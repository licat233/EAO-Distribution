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
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
import uuid
from typing import Any

import yaml

import release_pins


COMPONENT = "open_webui"
UPSTREAM_REPOSITORY = "https://github.com/open-webui/open-webui.git"
RELEASE_API = "https://api.github.com/repos/open-webui/open-webui/releases"
RAW_ROOT = "https://raw.githubusercontent.com/open-webui/open-webui"
DATA_DESTINATION = "/app/backend/data"
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
IMAGE_RE = re.compile(r"^eaio/open-webui:(v?\d+\.\d+\.\d+)-(?:branding|candidate)$")
BACKUP_ID_RE = re.compile(r"^pre-open-webui-[A-Za-z0-9._-]{1,100}$")
CRITICAL_TABLES = ("user", "model", "note", "function", "group")
ERROR_MARKERS = ("Traceback", "OperationalError", "migration failed")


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
    value = _env("EAIO_OPENWEBUI_RUNTIME_DIR")
    if not value:
        raise UpgradeError("EAIO_OPENWEBUI_RUNTIME_DIR_REQUIRED")
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise UpgradeError("EAIO_OPENWEBUI_RUNTIME_DIR_INVALID")
    return path


def _compose_file() -> Path:
    value = _env("EAIO_OPENWEBUI_COMPOSE_FILE")
    path = Path(value).expanduser() if value else _runtime_dir() / "docker-compose.bootstrap.yml"
    path = path.resolve()
    if not path.is_file():
        raise UpgradeError("EAIO_OPENWEBUI_COMPOSE_FILE_INVALID")
    return path


def _state_dir() -> Path:
    value = _env("EAIO_UPGRADE_STATE_DIR")
    path = Path(value).expanduser() if value else _runtime_dir() / "upgrade-state"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path.resolve()


def _backup_root() -> Path:
    value = _env("EAIO_UPGRADE_BACKUP_ROOT")
    runtime = _runtime_dir()
    path = Path(value).expanduser() if value else runtime.parent.parent / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _docker() -> str:
    return _env("EAIO_DOCKER_BIN", "docker")


def _container() -> str:
    return _env("EAIO_OPENWEBUI_CONTAINER", "eaio-open-webui")


def _project() -> str:
    return _env("EAIO_OPENWEBUI_COMPOSE_PROJECT", "eaio-openwebui")


def _service() -> str:
    return _env("EAIO_OPENWEBUI_COMPOSE_SERVICE", "open-webui")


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
    frozen = release_pins.pin("open_webui", target=False)
    if frozen is not None:
        version = normalize_version(frozen["version"])
        return {"version": version, "commit": frozen["commit"],
                "image": frozen["artifact"], "container_image": _formal_image(version)}
    data = yaml.safe_load((_repo_root() / "config" / "validated-stack.yaml").read_text())
    item = data["components"]["open_webui"] if "components" in data else data["open_webui"]
    return {
        "version": normalize_version(item["version"]),
        "commit": str(item["commit"]),
        "image": str(item["acquisition"]["image"]),
        "container_image": str(item["runtime_identity"]["container_image"]),
    }


def _docker_inspect(name: str) -> dict[str, Any]:
    result = _run([_docker(), "inspect", name], timeout=30)
    payload = json.loads(result.stdout)
    if not payload:
        raise UpgradeError("OPENWEBUI_CONTAINER_NOT_FOUND")
    return payload[0]


def _runtime_info() -> dict[str, Any]:
    item = _docker_inspect(_container())
    image = str(item["Config"]["Image"])
    labels = item["Config"].get("Labels") or {}
    version = labels.get("org.opencontainers.image.version") or ""
    if version:
        version = normalize_version(version)
    else:
        match = IMAGE_RE.match(image)
        if not match:
            raise UpgradeError("OPENWEBUI_RUNTIME_VERSION_UNRESOLVED")
        version = normalize_version(match.group(1))
    mounts = item.get("Mounts") or []
    volume = next(
        (
            m.get("Name")
            for m in mounts
            if m.get("Type") == "volume" and m.get("Destination") == DATA_DESTINATION
        ),
        None,
    )
    if not volume:
        raise UpgradeError("OPENWEBUI_DATA_VOLUME_UNRESOLVED")
    state = item.get("State") or {}
    return {
        "version": version,
        "image": image,
        "image_id": item.get("Image", ""),
        "revision": labels.get("org.opencontainers.image.revision", ""),
        "status": state.get("Status", ""),
        "health": (state.get("Health") or {}).get("Status", ""),
        "volume": volume,
    }


def _http_text(url: str, timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "EAO-Upgrade-Manager/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _http_json(url: str, timeout: int = 20) -> dict[str, Any]:
    try:
        response_text = _http_text(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        # Use the host's already authorized GitHub CLI only for official release metadata.
        # Never handle or persist the CLI's credentials in this process.
        prefix = "https://api.github.com/repos/open-webui/open-webui/releases/"
        if exc.code not in (403, 429) or not url.startswith(prefix):
            raise
        route = url.removeprefix("https://api.github.com/")
        response_text = _run(["gh", "api", route], timeout=30).stdout
    payload = json.loads(response_text)
    if not isinstance(payload, dict):
        raise UpgradeError("UNEXPECTED_JSON_RESPONSE")
    return payload


def _verify_frontend_version_gate(base_url: str, root_html: str) -> str:
    if "EAO_FRONTEND_VERSION_GATE_START" not in root_html:
        raise UpgradeError("FRONTEND_VERSION_GATE_MISSING")
    manifest = _http_json(base_url.rstrip("/") + "/eao-frontend-version.json?probe=1", timeout=10)
    revision = str(manifest.get("revision") or "")
    if not re.fullmatch(r"eao-[0-9a-f]{16}", revision):
        raise UpgradeError("FRONTEND_VERSION_REVISION_INVALID")
    if manifest.get("strategy") != "eao-frontend-version-gate-v1":
        raise UpgradeError("FRONTEND_VERSION_STRATEGY_INVALID")
    return revision


def _release(target: str | None = None) -> dict[str, Any]:
    frozen = release_pins.pin("open_webui", target=True)
    if frozen is not None:
        release_pins.assert_version("open_webui", target or frozen["version"])
        return {"version": normalize_version(frozen["version"]),
                "published_at": None, "security_update": False,
                "html_url": None, "target_policy": "certified_eao_release_exact"}
    url = f"{RELEASE_API}/latest" if not target else f"{RELEASE_API}/tags/{normalize_version(target)}"
    data = _http_json(url)
    tag = normalize_version(data.get("tag_name", ""))
    if data.get("draft") or data.get("prerelease"):
        raise UpgradeError("TARGET_RELEASE_NOT_STABLE")
    body = str(data.get("body") or "")
    return {
        "version": tag,
        "published_at": data.get("published_at"),
        "security_update": "security advisory" in body.lower()
        or ("security" in body.lower() and "recommend" in body.lower()),
        "html_url": data.get("html_url"),
    }


def _target_commit(version: str) -> str:
    target = normalize_version(version)
    result = _run(
        ["git", "ls-remote", UPSTREAM_REPOSITORY, f"refs/tags/{target}"],
        timeout=45,
    )
    line = result.stdout.strip().splitlines()
    if len(line) != 1:
        raise UpgradeError("TARGET_TAG_COMMIT_UNRESOLVED")
    commit = line[0].split()[0]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise UpgradeError("TARGET_TAG_COMMIT_INVALID")
    release_pins.assert_commit("open_webui", commit)
    return commit


def _mapped_port(container: str) -> int:
    result = _run([_docker(), "port", container, "8080/tcp"], timeout=20)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise UpgradeError("OPENWEBUI_PORT_UNRESOLVED")
    try:
        return int(lines[0].rsplit(":", 1)[1])
    except Exception as exc:
        raise UpgradeError("OPENWEBUI_PORT_INVALID") from exc


def _wait_container_health(container: str, timeout: int = 60) -> str:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        item = _docker_inspect(container)
        state = item.get("State") or {}
        status = str(state.get("Status") or "")
        health = str((state.get("Health") or {}).get("Status") or "")
        last = health or status
        if status != "running":
            raise UpgradeError(f"OPENWEBUI_CONTAINER_NOT_RUNNING:{status}")
        if health in ("", "healthy"):
            return health or "running"
        if health == "unhealthy":
            raise UpgradeError("OPENWEBUI_CONTAINER_UNHEALTHY")
        time.sleep(1)
    raise UpgradeError(f"OPENWEBUI_CONTAINER_HEALTH_TIMEOUT:{last}")


def _wait_http(container: str, expected_version: str, timeout: int = 150) -> dict[str, Any]:
    port = _mapped_port(container)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            health = _http_json(base + "/health", timeout=4)
            if health.get("status") is True:
                config = _http_json(base + "/api/config", timeout=6)
                observed = normalize_version(str(config.get("version", "")))
                if observed != normalize_version(expected_version):
                    raise UpgradeError(
                        f"OPENWEBUI_VERSION_MISMATCH:{observed}:{expected_version}"
                    )
                return {"base_url": base, "config": config}
        except Exception as exc:
            last_error = str(exc)
        time.sleep(2)
    raise UpgradeError(f"OPENWEBUI_HEALTH_TIMEOUT:{last_error}")


def _db_summary_path(path: Path) -> dict[str, Any]:
    db = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in db.execute("select name from sqlite_master where type='table'").fetchall()
        }
        counts = {}
        for table in CRITICAL_TABLES:
            counts[table] = (
                int(db.execute(f'select count(*) from "{table}"').fetchone()[0])
                if table in tables
                else None
            )
        revision = None
        if "alembic_version" in tables:
            rows = db.execute("select version_num from alembic_version").fetchall()
            revision = rows[0][0] if rows else None
        integrity = db.execute("pragma integrity_check").fetchone()[0]
        return {"counts": counts, "revision": revision, "integrity": integrity}
    finally:
        db.close()


def _db_summary_container(container: str) -> dict[str, Any]:
    code = r"""
import json, sqlite3
p='/app/backend/data/webui.db'
db=sqlite3.connect(p)
tables={r[0] for r in db.execute("select name from sqlite_master where type='table'")}
counts={}
for t in ('user','model','note','function','group'):
    counts[t]=db.execute(f'select count(*) from "{t}"').fetchone()[0] if t in tables else None
revision=None
if 'alembic_version' in tables:
    rows=db.execute('select version_num from alembic_version').fetchall()
    revision=rows[0][0] if rows else None
integrity=db.execute('pragma integrity_check').fetchone()[0]
print(json.dumps({'counts':counts,'revision':revision,'integrity':integrity}))
"""
    result = _run([_docker(), "exec", "-i", container, "python3", "-"], input_text=code)
    return json.loads(result.stdout.strip())


def _verify_delivery_function(container: str) -> dict[str, Any]:
    code = r"""
import json, sqlite3
p='/app/backend/data/webui.db'
db=sqlite3.connect(p)
row=db.execute(
    "select is_active, is_global, content from function where id=?",
    ('eao_file_delivery',),
).fetchone()
if row is None:
    print(json.dumps({'exists': False}))
else:
    content=row[2] or ''
    print(json.dumps({
        'exists': True,
        'is_active': bool(row[0]),
        'is_global': bool(row[1]),
        'process_false': 'process=False' in content,
        'delivery_metadata': 'eao_delivery' in content,
    }))
"""
    result = _run([_docker(), "exec", "-i", container, "python3", "-"], input_text=code)
    data = json.loads(result.stdout.strip())
    if not data.get("exists"):
        raise UpgradeError("VERIFY_EAO_FILE_DELIVERY_FUNCTION_MISSING")
    if not data.get("is_active") or data.get("is_global"):
        raise UpgradeError("VERIFY_EAO_FILE_DELIVERY_FUNCTION_STATE_INVALID")
    if not data.get("process_false") or not data.get("delivery_metadata"):
        raise UpgradeError("VERIFY_EAO_FILE_DELIVERY_FUNCTION_CONTRACT_INVALID")
    return data


def _snapshot_db(target: Path) -> None:
    remote = "/tmp/eao-openwebui-upgrade-snapshot.db"
    code = f"""
import os, sqlite3
src=sqlite3.connect('/app/backend/data/webui.db')
p={remote!r}
try: os.remove(p)
except FileNotFoundError: pass
dst=sqlite3.connect(p)
src.backup(dst)
dst.close(); src.close()
"""
    _run([_docker(), "exec", "-i", _container(), "python3", "-"], input_text=code)
    try:
        _run([_docker(), "cp", f"{_container()}:{remote}", str(target)], timeout=60)
    finally:
        _run([_docker(), "exec", _container(), "rm", "-f", remote], check=False)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.chmod(path, 0o600)


def _prepare_path(target: str) -> Path:
    safe = normalize_version(target).replace(".", "_")
    return _state_dir() / f"openwebui-{safe}-prepare.json"


def _apply_path(target: str) -> Path:
    safe = normalize_version(target).replace(".", "_")
    return _state_dir() / f"openwebui-{safe}-apply.json"


def _candidate_image(target: str) -> str:
    return f"eaio/open-webui:{normalize_version(target)}-candidate"


def _openwebui_overlay_root() -> Path:
    return _repo_root() / "infrastructure" / "open-webui"


def _compatibility_manifest() -> dict[str, Any]:
    path = _openwebui_overlay_root() / "compatibility.yaml"
    if not path.is_file():
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_MANIFEST_MISSING")
    data = yaml.safe_load(path.read_text()) or {}
    if data.get("schema_version") != 1 or not isinstance(data.get("versions"), dict):
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_MANIFEST_INVALID")
    return data


def _safe_overlay_file(relative: str) -> Path:
    rel = Path(str(relative or ""))
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_PATH_INVALID")
    root = _openwebui_overlay_root().resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        raise UpgradeError(f"OPENWEBUI_COMPATIBILITY_FILE_MISSING:{relative}")
    return path


def _read_compatibility(version: str) -> dict[str, Any]:
    target = normalize_version(version)
    item = _compatibility_manifest()["versions"].get(target)
    if not isinstance(item, dict) or item.get("status") != "accepted":
        raise UpgradeError(f"OPENWEBUI_COMPATIBILITY_NOT_QUALIFIED:{target}")

    dockerfile = str(item.get("dockerfile") or "")
    patches = item.get("required_patches") or []
    tests = item.get("required_tests") or []
    assertions = item.get("image_assertions") or []
    if not dockerfile or not isinstance(patches, list) or not patches:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_ENTRY_INVALID")
    if not isinstance(tests, list) or not tests:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_ENTRY_INVALID")
    if not isinstance(assertions, list) or not assertions:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")

    assertion_ids: set[str] = set()
    for assertion in assertions:
        if not isinstance(assertion, dict):
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")
        assertion_id = str(assertion.get("id") or "").strip()
        path_locator = assertion.get("path")
        glob_locator = assertion.get("glob")
        markers = assertion.get("contains")
        if not assertion_id or assertion_id in assertion_ids:
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")
        if bool(path_locator) == bool(glob_locator):
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")
        locator = path_locator or glob_locator
        if not isinstance(locator, str) or not locator.startswith("/app/"):
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")
        if (
            not isinstance(markers, list)
            or not markers
            or any(not isinstance(marker, str) or not marker for marker in markers)
        ):
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_ASSERTIONS_INVALID")
        assertion_ids.add(assertion_id)

    _safe_overlay_file(dockerfile)
    for relative in patches:
        _safe_overlay_file(str(relative))
    for relative in tests:
        path = _safe_overlay_file(str(relative))
        if path.parent != _openwebui_overlay_root().resolve():
            raise UpgradeError("OPENWEBUI_COMPATIBILITY_TEST_PATH_INVALID")

    return {
        "version": target,
        "dockerfile": dockerfile,
        "required_patches": [str(value) for value in patches],
        "required_tests": [str(value) for value in tests],
        "image_assertions": assertions,
    }


def _compatibility_status(version: str) -> str:
    try:
        _read_compatibility(version)
        return "QUALIFIED"
    except UpgradeError as exc:
        if str(exc).startswith("OPENWEBUI_COMPATIBILITY_NOT_QUALIFIED:"):
            return "NOT_QUALIFIED"
        raise


def _compatibility_digest(compatibility: dict[str, Any]) -> str:
    h = hashlib.sha256()
    manifest = _openwebui_overlay_root() / "compatibility.yaml"
    files = [
        manifest,
        _safe_overlay_file("branding/custom.css"),
        _safe_overlay_file(compatibility["dockerfile"]),
        *[_safe_overlay_file(value) for value in compatibility["required_patches"]],
        *[_safe_overlay_file(value) for value in compatibility["required_tests"]],
    ]
    root = _repo_root().resolve()
    for path in files:
        rel = path.resolve().relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _qualified_dockerfile(target: str, compatibility: dict[str, Any]) -> str:
    source = _safe_overlay_file(compatibility["dockerfile"]).read_text()
    expected_base = f"FROM ghcr.io/open-webui/open-webui:{normalize_version(target)}"
    base_lines = [
        line.strip()
        for line in source.splitlines()
        if line.strip().startswith("FROM ghcr.io/open-webui/open-webui:")
    ]
    if base_lines != [expected_base]:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_DOCKERFILE_VERSION_MISMATCH")

    copied_patches = re.findall(r"(?m)^COPY (patches/[^ ]+\.py) ", source)
    expected_patches = compatibility["required_patches"]
    if copied_patches != expected_patches:
        raise UpgradeError("OPENWEBUI_COMPATIBILITY_PATCH_SET_MISMATCH")
    return source


def _materialize_candidate_context(
    target: str,
    destination: Path,
    compatibility: dict[str, Any] | None = None,
) -> dict[str, Any]:
    qualified = compatibility or _read_compatibility(target)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "Dockerfile").write_text(_qualified_dockerfile(target, qualified))
    css_input = destination / "branding" / "custom.css"
    css_input.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_safe_overlay_file("branding/custom.css"), css_input)
    for relative in qualified["required_patches"]:
        source = _safe_overlay_file(relative)
        output = destination / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, output)
    return qualified


def _formal_image(target: str) -> str:
    return f"eaio/open-webui:{normalize_version(target)}-branding"


def _check_workspace_source(target: str) -> None:
    for path in (
        "src/lib/components/layout/Sidebar.svelte",
        "src/lib/components/layout/Sidebar/UserMenu.svelte",
    ):
        text = _http_text(f"{RAW_ROOT}/{normalize_version(target)}/{path}", timeout=30)
        if "/workspace" not in text:
            raise UpgradeError(f"WORKSPACE_NAVIGATION_CONTRACT_CHANGED:{path}")


def _check_candidate_image(image: str, compatibility: dict[str, Any]) -> None:
    command = (
        "grep -Fq 'USER_PERMISSIONS_FEATURES_NOTES' /app/backend/open_webui/config.py"
        " && grep -Fq 'USER_PERMISSIONS_WORKSPACE_MODELS_ACCESS' /app/backend/open_webui/config.py"
        " && grep -Fq 'href=\"/static/custom.css?v=' /app/build/index.html"
        " && grep -Fq 'EAO_FRONTEND_VERSION_GATE_START' /app/build/index.html"
        " && test -s /app/build/eao-frontend-version.json"
        " && grep -Fq 'async def eao_cache_reset()' /app/backend/open_webui/main.py"
        " && grep -Fq 'no-cache, max-age=0, must-revalidate' /app/backend/open_webui/main.py"
        " && ! grep -Fq \"WEBUI_NAME += ' (Open WebUI)'\" /app/backend/open_webui/env.py"
    )
    _run(
        [_docker(), "run", "--rm", "--entrypoint", "sh", image, "-lc", command],
        timeout=60,
    )

    assertions = compatibility.get("image_assertions") or []
    code = """
import glob, json
from pathlib import Path
assertions = json.loads(%r)
for item in assertions:
    assertion_id = str(item.get('id') or 'unnamed')
    markers = item.get('contains') or []
    if not isinstance(markers, list) or not markers:
        raise SystemExit('invalid assertion markers:' + assertion_id)
    if item.get('path'):
        candidates = [str(item['path'])]
    elif item.get('glob'):
        candidates = glob.glob(str(item['glob']), recursive=True)
    else:
        raise SystemExit('invalid assertion locator:' + assertion_id)
    matched = False
    for candidate in candidates:
        path = Path(candidate)
        if not path.is_file():
            continue
        text = path.read_text(encoding='utf-8', errors='ignore')
        if all(str(marker) in text for marker in markers):
            matched = True
            break
    if not matched:
        raise SystemExit('compatibility assertion failed:' + assertion_id)
""" % json.dumps(assertions, ensure_ascii=False)
    _run(
        [_docker(), "run", "--rm", "--entrypoint", "python3", image, "-c", code],
        timeout=60,
    )


def _check_running_container_compatibility(
    container: str, compatibility: dict[str, Any]
) -> None:
    command = (
        "grep -Fq 'EAO_FRONTEND_VERSION_GATE_START' /app/build/index.html"
        " && grep -Fq 'async def eao_cache_reset()' /app/backend/open_webui/main.py"
        " && grep -Fq 'no-cache, max-age=0, must-revalidate' /app/backend/open_webui/main.py"
    )
    _run([_docker(), "exec", container, "sh", "-lc", command], timeout=30)

    assertions = compatibility.get("image_assertions") or []
    code = """
import glob, json
from pathlib import Path
assertions = json.loads(%r)
for item in assertions:
    assertion_id = str(item.get('id') or 'unnamed')
    markers = item.get('contains') or []
    if item.get('path'):
        candidates = [str(item['path'])]
    else:
        candidates = glob.glob(str(item.get('glob') or ''), recursive=True)
    matched = False
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            text = path.read_text(encoding='utf-8', errors='ignore')
            if markers and all(str(marker) in text for marker in markers):
                matched = True
                break
    if not matched:
        raise SystemExit('compatibility assertion failed:' + assertion_id)
""" % json.dumps(assertions, ensure_ascii=False)
    _run([_docker(), "exec", container, "python3", "-c", code], timeout=30)


def _copy_snapshot_to_volume(snapshot: Path, volume: str, image: str) -> None:
    command = "cp /from/webui.db /to/webui.db && chmod 600 /to/webui.db"
    _run(
        [
            _docker(),
            "run",
            "--rm",
            "--entrypoint",
            "sh",
            "-v",
            f"{snapshot.parent}:/from:ro",
            "-v",
            f"{volume}:/to",
            image,
            "-lc",
            command,
        ],
        timeout=90,
    )


def _candidate_smoke(image: str, target: str, snapshot: Path) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    container = f"eaio-openwebui-upgrade-test-{suffix}"
    volume = f"{container}-data"
    custom_css = _repo_root() / "infrastructure" / "open-webui" / "branding" / "custom.css"
    _run([_docker(), "volume", "create", volume], timeout=30)
    try:
        _copy_snapshot_to_volume(snapshot, volume, image)
        args = [
            _docker(),
            "run",
            "-d",
            "--name",
            container,
            "-p",
            "127.0.0.1::8080",
            "-e",
            "WEBUI_SECRET_KEY=eao-upgrade-candidate-only",
            "-e",
            "WEBUI_NAME=Enterprise AI Office",
            "-e",
            "ENABLE_SIGNUP=false",
            "-e",
            "ENABLE_LOGIN_FORM=true",
            "-e",
            "ENABLE_OPENAI_API=false",
            "-e",
            "ENABLE_OLLAMA_API=false",
            "-e",
            "ENABLE_NOTES=true",
            "-e",
            "USER_PERMISSIONS_FEATURES_NOTES=true",
            "-e",
            "USER_PERMISSIONS_WORKSPACE_MODELS_ACCESS=false",
            "-e",
            "USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS=false",
            "-e",
            "USER_PERMISSIONS_WORKSPACE_PROMPTS_ACCESS=false",
            "-e",
            "USER_PERMISSIONS_WORKSPACE_SKILLS_ACCESS=false",
            "-e",
            "USER_PERMISSIONS_WORKSPACE_TOOLS_ACCESS=false",
            "-v",
            f"{volume}:{DATA_DESTINATION}",
            "-v",
            f"{custom_css}:/app/build/static/custom.css:ro",
            image,
        ]
        _run(args, timeout=60)
        http = _wait_http(container, target)
        container_health = _wait_container_health(container)
        after = _db_summary_container(container)
        delivery_function = _verify_delivery_function(container)
        logs = _run([_docker(), "logs", container], check=False, timeout=30)
        combined = (logs.stdout or "") + "\n" + (logs.stderr or "")
        bad = [marker for marker in ERROR_MARKERS if marker.lower() in combined.lower()]
        if bad:
            raise UpgradeError("CANDIDATE_LOG_ERRORS:" + ",".join(bad))
        root = _http_text(http["base_url"] + "/", timeout=10)
        if "/static/custom.css?v=" not in root:
            raise UpgradeError("CUSTOM_CSS_CACHE_BUST_MISSING")
        frontend_revision = _verify_frontend_version_gate(http["base_url"], root)
        css = _http_text(http["base_url"] + "/static/custom.css", timeout=10)
        if 'a[href="/workspace"]' not in css:
            raise UpgradeError("WORKSPACE_CSS_POLICY_MISSING")
        return {
            "http": {
                "name": http["config"].get("name"),
                "version": http["config"].get("version"),
            },
            "db": after,
            "delivery_function": delivery_function,
            "frontend_revision": frontend_revision,
            "health": container_health,
        }
    finally:
        _run([_docker(), "rm", "-f", container], check=False, timeout=30)
        _run([_docker(), "volume", "rm", volume], check=False, timeout=30)


def _run_eao_tests(image: str, tests: list[str]) -> str:
    repo = _repo_root()
    result = _run(
        [
            _docker(),
            "run",
            "--rm",
            "--entrypoint",
            "python3",
            "-v",
            f"{repo}:/repo:ro",
            "-w",
            "/repo/infrastructure/open-webui",
            image,
            "-m",
            "unittest",
            "-q",
            *tests,
        ],
        timeout=120,
    )
    return (result.stdout + result.stderr).strip()


def check_upgrade() -> dict[str, Any]:
    runtime = _runtime_info()
    baseline = _read_baseline()
    latest = _release()
    latest_version = latest["version"]
    current = runtime["version"]
    if version_tuple(latest_version) > version_tuple(current):
        status = "UPDATE_AVAILABLE"
    elif version_tuple(latest_version) == version_tuple(current):
        status = "CURRENT"
    else:
        status = "RUNTIME_AHEAD_OF_LATEST"
    baseline_status = "MATCH" if baseline["version"] == current else "DRIFT"
    compatibility_status = _compatibility_status(latest_version)
    if status == "UPDATE_AVAILABLE" and baseline_status == "MATCH":
        next_action = "prepare" if compatibility_status == "QUALIFIED" else "qualify"
    else:
        next_action = "none"
    return {
        "status": status,
        "component": COMPONENT,
        "checked_at": _now(),
        "runtime_version": current,
        "runtime_image": runtime["image"],
        "repository_baseline_version": baseline["version"],
        "repository_baseline_status": baseline_status,
        "latest_version": latest_version,
        "latest_compatibility_status": compatibility_status,
        "latest_published_at": latest["published_at"],
        "latest_security_update": latest["security_update"],
        "release_url": latest["html_url"],
        "next_action": next_action,
    }


def prepare_upgrade(
    target_version: str = "", *, same_version_overlay: bool = False
) -> dict[str, Any]:
    runtime = _runtime_info()
    baseline = _read_baseline()
    release = _release(target_version or None)
    target = release["version"]
    current = runtime["version"]
    if baseline["version"] != current:
        raise UpgradeError("BASELINE_RUNTIME_DRIFT_REQUIRES_RECONCILIATION")
    if version_tuple(target) < version_tuple(current) or (
        target == current and not same_version_overlay
    ):
        return {
            "status": "ALREADY_CURRENT" if target == current else "TARGET_NOT_NEWER",
            "component": COMPONENT,
            "current_version": current,
            "target_version": target,
        }

    report: dict[str, Any] = {
        "status": "PREPARING",
        "component": COMPONENT,
        "prepared_at": _now(),
        "current_version": current,
        "target_version": target,
        "update_type": "SAME_VERSION_OVERLAY" if target == current else "VERSION_UPGRADE",
        "security_update": release["security_update"],
        "checks": {},
    }
    report_path = _prepare_path(target)
    candidate = _candidate_image(target)
    try:
        compatibility = _read_compatibility(target)
        report["checks"]["compatibility_contract"] = "PASS"
        report["compatibility_version"] = compatibility["version"]
        report["compatibility_patches"] = compatibility["required_patches"]
        report["compatibility_digest"] = _compatibility_digest(compatibility)
        report["target_commit"] = _target_commit(target)

        with tempfile.TemporaryDirectory(prefix="eao-openwebui-upgrade-") as tmp:
            tmpdir = Path(tmp)
            _materialize_candidate_context(target, tmpdir, compatibility)
            _run(
                [_docker(), "build", "-t", candidate, "."],
                timeout=900,
                cwd=tmpdir,
            )
            report["checks"]["candidate_build"] = "PASS"
            _check_candidate_image(candidate, compatibility)
            report["checks"]["overlay_contract"] = "PASS"
            _check_workspace_source(target)
            report["checks"]["workspace_navigation_contract"] = "PASS"

            snapshot = tmpdir / "webui.db"
            _snapshot_db(snapshot)
            before = _db_summary_path(snapshot)
            if before["integrity"] != "ok":
                raise UpgradeError("PRODUCTION_SNAPSHOT_INTEGRITY_FAILED")
            report["database_before"] = before
            report["checks"]["database_snapshot"] = "PASS"

            smoke = _candidate_smoke(candidate, target, snapshot)
            after = smoke["db"]
            report["database_after"] = after
            report["candidate_delivery_function"] = smoke["delivery_function"]
            report["candidate_frontend_revision"] = smoke["frontend_revision"]
            for table in CRITICAL_TABLES:
                if before["counts"].get(table) != after["counts"].get(table):
                    raise UpgradeError(f"CRITICAL_COUNT_CHANGED:{table}")
            if after["integrity"] != "ok":
                raise UpgradeError("CANDIDATE_DATABASE_INTEGRITY_FAILED")
            report["checks"]["candidate_runtime"] = "PASS"
            report["database_migration_changed"] = before["revision"] != after["revision"]

            _run_eao_tests(candidate, compatibility["required_tests"])
            report["checks"]["eao_openwebui_tests"] = "PASS"

        image = _docker_inspect(candidate)
        report["candidate_image"] = candidate
        report["candidate_image_id"] = image.get("Id", "")
        report["status"] = "READY_FOR_UPGRADE"
        report["approval_required"] = True
        report["rollback_required"] = True
        report["repository_promotion_required_after_apply"] = target != baseline["version"]
    except Exception as exc:
        report["status"] = "PREPARE_FAILED"
        report["error"] = str(exc)
    _write_json(report_path, report)
    report["report_file"] = str(report_path)
    return report


def _load_prepare(target: str) -> dict[str, Any]:
    path = _prepare_path(target)
    if not path.is_file():
        raise UpgradeError("PREPARE_REPORT_MISSING")
    data = json.loads(path.read_text())
    if data.get("status") != "READY_FOR_UPGRADE":
        raise UpgradeError("PREPARE_REPORT_NOT_READY")
    if normalize_version(data.get("target_version", "")) != normalize_version(target):
        raise UpgradeError("PREPARE_REPORT_TARGET_MISMATCH")
    compatibility = _read_compatibility(target)
    if data.get("compatibility_version") != compatibility["version"]:
        raise UpgradeError("PREPARE_COMPATIBILITY_VERSION_CHANGED")
    if data.get("compatibility_digest") != _compatibility_digest(compatibility):
        raise UpgradeError("PREPARE_COMPATIBILITY_OVERLAY_CHANGED")
    candidate = str(data.get("candidate_image") or "")
    if candidate != _candidate_image(target):
        raise UpgradeError("PREPARE_REPORT_IMAGE_MISMATCH")
    image = _docker_inspect(candidate)
    if image.get("Id") != data.get("candidate_image_id"):
        raise UpgradeError("CANDIDATE_IMAGE_ID_CHANGED")
    return data


def _copy_runtime_files(backup: Path) -> None:
    runtime = _runtime_dir()
    for name in ("Dockerfile", _compose_file().name, ".env"):
        source = runtime / name
        if source.is_file():
            target = backup / ("open-webui.env" if name == ".env" else name)
            shutil.copy2(source, target)
            if name == ".env":
                os.chmod(target, 0o600)
    patch_dir = runtime / "patches"
    if patch_dir.is_dir():
        shutil.copytree(patch_dir, backup / "patches")
    css_file = runtime / "branding" / "custom.css"
    if css_file.is_file():
        (backup / "branding").mkdir(exist_ok=True)
        shutil.copy2(css_file, backup / "branding" / "custom.css")


def _create_cold_backup(target: str, prepare: dict[str, Any]) -> Path:
    runtime = _runtime_info()
    backup = _backup_root() / f"pre-open-webui-{normalize_version(target)}-{_stamp()}"
    backup.mkdir(parents=True, exist_ok=False)
    os.chmod(backup, 0o700)
    _copy_runtime_files(backup)
    before = _db_summary_container(_container())
    manifest = {
        "schema_version": 1,
        "component": COMPONENT,
        "created_at": _now(),
        "backup_id": backup.name,
        "from_version": runtime["version"],
        "from_image": runtime["image"],
        "from_image_id": runtime["image_id"],
        "data_volume": runtime["volume"],
        "target_version": normalize_version(target),
        "prepare_report": str(_prepare_path(target)),
        "database": before,
    }
    _write_json(backup / "manifest.json", manifest)
    _run([_docker(), "stop", _container()], timeout=60)
    archive = backup / "open-webui-data.tar"
    try:
        command = "tar -cf /backup/open-webui-data.tar -C /data ."
        _run(
            [
                _docker(),
                "run",
                "--rm",
                "--entrypoint",
                "sh",
                "-v",
                f"{runtime['volume']}:/data:ro",
                "-v",
                f"{backup}:/backup",
                runtime["image"],
                "-lc",
                command,
            ],
            timeout=600,
        )
        if not archive.is_file() or archive.stat().st_size == 0:
            raise UpgradeError("COLD_BACKUP_ARCHIVE_MISSING")
        checksum = _sha256(archive)
        (backup / "open-webui-data.tar.sha256").write_text(
            f"{checksum}  open-webui-data.tar\n"
        )
    except Exception:
        _run([_docker(), "start", _container()], check=False, timeout=60)
        raise
    (_runtime_dir() / ".last-pre-upgrade-backup").write_text(str(backup) + "\n")
    return backup


def _replace_runtime_pins(current: str, target: str) -> None:
    runtime = _runtime_dir()
    compatibility = _read_compatibility(target)

    # Runtime is a deployment working copy, never the patch authority. Materialize
    # the exact repository-qualified overlay so later local rebuilds cannot reuse
    # stale runtime patch files.
    (runtime / "Dockerfile").write_text(_qualified_dockerfile(target, compatibility))
    patch_dir = runtime / "patches"
    patch_dir.mkdir(parents=True, exist_ok=True)
    expected = {Path(value).name for value in compatibility["required_patches"]}
    for existing in patch_dir.iterdir():
        if existing.name in expected:
            continue
        if existing.is_dir():
            shutil.rmtree(existing)
        else:
            existing.unlink()
    for relative in compatibility["required_patches"]:
        shutil.copy2(_safe_overlay_file(relative), patch_dir / Path(relative).name)
    css_destination = runtime / "branding" / "custom.css"
    if not css_destination.is_file():
        raise UpgradeError("RUNTIME_BRANDING_CUSTOM_CSS_MISSING")
    shutil.copy2(_safe_overlay_file("branding/custom.css"), css_destination)

    compose = _compose_file()
    text = compose.read_text()
    old_image = _formal_image(current)
    new_image = _formal_image(target)
    if text.count(old_image) != 1:
        raise UpgradeError("RUNTIME_COMPOSE_IMAGE_PIN_UNEXPECTED")
    compose.write_text(text.replace(old_image, new_image, 1))


def _compose_up() -> None:
    _run(
        [
            _docker(),
            "compose",
            "-p",
            _project(),
            "-f",
            str(_compose_file()),
            "up",
            "-d",
            "--no-build",
            "--force-recreate",
            "--no-deps",
            _service(),
        ],
        timeout=180,
        cwd=_runtime_dir(),
    )



def verify_upgrade(
    expected_version: str = "", expected_frontend_revision: str = ""
) -> dict[str, Any]:
    runtime = _runtime_info()
    expected = normalize_version(expected_version) if expected_version else runtime["version"]
    compatibility = _read_compatibility(expected)
    if runtime["version"] != expected:
        raise UpgradeError(f"VERIFY_VERSION_MISMATCH:{runtime['version']}:{expected}")
    if runtime["image"] != _formal_image(expected):
        raise UpgradeError(f"VERIFY_IMAGE_MISMATCH:{runtime['image']}:{_formal_image(expected)}")
    if runtime["status"] != "running":
        raise UpgradeError("VERIFY_CONTAINER_NOT_RUNNING")
    http = _wait_http(_container(), expected, timeout=90)
    container_health = _wait_container_health(_container(), timeout=60)
    db = _db_summary_container(_container())
    if db["integrity"] != "ok":
        raise UpgradeError("VERIFY_DATABASE_INTEGRITY_FAILED")

    inspect = _docker_inspect(_container())
    env = set(inspect["Config"].get("Env") or [])
    required_env = {
        "ENABLE_NOTES=true",
        "USER_PERMISSIONS_FEATURES_NOTES=true",
        "USER_PERMISSIONS_WORKSPACE_MODELS_ACCESS=false",
        "USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS=false",
        "USER_PERMISSIONS_WORKSPACE_PROMPTS_ACCESS=false",
        "USER_PERMISSIONS_WORKSPACE_SKILLS_ACCESS=false",
        "USER_PERMISSIONS_WORKSPACE_TOOLS_ACCESS=false",
    }
    if not required_env.issubset(env):
        raise UpgradeError("VERIFY_EAO_POLICY_ENV_MISMATCH")

    root = _http_text(http["base_url"] + "/", timeout=10)
    if "/static/custom.css?v=" not in root:
        raise UpgradeError("VERIFY_CUSTOM_CSS_CACHE_BUST_MISSING")
    frontend_revision = _verify_frontend_version_gate(http["base_url"], root)
    if expected_frontend_revision and frontend_revision != expected_frontend_revision:
        raise UpgradeError(
            f"VERIFY_FRONTEND_REVISION_MISMATCH:{frontend_revision}:{expected_frontend_revision}"
        )
    css = _http_text(http["base_url"] + "/static/custom.css", timeout=10)
    if 'a[href="/workspace"]' not in css:
        raise UpgradeError("VERIFY_WORKSPACE_CSS_POLICY_MISSING")

    _check_running_container_compatibility(_container(), compatibility)
    delivery_function = _verify_delivery_function(_container())

    logs = _run([_docker(), "logs", _container()], check=False, timeout=30)
    combined = (logs.stdout or "") + "\n" + (logs.stderr or "")
    bad = [marker for marker in ERROR_MARKERS if marker.lower() in combined.lower()]
    if bad:
        raise UpgradeError("VERIFY_LOG_ERRORS:" + ",".join(bad))

    return {
        "status": "PASS",
        "component": COMPONENT,
        "verified_at": _now(),
        "version": runtime["version"],
        "image": runtime["image"],
        "health": container_health,
        "database": db,
        "name": http["config"].get("name"),
        "frontend_revision": frontend_revision,
        "compatibility_version": compatibility["version"],
        "delivery_function": delivery_function,
    }


def _backup_by_id(backup_id: str) -> Path:
    value = str(backup_id or "").strip()
    if not BACKUP_ID_RE.fullmatch(value) or "/" in value or "\\" in value:
        raise UpgradeError("INVALID_BACKUP_ID")
    root = _backup_root()
    path = (root / value).resolve()
    if path.parent != root or not path.is_dir():
        raise UpgradeError("BACKUP_NOT_FOUND")
    return path


def _restore_backup(backup: Path) -> dict[str, Any]:
    manifest_path = backup / "manifest.json"
    archive = backup / "open-webui-data.tar"
    checksum_path = backup / "open-webui-data.tar.sha256"
    if not manifest_path.is_file() or not archive.is_file() or not checksum_path.is_file():
        raise UpgradeError("BACKUP_INCOMPLETE")
    manifest = json.loads(manifest_path.read_text())
    expected = checksum_path.read_text().split()[0]
    if _sha256(archive) != expected:
        raise UpgradeError("BACKUP_CHECKSUM_MISMATCH")
    old_image = str(manifest["from_image"])
    old_image_id = str(manifest.get("from_image_id") or "")
    old_version = normalize_version(manifest["from_version"])
    volume = str(manifest["data_volume"])
    if not old_image_id.startswith("sha256:"):
        raise UpgradeError("BACKUP_IMAGE_ID_INVALID")
    _docker_inspect(old_image_id)
    # Rebind the recorded runtime tag to the exact pre-upgrade image ID. This
    # also makes rollback correct after a same-version rebuild moved the tag.
    _run([_docker(), "tag", old_image_id, old_image], timeout=30)

    _run([_docker(), "stop", _container()], check=False, timeout=60)
    command = (
        "find /data -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +"
        " && tar -xf /backup/open-webui-data.tar -C /data"
    )
    _run(
        [
            _docker(),
            "run",
            "--rm",
            "--entrypoint",
            "sh",
            "-v",
            f"{volume}:/data",
            "-v",
            f"{backup}:/backup:ro",
            old_image,
            "-lc",
            command,
        ],
        timeout=600,
    )

    runtime = _runtime_dir()
    shutil.copy2(backup / "Dockerfile", runtime / "Dockerfile")
    shutil.copy2(backup / _compose_file().name, _compose_file())
    env_backup = backup / "open-webui.env"
    if env_backup.is_file():
        shutil.copy2(env_backup, runtime / ".env")
        os.chmod(runtime / ".env", 0o600)
    css_backup = backup / "branding" / "custom.css"
    if css_backup.is_file():
        shutil.copy2(css_backup, runtime / "branding" / "custom.css")
    patch_backup = backup / "patches"
    if patch_backup.is_dir():
        runtime_patches = runtime / "patches"
        if runtime_patches.exists():
            shutil.rmtree(runtime_patches)
        shutil.copytree(patch_backup, runtime_patches)

    _compose_up()
    result = verify_upgrade(old_version)
    result.update(
        {
            "status": "ROLLED_BACK",
            "backup_id": backup.name,
            "restored_version": old_version,
        }
    )
    return result


def apply_upgrade(target_version: str) -> dict[str, Any]:
    target = normalize_version(target_version)
    prepare = _load_prepare(target)
    runtime = _runtime_info()
    if runtime["version"] != normalize_version(prepare["current_version"]):
        raise UpgradeError("RUNTIME_CHANGED_AFTER_PREPARE")

    backup = _create_cold_backup(target, prepare)
    candidate = _candidate_image(target)
    formal = _formal_image(target)
    try:
        _run([_docker(), "tag", candidate, formal], timeout=30)
        _replace_runtime_pins(runtime["version"], target)
        _compose_up()
        verification = verify_upgrade(
            target, str(prepare.get("candidate_frontend_revision") or "")
        )
        for table, before_count in prepare["database_before"]["counts"].items():
            after_count = verification["database"]["counts"].get(table)
            if before_count != after_count:
                raise UpgradeError(f"POST_APPLY_CRITICAL_COUNT_CHANGED:{table}")
        result = {
            "status": "OVERLAY_APPLIED" if runtime["version"] == target else "UPGRADED",
            "component": COMPONENT,
            "applied_at": _now(),
            "from_version": runtime["version"],
            "target_version": target,
            "target_commit": prepare["target_commit"],
            "image": formal,
            "backup_id": backup.name,
            "verification": verification,
            "repository_promotion_required": _read_baseline()["version"] != target,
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
        marker = _runtime_dir() / ".last-pre-upgrade-backup"
        if not marker.is_file():
            raise UpgradeError("LAST_BACKUP_MARKER_MISSING")
        candidate = Path(marker.read_text().strip()).resolve()
        if candidate.parent != _backup_root() or not candidate.is_dir():
            raise UpgradeError("LAST_BACKUP_MARKER_INVALID")
        backup = candidate
    return _restore_backup(backup)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Bounded EAO OpenWebUI upgrade manager")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    p = sub.add_parser("prepare")
    p.add_argument("--target", default="")
    p.add_argument("--same-version-overlay", action="store_true")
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
        result = prepare_upgrade(args.target, same_version_overlay=args.same_version_overlay)
    elif args.command == "verify":
        result = verify_upgrade(args.target)
    elif args.command == "apply":
        if not args.confirm_production_upgrade:
            raise UpgradeError("EXPLICIT_PRODUCTION_UPGRADE_CONFIRMATION_REQUIRED")
        result = apply_upgrade(args.target)
    else:
        if not args.confirm_rollback:
            raise UpgradeError("EXPLICIT_ROLLBACK_CONFIRMATION_REQUIRED")
        result = rollback_upgrade(args.backup_id)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
