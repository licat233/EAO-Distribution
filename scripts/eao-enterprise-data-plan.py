#!/usr/bin/env python3
"""Company-scoped NAS Catalog and Ledger *planning* preflight.

No mount traversal, database access, MCP registration, or runtime mutation.
Uses the canonical executable v2 Company Pack and checks protected metadata
configuration. This script never authorizes live optional capabilities.
"""
from __future__ import annotations

import argparse
import json
import re
import stat
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eao_profile_contracts import validate_company_pack

IDENTITY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,80}\Z")
ALLOWED_ENABLED_CAPS = frozenset({"enterprise_archive", "eao_ledger", "private_drive"})
DELIVERY_PROFILES = frozenset({
    "general", "operations", "sales", "procurement", "finance", "management"
})


def external_regular_file(path: Path, *, protected: bool = False) -> Path:
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("External company configuration must be an absolute regular file")
    if ROOT in path.resolve().parents:
        raise ValueError("Customer file must remain outside Distribution repository")
    if protected and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("NAS share access map must be owner-only")
    return path


def explicit_profiles(capability: dict, known: set[str], name: str) -> list[str]:
    selected = capability.get("allowed_profiles")
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(x, str) or x not in known for x in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError(name + " requires explicit distinct employee Profiles")
    return selected


def archive_plan(capability: dict, known: set[str], *, config_path: Path | None) -> dict:
    profiles = explicit_profiles(capability, known, "Enterprise Archive")
    for field in ("catalog_path", "config_path"):
        value = capability.get(field)
        if (not isinstance(value, str) or not Path(value).is_absolute()
                or ".." in Path(value).parts):
            raise ValueError("Enterprise Archive requires external absolute " + field)
        if ROOT in Path(value).parents:
            raise ValueError("Enterprise Archive operational data cannot be in source Git")
    ref = capability.get("source_credential_ref")
    if not isinstance(ref, str) or not IDENTITY.fullmatch(ref):
        raise ValueError("Enterprise Archive requires a symbolic credential reference")
    declared = Path(capability["config_path"])
    if config_path is None or declared != config_path:
        raise ValueError("Company Pack Archive config path requires exact protected file")
    raw = external_regular_file(config_path, protected=True).read_text(encoding="utf-8")
    data = json.loads(raw)
    shares = data.get("shares") if isinstance(data, dict) else None
    if not isinstance(shares, dict) or not shares:
        raise ValueError("NAS Catalog share configuration missing")
    by_profile = {p: [] for p in profiles}
    for name, config in shares.items():
        if not isinstance(name, str) or not IDENTITY.fullmatch(name):
            raise ValueError("Unsafe NAS logical share name")
        if not isinstance(config, dict):
            raise ValueError("Invalid NAS share configuration")
        mount = config.get("path")
        if (not isinstance(mount, str) or not Path(mount).is_absolute()
                or ".." in Path(mount).parts):
            raise ValueError("NAS share must have a company-owned absolute mount path")
        grants = config.get("profiles")
        if (not isinstance(grants, list) or not grants
                or len(set(grants)) != len(grants)
                or any(g not in profiles for g in grants)):
            raise ValueError("NAS share grants exceed Company Pack allowed Profiles")
        for pid in grants:
            by_profile[pid].append(name)
    if any(not resources for resources in by_profile.values()):
        raise ValueError("NAS authorized Profile has no scoped share")
    return {
        "allowed_profiles": sorted(profiles),
        "logical_share_count": len(shares),
        "share_names_by_profile": {k: sorted(v) for k, v in sorted(by_profile.items())},
        "file_delivery_eligible_profiles": sorted(DELIVERY_PROFILES.intersection(profiles)),
        "runtime_catalog_access": "not-checked",
        "status": "PLAN_ONLY",
    }


def ledger_plan(capability: dict, known: set[str], company_id: str) -> dict:
    profiles = explicit_profiles(capability, known, "EAO Ledger")
    if capability.get("storage_scope") != "dedicated-company":
        raise ValueError("Ledger must declare dedicated-company storage scope")
    if capability.get("database_company_id") != company_id:
        raise ValueError("Ledger database company identity conflicts with Company Pack")
    database_name = capability.get("database_name")
    company_key = company_id.replace("-", "_")
    if (not isinstance(database_name, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{2,62}", database_name)
            or company_key not in database_name):
        raise ValueError("Ledger dedicated database name must contain company identity")
    ref = capability.get("dsn_ref")
    if not isinstance(ref, str) or not IDENTITY.fullmatch(ref):
        raise ValueError("Ledger requires a symbolic per-company DSN reference")
    if capability.get("access") != "read-write-audited":
        raise ValueError("Ledger native adapter includes writes: declare audited access")
    return {
        "allowed_profiles": sorted(profiles),
        "storage_scope": "dedicated-company",
        "runtime_database_access": "not-checked",
        "status": "PLAN_ONLY",
    }


def enterprise_data_plan(company: dict, *, archive_config: Path | None = None) -> dict:
    selected = validate_company_pack(
        company, ROOT, allowed_enabled=ALLOWED_ENABLED_CAPS)
    known = {x["id"] for x in selected}
    capabilities = company["capabilities"]
    summary = {}
    if capabilities.get("enterprise_archive", {}).get("enabled") is True:
        summary["enterprise_archive"] = archive_plan(
            capabilities["enterprise_archive"], known, config_path=archive_config)
    if capabilities.get("eao_ledger", {}).get("enabled") is True:
        summary["eao_ledger"] = ledger_plan(
            capabilities["eao_ledger"], known, company["company"]["id"])
    if not summary:
        raise ValueError("No supported enterprise data capabilities selected")
    return {
        "company_id": company["company"]["id"],
        "phase": "optional_enterprise_data_configuration",
        "status": "PLAN_ONLY_NOT_PROVISIONED",
        "capabilities": summary,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--archive-config", type=Path)
    args = ap.parse_args()
    company_file = external_regular_file(args.company)
    config_file = (external_regular_file(args.archive_config, protected=True)
                   if args.archive_config is not None else None)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    result = enterprise_data_plan(company, archive_config=config_file)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, json.JSONDecodeError) as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
