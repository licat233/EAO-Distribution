#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import uuid
from typing import Any

import yaml

import release_pins


COMPONENT = "weknora"
UPSTREAM_REPOSITORY = "https://github.com/Tencent/WeKnora.git"
RELEASE_API = "https://api.github.com/repos/Tencent/WeKnora/releases"
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
BACKUP_ID_RE = re.compile(r"^pre-weknora-[A-Za-z0-9._-]{1,100}$")
CRITICAL_TABLES = (
    "users",
    "tenants",
    "tenant_members",
    "knowledge_bases",
    "knowledges",
    "chunks",
    "wiki_pages",
    "models",
    "tenant_api_keys",
    "custom_agents",
)
ERROR_MARKERS = (
    "panic:",
    "fatal error",
    "migration failed",
    "dirty database version",
    "failed to migrate",
)
REQUIRED_SOURCE_FILES = (
    "docker-compose.yml",
    "config/config.yaml",
    "internal/router/router.go",
    "internal/router/routes_auth_tenant.go",
    "internal/router/routes_knowledge.go",
    "internal/router/routes_infra.go",
)
EAO_RESERVED_PATHS = (
    "docker-compose.eaio-override.yml",
    "eao-adapter",
)


class UpgradeError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _repo_root() -> Path:
    configured = _env("EAIO_REPO_ROOT")
    root = Path(configured).expanduser() if configured else Path(__file__).resolve().parents[2]
    if release_pins.configured():
        if not (root / "distribution" / "release-manifest.schema.yaml").is_file():
            raise UpgradeError("EAIO_DISTRIBUTION_ROOT_INVALID")
    elif not (root / "config" / "validated-stack.yaml").is_file():
        raise UpgradeError("EAIO_REPO_ROOT_INVALID")
    return root.resolve()


def _runtime_dir() -> Path:
    value = _env("EAIO_WEKNORA_RUNTIME_DIR")
    if not value:
        raise UpgradeError("EAIO_WEKNORA_RUNTIME_DIR_REQUIRED")
    path = Path(value).expanduser().resolve()
    if not path.is_dir() or not (path / ".git").exists():
        raise UpgradeError("EAIO_WEKNORA_RUNTIME_DIR_INVALID")
    return path


def _override_file() -> Path:
    value = _env("EAIO_WEKNORA_COMPOSE_OVERRIDE")
    path = Path(value).expanduser() if value else _runtime_dir() / "docker-compose.eaio-override.yml"
    path = path.resolve()
    if not path.is_file():
        raise UpgradeError("EAIO_WEKNORA_COMPOSE_OVERRIDE_INVALID")
    return path


def _state_dir() -> Path:
    value = _env("EAIO_WEKNORA_UPGRADE_STATE_DIR") or _env("EAIO_UPGRADE_STATE_DIR")
    path = Path(value).expanduser() if value else _runtime_dir() / "upgrade-state"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path.resolve()


def _backup_root() -> Path:
    value = _env("EAIO_WEKNORA_UPGRADE_BACKUP_ROOT") or _env("EAIO_UPGRADE_BACKUP_ROOT")
    runtime = _runtime_dir()
    path = Path(value).expanduser() if value else runtime.parent.parent / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _docker() -> str:
    return _env("EAIO_DOCKER_BIN", "docker")


def _app_container() -> str:
    return _env("EAIO_WEKNORA_APP_CONTAINER", "WeKnora-app")


def _frontend_container() -> str:
    return _env("EAIO_WEKNORA_FRONTEND_CONTAINER", "WeKnora-frontend")


def _docreader_container() -> str:
    return _env("EAIO_WEKNORA_DOCREADER_CONTAINER", "WeKnora-docreader")


def _postgres_container() -> str:
    return _env("EAIO_WEKNORA_POSTGRES_CONTAINER", "WeKnora-postgres")


def _redis_container() -> str:
    return _env("EAIO_WEKNORA_REDIS_CONTAINER", "WeKnora-redis")


def _run(
    args: list[str],
    *,
    input_text: str | None = None,
    timeout: int = 180,
    check: bool = True,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        cwd=str(cwd) if cwd else None,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise UpgradeError(f"COMMAND_FAILED:{args[0]}:{detail}")
    return result


def _run_with_input_file(
    args: list[str],
    source: Path,
    *,
    timeout: int = 300,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    with source.open("rb") as handle:
        result = subprocess.run(
            args,
            stdin=handle,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", errors="replace")[-2000:]
        raise UpgradeError(f"COMMAND_FAILED:{args[0]}:{detail}")
    return result


def _run_to_file(args: list[str], target: Path, *, timeout: int = 300) -> None:
    with target.open("wb") as handle:
        result = subprocess.run(
            args,
            stdout=handle,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace")[-2000:]
        raise UpgradeError(f"COMMAND_FAILED:{args[0]}:{detail}")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def normalize_version(value: str) -> str:
    raw = str(value or "").strip()
    match = VERSION_RE.fullmatch(raw)
    if not match:
        raise UpgradeError("INVALID_STABLE_VERSION")
    return "v" + ".".join(match.groups())


def version_tuple(value: str) -> tuple[int, int, int]:
    normalized = normalize_version(value)
    match = VERSION_RE.fullmatch(normalized)
    assert match
    return tuple(int(x) for x in match.groups())


def _read_baseline() -> dict[str, str]:
    frozen = release_pins.pin("weknora", target=False)
    if frozen is not None:
        return {"version": normalize_version(frozen["version"]),
                "commit": frozen["commit"], "container_image": frozen["artifact"]}
    data = yaml.safe_load((_repo_root() / "config" / "validated-stack.yaml").read_text())
    item = data["components"]["weknora"]
    return {
        "version": normalize_version(item["version"]),
        "commit": str(item["commit"]),
        "container_image": str(item["runtime_identity"]["container_image"]),
    }


def _docker_inspect(name: str) -> dict[str, Any]:
    result = _run([_docker(), "inspect", name], timeout=30)
    payload = json.loads(result.stdout)
    if not payload:
        raise UpgradeError(f"CONTAINER_NOT_FOUND:{name}")
    return payload[0]


def _docker_image_inspect(image: str) -> dict[str, Any]:
    result = _run([_docker(), "image", "inspect", image], timeout=30)
    payload = json.loads(result.stdout)
    if not payload:
        raise UpgradeError(f"IMAGE_NOT_FOUND:{image}")
    return payload[0]


def _container_env(name: str) -> dict[str, str]:
    item = _docker_inspect(name)
    env: dict[str, str] = {}
    for raw in (item.get("Config") or {}).get("Env") or []:
        if "=" in raw:
            key, value = raw.split("=", 1)
            env[key] = value
    return env


def _write_env_file(path: Path, values: dict[str, str]) -> None:
    lines: list[str] = []
    for key in sorted(values):
        value = values[key]
        if "\n" in value or "\r" in value:
            raise UpgradeError(f"UNSAFE_ENV_VALUE:{key}")
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def _runtime_env_version() -> str:
    path = _runtime_dir() / ".env"
    if not path.is_file():
        raise UpgradeError("WEKNORA_RUNTIME_ENV_MISSING")
    matches = []
    for line in path.read_text().splitlines():
        if line.startswith("WEKNORA_VERSION="):
            matches.append(line.split("=", 1)[1].strip())
    if len(matches) != 1:
        raise UpgradeError("WEKNORA_VERSION_PIN_UNEXPECTED")
    return normalize_version(matches[0])


def _runtime_git() -> dict[str, Any]:
    runtime = _runtime_dir()
    commit = _run(["git", "rev-parse", "HEAD"], cwd=runtime, timeout=20).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise UpgradeError("WEKNORA_RUNTIME_COMMIT_INVALID")
    dirty = _run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=runtime,
        timeout=20,
    ).stdout.strip()
    remote = _run(["git", "remote", "get-url", "origin"], cwd=runtime, timeout=20).stdout.strip()
    return {
        "commit": commit,
        "tracked_dirty": bool(dirty),
        "origin": remote,
    }


def _version_from_container(name: str) -> tuple[str, str, str, str]:
    item = _docker_inspect(name)
    labels = (item.get("Config") or {}).get("Labels") or {}
    version = normalize_version(labels.get("org.opencontainers.image.version") or "")
    revision = str(labels.get("org.opencontainers.image.revision") or "")
    image = str((item.get("Config") or {}).get("Image") or "")
    image_id = str(item.get("Image") or "")
    return version, revision, image, image_id


def _runtime_info() -> dict[str, Any]:
    app_v, app_rev, app_image, app_id = _version_from_container(_app_container())
    doc_v, doc_rev, doc_image, doc_id = _version_from_container(_docreader_container())
    ui_v, ui_rev, ui_image, ui_id = _version_from_container(_frontend_container())
    if len({app_v, doc_v, ui_v}) != 1:
        raise UpgradeError("WEKNORA_COMPONENT_VERSION_SKEW")
    if len({app_rev, doc_rev, ui_rev}) != 1:
        raise UpgradeError("WEKNORA_COMPONENT_REVISION_SKEW")

    app = _docker_inspect(_app_container())
    state = app.get("State") or {}
    mounts = app.get("Mounts") or []
    data_volume = next(
        (
            m.get("Name")
            for m in mounts
            if m.get("Type") == "volume" and m.get("Destination") == "/data/files"
        ),
        None,
    )
    if not data_volume:
        raise UpgradeError("WEKNORA_DATA_VOLUME_UNRESOLVED")
    git = _runtime_git()
    env_version = _runtime_env_version()
    if app_v != env_version:
        raise UpgradeError("WEKNORA_RUNTIME_ENV_VERSION_DRIFT")
    if app_rev and git["commit"] != app_rev:
        raise UpgradeError("WEKNORA_RUNTIME_SOURCE_IMAGE_DRIFT")
    postgres_item = _docker_inspect(_postgres_container())
    redis_item = _docker_inspect(_redis_container())
    return {
        "version": app_v,
        "revision": app_rev,
        "source_commit": git["commit"],
        "source_tracked_dirty": git["tracked_dirty"],
        "source_origin": git["origin"],
        "status": state.get("Status", ""),
        "health": (state.get("Health") or {}).get("Status", ""),
        "data_volume": data_volume,
        "images": {
            "app": {"name": app_image, "id": app_id},
            "docreader": {"name": doc_image, "id": doc_id},
            "frontend": {"name": ui_image, "id": ui_id},
            "postgres": {
                "name": str((postgres_item.get("Config") or {}).get("Image") or ""),
                "id": str(postgres_item.get("Image") or ""),
            },
            "redis": {
                "name": str((redis_item.get("Config") or {}).get("Image") or ""),
                "id": str(redis_item.get("Image") or ""),
            },
        },
    }


def _http_text(url: str, timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "EAO-Upgrade-Manager/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _http_json(url: str, timeout: int = 20) -> dict[str, Any]:
    payload = json.loads(_http_text(url, timeout=timeout))
    if not isinstance(payload, dict):
        raise UpgradeError("UNEXPECTED_JSON_RESPONSE")
    return payload


def _stable_tags() -> list[str]:
    result = _run(
        ["git", "ls-remote", "--tags", "--refs", UPSTREAM_REPOSITORY],
        timeout=45,
    )
    tags: set[str] = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].startswith("refs/tags/"):
            continue
        raw = parts[1].removeprefix("refs/tags/")
        try:
            tags.add(normalize_version(raw))
        except UpgradeError:
            continue
    if not tags:
        raise UpgradeError("NO_STABLE_UPSTREAM_TAGS")
    return sorted(tags, key=version_tuple)


def _release(target: str | None = None) -> dict[str, Any]:
    frozen = release_pins.pin("weknora", target=True)
    if frozen is not None:
        release_pins.assert_version("weknora", target or frozen["version"])
        return {"version": normalize_version(frozen["version"]),
                "published_at": None, "breaking_change": None,
                "migration_notes_present": None,
                "metadata_source": "certified_eao_release_exact"}
    stable_tags = _stable_tags()
    tag = normalize_version(target) if target else stable_tags[-1]
    if tag not in stable_tags:
        raise UpgradeError("TARGET_STABLE_TAG_NOT_FOUND")

    payload: dict[str, Any] = {
        "version": tag,
        "published_at": None,
        "security_mentions_in_release_notes": None,
        "breaking_change": None,
        "migration_notes_present": None,
        "html_url": f"https://github.com/Tencent/WeKnora/releases/tag/{tag}",
        "metadata_source": "git_tags",
    }
    url = f"{RELEASE_API}/tags/{tag}"
    try:
        data = _http_json(url)
        observed = normalize_version(data.get("tag_name", ""))
        if observed != tag or data.get("draft") or data.get("prerelease"):
            raise UpgradeError("TARGET_RELEASE_METADATA_MISMATCH")
        body = str(data.get("body") or "")
        lower = body.lower()
        payload.update(
            {
                "published_at": data.get("published_at"),
                "security_mentions_in_release_notes": "security" in lower,
                "breaking_change": "breaking" in lower,
                "migration_notes_present": "migration" in lower,
                "html_url": data.get("html_url") or payload["html_url"],
                "metadata_source": "github_release_api+git_tags",
            }
        )
    except Exception:
        pass
    return payload


def _target_commit(version: str) -> str:
    target = normalize_version(version)
    result = _run(
        [
            "git",
            "ls-remote",
            UPSTREAM_REPOSITORY,
            f"refs/tags/{target}",
            f"refs/tags/{target}^{{}}",
        ],
        timeout=45,
    )
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2:
            refs[parts[1]] = parts[0]
    commit = refs.get(f"refs/tags/{target}^{{}}") or refs.get(f"refs/tags/{target}") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise UpgradeError("TARGET_TAG_COMMIT_UNRESOLVED")
    release_pins.assert_commit("weknora", commit)
    return commit


def _fetch_candidate(version: str, commit: str) -> None:
    target = normalize_version(version)
    runtime = _runtime_dir()
    ref = f"refs/eao-upgrade-candidates/{target}"
    _run(
        ["git", "fetch", "--force", "origin", f"{commit}:{ref}"],
        cwd=runtime,
        timeout=120,
    )
    observed = _run(["git", "rev-parse", ref], cwd=runtime, timeout=20).stdout.strip()
    if observed != commit:
        raise UpgradeError("FETCHED_CANDIDATE_COMMIT_MISMATCH")


def _candidate_images(version: str) -> dict[str, str]:
    target = normalize_version(version)
    return {
        "app": f"wechatopenai/weknora-app:{target}",
        "docreader": f"wechatopenai/weknora-docreader:{target}",
        "frontend": f"wechatopenai/weknora-ui:{target}",
    }


def _pull_candidate_images(version: str, commit: str) -> dict[str, dict[str, str]]:
    identities: dict[str, dict[str, str]] = {}
    for component, image_name in _candidate_images(version).items():
        _run([_docker(), "pull", image_name], timeout=900)
        item = _docker_image_inspect(image_name)
        labels = (item.get("Config") or {}).get("Labels") or {}
        observed_version = normalize_version(labels.get("org.opencontainers.image.version") or "")
        observed_revision = str(labels.get("org.opencontainers.image.revision") or "")
        if observed_version != normalize_version(version):
            raise UpgradeError(f"CANDIDATE_IMAGE_VERSION_MISMATCH:{component}")
        if observed_revision and observed_revision != commit:
            raise UpgradeError(f"CANDIDATE_IMAGE_REVISION_MISMATCH:{component}")
        identities[component] = {
            "image": image_name,
            "image_id": str(item.get("Id") or ""),
            "revision": observed_revision,
        }
    return identities


def _compose_services(source: Path) -> list[str]:
    runtime = _runtime_dir()
    shutil.copy2(_override_file(), source / "docker-compose.eaio-override.yml")
    adapter = runtime / "eao-adapter"
    if not adapter.is_dir():
        raise UpgradeError("EAO_WEKNORA_ADAPTER_MISSING")
    target_adapter = source / "eao-adapter"
    if target_adapter.exists():
        shutil.rmtree(target_adapter)
    shutil.copytree(adapter, target_adapter)
    result = _run(
        [
            _docker(),
            "compose",
            "--env-file",
            str(runtime / ".env"),
            "-f",
            str(source / "docker-compose.yml"),
            "-f",
            str(source / "docker-compose.eaio-override.yml"),
            "config",
            "--services",
        ],
        cwd=source,
        timeout=90,
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _candidate_source_contract(source: Path, current_commit: str, target_commit: str) -> dict[str, Any]:
    for rel in REQUIRED_SOURCE_FILES:
        if not (source / rel).is_file():
            raise UpgradeError(f"WEKNORA_SOURCE_CONTRACT_MISSING:{rel}")
    compose = (source / "docker-compose.yml").read_text()
    version_marker = "$" + "{WEKNORA_VERSION"
    required_strings = (
        "wechatopenai/weknora-ui:" + version_marker,
        "wechatopenai/weknora-app:" + version_marker,
        "wechatopenai/weknora-docreader:" + version_marker,
        "container_name: WeKnora-app",
        "container_name: WeKnora-docreader",
        "container_name: WeKnora-frontend",
        "WeKnora-network",
        "AUTO_MIGRATE",
    )
    missing = [value for value in required_strings if value not in compose]
    if missing:
        raise UpgradeError("WEKNORA_COMPOSE_CONTRACT_CHANGED:" + ",".join(missing))

    tree = _run(
        ["git", "ls-tree", "-r", "--name-only", target_commit],
        cwd=_runtime_dir(),
        timeout=30,
    ).stdout.splitlines()
    collisions = [
        path
        for path in tree
        if any(path == reserved or path.startswith(reserved + "/") for reserved in EAO_RESERVED_PATHS)
    ]
    if collisions:
        raise UpgradeError("EAO_ADAPTER_PATH_COLLISION:" + ",".join(collisions[:5]))

    services = _compose_services(source)
    for service in ("frontend", "app", "docreader", "postgres", "redis"):
        if service not in services:
            raise UpgradeError(f"WEKNORA_COMPOSE_SERVICE_MISSING:{service}")

    migration_diff = _run(
        [
            "git",
            "diff",
            "--name-status",
            current_commit,
            target_commit,
            "--",
            "migrations/versioned",
        ],
        cwd=_runtime_dir(),
        timeout=30,
    ).stdout.splitlines()
    new_up = []
    changed_history = []
    for row in migration_diff:
        parts = row.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0], parts[-1]
        if status.startswith("A") and path.endswith(".up.sql"):
            new_up.append(path)
        elif status[0] in {"M", "D", "R"}:
            changed_history.append(row)

    current_compose = _runtime_dir() / "docker-compose.yml"
    compose_changed = (
        hashlib.sha256(current_compose.read_bytes()).hexdigest()
        != hashlib.sha256((source / "docker-compose.yml").read_bytes()).hexdigest()
    )
    return {
        "required_files": "PASS",
        "compose_merge": "PASS",
        "services": services,
        "new_migrations": new_up,
        "migration_history_changes": changed_history,
        "compose_changed": compose_changed,
        "stateful_backing_services_policy": "postgres_and_redis_not_upgraded_by_weknora_manager",
    }


def _snapshot_database(target: Path) -> None:
    _run_to_file(
        [
            _docker(),
            "exec",
            _postgres_container(),
            "sh",
            "-lc",
            'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges',
        ],
        target,
        timeout=600,
    )
    if not target.is_file() or target.stat().st_size == 0:
        raise UpgradeError("WEKNORA_DATABASE_SNAPSHOT_EMPTY")


def _validate_dump(path: Path) -> None:
    image_name = str((_docker_inspect(_postgres_container()).get("Config") or {}).get("Image") or "")
    if not image_name:
        raise UpgradeError("WEKNORA_POSTGRES_IMAGE_UNRESOLVED")
    result = _run_with_input_file(
        [
            _docker(),
            "run",
            "--rm",
            "-i",
            "--entrypoint",
            "pg_restore",
            image_name,
            "--list",
        ],
        path,
        timeout=120,
    )
    if not result.stdout.strip():
        raise UpgradeError("WEKNORA_DATABASE_DUMP_INVALID")


def _db_summary(container: str) -> dict[str, Any]:
    env = _container_env(container)
    user = env.get("POSTGRES_USER") or env.get("DB_USER") or ""
    db = env.get("POSTGRES_DB") or env.get("DB_NAME") or ""
    if not user or not db:
        raise UpgradeError("WEKNORA_POSTGRES_ENV_UNRESOLVED")
    selects = [f"select '{table}', count(*)::text from {table}" for table in CRITICAL_TABLES]
    sql = " union all ".join(selects) + ";"
    result = _run(
        [
            _docker(),
            "exec",
            container,
            "psql",
            "-U",
            user,
            "-d",
            db,
            "-At",
            "-F",
            "\t",
            "-c",
            sql,
        ],
        timeout=60,
    )
    counts: dict[str, int] = {}
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        key, value = line.split("\t", 1)
        counts[key] = int(value)
    migration = _run(
        [
            _docker(),
            "exec",
            container,
            "psql",
            "-U",
            user,
            "-d",
            db,
            "-At",
            "-F",
            "\t",
            "-c",
            "select version::text, dirty::text from schema_migrations limit 1;",
        ],
        timeout=30,
        check=False,
    )
    migration_version = None
    migration_dirty = None
    if migration.returncode == 0 and migration.stdout.strip():
        parts = migration.stdout.strip().split("\t", 1)
        migration_version = parts[0]
        migration_dirty = len(parts) > 1 and parts[1].lower() == "true"
    return {
        "counts": counts,
        "migration_version": migration_version,
        "migration_dirty": migration_dirty,
    }


def _wait_postgres(container: str, timeout: int = 90) -> None:
    env = _container_env(container)
    user = env.get("POSTGRES_USER", "")
    db = env.get("POSTGRES_DB", "")
    deadline = time.time() + timeout
    last = ""
    init_marker = "PostgreSQL init process complete; ready for start up."
    while time.time() < deadline:
        logs = _run(
            [_docker(), "logs", container],
            timeout=10,
            check=False,
        )
        combined_logs = (logs.stdout or "") + "\n" + (logs.stderr or "")
        init_complete = init_marker in combined_logs
        result = _run(
            [_docker(), "exec", container, "pg_isready", "-U", user, "-d", db],
            timeout=10,
            check=False,
        )
        if init_complete and result.returncode == 0:
            return
        readiness = (result.stderr or result.stdout).strip()
        last = f"init_complete={init_complete}; readiness={readiness}"
        time.sleep(2)
    raise UpgradeError(f"CANDIDATE_POSTGRES_TIMEOUT:{last}")


def _mapped_port(container: str, port: str) -> int:
    result = _run([_docker(), "port", container, port], timeout=20)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise UpgradeError(f"PORT_UNRESOLVED:{container}:{port}")
    return int(lines[0].rsplit(":", 1)[1])


def _wait_weknora_health(container: str, timeout: int = 180) -> dict[str, Any]:
    port = _mapped_port(container, "8080/tcp")
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            payload = _http_json(url, timeout=4)
            if payload.get("status") == "ok":
                return {"url": url, "status": "ok"}
        except Exception as exc:
            last = str(exc)
        time.sleep(2)
    raise UpgradeError(f"WEKNORA_HEALTH_TIMEOUT:{last}")


def _candidate_smoke(
    target: str,
    commit: str,
    source: Path,
    dump: Path,
    image_identities: dict[str, dict[str, str]],
) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    prefix = f"eaio-wk-upgrade-{suffix}"
    network = f"{prefix}-net"
    pgvol = f"{prefix}-pg"
    datavol = f"{prefix}-data"
    tmpvol = f"{prefix}-tmp"
    pg = f"{prefix}-postgres"
    redis = f"{prefix}-redis"
    doc = f"{prefix}-docreader"
    app = f"{prefix}-app"
    frontend = f"{prefix}-frontend"
    temp = Path(tempfile.mkdtemp(prefix="weknora-candidate-env-", dir=str(_state_dir())))
    created_containers: list[str] = []
    created_volumes: list[str] = []
    try:
        pg_env = _container_env(_postgres_container())
        app_env = _container_env(_app_container())
        doc_env = _container_env(_docreader_container())
        if not app_env.get("REDIS_PASSWORD"):
            raise UpgradeError("WEKNORA_REDIS_PASSWORD_UNRESOLVED")
        app_env["DB_HOST"] = "postgres"
        app_env["REDIS_ADDR"] = "redis:6379"
        app_env["DOCREADER_ADDR"] = "docreader:50051"
        app_env["AUTO_MIGRATE"] = "true"
        app_env["LANGFUSE_ENABLED"] = "false"
        pg_env_file = temp / "postgres.env"
        app_env_file = temp / "app.env"
        doc_env_file = temp / "docreader.env"
        redis_env_file = temp / "redis.env"
        _write_env_file(pg_env_file, pg_env)
        _write_env_file(app_env_file, app_env)
        _write_env_file(doc_env_file, doc_env)
        _write_env_file(redis_env_file, {"REDIS_PASSWORD": app_env["REDIS_PASSWORD"]})

        _run([_docker(), "network", "create", network], timeout=30)
        for volume in (pgvol, datavol, tmpvol):
            _run([_docker(), "volume", "create", volume], timeout=30)
            created_volumes.append(volume)

        prod_pg = _docker_inspect(_postgres_container())
        pg_image = str((prod_pg.get("Config") or {}).get("Image") or "")
        pg_shm = int((prod_pg.get("HostConfig") or {}).get("ShmSize") or 0)
        redis_image = str((_docker_inspect(_redis_container()).get("Config") or {}).get("Image") or "")
        _run(
            [
                _docker(), "run", "-d", "--name", pg,
                "--network", network, "--network-alias", "postgres",
                *(["--shm-size", f"{pg_shm}b"] if pg_shm else []),
                "--env-file", str(pg_env_file),
                "-v", f"{pgvol}:/var/lib/postgresql/data",
                pg_image,
            ],
            timeout=90,
        )
        created_containers.append(pg)
        _wait_postgres(pg)

        pg_user = pg_env.get("POSTGRES_USER", "")
        pg_db = pg_env.get("POSTGRES_DB", "")
        try:
            _run_with_input_file(
                [
                    _docker(), "exec", "-i", pg,
                    "pg_restore", "-U", pg_user, "-d", pg_db,
                    "--clean", "--if-exists", "--no-owner", "--no-privileges",
                ],
                dump,
                timeout=600,
            )
        except UpgradeError as exc:
            pg_state = _docker_inspect(pg).get("State") or {}
            pg_logs = _run([_docker(), "logs", "--tail", "120", pg], check=False, timeout=30)
            detail = ((pg_logs.stdout or "") + "\n" + (pg_logs.stderr or ""))[-4000:]
            raise UpgradeError(
                f"CANDIDATE_DATABASE_RESTORE_FAILED:status={pg_state.get('Status')}:"
                f"oom={pg_state.get('OOMKilled')}:{detail}"
            ) from exc
        before = _db_summary(pg)

        _run(
            [
                _docker(), "run", "-d", "--name", redis,
                "--network", network, "--network-alias", "redis",
                "--env-file", str(redis_env_file),
                redis_image,
                "sh", "-lc",
                'exec redis-server --appendonly yes --requirepass "$REDIS_PASSWORD"',
            ],
            timeout=60,
        )
        created_containers.append(redis)

        _run(
            [
                _docker(), "run", "-d", "--name", doc,
                "--network", network, "--network-alias", "docreader",
                "--env-file", str(doc_env_file),
                "-v", f"{tmpvol}:/tmp/docreader",
                image_identities["docreader"]["image"],
            ],
            timeout=90,
        )
        created_containers.append(doc)

        _run(
            [
                _docker(), "run", "-d", "--name", app,
                "--network", network, "--network-alias", "app",
                "--env-file", str(app_env_file),
                "-p", "127.0.0.1::8080",
                "-v", f"{source / 'config' / 'config.yaml'}:/app/config/config.yaml:ro",
                "-v", f"{datavol}:/data/files",
                "-v", f"{tmpvol}:/tmp/docreader:ro",
                image_identities["app"]["image"],
            ],
            timeout=90,
        )
        created_containers.append(app)

        health = _wait_weknora_health(app)

        frontend_entrypoint = _repo_root() / "infrastructure" / "weknora" / "frontend-entrypoint.sh"
        if not frontend_entrypoint.is_file():
            raise UpgradeError("EAO_FRONTEND_ADAPTER_MISSING")
        _run(
            [
                _docker(), "run", "-d", "--name", frontend,
                "--network", network,
                "-e", "APP_SCHEME=http",
                "-e", "APP_HOST=app",
                "-e", "APP_PORT=8080",
                "-p", "127.0.0.1::80",
                "-v", f"{frontend_entrypoint}:/eao/frontend-entrypoint.sh:ro",
                "--entrypoint", "/bin/sh",
                image_identities["frontend"]["image"],
                "/eao/frontend-entrypoint.sh",
            ],
            timeout=90,
        )
        created_containers.append(frontend)
        frontend_port = _mapped_port(frontend, "80/tcp")
        frontend_url = f"http://127.0.0.1:{frontend_port}/"
        deadline = time.time() + 90
        frontend_ok = False
        frontend_error = ""
        while time.time() < deadline:
            try:
                request = urllib.request.Request(
                    frontend_url,
                    headers={"User-Agent": "EAO-Upgrade-Manager/1"},
                )
                with urllib.request.urlopen(request, timeout=4) as response:
                    body = response.read(256)
                    if response.status == 200 and body:
                        frontend_ok = True
                        break
            except Exception as exc:
                frontend_error = str(exc)
            time.sleep(2)
        if not frontend_ok:
            logs = _run([_docker(), "logs", frontend], check=False, timeout=30)
            detail = ((logs.stdout or "") + "\n" + (logs.stderr or ""))[-1500:]
            raise UpgradeError(f"CANDIDATE_FRONTEND_HEALTH_FAILED:{frontend_error}:{detail}")

        after = _db_summary(pg)
        if before["counts"] != after["counts"]:
            raise UpgradeError("CANDIDATE_CRITICAL_DATA_COUNT_CHANGED")
        if after.get("migration_dirty"):
            raise UpgradeError("CANDIDATE_DATABASE_MIGRATION_DIRTY")

        app_item = _docker_inspect(app)
        labels = (app_item.get("Config") or {}).get("Labels") or {}
        if normalize_version(labels.get("org.opencontainers.image.version") or "") != normalize_version(target):
            raise UpgradeError("CANDIDATE_RUNTIME_VERSION_MISMATCH")
        observed_revision = str(labels.get("org.opencontainers.image.revision") or "")
        if observed_revision and observed_revision != commit:
            raise UpgradeError("CANDIDATE_RUNTIME_REVISION_MISMATCH")

        logs = _run([_docker(), "logs", app], check=False, timeout=30)
        combined = ((logs.stdout or "") + "\n" + (logs.stderr or "")).lower()
        bad = [marker for marker in ERROR_MARKERS if marker in combined]
        if bad:
            raise UpgradeError("CANDIDATE_LOG_ERRORS:" + ",".join(bad))

        return {
            "health": health,
            "frontend": {"status": "ok", "url": frontend_url},
            "database_before": before,
            "database_after": after,
            "critical_counts_preserved": True,
            "migration_clean": True,
            "runtime_version": normalize_version(target),
            "runtime_revision": observed_revision,
        }
    finally:
        for name in reversed(created_containers):
            _run([_docker(), "rm", "-f", name], check=False, timeout=30)
        for volume in reversed(created_volumes):
            _run([_docker(), "volume", "rm", volume], check=False, timeout=30)
        _run([_docker(), "network", "rm", network], check=False, timeout=30)
        shutil.rmtree(temp, ignore_errors=True)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.chmod(path, 0o600)


def _prepare_path(target: str) -> Path:
    safe = normalize_version(target).replace(".", "_")
    return _state_dir() / f"weknora-{safe}-prepare.json"


def _apply_path(target: str) -> Path:
    safe = normalize_version(target).replace(".", "_")
    return _state_dir() / f"weknora-{safe}-apply.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_upgrade() -> dict[str, Any]:
    runtime = _runtime_info()
    baseline = _read_baseline()
    latest = _release()
    current = runtime["version"]
    latest_version = latest["version"]
    if version_tuple(latest_version) > version_tuple(current):
        status = "UPDATE_AVAILABLE"
    elif version_tuple(latest_version) == version_tuple(current):
        status = "CURRENT"
    else:
        status = "RUNTIME_AHEAD_OF_LATEST"
    baseline_match = baseline["version"] == current and baseline["commit"] == runtime["source_commit"]
    identity_match = runtime["revision"] == runtime["source_commit"] and not runtime["source_tracked_dirty"]
    return {
        "status": status,
        "component": COMPONENT,
        "checked_at": _now(),
        "current_version": current,
        "current_commit": runtime["source_commit"],
        "latest_stable_version": latest_version,
        "latest_release": latest,
        "repository_baseline_version": baseline["version"],
        "repository_baseline_commit": baseline["commit"],
        "repository_baseline_status": "MATCH" if baseline_match else "DRIFT",
        "runtime_identity_status": "MATCH" if identity_match else "DRIFT",
        "runtime_health": runtime["health"],
        "next_action": "prepare" if status == "UPDATE_AVAILABLE" and baseline_match and identity_match else "none",
        "policy": "rolling_validated_no_unattended_apply",
    }


def prepare_upgrade(target_version: str = "", *, allow_current_rehearsal: bool = False) -> dict[str, Any]:
    runtime = _runtime_info()
    baseline = _read_baseline()
    if baseline["version"] != runtime["version"] or baseline["commit"] != runtime["source_commit"]:
        raise UpgradeError("BASELINE_RUNTIME_DRIFT")
    if runtime["source_tracked_dirty"]:
        raise UpgradeError("WEKNORA_TRACKED_SOURCE_DIRTY")

    release = _release(target_version or None)
    target = release["version"]
    current = runtime["version"]
    if version_tuple(target) < version_tuple(current):
        raise UpgradeError("DOWNGRADE_REQUIRES_ROLLBACK")
    if target == current and not allow_current_rehearsal:
        return {
            "status": "ALREADY_CURRENT",
            "component": COMPONENT,
            "current_version": current,
            "target_version": target,
        }

    commit = _target_commit(target)
    _fetch_candidate(target, commit)
    source = Path(tempfile.mkdtemp(prefix=f"weknora-{target}-source-", dir=str(_state_dir())))
    shutil.rmtree(source)
    dump = _state_dir() / f".weknora-{target}-{uuid.uuid4().hex[:8]}.dump"
    added_worktree = False
    try:
        _run(
            ["git", "worktree", "add", "--detach", str(source), commit],
            cwd=_runtime_dir(),
            timeout=120,
        )
        added_worktree = True
        contract = _candidate_source_contract(source, runtime["source_commit"], commit)
        images = _pull_candidate_images(target, commit)
        _snapshot_database(dump)
        _validate_dump(dump)
        smoke = _candidate_smoke(target, commit, source, dump, images)
        report = {
            "status": "REHEARSAL_PASS" if target == current else "READY_FOR_UPGRADE",
            "component": COMPONENT,
            "prepared_at": _now(),
            "current_version": current,
            "current_commit": runtime["source_commit"],
            "target_version": target,
            "target_commit": commit,
            "release": release,
            "source_contract": contract,
            "candidate_images": images,
            "candidate_smoke": smoke,
            "runtime_fingerprint": {
                "version": runtime["version"],
                "source_commit": runtime["source_commit"],
                "data_volume": runtime["data_volume"],
                "images": runtime["images"],
            },
            "production_mutated": False,
            "stateful_backing_services_upgraded": False,
            "automatic_rollback_required_on_apply_failure": True,
        }
        if target != current:
            _write_json(_prepare_path(target), report)
        return report
    finally:
        dump.unlink(missing_ok=True)
        if added_worktree:
            _run(
                ["git", "worktree", "remove", "--force", str(source)],
                cwd=_runtime_dir(),
                timeout=60,
                check=False,
            )
        shutil.rmtree(source, ignore_errors=True)


def _load_prepare(target: str) -> dict[str, Any]:
    path = _prepare_path(target)
    if not path.is_file():
        raise UpgradeError("WEKNORA_PREPARE_REPORT_MISSING")
    payload = json.loads(path.read_text())
    if payload.get("status") != "READY_FOR_UPGRADE":
        raise UpgradeError("WEKNORA_PREPARE_NOT_READY")
    if normalize_version(payload.get("target_version", "")) != normalize_version(target):
        raise UpgradeError("WEKNORA_PREPARE_TARGET_MISMATCH")
    return payload


def _compose_cmd() -> list[str]:
    runtime = _runtime_dir()
    return [
        _docker(),
        "compose",
        "-f",
        str(runtime / "docker-compose.yml"),
        "-f",
        str(_override_file()),
    ]


def _stop_application_services() -> None:
    _run(
        _compose_cmd() + ["stop", "frontend", "app", "docreader"],
        cwd=_runtime_dir(),
        timeout=180,
    )


def _start_application_services(*, pull: bool) -> None:
    if pull:
        _run(
            _compose_cmd() + ["pull", "frontend", "app", "docreader"],
            cwd=_runtime_dir(),
            timeout=900,
        )
    _run(
        _compose_cmd() + ["up", "-d", "--no-deps", "docreader", "app", "frontend"],
        cwd=_runtime_dir(),
        timeout=300,
    )


def _replace_runtime_version(current: str, target: str) -> None:
    path = _runtime_dir() / ".env"
    text = path.read_text()
    old = f"WEKNORA_VERSION={normalize_version(current)}"
    new = f"WEKNORA_VERSION={normalize_version(target)}"
    if text.count(old) != 1:
        raise UpgradeError("WEKNORA_VERSION_PIN_REPLACE_UNEXPECTED")
    path.write_text(text.replace(old, new, 1))
    os.chmod(path, 0o600)


def _copy_overlay_backup(backup: Path) -> None:
    runtime = _runtime_dir()
    overlay = backup / "runtime-overlay"
    overlay.mkdir(mode=0o700)
    for rel in (".env", "docker-compose.eaio-override.yml"):
        src = runtime / rel
        if src.is_file():
            shutil.copy2(src, overlay / rel)
    for rel in ("eao-adapter", "config/nginx"):
        src = runtime / rel
        if src.is_dir():
            dst = overlay / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)


def _archive_data_volume(backup: Path, runtime: dict[str, Any]) -> Path:
    archive = backup / "data-files.tar.gz"
    app_image = runtime["images"]["app"]["name"]
    _run(
        [
            _docker(), "run", "--rm",
            "-v", f"{runtime['data_volume']}:/data:ro",
            "-v", f"{backup}:/backup",
            "--entrypoint", "sh",
            app_image,
            "-lc",
            "tar -czf /backup/data-files.tar.gz -C /data .",
        ],
        timeout=600,
    )
    if not archive.is_file() or archive.stat().st_size == 0:
        raise UpgradeError("WEKNORA_DATA_ARCHIVE_EMPTY")
    return archive


def _create_cold_backup(target: str, prepare: dict[str, Any]) -> Path:
    runtime = _runtime_info()
    if runtime["version"] != normalize_version(prepare["current_version"]):
        raise UpgradeError("PRODUCTION_CHANGED_SINCE_PREPARE")
    backup_id = f"pre-weknora-{normalize_version(target)}-{_stamp()}"
    backup = _backup_root() / backup_id
    if backup.exists():
        raise UpgradeError("WEKNORA_BACKUP_ALREADY_EXISTS")
    backup.mkdir(mode=0o700)
    stopped = False
    try:
        _stop_application_services()
        stopped = True
        db_dump = backup / "postgres.dump"
        _snapshot_database(db_dump)
        _validate_dump(db_dump)
        archive = _archive_data_volume(backup, runtime)
        _copy_overlay_backup(backup)
        manifest = {
            "component": COMPONENT,
            "backup_id": backup_id,
            "created_at": _now(),
            "source_version": runtime["version"],
            "source_commit": runtime["source_commit"],
            "target_version": normalize_version(target),
            "runtime": runtime,
            "database": _db_summary(_postgres_container()),
            "files": {
                "postgres.dump": _sha256(db_dump),
                "data-files.tar.gz": _sha256(archive),
            },
        }
        _write_json(backup / "manifest.json", manifest)
        marker = _runtime_dir() / ".last-pre-weknora-upgrade-backup"
        marker.write_text(str(backup.resolve()) + "\n")
        os.chmod(marker, 0o600)
        return backup
    except Exception:
        if stopped:
            _start_application_services(pull=False)
        raise


def _candidate_images_match(prepared: dict[str, Any]) -> None:
    for component, expected in prepared["candidate_images"].items():
        item = _docker_image_inspect(expected["image"])
        if str(item.get("Id") or "") != expected["image_id"]:
            raise UpgradeError(f"CANDIDATE_IMAGE_CHANGED:{component}")


def _frontend_health() -> dict[str, Any]:
    item = _docker_inspect(_frontend_container())
    ports = ((item.get("NetworkSettings") or {}).get("Ports") or {}).get("80/tcp") or []
    if not ports:
        raise UpgradeError("WEKNORA_FRONTEND_PORT_UNRESOLVED")
    port = int(ports[0]["HostPort"])
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/",
        headers={"User-Agent": "EAO-Upgrade-Manager/1"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read(256)
        if response.status != 200 or not body:
            raise UpgradeError("WEKNORA_FRONTEND_HEALTH_FAILED")
    return {"status": "ok", "port": port}


def verify_upgrade(expected_version: str = "") -> dict[str, Any]:
    runtime = _runtime_info()
    if expected_version and runtime["version"] != normalize_version(expected_version):
        raise UpgradeError(
            f"WEKNORA_VERSION_MISMATCH:{runtime['version']}:{normalize_version(expected_version)}"
        )
    app_url = _env("EAIO_WEKNORA_APP_URL", "http://127.0.0.1:18081").rstrip("/")
    health = _http_json(app_url + "/health", timeout=10)
    if health.get("status") != "ok":
        raise UpgradeError("WEKNORA_APP_HEALTH_FAILED")
    frontend = _frontend_health()
    database = _db_summary(_postgres_container())
    if database.get("migration_dirty"):
        raise UpgradeError("WEKNORA_DATABASE_MIGRATION_DIRTY")
    logs = _run([_docker(), "logs", "--tail", "500", _app_container()], check=False, timeout=30)
    combined = ((logs.stdout or "") + "\n" + (logs.stderr or "")).lower()
    bad = [marker for marker in ERROR_MARKERS if marker in combined]
    if bad:
        raise UpgradeError("WEKNORA_RUNTIME_LOG_ERRORS:" + ",".join(bad))
    return {
        "status": "PASS",
        "component": COMPONENT,
        "verified_at": _now(),
        "version": runtime["version"],
        "commit": runtime["source_commit"],
        "health": health,
        "frontend": frontend,
        "database": database,
        "runtime_identity_status": (
            "MATCH"
            if runtime["revision"] == runtime["source_commit"] and not runtime["source_tracked_dirty"]
            else "DRIFT"
        ),
    }


def _backup_by_id(backup_id: str) -> Path:
    raw = str(backup_id or "").strip()
    if not BACKUP_ID_RE.fullmatch(raw):
        raise UpgradeError("INVALID_WEKNORA_BACKUP_ID")
    path = (_backup_root() / raw).resolve()
    if path.parent != _backup_root() or not path.is_dir():
        raise UpgradeError("WEKNORA_BACKUP_NOT_FOUND")
    if not (path / "manifest.json").is_file():
        raise UpgradeError("WEKNORA_BACKUP_MANIFEST_MISSING")
    return path


def _restore_database(backup: Path) -> None:
    dump = backup / "postgres.dump"
    _validate_dump(dump)
    env = _container_env(_postgres_container())
    user = env.get("POSTGRES_USER", "")
    db = env.get("POSTGRES_DB", "")
    if not user or not db:
        raise UpgradeError("WEKNORA_POSTGRES_ENV_UNRESOLVED")
    _run(
        [
            _docker(), "exec", _postgres_container(), "sh", "-lc",
            # ParadeDB may precreate its "paradedb" schema in template1.
            # Restoring a full custom-format backup into that template fails
            # with duplicate-schema errors. Use pristine template0 so the
            # archived DDL is the sole authority for the restored database.
            'dropdb --if-exists --force -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -T template0 -U "$POSTGRES_USER" "$POSTGRES_DB"',
        ],
        timeout=120,
    )
    _run_with_input_file(
        [
            _docker(), "exec", "-i", _postgres_container(),
            "pg_restore", "-U", user, "-d", db,
            "--no-owner", "--no-privileges", "--exit-on-error",
        ],
        dump,
        timeout=600,
    )


def _restore_data_volume(backup: Path, manifest: dict[str, Any]) -> None:
    archive = backup / "data-files.tar.gz"
    expected = manifest["files"]["data-files.tar.gz"]
    if _sha256(archive) != expected:
        raise UpgradeError("WEKNORA_DATA_ARCHIVE_CHECKSUM_MISMATCH")
    volume = manifest["runtime"]["data_volume"]
    image_name = manifest["runtime"]["images"]["app"]["name"]
    _run(
        [
            _docker(), "run", "--rm",
            "-v", f"{volume}:/restore",
            "-v", f"{backup}:/backup:ro",
            "--entrypoint", "sh",
            image_name,
            "-lc",
            "find /restore -mindepth 1 -maxdepth 1 -exec rm -rf {} +; "
            "tar -xzf /backup/data-files.tar.gz -C /restore",
        ],
        timeout=600,
    )


def _restore_overlay(backup: Path) -> None:
    runtime = _runtime_dir()
    overlay = backup / "runtime-overlay"
    if not overlay.is_dir():
        raise UpgradeError("WEKNORA_RUNTIME_OVERLAY_BACKUP_MISSING")
    for rel in (".env", "docker-compose.eaio-override.yml"):
        src = overlay / rel
        if src.is_file():
            shutil.copy2(src, runtime / rel)
    for rel in ("eao-adapter", "config/nginx"):
        src = overlay / rel
        dst = runtime / rel
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)


def _restore_backup(backup: Path) -> dict[str, Any]:
    manifest = json.loads((backup / "manifest.json").read_text())
    if manifest.get("component") != COMPONENT:
        raise UpgradeError("WEKNORA_BACKUP_COMPONENT_MISMATCH")
    dump = backup / "postgres.dump"
    if _sha256(dump) != manifest["files"]["postgres.dump"]:
        raise UpgradeError("WEKNORA_DATABASE_DUMP_CHECKSUM_MISMATCH")
    _stop_application_services()
    _run(
        ["git", "checkout", "--detach", manifest["source_commit"]],
        cwd=_runtime_dir(),
        timeout=120,
    )
    _restore_overlay(backup)
    _restore_database(backup)
    _restore_data_volume(backup, manifest)
    _start_application_services(pull=False)
    verification = verify_upgrade(manifest["source_version"])
    restored_db = verification["database"]
    if restored_db["counts"] != manifest["database"]["counts"]:
        raise UpgradeError("WEKNORA_ROLLBACK_CRITICAL_DATA_COUNT_MISMATCH")
    return {
        "status": "ROLLED_BACK",
        "component": COMPONENT,
        "backup_id": manifest["backup_id"],
        "restored_version": manifest["source_version"],
        "restored_commit": manifest["source_commit"],
        "verification": verification,
    }


def apply_upgrade(target_version: str) -> dict[str, Any]:
    target = normalize_version(target_version)
    prepared = _load_prepare(target)
    runtime = _runtime_info()
    if runtime["version"] != normalize_version(prepared["current_version"]):
        raise UpgradeError("PRODUCTION_CHANGED_SINCE_PREPARE")
    if runtime["source_commit"] != prepared["current_commit"]:
        raise UpgradeError("PRODUCTION_COMMIT_CHANGED_SINCE_PREPARE")
    _candidate_images_match(prepared)
    backup = _create_cold_backup(target, prepared)
    try:
        _run(
            ["git", "checkout", "--detach", prepared["target_commit"]],
            cwd=_runtime_dir(),
            timeout=120,
        )
        _replace_runtime_version(prepared["current_version"], target)
        # Install the same adapter proven in candidate rehearsal; the old
        # runtime overlay was already captured in the cold rollback backup.
        adapter = _repo_root() / "infrastructure" / "weknora" / "frontend-entrypoint.sh"
        if not adapter.is_file():
            raise UpgradeError("EAO_FRONTEND_ADAPTER_MISSING")
        shutil.copy2(adapter, _runtime_dir() / "eao-adapter" / "frontend-entrypoint.sh")
        _start_application_services(pull=True)
        verification = verify_upgrade(target)
        before = json.loads((backup / "manifest.json").read_text())["database"]["counts"]
        after = verification["database"]["counts"]
        if before != after:
            raise UpgradeError("WEKNORA_POST_UPGRADE_CRITICAL_DATA_COUNT_MISMATCH")
        baseline = _read_baseline()
        result = {
            "status": "UPGRADED",
            "component": COMPONENT,
            "upgraded_at": _now(),
            "from_version": prepared["current_version"],
            "to_version": target,
            "target_commit": prepared["target_commit"],
            "backup_id": backup.name,
            "verification": verification,
            "stateful_backing_services_upgraded": False,
            "repository_promotion_required": baseline["version"] != target,
        }
        _write_json(_apply_path(target), result)
        return result
    except Exception as exc:
        rollback = _restore_backup(backup)
        failed = {
            "status": "UPGRADE_FAILED_AUTO_ROLLED_BACK",
            "component": COMPONENT,
            "target_version": target,
            "error": str(exc),
            "backup_id": backup.name,
            "rollback": rollback,
        }
        _write_json(_apply_path(target), failed)
        return failed


def rollback_upgrade(backup_id: str = "") -> dict[str, Any]:
    if backup_id:
        backup = _backup_by_id(backup_id)
    else:
        marker = _runtime_dir() / ".last-pre-weknora-upgrade-backup"
        if not marker.is_file():
            raise UpgradeError("LAST_WEKNORA_BACKUP_MARKER_MISSING")
        candidate = Path(marker.read_text().strip()).resolve()
        if candidate.parent != _backup_root() or not candidate.is_dir():
            raise UpgradeError("LAST_WEKNORA_BACKUP_MARKER_INVALID")
        backup = candidate
    return _restore_backup(backup)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Bounded EAO WeKnora upgrade manager")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    p = sub.add_parser("prepare")
    p.add_argument("--target", default="")
    p.add_argument("--rehearse-current", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("--target", default="")
    p = sub.add_parser("apply")
    p.add_argument("--target", required=True)
    p.add_argument("--confirm-production-upgrade", action="store_true")
    p = sub.add_parser("rollback")
    p.add_argument("--backup-id", default="")
    p.add_argument("--confirm-rollback", action="store_true")
    args = parser.parse_args()

    if args.command == "check":
        result = check_upgrade()
    elif args.command == "prepare":
        result = prepare_upgrade(args.target, allow_current_rehearsal=args.rehearse_current)
    elif args.command == "verify":
        result = verify_upgrade(args.target)
    elif args.command == "apply":
        if not args.confirm_production_upgrade:
            raise UpgradeError("EXPLICIT_WEKNORA_UPGRADE_CONFIRMATION_REQUIRED")
        result = apply_upgrade(args.target)
    else:
        if not args.confirm_rollback:
            raise UpgradeError("EXPLICIT_WEKNORA_ROLLBACK_CONFIRMATION_REQUIRED")
        result = rollback_upgrade(args.backup_id)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
