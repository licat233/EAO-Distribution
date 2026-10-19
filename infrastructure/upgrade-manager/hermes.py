#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.request

import yaml

import release_pins


UPSTREAM_REPOSITORY = "https://github.com/NousResearch/hermes-agent.git"
UPSTREAM_BRANCH = "main"
UPSTREAM_LATEST_RELEASE_API = "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
JOB_RE = re.compile(r"^hermes-[a-z0-9-]{8,120}$")
CODEX_EVENT_STALE_TIMEOUT_KEY = "HERMES_CODEX_EVENT_STALE_TIMEOUT_SECONDS"
MIN_CODEX_EVENT_STALE_TIMEOUT_SECONDS = 120.0
PRODUCTION_PROFILES = (
    "general", "operations", "sales", "procurement",
    "finance", "management", "maintainer",
)
CRITICAL_SOURCE_FILES = (
    "hermes_cli/main.py",
    "hermes_cli/update_cmd.py",
    "hermes_cli/profiles.py",
    "hermes_cli/env_loader.py",
    "agent/chat_completion_helpers.py",
    "gateway/config.py",
    "gateway/run.py",
    "gateway/platforms/api_server.py",
)
CANDIDATE_TESTS = (
    "tests/hermes_cli/test_update_channel_stable.py",
    "tests/hermes_cli/test_update_no_gateway_restart.py",
    "tests/hermes_cli/test_update_launchd_restart_verification.py",
    "tests/hermes_cli/test_gateway_multiplex_status.py",
    "tests/hermes_cli/test_env_loader.py",
    "tests/agent/test_codex_ttfb_watchdog.py",
    "tests/gateway/test_multiplex_api_server_routing.py",
    "tests/gateway/test_multiplex_profile_authz.py",
)


class HermesUpgradeError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _require_dir(name: str, default: str = "") -> Path:
    value = _env(name, default)
    if not value:
        raise HermesUpgradeError(f"{name}_REQUIRED")
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise HermesUpgradeError(f"{name}_INVALID")
    return path


def _hermes_home() -> Path:
    return _require_dir("EAIO_HERMES_HOME", str(Path.home() / ".hermes"))


def _hermes_repo() -> Path:
    return _require_dir("EAIO_HERMES_REPO", str(_hermes_home() / "hermes-agent"))


def _hermes_bin() -> str:
    value = _env("EAIO_HERMES_BIN", str(Path.home() / ".local/bin/hermes"))
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise HermesUpgradeError("EAIO_HERMES_BIN_INVALID")
    return str(path)


def _hermes_python() -> str:
    value = _env("EAIO_HERMES_PYTHON", str(_hermes_repo() / "venv/bin/python"))
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise HermesUpgradeError("EAIO_HERMES_PYTHON_INVALID")
    return str(path)


def _uv_bin() -> str:
    value = _env("EAIO_HERMES_UV_BIN", str(_hermes_home() / "bin/uv"))
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise HermesUpgradeError("EAIO_HERMES_UV_BIN_INVALID")
    return str(path)


def _eao_repo() -> Path:
    return _require_dir("EAIO_REPO_ROOT")


def _state_dir() -> Path:
    path = _require_dir("EAIO_HERMES_UPGRADE_STATE_DIR")
    os.chmod(path, 0o700)
    return path


def _backup_root() -> Path:
    path = _require_dir("EAIO_HERMES_UPGRADE_BACKUP_ROOT")
    os.chmod(path, 0o700)
    return path


def _lock_dir() -> Path:
    return _state_dir() / "hermes-transaction.lock"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _lock_metadata() -> dict[str, Any] | None:
    path = _lock_dir() / "owner.json"
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else None
    except Exception:
        return None


def _write_lock_metadata(owner: str, operation: str, pid: int) -> None:
    lock = _lock_dir()
    payload = {
        "owner": owner,
        "operation": operation,
        "pid": int(pid),
        "created_at": _now(),
    }
    _write_json(lock / "owner.json", payload)


def _acquire_transaction_lock(owner: str, operation: str) -> None:
    lock = _lock_dir()
    for _ in range(2):
        try:
            lock.mkdir(mode=0o700)
            _write_lock_metadata(owner, operation, os.getpid())
            return
        except FileExistsError:
            meta = _lock_metadata() or {}
            pid = int(meta.get("pid") or 0)
            if _pid_alive(pid):
                raise HermesUpgradeError(
                    f"HERMES_UPGRADE_BUSY:{meta.get('operation','unknown')}:{meta.get('owner','unknown')}"
                )
            shutil.rmtree(lock, ignore_errors=True)
    raise HermesUpgradeError("HERMES_UPGRADE_LOCK_UNAVAILABLE")


def _adopt_transaction_lock(owner: str, operation: str) -> None:
    meta = _lock_metadata()
    if not meta or meta.get("owner") != owner:
        raise HermesUpgradeError("HERMES_UPGRADE_LOCK_OWNERSHIP_LOST")
    _write_lock_metadata(owner, operation, os.getpid())


def _release_transaction_lock(owner: str) -> None:
    lock = _lock_dir()
    meta = _lock_metadata()
    if not meta or meta.get("owner") != owner:
        return
    shutil.rmtree(lock, ignore_errors=True)


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 300,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    result = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=merged,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if check and result.returncode != 0:
        combined = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        detail = combined[-8000:]
        raise HermesUpgradeError(f"COMMAND_FAILED:{Path(args[0]).name}:{detail}")
    return result


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _git(*args: str, repo: Path | None = None, check: bool = True, timeout: int = 120):
    return _run(
        ["git", "-C", str(repo or _hermes_repo()), *args],
        check=check,
        timeout=timeout,
    )


def _head(repo: Path | None = None) -> str:
    value = _git("rev-parse", "HEAD", repo=repo).stdout.strip()
    if not SHA_RE.fullmatch(value):
        raise HermesUpgradeError("HERMES_HEAD_INVALID")
    return value


def _branch() -> str:
    return _git("branch", "--show-current").stdout.strip()


def _clean() -> bool:
    return not _git("status", "--porcelain").stdout.strip()


def _parse_project_version(text: str) -> str:
    in_project = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == "[project]":
            in_project = True
            continue
        if in_project and line.startswith("[") and line.endswith("]"):
            break
        if in_project:
            match = re.fullmatch(r'version\s*=\s*["\'](\d+\.\d+\.\d+)["\']', line)
            if match:
                return match.group(1)
    raise HermesUpgradeError("HERMES_VERSION_INVALID")


def _version_from_pyproject(path: Path) -> str:
    return _parse_project_version(path.read_text(encoding="utf-8"))


def _live_hermes_version() -> str:
    # Use Hermes' own local version resolver, not `hermes --version`: the latter
    # also makes a synchronous update-status request that can exceed 60 seconds.
    # Source installs may have 0.0.0 package metadata; the Git tag is authoritative.
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from hermes_cli.version_info import get_version_info; "
        "print(get_version_info().derived_version)"
    )
    result = _run(
        [_hermes_python(), "-I", "-c", probe, str(_hermes_repo())],
        check=False,
        timeout=30,
    )
    version = (result.stdout or "").strip()
    if result.returncode == 0 and re.fullmatch(r"\d+\.\d+\.\d+", version):
        return version
    raise HermesUpgradeError("HERMES_LIVE_VERSION_UNRESOLVED")


def _runtime_info() -> dict[str, Any]:
    repo = _hermes_repo()
    return {
        "commit": _head(repo),
        "branch": _branch(),
        "clean": _clean(),
        "version": _live_hermes_version(),
    }


def _latest_stable_release() -> dict[str, str]:
    last_error = ""
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(
                UPSTREAM_LATEST_RELEASE_API,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "EAO-Upgrade-Manager"},
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    if int(response.status) != 200:
                        raise HermesUpgradeError(
                            f"HERMES_UPSTREAM_RELEASE_HTTP:{response.status}"
                        )
                    payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                # GitHub's anonymous API quota may be exhausted on shared networks.
                # Reuse the operator's existing gh login without exposing its token.
                if exc.code != 403 or not shutil.which("gh"):
                    raise
                authenticated = _run(
                    ["gh", "api", "repos/NousResearch/hermes-agent/releases/latest"],
                    timeout=30,
                    check=False,
                )
                if authenticated.returncode != 0:
                    raise HermesUpgradeError(
                        "HERMES_AUTHENTICATED_RELEASE_CHECK_FAILED"
                    ) from exc
                payload = json.loads(authenticated.stdout)
            if payload.get("draft") or payload.get("prerelease"):
                raise HermesUpgradeError("HERMES_UPSTREAM_RELEASE_NOT_STABLE")
            tag = str(payload.get("tag_name") or "").strip()
            if not re.fullmatch(r"v[0-9A-Za-z._-]+", tag):
                raise HermesUpgradeError("HERMES_UPSTREAM_RELEASE_TAG_INVALID")

            result = _run(
                [
                    "git", "ls-remote", "--tags", UPSTREAM_REPOSITORY,
                    f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}",
                ],
                env={"GIT_TERMINAL_PROMPT": "0"},
                timeout=90,
            )
            exact_ref = f"refs/tags/{tag}"
            peeled_ref = f"{exact_ref}^{{}}"
            refs: dict[str, str] = {}
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) != 2:
                    continue
                sha, ref = parts
                if SHA_RE.fullmatch(sha):
                    refs[ref] = sha
            commit = refs.get(peeled_ref) or refs.get(exact_ref)
            if not commit:
                raise HermesUpgradeError("HERMES_UPSTREAM_RELEASE_COMMIT_UNRESOLVED")
            return {"tag": tag, "commit": commit}
        except (
            HermesUpgradeError,
            subprocess.TimeoutExpired,
            urllib.error.URLError,
            json.JSONDecodeError,
        ) as exc:
            last_error = str(exc)
            if attempt < 3:
                time.sleep(attempt * 2)
    raise HermesUpgradeError(f"HERMES_UPSTREAM_RELEASE_FAILED:{last_error}")


def _prepare_path(commit: str) -> Path:
    return _state_dir() / f"hermes-{commit}-prepare.json"


def _job_path(job_id: str) -> Path:
    if not JOB_RE.fullmatch(job_id):
        raise HermesUpgradeError("INVALID_HERMES_JOB_ID")
    return _state_dir() / f"{job_id}.json"


def _job_log_path(job_id: str) -> Path:
    if not JOB_RE.fullmatch(job_id):
        raise HermesUpgradeError("INVALID_HERMES_JOB_ID")
    return _state_dir() / f"{job_id}.log"


def _latest_job_id(*, successful_upgrade_only: bool = False) -> str:
    candidates = []
    for path in _state_dir().glob("hermes-*.json"):
        job_id = path.stem
        if not JOB_RE.fullmatch(job_id):
            continue
        try:
            data = _read_json(path)
        except Exception:
            continue
        if successful_upgrade_only and data.get("status") != "UPGRADED":
            continue
        candidates.append((path.stat().st_mtime, job_id))
    if not candidates:
        raise HermesUpgradeError(
            "NO_SUCCESSFUL_HERMES_UPGRADE_JOB"
            if successful_upgrade_only
            else "NO_HERMES_UPGRADE_JOB"
        )
    return max(candidates)[1]


def _frozen_repo(commit: str) -> Path:
    if not SHA_RE.fullmatch(commit):
        raise HermesUpgradeError("INVALID_HERMES_COMMIT")
    return _state_dir() / "frozen" / f"{commit}.git"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.chmod(path, 0o600)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise HermesUpgradeError(f"STATE_FILE_MISSING:{path.name}")
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise HermesUpgradeError("STATE_FILE_INVALID")
    return value


def _create_frozen_remote(commit: str, destination: Path, source: str) -> None:
    if not SHA_RE.fullmatch(commit):
        raise HermesUpgradeError("INVALID_HERMES_COMMIT")
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run(["git", "init", "--bare", str(destination)], timeout=30)
    fetch_error = ""
    for attempt in range(1, 4):
        try:
            _run(
                [
                    "git", "-C", str(destination), "fetch",
                    source, f"{commit}:refs/heads/{UPSTREAM_BRANCH}",
                ],
                env={"GIT_TERMINAL_PROMPT": "0"},
                timeout=1200,
            )
            fetch_error = ""
            break
        except (HermesUpgradeError, subprocess.TimeoutExpired) as exc:
            fetch_error = str(exc)
            if attempt < 3:
                time.sleep(attempt * 2)
    if fetch_error:
        raise HermesUpgradeError(f"HERMES_FROZEN_FETCH_FAILED:{fetch_error}")
    observed = _git(
        "rev-parse", f"refs/heads/{UPSTREAM_BRANCH}", repo=destination
    ).stdout.strip()
    if observed != commit:
        raise HermesUpgradeError("FROZEN_REMOTE_COMMIT_MISMATCH")


def _candidate_version(frozen: Path, commit: str, release_tag: str = "") -> str:
    raw = _git("show", f"{commit}:pyproject.toml", repo=frozen).stdout
    try:
        package_version = _parse_project_version(raw)
    except HermesUpgradeError as exc:
        raise HermesUpgradeError("CANDIDATE_VERSION_INVALID") from exc
    if not release_tag:
        return package_version
    if not re.fullmatch(r"v\d+\.\d+\.\d+", release_tag):
        raise HermesUpgradeError("CANDIDATE_RELEASE_TAG_INVALID")
    tagged_commit = _git("rev-parse", f"refs/tags/{release_tag}^{{}}", repo=frozen).stdout.strip()
    if tagged_commit != commit:
        raise HermesUpgradeError("CANDIDATE_RELEASE_TAG_COMMIT_MISMATCH")
    version = release_tag[1:]
    if package_version not in (version, "0.0.0"):
        raise HermesUpgradeError("CANDIDATE_PACKAGE_VERSION_CONFLICT")
    return version


def _efficiency_baseline() -> dict[str, Any] | None:
    script = _eao_repo() / "scripts/hermes-efficiency-baseline.py"
    if not script.is_file():
        return None
    result = _run(
        [sys.executable, str(script), "--format", "json"],
        cwd=_eao_repo(),
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        return {"status": "FAILED", "returncode": result.returncode}
    try:
        payload = json.loads(result.stdout)
        return {"status": "PASS", "data": payload}
    except Exception:
        return {"status": "FAILED", "reason": "invalid-json"}


def check_hermes_upgrade() -> dict[str, Any]:
    runtime = _runtime_info()
    frozen = release_pins.pin("hermes", target=True)
    release = {"commit": frozen["commit"], "tag": frozen["tag"]} if frozen else _latest_stable_release()
    target_policy = "certified_eao_release_exact" if frozen else "latest_stable_release"
    target = release["commit"]
    status = "CURRENT" if runtime["commit"] == target else "UPDATE_AVAILABLE"
    try:
        shared_env = _shared_gateway_codex_watchdog_contract()
        shared_env_status = "PASS"
    except HermesUpgradeError as exc:
        shared_env = {"error": str(exc)}
        shared_env_status = "FAIL"
    try:
        profile_routes = _production_profile_model_route_contract()
        profile_route_status = "PASS"
    except HermesUpgradeError as exc:
        profile_routes = {"error": str(exc)}
        profile_route_status = "FAIL"
    next_action = "prepare" if status == "UPDATE_AVAILABLE" else "none"
    if shared_env_status != "PASS":
        next_action = "reconcile_shared_gateway_env"
    elif profile_route_status != "PASS":
        next_action = "reconcile_profile_model_routes"
    return {
        "status": status,
        "component": "hermes_agent",
        "checked_at": _now(),
        "current_version": runtime["version"],
        "current_commit": runtime["commit"],
        "branch": runtime["branch"],
        "working_tree_clean": runtime["clean"],
        "target_commit": target,
        "target_release_tag": release["tag"],
        "target_policy": target_policy,
        "shared_gateway_codex_watchdog": shared_env,
        "shared_gateway_env_status": shared_env_status,
        "profile_model_routes": profile_routes,
        "profile_model_route_status": profile_route_status,
        "next_action": next_action,
    }


_SENSITIVE_KEY_FRAGMENTS = (
    "api_key", "apikey", "token", "secret", "password", "credential",
)


def _sanitize_config_value(value: Any, *, parent_key: str = "") -> Any:
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, child in value.items():
            key_text = str(key).lower()
            if parent_key == "mcp_servers" and key_text == "env":
                out[key] = {
                    env_key: "__EAO_CANDIDATE_REDACTED__"
                    for env_key in child
                } if isinstance(child, dict) else {}
                continue
            if key_text == "env" and isinstance(child, dict):
                out[key] = {
                    env_key: "__EAO_CANDIDATE_REDACTED__"
                    for env_key in child
                }
                continue
            if any(fragment in key_text for fragment in _SENSITIVE_KEY_FRAGMENTS):
                if isinstance(child, (str, int, float, bool)) or child is None:
                    out[key] = "__EAO_CANDIDATE_REDACTED__"
                    continue
            out[key] = _sanitize_config_value(child, parent_key=key_text)
        return out
    if isinstance(value, list):
        return [_sanitize_config_value(item, parent_key=parent_key) for item in value]
    return value


def _write_sanitized_yaml(source: Path, destination: Path) -> None:
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    sanitized = _sanitize_config_value(data)
    destination.write_text(
        yaml.safe_dump(sanitized, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    os.chmod(destination, 0o600)


def _copy_sanitized_profile_state(target_home: Path) -> list[str]:
    source_home = _hermes_home()
    target_home.mkdir(parents=True, exist_ok=True)
    root_cfg = source_home / "config.yaml"
    if root_cfg.is_file():
        _write_sanitized_yaml(root_cfg, target_home / "config.yaml")
    copied = []
    for profile in PRODUCTION_PROFILES:
        src = source_home / "profiles" / profile
        dst = target_home / "profiles" / profile
        if not src.is_dir():
            raise HermesUpgradeError(f"PRODUCTION_PROFILE_MISSING:{profile}")
        dst.mkdir(parents=True, exist_ok=True)
        cfg = src / "config.yaml"
        if cfg.is_file():
            _write_sanitized_yaml(cfg, dst / "config.yaml")
        for name in ("SOUL.md", ".no-bundled-skills"):
            p = src / name
            if p.is_file():
                shutil.copy2(p, dst / name)
        copied.append(profile)
    return copied


def _candidate_multiplex_watchdog_contract(source: Path) -> dict[str, Any]:
    watchdog = source / "agent/chat_completion_helpers.py"
    env_loader = source / "hermes_cli/env_loader.py"
    watchdog_text = watchdog.read_text(encoding="utf-8")
    env_loader_text = env_loader.read_text(encoding="utf-8")
    if CODEX_EVENT_STALE_TIMEOUT_KEY not in watchdog_text:
        raise HermesUpgradeError(
            "CANDIDATE_CODEX_EVENT_STALE_TIMEOUT_CONTRACT_MISSING"
        )
    if "multiplex: skipping process-global dotenv load for routed" not in env_loader_text:
        raise HermesUpgradeError(
            "CANDIDATE_MULTIPLEX_DOTENV_SCOPE_CONTRACT_MISSING"
        )
    return {
        "codex_watchdog_env_contract": "PASS",
        "multiplex_dotenv_scope_contract": "PASS",
    }


def _candidate_acceptance(frozen: Path, commit: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="eao-hermes-candidate-") as tmp:
        root = Path(tmp)
        source = root / "source"
        _run(
            [
                "git", f"--git-dir={frozen}", "worktree", "add",
                "--detach", str(source), commit,
            ],
            timeout=120,
        )
        try:
            for rel in CRITICAL_SOURCE_FILES:
                if not (source / rel).is_file():
                    raise HermesUpgradeError(f"CANDIDATE_CRITICAL_FILE_MISSING:{rel}")
            watchdog_contract = _candidate_multiplex_watchdog_contract(source)
            _run(
                [
                    _hermes_python(), "-m", "py_compile",
                    *[str(source / rel) for rel in CRITICAL_SOURCE_FILES],
                ],
                timeout=120,
            )

            candidate_env = source / ".venv"
            env = {
                "UV_PROJECT_ENVIRONMENT": str(candidate_env),
                "UV_CACHE_DIR": str(_state_dir() / "uv-cache"),
            }
            _run(
                [
                    _uv_bin(), "sync", "--locked",
                    "--group", "dev",
                    "--extra", "messaging",
                ],
                cwd=source,
                env=env,
                timeout=1200,
            )
            candidate_python = candidate_env / "bin/python"
            candidate_hermes = candidate_env / "bin/hermes"
            if not candidate_hermes.is_file():
                raise HermesUpgradeError("CANDIDATE_HERMES_ENTRYPOINT_MISSING")

            sanitized_home = root / "home"
            test_home = root / "test-home"
            test_home.mkdir(parents=True, exist_ok=True)
            profiles = _copy_sanitized_profile_state(sanitized_home)
            base_env = {
                "HOME": str(test_home),
                "HERMES_HOME": str(sanitized_home),
                "PATH": f"{candidate_env / 'bin'}:{os.environ.get('PATH', '')}",
            }
            version = _run(
                [str(candidate_hermes), "--version"],
                cwd=source,
                env=base_env,
                timeout=60,
            ).stdout.strip().splitlines()[0]

            for profile in profiles:
                profile_env = dict(base_env)
                profile_env["HERMES_PROFILE"] = profile
                _run(
                    [str(candidate_hermes), "profile", "show", profile],
                    cwd=source,
                    env=profile_env,
                    timeout=60,
                )

            _run(
                [
                    str(source / "scripts/run_tests.sh"),
                    *CANDIDATE_TESTS,
                    "-q",
                ],
                cwd=source,
                env=base_env,
                timeout=1200,
            )
            return {
                "critical_source_compile": "PASS",
                "isolated_locked_dependency_sync": "PASS",
                "candidate_cli": "PASS",
                "candidate_version_line": version,
                "profile_config_parse": f"PASS:{len(profiles)}",
                "selected_upstream_tests": f"PASS:{len(CANDIDATE_TESTS)}",
                **watchdog_contract,
            }
        finally:
            _run(
                ["git", f"--git-dir={frozen}", "worktree", "remove", "--force", str(source)],
                timeout=120,
                check=False,
            )


def _prepare_hermes_upgrade_unlocked(target_commit: str = "") -> dict[str, Any]:
    runtime = _runtime_info()
    if runtime["branch"] != UPSTREAM_BRANCH:
        raise HermesUpgradeError("HERMES_NOT_ON_MAIN")
    if not runtime["clean"]:
        raise HermesUpgradeError("HERMES_WORKTREE_DIRTY")
    shared_gateway_env = _shared_gateway_codex_watchdog_contract()
    profile_model_routes = _production_profile_model_route_contract()

    frozen = release_pins.pin("hermes", target=True)
    if frozen is None:
        release = _latest_stable_release()
        target_policy = "latest_stable_release"
    else:
        if not frozen["tag"]:
            raise HermesUpgradeError("DISTRIBUTION_HERMES_TAG_MISSING")
        release = {"commit": frozen["commit"], "tag": frozen["tag"]}
        target_policy = "certified_eao_release_exact"
    stable_commit = release["commit"]
    target = target_commit.strip() or stable_commit
    if not SHA_RE.fullmatch(target):
        raise HermesUpgradeError("INVALID_HERMES_TARGET_COMMIT")
    if target != stable_commit:
        if frozen is None:
            raise HermesUpgradeError("HERMES_TARGET_MUST_MATCH_LATEST_STABLE_RELEASE")
        raise HermesUpgradeError("HERMES_TARGET_MUST_MATCH_APPROVED_RELEASE")
    if target == runtime["commit"]:
        return {
            "status": "ALREADY_CURRENT",
            "component": "hermes_agent",
            "current_commit": runtime["commit"],
            "target_commit": target,
            "target_release_tag": release["tag"],
            "target_policy": target_policy,
            "current_version": runtime["version"],
            "shared_gateway_codex_watchdog": shared_gateway_env,
            "profile_model_routes": profile_model_routes,
        }

    frozen = _frozen_repo(target)
    report: dict[str, Any] = {
        "status": "PREPARING",
        "component": "hermes_agent",
        "prepared_at": _now(),
        "current_commit": runtime["commit"],
        "current_version": runtime["version"],
        "target_commit": target,
        "target_release_tag": release["tag"],
        "target_policy": target_policy,
        "checks": {},
    }
    path = _prepare_path(target)
    report["checks"]["shared_gateway_codex_watchdog"] = shared_gateway_env
    report["checks"]["profile_model_routes"] = profile_model_routes
    try:
        _create_frozen_remote(target, frozen, UPSTREAM_REPOSITORY)
        report["checks"]["exact_commit_frozen_remote"] = "PASS"
        report["target_version"] = _candidate_version(frozen, target, release["tag"])
        report["checks"].update(_candidate_acceptance(frozen, target))
        efficiency = _efficiency_baseline()
        if efficiency is not None and efficiency.get("status") != "PASS":
            raise HermesUpgradeError("HERMES_EFFICIENCY_BASELINE_FAILED")
        report["efficiency_before"] = efficiency
        report["frozen_remote"] = str(frozen)
        report["status"] = "READY_FOR_UPGRADE"
        report["approval_required"] = True
        report["gateway_restart_expected"] = True
        report["rollback_required"] = True
    except Exception as exc:
        report["status"] = "PREPARE_FAILED"
        report["error"] = str(exc)
    _write_json(path, report)
    report["report_file"] = str(path)
    return report


def prepare_hermes_upgrade(target_commit: str = "") -> dict[str, Any]:
    owner = f"prepare-{os.getpid()}-{_stamp().lower()}"
    _acquire_transaction_lock(owner, "prepare")
    try:
        return _prepare_hermes_upgrade_unlocked(target_commit)
    finally:
        _release_transaction_lock(owner)


def _load_prepare(commit: str) -> dict[str, Any]:
    if not SHA_RE.fullmatch(commit):
        raise HermesUpgradeError("INVALID_HERMES_TARGET_COMMIT")
    data = _read_json(_prepare_path(commit))
    if data.get("status") != "READY_FOR_UPGRADE":
        raise HermesUpgradeError("HERMES_PREPARE_NOT_READY")
    if data.get("target_commit") != commit:
        raise HermesUpgradeError("HERMES_PREPARE_TARGET_MISMATCH")
    frozen = Path(str(data.get("frozen_remote", ""))).resolve()
    if frozen != _frozen_repo(commit).resolve() or not frozen.is_dir():
        raise HermesUpgradeError("HERMES_FROZEN_REMOTE_MISSING")
    observed = _git(
        "rev-parse", f"refs/heads/{UPSTREAM_BRANCH}", repo=frozen
    ).stdout.strip()
    if observed != commit:
        raise HermesUpgradeError("HERMES_FROZEN_REMOTE_CHANGED")
    return data


def _backup_dir(job_id: str) -> Path:
    path = (_backup_root() / job_id).resolve()
    if path.parent != _backup_root().resolve():
        raise HermesUpgradeError("HERMES_BACKUP_PATH_INVALID")
    path.mkdir(parents=True, exist_ok=False)
    os.chmod(path, 0o700)
    return path


def _update_job(job_id: str, **values: Any) -> dict[str, Any]:
    path = _job_path(job_id)
    data = _read_json(path) if path.exists() else {"job_id": job_id}
    data.update(values)
    data["updated_at"] = _now()
    _write_json(path, data)
    return data


def _profile_model_route(profile: str) -> dict[str, str]:
    path = _hermes_home() / "profiles" / profile / "config.yaml"
    if not path.is_file():
        raise HermesUpgradeError(f"HERMES_PROFILE_CONFIG_MISSING:{profile}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    model = data.get("model")
    if not isinstance(model, dict):
        raise HermesUpgradeError(f"HERMES_PROFILE_MODEL_CONFIG_INVALID:{profile}")
    provider = str(model.get("provider") or "").strip()
    default_model = str(model.get("default") or "").strip()
    base_url = str(model.get("base_url") or "").strip()
    if not provider:
        raise HermesUpgradeError(f"HERMES_PROFILE_PROVIDER_UNRESOLVED:{profile}")
    if not default_model:
        raise HermesUpgradeError(f"HERMES_PROFILE_MODEL_UNRESOLVED:{profile}")
    if provider.lower() == "openai-codex" and base_url:
        raise HermesUpgradeError(
            f"HERMES_PROFILE_CODEX_CUSTOM_BASE_URL_FORBIDDEN:{profile}"
        )
    return {
        "provider": provider,
        "model": default_model,
        "base_url": base_url,
    }


def _production_profile_model_route_contract() -> dict[str, Any]:
    profiles: dict[str, Any] = {}
    for profile in PRODUCTION_PROFILES:
        route = _profile_model_route(profile)
        profiles[profile] = {
            "provider": route["provider"],
            "model": route["model"],
            "custom_base_url": bool(route["base_url"]),
        }
    return {"status": "PASS", "profiles": profiles}


def _profile_provider(profile: str) -> str:
    return _profile_model_route(profile)["provider"]


def _dotenv_value(path: Path, key: str) -> str | None:
    if not path.is_file():
        return None
    value = None
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, sep, raw_value = line.partition("=")
        if not sep or name.strip() != key:
            continue
        candidate = raw_value.strip()
        if len(candidate) >= 2 and candidate[0] == candidate[-1] and candidate[0] in {"'", '"'}:
            candidate = candidate[1:-1]
        elif " #" in candidate:
            candidate = candidate.split(" #", 1)[0].rstrip()
        value = candidate
    return value


def _shared_gateway_codex_watchdog_contract() -> dict[str, Any]:
    env_path = _hermes_home() / ".env"
    raw = _dotenv_value(env_path, CODEX_EVENT_STALE_TIMEOUT_KEY)
    if raw is None:
        raise HermesUpgradeError(
            f"HERMES_SHARED_GATEWAY_ENV_MISSING:{CODEX_EVENT_STALE_TIMEOUT_KEY}"
        )
    try:
        seconds = float(raw)
    except ValueError as exc:
        raise HermesUpgradeError(
            f"HERMES_SHARED_GATEWAY_CODEX_WATCHDOG_INVALID:{raw}"
        ) from exc
    if seconds < MIN_CODEX_EVENT_STALE_TIMEOUT_SECONDS:
        raise HermesUpgradeError(
            "HERMES_SHARED_GATEWAY_CODEX_WATCHDOG_TOO_LOW:"
            f"{seconds:g}:{MIN_CODEX_EVENT_STALE_TIMEOUT_SECONDS:g}"
        )
    return {
        "shared_gateway_env": "PASS",
        "codex_event_stale_timeout_seconds": seconds,
        "minimum_required_seconds": MIN_CODEX_EVENT_STALE_TIMEOUT_SECONDS,
        "scope": "HERMES_HOME/.env",
    }


def _docker_bin() -> str:
    value = _env("EAIO_DOCKER_BIN", "docker")
    resolved = shutil.which(str(Path(value).expanduser()) if "/" in value else value)
    if not resolved or not Path(resolved).is_file():
        raise HermesUpgradeError("EAIO_DOCKER_BIN_INVALID")
    # Preserve wrapper/symlink argv[0]. OrbStack's docker shim dispatches by the
    # invoked command name and fails if resolved to its docker-tools target.
    return resolved


def _gateway_host() -> str:
    return _env("EAIO_HERMES_GATEWAY_HOST", "127.0.0.1")


def _gateway_port() -> int:
    raw = _env("EAIO_HERMES_GATEWAY_PORT", "8642")
    try:
        port = int(raw)
    except ValueError as exc:
        raise HermesUpgradeError("EAIO_HERMES_GATEWAY_PORT_INVALID") from exc
    if not 1 <= port <= 65535:
        raise HermesUpgradeError("EAIO_HERMES_GATEWAY_PORT_INVALID")
    return port


def _gateway_health_url() -> str:
    return _env(
        "EAIO_HERMES_GATEWAY_HEALTH_URL",
        f"http://{_gateway_host()}:{_gateway_port()}/health",
    )


def _openwebui_gateway_health_url() -> str:
    return _env(
        "EAIO_HERMES_OPENWEBUI_GATEWAY_HEALTH_URL",
        f"http://host.docker.internal:{_gateway_port()}/health",
    )


def _openwebui_container() -> str:
    value = _env("EAIO_OPENWEBUI_CONTAINER", "eaio-open-webui")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise HermesUpgradeError("EAIO_OPENWEBUI_CONTAINER_INVALID")
    return value


def _health_payload(url: str, *, timeout: float = 5.0) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            status = int(response.status)
            raw = response.read(4096).decode("utf-8", errors="replace")
    except Exception as exc:
        raise HermesUpgradeError(f"HERMES_GATEWAY_HEALTH_UNREACHABLE:{url}:{exc}") from exc
    if status != 200:
        raise HermesUpgradeError(f"HERMES_GATEWAY_HEALTH_HTTP:{status}")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HermesUpgradeError("HERMES_GATEWAY_HEALTH_INVALID_JSON") from exc
    if payload.get("status") != "ok" or payload.get("platform") != "hermes-agent":
        raise HermesUpgradeError("HERMES_GATEWAY_HEALTH_IDENTITY_MISMATCH")
    return payload


def _probe_gateway_runtime_chain() -> dict[str, Any]:
    gateway = _run(
        [_hermes_bin(), "gateway", "list"],
        timeout=90,
        check=False,
    )
    if gateway.returncode != 0:
        detail = ((gateway.stdout or "") + "\n" + (gateway.stderr or "")).strip()
        raise HermesUpgradeError(
            f"HERMES_GATEWAY_PROCESS_UNAVAILABLE:{detail[-2000:]}"
        )
    for profile in ("default", *PRODUCTION_PROFILES):
        if profile not in gateway.stdout:
            raise HermesUpgradeError(f"HERMES_GATEWAY_PROFILE_MISSING:{profile}")

    host = _gateway_host()
    port = _gateway_port()
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError as exc:
        raise HermesUpgradeError(
            f"HERMES_GATEWAY_LISTENER_UNAVAILABLE:{host}:{port}:{exc}"
        ) from exc

    host_health = _health_payload(_gateway_health_url())

    script = (
        "import json,sys,urllib.request;"
        "r=urllib.request.urlopen(sys.argv[1],timeout=5);"
        "raw=r.read(4096).decode();"
        "p=json.loads(raw);"
        "assert r.status==200 and p.get('status')=='ok' "
        "and p.get('platform')=='hermes-agent';"
        "print(json.dumps(p,sort_keys=True))"
    )
    container_health = _run(
        [
            _docker_bin(), "exec", _openwebui_container(), "python3", "-c",
            script, _openwebui_gateway_health_url(),
        ],
        timeout=30,
        check=False,
    )
    if container_health.returncode != 0:
        detail = ((container_health.stdout or "") + "\n" + (container_health.stderr or "")).strip()
        raise HermesUpgradeError(
            f"HERMES_OPENWEBUI_GATEWAY_UNREACHABLE:{detail[-2000:]}"
        )

    return {
        "gateway_process": "PASS",
        "gateway_profiles": f"PASS:{1 + len(PRODUCTION_PROFILES)}",
        "gateway_listener": f"PASS:{host}:{port}",
        "gateway_health": f"PASS:{host_health.get('version', 'unknown')}",
        "openwebui_to_gateway": "PASS",
    }


def _gateway_chain_error(exc: Exception) -> bool:
    text = str(exc)
    return text.startswith(
        (
            "HERMES_GATEWAY_PROCESS_UNAVAILABLE:",
            "HERMES_GATEWAY_PROFILE_MISSING:",
            "HERMES_GATEWAY_LISTENER_UNAVAILABLE:",
            "HERMES_GATEWAY_HEALTH_",
            "HERMES_OPENWEBUI_GATEWAY_UNREACHABLE:",
        )
    )


def _wait_for_listener_release(timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    host, port = _gateway_host(), _gateway_port()
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                pass
        except OSError:
            return
        time.sleep(0.5)
    raise HermesUpgradeError(f"HERMES_GATEWAY_PORT_NOT_RELEASED:{host}:{port}")


def _wait_for_gateway_chain(timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error = "HERMES_GATEWAY_CHAIN_NOT_READY"
    while time.monotonic() < deadline:
        try:
            return _probe_gateway_runtime_chain()
        except HermesUpgradeError as exc:
            if not _gateway_chain_error(exc):
                raise
            last_error = str(exc)
            time.sleep(1)
    raise HermesUpgradeError(f"HERMES_GATEWAY_CHAIN_TIMEOUT:{last_error}")


def _clean_gateway_restart() -> dict[str, Any]:
    _run([_hermes_bin(), "gateway", "stop"], timeout=120, check=False)
    _wait_for_listener_release()
    restarted = _run(
        [_hermes_bin(), "gateway", "start"],
        timeout=180,
        check=False,
    )
    if restarted.returncode != 0:
        detail = ((restarted.stdout or "") + "\n" + (restarted.stderr or "")).strip()
        raise HermesUpgradeError(f"HERMES_GATEWAY_RECOVERY_START_FAILED:{detail[-2000:]}")
    return _wait_for_gateway_chain()


def _verify_profiles_and_gateway(expected_commit: str) -> dict[str, Any]:
    observed = _head()
    if observed != expected_commit:
        raise HermesUpgradeError(
            f"HERMES_COMMIT_MISMATCH:{observed}:{expected_commit}"
        )
    if not _clean():
        raise HermesUpgradeError("HERMES_WORKTREE_DIRTY_AFTER_UPDATE")

    shared_gateway_env = _shared_gateway_codex_watchdog_contract()
    profile_model_routes = _production_profile_model_route_contract()
    gateway_chain = _probe_gateway_runtime_chain()

    for profile in PRODUCTION_PROFILES:
        env = {"HERMES_PROFILE": profile}
        _run(
            [_hermes_bin(), "profile", "show", profile],
            env=env,
            timeout=60,
        )
        provider = _profile_provider(profile)
        auth = _run(
            [_hermes_bin(), "auth", "status", provider],
            env=env,
            timeout=60,
            check=False,
        )
        if auth.returncode != 0:
            raise HermesUpgradeError(f"HERMES_PROFILE_AUTH_STATUS_FAILED:{profile}")

    version = _live_hermes_version()
    efficiency = _efficiency_baseline()
    if efficiency is not None and efficiency.get("status") != "PASS":
        raise HermesUpgradeError("HERMES_POST_UPGRADE_EFFICIENCY_BASELINE_FAILED")
    return {
        "status": "PASS",
        "commit": observed,
        "version": version,
        **gateway_chain,
        "shared_gateway_codex_watchdog": shared_gateway_env,
        "profile_model_routes": profile_model_routes,
        "profile_parse": f"PASS:{len(PRODUCTION_PROFILES)}",
        "profile_auth_status": f"PASS:{len(PRODUCTION_PROFILES)}",
        "efficiency_after": efficiency,
    }


def verify_hermes_upgrade(
    expected_commit: str = "",
    job_id: str = "",
) -> dict[str, Any]:
    if job_id:
        if job_id == "latest":
            job_id = _latest_job_id()
        data = _read_json(_job_path(job_id))
        status = str(data.get("status", "UNKNOWN"))
        if status in {
            "QUEUED", "RUNNING", "BACKING_UP", "UPDATING",
            "VERIFYING", "RECOVERING_GATEWAY", "ROLLING_BACK",
        }:
            return {
                "status": status,
                "job_id": job_id,
                "started_at": data.get("started_at"),
                "updated_at": data.get("updated_at"),
            }
        return data

    target = expected_commit.strip() or _head()
    if not SHA_RE.fullmatch(target):
        raise HermesUpgradeError("INVALID_HERMES_EXPECTED_COMMIT")
    result = _verify_profiles_and_gateway(target)
    result["component"] = "hermes_agent"
    result["verified_at"] = _now()
    return result


def _save_remote_state() -> dict[str, str | None]:
    origin = _git("remote", "get-url", "origin").stdout.strip()
    upstream = _git("remote", "get-url", "upstream", check=False)
    return {
        "origin": origin,
        "upstream": upstream.stdout.strip() if upstream.returncode == 0 else None,
    }


def _set_frozen_origin(frozen: Path) -> dict[str, str | None]:
    state = _save_remote_state()
    _git("remote", "set-url", "origin", str(frozen))
    if state["upstream"]:
        _git("remote", "remove", "upstream")
    return state


def _restore_remotes(state: dict[str, str | None]) -> None:
    _git("remote", "set-url", "origin", str(state["origin"]))
    if state.get("upstream"):
        _git("remote", "remove", "upstream", check=False)
        _git("remote", "add", "upstream", str(state["upstream"]))


def _full_backup(backup_dir: Path) -> Path:
    output = backup_dir / "hermes-home.zip"
    result = _run(
        [_hermes_bin(), "backup", "-o", str(output), "-k", "0"],
        timeout=1200,
    )
    if not output.is_file() or output.stat().st_size == 0:
        raise HermesUpgradeError(f"HERMES_FULL_BACKUP_MISSING:{result.stdout[-500:]}")
    return output


def _create_local_rollback_remote(
    commit: str,
    backup_dir: Path,
    source_remote: Path,
) -> Path:
    destination = backup_dir / "rollback.git"
    # The prepared candidate remote is a complete, transaction-frozen object graph.
    # Copy the accepted old commit from that local source instead of re-downloading
    # hundreds of thousands of objects or trusting the live shallow checkout.
    _create_frozen_remote(commit, destination, str(source_remote))
    return destination


def _rollback_worker(job_id: str, source_job: dict[str, Any]) -> dict[str, Any]:
    old_commit = str(source_job["from_commit"])
    backup_zip = Path(str(source_job["backup_zip"])).resolve()
    rollback_remote = Path(str(source_job["rollback_remote"])).resolve()
    if not backup_zip.is_file() or not rollback_remote.is_dir():
        raise HermesUpgradeError("HERMES_ROLLBACK_MATERIAL_MISSING")

    _update_job(job_id, status="ROLLING_BACK")
    _run([_hermes_bin(), "gateway", "stop"], timeout=120, check=False)
    remotes = _set_frozen_origin(rollback_remote)
    try:
        _git("fetch", "origin", UPSTREAM_BRANCH, timeout=180)
        _git("reset", "--hard", old_commit)
        _run(
            [_hermes_bin(), "import", "--force", str(backup_zip)],
            timeout=1200,
        )
        _run(
            [
                _hermes_bin(), "update", "--yes", "--no-backup",
                "--no-gateway-restart",
            ],
            timeout=1800,
        )
        _clean_gateway_restart()
    finally:
        _restore_remotes(remotes)

    verification = _verify_profiles_and_gateway(old_commit)
    return {
        "status": "ROLLED_BACK",
        "restored_commit": old_commit,
        "verification": verification,
    }


def _verify_after_apply_with_gateway_recovery(
    job_id: str,
    target: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    try:
        return _verify_profiles_and_gateway(target), None
    except HermesUpgradeError as exc:
        if not _gateway_chain_error(exc):
            raise
        _update_job(
            job_id,
            status="RECOVERING_GATEWAY",
            gateway_recovery_trigger=str(exc),
        )
        _clean_gateway_restart()
        verification = _verify_profiles_and_gateway(target)
        return verification, {
            "status": "RECOVERED",
            "trigger": str(exc),
            "recovered_at": _now(),
        }


def _apply_worker(job_id: str) -> None:
    job = _read_json(_job_path(job_id))
    target = str(job["target_commit"])
    prepare = _load_prepare(target)
    runtime = _runtime_info()
    if runtime["commit"] != prepare["current_commit"]:
        raise HermesUpgradeError("HERMES_RUNTIME_CHANGED_AFTER_PREPARE")
    if runtime["branch"] != UPSTREAM_BRANCH or not runtime["clean"]:
        raise HermesUpgradeError("HERMES_RUNTIME_NOT_SAFE_FOR_APPLY")
    _shared_gateway_codex_watchdog_contract()

    _update_job(job_id, status="BACKING_UP", from_commit=runtime["commit"])
    backup_dir = _backup_dir(job_id)
    backup_zip = _full_backup(backup_dir)
    rollback_remote = _create_local_rollback_remote(
        runtime["commit"],
        backup_dir,
        Path(prepare["frozen_remote"]),
    )
    _update_job(
        job_id,
        backup_zip=str(backup_zip),
        rollback_remote=str(rollback_remote),
        status="UPDATING",
    )

    remotes = _set_frozen_origin(Path(prepare["frozen_remote"]))
    try:
        _run(
            [_hermes_bin(), "update", "--yes"],
            timeout=2400,
        )
    finally:
        _restore_remotes(remotes)

    _update_job(job_id, status="VERIFYING")
    verification, gateway_recovery = _verify_after_apply_with_gateway_recovery(
        job_id,
        target,
    )
    _update_job(
        job_id,
        status="UPGRADED",
        completed_at=_now(),
        to_commit=target,
        verification=verification,
        gateway_recovery=gateway_recovery,
    )


def _worker_unlocked(job_id: str) -> int:
    try:
        _update_job(job_id, status="RUNNING", started_at=_now())
        job = _read_json(_job_path(job_id))
        if job.get("mode") == "rollback":
            source = _read_json(_job_path(str(job["source_job_id"])))
            result = _rollback_worker(job_id, source)
            _update_job(job_id, completed_at=_now(), **result)
            return 0

        try:
            _apply_worker(job_id)
            return 0
        except Exception as exc:
            current = _read_json(_job_path(job_id))
            if current.get("backup_zip") and current.get("rollback_remote"):
                try:
                    result = _rollback_worker(job_id, current)
                    _update_job(
                        job_id,
                        status="UPGRADE_FAILED_AUTO_ROLLED_BACK",
                        error=str(exc),
                        rollback=result,
                        completed_at=_now(),
                    )
                    return 1
                except Exception as rollback_exc:
                    _update_job(
                        job_id,
                        status="UPGRADE_FAILED_ROLLBACK_FAILED",
                        error=str(exc),
                        rollback_error=str(rollback_exc),
                        completed_at=_now(),
                    )
                    return 2
            raise
    except Exception as exc:
        _update_job(
            job_id,
            status="FAILED",
            error=str(exc),
            completed_at=_now(),
        )
        return 1


def _worker(job_id: str) -> int:
    _adopt_transaction_lock(job_id, "worker")
    try:
        return _worker_unlocked(job_id)
    finally:
        _release_transaction_lock(job_id)


def start_hermes_upgrade(target_commit: str) -> dict[str, Any]:
    target = target_commit.strip()
    prepare = _load_prepare(target)
    runtime = _runtime_info()
    if runtime["commit"] != prepare["current_commit"]:
        raise HermesUpgradeError("HERMES_RUNTIME_CHANGED_AFTER_PREPARE")
    if not runtime["clean"]:
        raise HermesUpgradeError("HERMES_WORKTREE_DIRTY")

    job_id = f"hermes-upgrade-{target[:12]}-{_stamp().lower()}"
    _acquire_transaction_lock(job_id, "apply")
    try:
        _write_json(
            _job_path(job_id),
            {
                "job_id": job_id,
                "mode": "upgrade",
                "status": "QUEUED",
                "created_at": _now(),
                "target_commit": target,
                "target_version": prepare.get("target_version"),
                "from_commit": runtime["commit"],
                "from_version": runtime["version"],
            },
        )
        log = _job_log_path(job_id).open("ab")
        try:
            subprocess.Popen(
                [
                    _hermes_python(), str(Path(__file__).resolve()),
                    "worker", "--job-id", job_id,
                ],
                cwd=str(_eao_repo()),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            log.close()
    except Exception:
        _release_transaction_lock(job_id)
        raise
    return {
        "status": "UPGRADE_STARTED",
        "component": "hermes_agent",
        "job_id": job_id,
        "target_commit": target,
        "target_version": prepare.get("target_version"),
        "gateway_restart_expected": True,
        "verify_with_job_id": job_id,
    }


def start_hermes_rollback(source_job_id: str = "") -> dict[str, Any]:
    if not source_job_id or source_job_id == "latest":
        source_job_id = _latest_job_id(successful_upgrade_only=True)
    source = _read_json(_job_path(source_job_id))
    if source.get("status") != "UPGRADED":
        raise HermesUpgradeError("HERMES_SOURCE_JOB_NOT_SUCCESSFUL_UPGRADE")
    if not source.get("backup_zip") or not source.get("rollback_remote"):
        raise HermesUpgradeError("HERMES_ROLLBACK_MATERIAL_MISSING")

    job_id = f"hermes-rollback-{str(source['from_commit'])[:12]}-{_stamp().lower()}"
    _acquire_transaction_lock(job_id, "rollback")
    try:
        _write_json(
            _job_path(job_id),
            {
                "job_id": job_id,
                "mode": "rollback",
                "status": "QUEUED",
                "created_at": _now(),
                "source_job_id": source_job_id,
            },
        )
        log = _job_log_path(job_id).open("ab")
        try:
            subprocess.Popen(
                [
                    _hermes_python(), str(Path(__file__).resolve()),
                    "worker", "--job-id", job_id,
                ],
                cwd=str(_eao_repo()),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            log.close()
    except Exception:
        _release_transaction_lock(job_id)
        raise
    return {
        "status": "ROLLBACK_STARTED",
        "component": "hermes_agent",
        "job_id": job_id,
        "source_job_id": source_job_id,
        "verify_with_job_id": job_id,
    }


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Bounded EAO Hermes upgrade manager")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    p = sub.add_parser("prepare")
    p.add_argument("--target-commit", default="")
    p = sub.add_parser("verify")
    p.add_argument("--expected-commit", default="")
    p.add_argument("--job-id", default="")
    p = sub.add_parser("worker")
    p.add_argument("--job-id", required=True)
    args = parser.parse_args()

    if args.command == "check":
        result = check_hermes_upgrade()
    elif args.command == "prepare":
        result = prepare_hermes_upgrade(args.target_commit)
    elif args.command == "verify":
        result = verify_hermes_upgrade(args.expected_commit, args.job_id)
    else:
        return _worker(args.job_id)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())

