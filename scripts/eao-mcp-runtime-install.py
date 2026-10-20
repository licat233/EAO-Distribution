#!/usr/bin/env python3
"""Install isolated Enterprise Archive/Ledger Python MCP runtimes from offline wheels.

Only an explicit nonproduction qualification installation is permitted.
Requires a maintainer-approved SHA256 inventory of every local .whl file;
never contacts PyPI, grants Docker access or alters global Python packages.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = {
    "archive": ROOT / "infrastructure/enterprise-archive/requirements.txt",
    "ledger": ROOT / "infrastructure/ledger/requirements.txt",
}
HEX = re.compile(r"[a-f0-9]{64}\Z")
WHEEL = re.compile(r"[A-Za-z0-9_+.-]+\.whl\Z")


def protected_directory(folder: Path, *, owner_only: bool = True) -> Path:
    if (not folder.is_absolute() or folder.is_symlink() or not folder.is_dir()
            or ROOT in folder.resolve().parents or ROOT in folder.parents):
        raise ValueError("Runtime directory must be external, absolute and regular")
    st = folder.stat()
    if owner_only and (stat.S_IMODE(st.st_mode) & 0o077 or st.st_uid != os.geteuid()):
        raise ValueError("Private runtime directory must be owned by current service user")
    return folder


def verified_wheelhouse(folder: Path, inventory: Path) -> int:
    protected_directory(folder, owner_only=False)
    if (not inventory.is_absolute() or inventory.is_symlink() or not inventory.is_file()
            or folder not in inventory.parents):
        raise ValueError("Wheelhouse inventory must be an external local file")
    data = json.loads(inventory.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("schema_version") != 1
            or not isinstance(data.get("wheels"), list) or not data["wheels"]):
        raise ValueError("Invalid offline wheelhouse approval inventory")
    recorded = set()
    for item in data["wheels"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid Wheel approval entry")
        name, digest = item.get("filename"), item.get("sha256")
        if (not isinstance(name, str) or not WHEEL.fullmatch(name)
                or not isinstance(digest, str) or not HEX.fullmatch(digest)
                or name in recorded):
            raise ValueError("Wheelhouse inventory has invalid or duplicate wheel")
        recorded.add(name)
        artifact = folder / name
        if artifact.is_symlink() or not artifact.is_file():
            raise ValueError("Wheelhouse manifest wheel missing or linked")
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != digest:
            raise ValueError("Wheelhouse digest verification failed")
    actual = {p.name for p in folder.iterdir() if p.name.endswith(".whl")}
    if actual != recorded:
        raise ValueError("Unapproved wheel missing from offline inventory")
    return len(recorded)


def expected_requirements(component: str) -> Path:
    if component not in COMPONENTS:
        raise ValueError("Unapproved optional MCP component")
    path = COMPONENTS[component]
    if not path.is_file() or path.is_symlink():
        raise ValueError("Bundled component requirements absent")
    return path


def runtime_path(root: Path, component: str) -> Path:
    if component not in COMPONENTS:
        raise ValueError("Unapproved optional MCP component")
    if not root.is_absolute() or ".." in root.parts or ROOT in root.parents:
        raise ValueError("Invalid external runtime path")
    return root / ("mcp-" + component)


def install(component: str, *, runtime_root: Path, wheelhouse: Path,
            inventory: Path, apply: bool = False) -> dict:
    if os.geteuid() == 0:
        raise ValueError("Do not install employee MCP runtimes as root")
    root = protected_directory(runtime_root)
    count = verified_wheelhouse(wheelhouse, inventory)
    requirements = expected_requirements(component)
    dest = runtime_path(root, component)
    if dest.exists() or dest.is_symlink():
        raise ValueError("Existing MCP venv must be preserved; do not overwrite")
    if not apply:
        return {"status": "PLAN_ONLY_NO_RUNTIME_MUTATION", "component": component,
                "target": str(dest), "wheel_count": count, "offline": True}
    stage = Path(tempfile.mkdtemp(prefix=".eao-" + component + "-", dir=root))
    try:
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(stage)],
                       check=True, timeout=120, capture_output=True)
        python = stage / "bin/python"
        if not python.is_file():
            raise ValueError("New isolated Python venv executable absent")
        # pip has no network path and sees only locally approved wheels.
        subprocess.run([str(python), "-m", "pip", "install", "--no-index",
                        "--no-cache-dir", "--find-links", str(wheelhouse),
                        "--disable-pip-version-check", "-r", str(requirements)],
                       check=True, timeout=360, capture_output=True)
        test = ("from mcp.server import MCPServer; import pypdf" if component == "archive"
                else "from mcp.server import MCPServer; import psycopg")
        subprocess.run([str(python), "-c", test], check=True,
                       capture_output=True, timeout=30)
        stage.rename(dest)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"status": "ISOLATED_MCP_RUNTIME_INSTALLED_ACCEPTANCE_PENDING",
            "component": component, "python": str(dest / "bin/python"),
            "offline": True, "wheel_count": count}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--component", required=True, choices=tuple(COMPONENTS))
    ap.add_argument("--runtime-root", type=Path, required=True)
    ap.add_argument("--wheelhouse", type=Path, required=True)
    ap.add_argument("--inventory", type=Path, required=True)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only explicit draft qualification runtime setup supported")
    meta_file = ROOT / "EAO-DISTRIBUTION.json"
    if not meta_file.is_file():
        raise ValueError("Exported nonproduction artifact required")
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if (meta.get("production_install_authorized") is not False
            or meta.get("release_certification_status") != "draft"):
        raise ValueError("Production dependency installer not certified")
    rel = "infrastructure/" + ("enterprise-archive" if args.component == "archive"
                               else "ledger") + "/requirements.txt"
    source = expected_requirements(args.component)
    if (meta.get("files") or {}).get(rel) != hashlib.sha256(source.read_bytes()).hexdigest():
        raise ValueError("Component dependency declarations conflict with sealed artifact")
    print(json.dumps(install(args.component, runtime_root=args.runtime_root,
                             wheelhouse=args.wheelhouse,
                             inventory=args.inventory, apply=args.apply), sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
