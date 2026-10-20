#!/usr/bin/env python3
"""Bounded optional WebUI File Delivery activation on a qualification host.

Requires a ready company Archive Catalog and exact running EAO-owned WebUI.
Uses its existing Docker Compose service and native Function API; no new daemon,
NAS mounts inside WebUI, generic Docker grants to employees, or DB mutation.
"""
from __future__ import annotations

import argparse
import importlib.util
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "eao_file_delivery", ROOT / "scripts/eao-file-delivery-reconcile.py")
delivery = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(delivery)


def qualified_container_info(raw: str, *, expected_container: str, project: str,
                             image: str = "eaio/open-webui:v0.12.3-branding") -> dict:
    data = json.loads(raw)
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError("Unexpected EAO WebUI container identity")
    info = data[0]
    config = info.get("Config") or {}
    labels = config.get("Labels") or {}
    if (info.get("Name", "").lstrip("/") != expected_container
            or (info.get("State") or {}).get("Running") is not True
            or labels.get("com.docker.compose.project") != project
            or labels.get("com.docker.compose.service") != "open-webui"
            or config.get("Image") != image):
        raise ValueError("Refusing to alter a non-owned/non-running Open WebUI container")
    return info


def enable(company_path: Path, archive_config: Path, secrets_dir: Path,
           *, apply: bool = False) -> dict:
    meta = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if (meta.get("production_install_authorized") is not False
            or meta.get("release_certification_status") != "draft"):
        raise ValueError("File Delivery only authorized for nonproduction draft qualification")
    for relative in (
        "infrastructure/open-webui/eao_file_delivery_filter.py",
        "infrastructure/open-webui/docker-compose.ubuntu-file-delivery.yml",
    ):
        expected = (meta.get("files") or {}).get(relative)
        if expected != hashlib.sha256((ROOT / relative).read_bytes()).hexdigest():
            raise ValueError("File Delivery code/Compose artifact integrity mismatch")
    company_file = delivery.plan.external_regular_file(company_path)
    share_map = delivery.plan.external_regular_file(archive_config, protected=True)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    _profiles, enabled = delivery.selected_profiles(company)
    source, runtime = delivery.mount_paths(company, share_map)
    credential_root = secrets_dir.resolve(strict=True)
    webui_env_file = credential_root / "open-webui.env"
    env = delivery.api_mod.read_env(webui_env_file)
    container = env.get("EAIO_OPENWEBUI_CONTAINER", "eaio-open-webui")
    project = env.get("EAIO_OPENWEBUI_PROJECT", "eaio-openwebui")
    if not all(isinstance(x, str) and re.fullmatch(r"[a-zA-Z][A-Za-z0-9_.-]{2,80}", x)
               for x in (container, project)):
        raise ValueError("Unsafe isolated Compose/container identity")
    if not apply:
        return {"status": "PLAN_ONLY_NO_MUTATIONS", "profiles": sorted(enabled),
                "existing_core_container_required": True,
                "archive_read_only_metadata_mounts": True,
                "native_function_activation": "pending"}
    prior = subprocess.run(["docker", "inspect", container], check=True,
                           capture_output=True, text=True, timeout=12)
    image_name = env.get("EAIO_OPENWEBUI_IMAGE", "eaio/open-webui:v0.12.3-branding")
    if not isinstance(image_name, str) or not image_name or "latest" in image_name:
        raise ValueError("EAO WebUI image must be version-pinned")
    qualified_container_info(prior.stdout, expected_container=container,
                             project=project, image=image_name)
    # Before the Docker Compose overlay, preflight the actual native Function
    # identity, model ownership and exact existing group read ACLs.
    admin_api = delivery.api_mod.Api(delivery.api_mod.safe_local_url(
        env.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "WebUI"))
    admin_api.token = delivery.api_mod.token_of(admin_api.request(
        "/api/v1/auths/signin", method="POST",
        payload={"email": delivery.api_mod.required(
            env.get("OPEN_WEBUI_ADMIN_EMAIL"), "admin email"),
                 "password": delivery.api_mod.required(
                     env.get("OPEN_WEBUI_ADMIN_PASSWORD"), "admin password")}),
        "Open WebUI")
    delivery.reconcile_native_function(
        admin_api, company, _profiles, enabled, apply=False)
    # Compose overlays only the already-owned WebUI service. The volume of
    # persistent WebUI data is retained by Compose target-path merge.
    child_env = dict(os.environ)
    child_env["EAIO_DISTRIBUTION_ROOT"] = str(ROOT)
    child_env["EAIO_ARCHIVE_RUNTIME"] = str(runtime)
    compose = [
        "docker", "compose", "--env-file", str(webui_env_file),
        "-f", "docker-compose.ubuntu-core.yml",
        "-f", "docker-compose.ubuntu-file-delivery.yml",
    ]
    subprocess.run(compose + ["config", "--quiet"], check=True,
                   env=child_env, cwd=ROOT / "infrastructure/open-webui",
                   timeout=30, capture_output=True)
    subprocess.run(compose + [
        "up", "-d", "--no-deps", "--no-build", "--pull", "never", "open-webui"
    ], check=True, env=child_env,
        cwd=ROOT / "infrastructure/open-webui", timeout=180, capture_output=True)
    # The native Function is bound only after runtime mounts are inspected,
    # and every target Model ACL is validated without side effects.
    delivery.verified_webui_container(env, source, runtime)
    api = delivery.api_mod.Api(delivery.api_mod.safe_local_url(
        env.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "WebUI"))
    api.token = delivery.api_mod.token_of(api.request("/api/v1/auths/signin", method="POST",
        payload={"email": delivery.api_mod.required(
            env.get("OPEN_WEBUI_ADMIN_EMAIL"), "admin email"),
                 "password": delivery.api_mod.required(
                     env.get("OPEN_WEBUI_ADMIN_PASSWORD"), "admin password")}),
        "Open WebUI")
    result = delivery.reconcile_native_function(api, company, _profiles, enabled, apply=True)
    result["status"] = "CONFIGURED_EMPLOYEE_FILE_DELIVERY_E2E_PENDING"
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--archive-config", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only explicit draft qualification lane can enable File Delivery")
    result = enable(args.company, args.archive_config, args.secrets_dir, apply=args.apply)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError) as e:
        print("BLOCKED: " + type(e).__name__, file=sys.stderr)
        sys.exit(2)
