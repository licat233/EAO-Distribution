#!/usr/bin/env python3
"""Company Catalog initialization from explicitly read-only NAS mounts.

Uses the existing Enterprise Archive implementation. Does not read document
bodies or mutate NAS shares. Existing Catalog re-enumeration requires --refresh.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eao_data_plan", ROOT / "scripts/eao-enterprise-data-plan.py")
plan = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(plan)


def assert_readonly_nas_mounts(share_map: dict) -> None:
    for share, config in share_map["shares"].items():
        root = Path(config["path"])
        if (not root.is_absolute() or root.is_symlink()
                or not root.is_dir() or not os.path.ismount(root)):
            raise ValueError("NAS share is not a mounted authorized directory: " + share)
        flags = os.statvfs(root).f_flag
        if not (flags & getattr(os, "ST_RDONLY", 1)):
            raise ValueError("NAS share must be mounted read-only: " + share)


def verify_existing_catalog(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Existing Archive Catalog must be a regular file")
    with sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True) as db:
        schema = db.execute(
            "SELECT value FROM catalog_meta WHERE key='schema_version'").fetchone()
        table = db.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='files' AND type='table'"
        ).fetchone()
        if schema != ("1",) or table != (1,):
            raise ValueError("Existing Archive Catalog schema conflicts with Release")


def setup(company: dict, *, archive_config: Path, apply: bool = False,
          refresh: bool = False) -> dict:
    plan.enterprise_data_plan(company, archive_config=archive_config)
    cap = company["capabilities"].get("enterprise_archive") or {}
    if cap.get("enabled") is not True:
        raise ValueError("Enterprise Archive capability not enabled")
    catalog = Path(cap["catalog_path"])
    if (catalog.is_symlink() or ROOT in catalog.resolve().parents
            or not catalog.is_absolute()):
        raise ValueError("Unsafe company Catalog runtime path")
    source = json.loads(archive_config.read_text(encoding="utf-8"))
    if not apply:
        return {"status": "PLAN_ONLY", "share_count": len(source["shares"]),
                "would_refresh": bool(refresh), "nas_file_content_touched": False}
    if os.geteuid() == 0:
        raise ValueError("Never scan NAS as root")
    assert_readonly_nas_mounts(source)
    parent = catalog.parent
    if parent.is_symlink() or ROOT in parent.resolve().parents:
        raise ValueError("Unsafe Catalog directory")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if parent.stat().st_mode & 0o077:
        raise ValueError("Catalog metadata directory must be owner-only")
    def ensure_delivery_cache():
        delivery = cap.get("file_delivery") or {}
        if delivery.get("enabled") is True:
            if archive_config != parent / "config.json":
                raise ValueError("File Delivery requires Archive config.json alongside Catalog")
            cache = parent / "delivery-cache"
            if cache.is_symlink():
                raise ValueError("Unsafe File Delivery staging directory")
            cache.mkdir(mode=0o700, exist_ok=True)
            if cache.stat().st_mode & 0o077:
                raise ValueError("File Delivery staging must be owner-only")
    if catalog.exists():
        verify_existing_catalog(catalog)
        if not refresh:
            ensure_delivery_cache()
            return {"status": "EXISTING_CATALOG_REUSED",
                    "share_count": len(source["shares"]),
                    "nas_file_content_touched": False}
    oldmask = os.umask(0o077)
    try:
        result = subprocess.run([
            sys.executable, str(ROOT / "infrastructure/enterprise-archive/catalog.py"),
            "--db", str(catalog), "--config", str(archive_config), "scan"
        ], check=True, capture_output=True, text=True, timeout=7200)
    finally:
        os.umask(oldmask)
    summary = json.loads(result.stdout)
    if summary.get("status") != "SUCCESS" or set(summary.get("shares", {})) != set(source["shares"]):
        raise ValueError("Catalog initial scan did not cover declared shares")
    verify_existing_catalog(catalog)
    ensure_delivery_cache()
    return {"status": "METADATA_SCAN_COMPLETE_NOT_EMPLOYEE_ACCEPTED",
            "share_count": len(source["shares"]), "nas_file_content_touched": False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", type=Path, required=True)
    ap.add_argument("--archive-config", type=Path, required=True)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Catalog preparation only for authorized draft qualification")
    if args.refresh and not args.apply:
        raise ValueError("--refresh requires explicit --apply")
    identity = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if (identity.get("production_install_authorized") is not False
            or identity.get("release_certification_status") != "draft"):
        raise ValueError("Production runtime not authorized")
    company_file = plan.external_regular_file(args.company)
    archive_map = plan.external_regular_file(args.archive_config, protected=True)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    print(json.dumps(setup(company, archive_config=archive_map, apply=args.apply,
                           refresh=args.refresh), sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, json.JSONDecodeError,
            sqlite3.Error, subprocess.SubprocessError) as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
