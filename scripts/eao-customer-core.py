#!/usr/bin/env python3
"""Bounded Ubuntu core bootstrap, qualification lane only.

Starts exactly pinned upstream WeKnora and EAO Open WebUI services. This does
NOT configure Hermes, employee RBAC, model/provider secrets or real knowledge;
therefore it must never claim a finished Enterprise AI Office installation.
"""
from __future__ import annotations
import argparse
import ipaddress
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "distribution/releases/2.0.0-ubuntu-26.04.yaml"
INDEX = ROOT / "EAO-DISTRIBUTION.json"

def run(command: list[str], *, cwd: Path | None = None,
        env: dict[str, str] | None = None) -> None:
    print("RUN:", " ".join(command[:8]), flush=True)
    subprocess.run(command, cwd=cwd, env=env, check=True)

def require_env(path: Path, fields: set[str]) -> dict[str, str]:
    if not path.is_file() or path.is_symlink():
        raise ValueError("Missing protected credential file: " + str(path))
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Credential file must have mode 0600: " + str(path))
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, val = line.partition("=")
        if sep:
            data[key.strip()] = val.strip()
    for name in fields:
        if not data.get(name):
            raise ValueError("Missing required secret variable: " + name)
    return data

def host_check():
    os_release = Path("/etc/os-release").read_text(encoding="utf-8")
    if not re.search(r'(?m)^ID="?ubuntu"?$', os_release):
        raise ValueError("Ubuntu required")
    if not re.search(r'(?m)^VERSION_ID="?26\.04"?$', os_release):
        raise ValueError("This qualification candidate requires Ubuntu 26.04")
    if platform.machine() not in ("x86_64", "amd64"):
        raise ValueError("Ubuntu amd64 required")
    for cmd in ("docker", "git"):
        if not shutil.which(cmd):
            raise ValueError("Required runtime missing: " + cmd)
    run(["docker", "compose", "version"])

def candidate_check():
    data = json.loads(INDEX.read_text(encoding="utf-8"))
    if (data.get("artifact_kind") != "EAO-Distribution-Ubuntu-QUALIFICATION-CANDIDATE"
            or data.get("production_install_authorized") is not False):
        raise ValueError("Not a valid non-production qualification candidate")
    if not re.search(r"(?m)^\s*certification_status:\s*draft\s*$",
                     RELEASE.read_text(encoding="utf-8")):
        raise ValueError("Unexpected Release state; refusing qualification shortcut")
    for filename, digest in data.get("files", {}).items():
        import hashlib
        file = ROOT / filename
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError("Distribution file integrity mismatch: " + filename)

def pin_weknora(target: Path, credentials_file: Path, *,
                authorized_resume: bool = False) -> None:
    commit = "f17ee8a8da901bd658a4cb25f40b5fd41adbfdd7"
    if target.exists():
        if not authorized_resume or target.is_symlink():
            raise ValueError("Refusing to replace existing WeKnora checkout")
        # Resume only a precisely identified previous attempt from this
        # distribution. Never adopt arbitrary source trees or data.
        current = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=target,
            capture_output=True, text=True, check=True
        ).stdout.strip()
        if current != commit:
            raise ValueError("Incomplete/changed WeKnora source: manual recovery required")
        linked_env = target / ".env"
        if not linked_env.is_symlink() or linked_env.resolve() != credentials_file.resolve():
            raise ValueError("WeKnora runtime credential binding differs from recorded attempt")
        adapter = target / "eao-adapter"
        for name in ("docker-compose.eaio.override.yml", "frontend-entrypoint.sh"):
            saved = adapter / name
            if (saved.is_symlink() or not saved.is_file()
                    or saved.read_bytes() != (ROOT / "infrastructure/weknora" / name).read_bytes()):
                raise ValueError("WeKnora EAO adapter changed; refuse to resume")
        if ((target / "docker-compose.eaio.override.yml").read_bytes()
                != (ROOT / "infrastructure/weknora/docker-compose.eaio.override.yml").read_bytes()):
            raise ValueError("WeKnora Compose adapter changed; refuse to resume")
        print("REUSED_EXACT_PREVIOUS_WEKNORA_QUALIFICATION", flush=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "clone", "--quiet", "https://github.com/Tencent/WeKnora.git", str(target)])
    run(["git", "checkout", "--quiet", commit], cwd=target)
    found = subprocess.run(["git", "rev-parse", "HEAD"], cwd=target,
                           capture_output=True, text=True, check=True).stdout.strip()
    if found != commit:
        raise ValueError("WeKnora source identity mismatch")
    adapter = target / "eao-adapter"
    adapter.mkdir(exist_ok=True)
    for name in ("docker-compose.eaio.override.yml", "frontend-entrypoint.sh"):
        shutil.copy2(ROOT / "infrastructure/weknora" / name, adapter / name)
    shutil.copy2(adapter / "docker-compose.eaio.override.yml",
                 target / "docker-compose.eaio.override.yml")
    (target / ".env").symlink_to(credentials_file)

def _wait_for_owned_weknora_app(container_name: str, project: str, *,
                                max_seconds: int = 150) -> bool:
    """Allow slow first-run database migrations without adopting another app.

    A failed Compose dependency wait is recoverable only when *our* exact
    Compose project's app becomes healthy. Other failures still fail closed.
    """
    deadline = time.monotonic() + max_seconds
    while True:
        result = subprocess.run(["docker", "inspect", container_name],
                                capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            return False
        details = json.loads(result.stdout)
        if not isinstance(details, list) or len(details) != 1:
            return False
        info = details[0]
        labels = (info.get("Config") or {}).get("Labels") or {}
        if labels.get("com.docker.compose.project") != project:
            raise ValueError("Existing WeKnora container belongs to another Docker project")
        status = ((info.get("State") or {}).get("Health") or {}).get("Status")
        if status == "healthy":
            return True
        if status not in ("starting", "unhealthy") or time.monotonic() >= deadline:
            return False
        time.sleep(min(5, max(0, deadline - time.monotonic())))


def start_weknora_compose(command: list[str], *, cwd: Path,
                          app_container: str, project: str) -> None:
    try:
        run(command, cwd=cwd)
    except subprocess.CalledProcessError:
        # Docker Compose can reject a slow app during its first database
        # migration, before the health check becomes healthy. No other failure
        # is suppressed and only one bounded retry is permitted.
        if not _wait_for_owned_weknora_app(app_container, project):
            raise
        print("WEKNORA_FIRST_BOOT_APP_HEALTH_CONFIRMED; RETRY_ONCE", flush=True)
        run(command, cwd=cwd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--secrets-dir", type=Path)
    parser.add_argument("--runtime-root", type=Path, default=Path("/opt/eao-distribution"))
    args = parser.parse_args()
    candidate_check()
    if args.plan:
        print("PLAN: Ubuntu 26.04 amd64; WeKnora v0.9.0 official images;"
              " Open WebUI v0.13.0 pinned EAO overlay; Hermes/RBAC/RAG remain separate.")
        print("PRODUCTION_READY=false")
        return
    if not args.qualification:
        raise ValueError("Draft candidate: --qualification required; production install refused")
    if args.secrets_dir is None:
        raise ValueError("--secrets-dir is required")
    host_check()
    if not args.runtime_root.is_absolute():
        raise ValueError("Runtime root must be absolute")
    if args.runtime_root.is_symlink():
        raise ValueError("Runtime root cannot be a symlink")
    home = args.runtime_root.resolve(strict=False)
    secrets = args.secrets_dir.resolve(strict=True)
    webui = secrets / "open-webui.env"
    weknora = secrets / "weknora.env"
    variables = require_env(weknora, {"DB_PASSWORD", "REDIS_PASSWORD",
                                      "JWT_SECRET", "SYSTEM_AES_KEY", "WEKNORA_VERSION",
                                      "FRONTEND_PORT", "APP_PORT"})
    def optional_identity(values: dict, env_var: str):
        raw = values.get(env_var, "")
        if raw and not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{2,80}", raw):
            raise ValueError("Invalid isolated Docker identifier: " + env_var)

    for key in ("EAIO_WEKNORA_PROJECT", "EAIO_WEKNORA_FRONTEND_CONTAINER",
                "EAIO_WEKNORA_APP_CONTAINER", "EAIO_WEKNORA_DOCREADER_CONTAINER",
                "EAIO_WEKNORA_POSTGRES_CONTAINER", "EAIO_WEKNORA_REDIS_CONTAINER"):
        optional_identity(variables, key)
    webui_variables = require_env(webui, {
        "EAIO_EMPLOYEE_URL", "OPEN_WEBUI_SECRET_KEY",
        "OPEN_WEBUI_ADMIN_EMAIL", "OPEN_WEBUI_ADMIN_PASSWORD",
    })
    for key in ("EAIO_OPENWEBUI_PROJECT", "EAIO_OPENWEBUI_CONTAINER"):
        optional_identity(webui_variables, key)
    bind = webui_variables.get("EAIO_WEBUI_BIND_IP", "127.0.0.1")
    try:
        address = ipaddress.ip_address(bind)
    except ValueError:
        raise ValueError("EAIO_WEBUI_BIND_IP must be an explicit local IP address") from None
    if not (address.is_loopback or address.is_private):
        raise ValueError("WebUI bind must remain private or loopback")
    webui_port = webui_variables.get("EAIO_WEBUI_PORT", "3000")
    if not webui_port.isdigit() or not 1 <= int(webui_port) <= 65535:
        raise ValueError("EAIO_WEBUI_PORT must be a valid local port")
    if variables["WEKNORA_VERSION"] != "v0.9.0":
        raise ValueError("WeKnora version must be pinned at v0.9.0")
    for key in ("FRONTEND_PORT", "APP_PORT"):
        if not variables[key].startswith("127.0.0.1:"):
            raise ValueError("WeKnora ports must be loopback-only: " + key)
    build_mode = webui_variables.get("EAIO_WEBUI_BUILD_MODE", "buildkit")
    if build_mode not in ("buildkit", "classic"):
        raise ValueError("EAIO_WEBUI_BUILD_MODE must be buildkit or classic")
    # A transaction marker records *only* the exact distribution and local
    # target paths, never credentials, access tokens or customer data.
    marker = home / ".eao-core-bootstrap.json"
    expected = {
        "qualification_only": True,
        "source_commit": json.loads(INDEX.read_text(encoding="utf-8"))["export_source_commit"],
        "release_sha256": hashlib.sha256(RELEASE.read_bytes()).hexdigest(),
        "credential_directory": str(secrets),
        "version": 1,
    }
    resume = False
    if home.exists() and any(home.iterdir()):
        if marker.is_symlink() or not marker.is_file():
            raise ValueError("Existing runtime has no owned bootstrap marker: refuse takeover")
        if stat.S_IMODE(marker.stat().st_mode) & 0o077:
            raise ValueError("Bootstrap marker is not owner-only")
        if json.loads(marker.read_text(encoding="utf-8")) != expected:
            raise ValueError("Existing bootstrap belongs to another distribution/secret scope")
        resume = True
    else:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with marker.open("x", encoding="utf-8") as file:
            json.dump(expected, file, sort_keys=True)
            file.write("\n")
        marker.chmod(0o600)
    target = home / "upstream/weknora"
    pin_weknora(target, weknora, authorized_resume=resume)
    # Use upstream official images: no customer-specific WeKnora rebuild.
    start_weknora_compose(
        ["docker", "compose", "--env-file", str(weknora), "-f",
         "docker-compose.yml", "-f", "docker-compose.eaio.override.yml",
         "up", "-d", "--no-build", "app", "frontend"],
        cwd=target,
        app_container=variables.get("EAIO_WEKNORA_APP_CONTAINER", "WeKnora-app"),
        project=variables.get("EAIO_WEKNORA_PROJECT", "weknora"))
    # Upstream dependency services start with app/frontend as required.
    webui_dir = ROOT / "infrastructure/open-webui"
    webui_build_env = dict(os.environ)
    if build_mode == "classic":
        # OrbStack's Ubuntu amd64 VM denies overlay mounts for BuildKit.
        # Legacy Docker build is explicitly selected per deployment; do not
        # change the system-wide Docker daemon or touch unrelated images.
        webui_build_env["DOCKER_BUILDKIT"] = "0"
    run(["docker", "compose", "--env-file", str(webui),
         "-f", "docker-compose.ubuntu-core.yml", "up", "-d", "--build"],
        cwd=webui_dir, env=webui_build_env)
    print("CORE_SERVICES_STARTED; FULL_EAO_NOT_CONFIGURED")
    print("PENDING: Hermes host-native Profile, model+knowledge API reconciliation,"
          " RBAC, Skills, voice/file delivery selection, end-to-end acceptance.")

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        print("BLOCKED:", e, file=sys.stderr)
        sys.exit(2)
