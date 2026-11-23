#!/usr/bin/env python3
"""Optional native Open WebUI File Delivery Function reconciliation (draft lane).

Preconditions: company-owned Catalog/config/cache exist; the *running* WebUI
container has exactly two read-only Archive metadata/code mounts. It never sees
raw NAS shares. Mutations use supported Open WebUI Admin APIs only. This is not
proof that an employee has successfully received a file.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eao_profile_contracts import validate_company_pack
from eao_enterprise_data_runtime import plan

spec = importlib.util.spec_from_file_location(
    "eao_company_api", ROOT / "scripts/eao-company-reconcile.py")
api_mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(api_mod)

FUNCTION_ID = "eao_file_delivery"
FUNCTION_PATH = ROOT / "infrastructure/open-webui/eao_file_delivery_filter.py"
ALLOWED_BY_FILTER = {"general", "operations", "sales", "procurement", "finance", "management"}


def selected_profiles(company: dict) -> tuple[list[dict], list[str]]:
    profiles = validate_company_pack(
        company, ROOT, allowed_enabled=plan.ALLOWED_ENABLED_CAPS)
    archive = (company.get("capabilities") or {}).get("enterprise_archive") or {}
    if archive.get("enabled") is not True:
        raise ValueError("File Delivery requires enabled, scoped Enterprise Archive")
    delivery = archive.get("file_delivery") or {}
    if delivery.get("enabled") is not True:
        raise ValueError("File Delivery requires explicit separate enablement")
    declared = delivery.get("allowed_profiles")
    known = {item["id"] for item in profiles}
    allowed = set(archive.get("allowed_profiles") or [])
    if (not isinstance(declared, list) or not declared
            or any(not isinstance(x, str) or x not in known or
                   x not in allowed or x not in ALLOWED_BY_FILTER for x in declared)
            or len(declared) != len(set(declared))):
        raise ValueError("File Delivery Profile selection exceeds Archive boundary")
    if any("enterprise-archive" not in company["mcp_control_plane"]["profile_allowlists"][pid]
           for pid in declared):
        raise ValueError("File Delivery Profile must already have scoped Archive MCP")
    for pid in declared:
        tools = ((archive.get("tool_grants") or {}).get(pid) or [])
        if "archive_get_metadata" not in tools:
            raise ValueError("File Delivery requires authorized archive_get_metadata tool")
    return profiles, declared


def mount_paths(company: dict, share_map: Path) -> tuple[Path, Path]:
    cap = company["capabilities"]["enterprise_archive"]
    catalog = Path(cap["catalog_path"])
    archive_runtime = catalog.parent
    expected = archive_runtime / "config.json"
    if (not catalog.is_absolute() or catalog.name != "catalog.sqlite"
            or share_map != expected or cap["config_path"] != str(expected)
            or not (archive_runtime / "delivery-cache").is_dir()
            or ROOT in archive_runtime.resolve().parents
            or archive_runtime.is_symlink()):
        raise ValueError("File Delivery needs established company Archive runtime layout")
    plan.enterprise_data_plan(company, archive_config=share_map)
    # Only Catalog metadata and staging copies are mounted in Open WebUI.
    return ROOT / "infrastructure/enterprise-archive", archive_runtime


def verify_readonly_mounts(mounts: list[dict], code: Path, runtime: Path) -> None:
    expected = {
        "/eao/enterprise-archive": code.resolve(),
        "/eao/archive": runtime.resolve(),
    }
    found = {}
    for mount in mounts:
        dest = mount.get("Destination")
        if dest in expected:
            if dest in found:
                raise ValueError("Duplicate File Delivery mount")
            source = Path(mount.get("Source", ""))
            if (not source.is_absolute() or source.resolve() != expected[dest]
                    or mount.get("RW") is not False):
                raise ValueError("File Delivery mount is writable or not company-scoped")
            found[dest] = True
    if set(found) != set(expected):
        raise ValueError("Required read-only Archive mounts absent from Open WebUI")


def verified_webui_container(env: dict, code: Path, runtime: Path) -> None:
    name = env.get("EAIO_OPENWEBUI_CONTAINER", "eaio-open-webui")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,80}", name):
        raise ValueError("Invalid qualified Open WebUI container identity")
    result = subprocess.run(["docker", "inspect", name], check=True,
                            capture_output=True, text=True, timeout=12)
    data = json.loads(result.stdout)
    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("Ambiguous Open WebUI container identity")
    info = data[0]
    if (info.get("State") or {}).get("Running") is not True:
        raise ValueError("Open WebUI container not running")
    verify_readonly_mounts(info.get("Mounts") or [], code, runtime)


def group_acl_semantics(grants: list) -> set[tuple[str, str, str]]:
    if not isinstance(grants, list):
        raise ValueError("No auditable WebUI model access grants")
    result = set()
    for value in grants:
        if not isinstance(value, dict):
            raise ValueError("Unrecognized model access grant")
        principal = value.get("principal_type")
        gid = value.get("principal_id")
        permission = value.get("permission")
        if not all(isinstance(x, str) and x for x in (principal, gid, permission)):
            raise ValueError("Invalid model access grant")
        result.add((principal, gid, permission))
    return result


def required_groups(api, company: dict) -> dict[str, str]:
    groups = api_mod.collection(
        api.request("/api/v1/groups/"), "Open WebUI groups", ("groups",))
    mapped = {}
    for group in company["employee_access"]["web"]["groups"]:
        matches = [g for g in groups if g.get("name") == group["display_name"]]
        if len(matches) != 1 or not isinstance(matches[0].get("id"), str):
            raise ValueError("Missing or ambiguous company employee group")
        mapped[group["id"]] = matches[0]["id"]
    return mapped


def reconcile_native_function(api, company: dict, profiles: list[dict],
                              enabled_profiles: list[str], *, apply: bool):
    """Read/validate ALL target ACLs before issuing a single API mutation."""
    group_map = required_groups(api, company)
    planned = []
    for p in profiles:
        pid = p["id"]
        raw = api.request("/api/v1/models/model?" + urlencode({"id": pid}),
                          missing_ok=True)
        if not isinstance(raw, dict):
            raise ValueError("Selected Profile has no native Open WebUI Model")
        model = raw.get("data", raw)
        if model.get("id") != pid or model.get("base_model_id") is not None:
            raise ValueError("Unexpected model ownership for File Delivery")
        actual_acl = group_acl_semantics(model.get("access_grants"))
        expected_acl = {("group", group_map[g], "read") for g in p["employee_groups"]}
        if actual_acl != expected_acl:
            raise ValueError("File Delivery cannot change existing employee read ACL")
        metadata = model.get("meta") or {}
        filters = metadata.get("filterIds") or []
        if not isinstance(filters, list) or any(not isinstance(x, str) for x in filters):
            raise ValueError("Unknown Open WebUI Filter IDs")
        if pid not in enabled_profiles and FUNCTION_ID in filters:
            raise ValueError("Unapproved Profile already has File Delivery Filter")
        planned.append((p, model, filters))
    funcs = api_mod.collection(
        api.request("/api/v1/functions/list"), "Open WebUI Functions", ("functions",))
    existing = [f for f in funcs if f.get("id") == FUNCTION_ID]
    if len(existing) > 1:
        raise ValueError("Duplicate native File Delivery Function")
    source = FUNCTION_PATH.read_text(encoding="utf-8")
    if not source.startswith('"""') or "class Filter:" not in source:
        raise ValueError("Unexpected File Delivery source format")
    if existing:
        detail = api.request("/api/v1/functions/id/" + FUNCTION_ID)
        if (detail.get("type") != "filter" or detail.get("is_global") is not False
                or detail.get("content") != source):
            raise ValueError("Existing File Delivery Function differs; explicit migration required")
    if not apply:
        return {"profiles": sorted(enabled_profiles), "function": "planned",
                "model_bindings": sum(p["id"] in enabled_profiles for p, _, _ in planned),
                "status": "PLAN_ONLY"}
    if not existing:
        api.request("/api/v1/functions/create", method="POST",
                    payload={"id": FUNCTION_ID, "name": "EAO File Delivery",
                             "content": source,
                             "meta": {"description": "Current-user authorized Archive attachment"}})
    current = api.request("/api/v1/functions/id/" + FUNCTION_ID)
    if current.get("is_global") is not False:
        raise ValueError("File Delivery Function must remain non-global")
    if current.get("is_active") is not True:
        switched = api.request("/api/v1/functions/id/" + FUNCTION_ID + "/toggle",
                               method="POST")
        if switched.get("is_active") is not True or switched.get("is_global") is not False:
            raise ValueError("Native File Delivery Filter activation did not verify")
    for p, model, filters in planned:
        pid = p["id"]
        if pid not in enabled_profiles or FUNCTION_ID in filters:
            continue
        desired = {
            "id": pid, "base_model_id": model.get("base_model_id"),
            "name": model["name"], "meta": {**(model.get("meta") or {}),
                                           "filterIds": filters + [FUNCTION_ID]},
            "params": model.get("params") or {},
            "access_grants": model["access_grants"],
            "is_active": model.get("is_active", True),
        }
        api.request("/api/v1/models/model/update", method="POST", payload=desired)
        latest = api.request("/api/v1/models/model?" + urlencode({"id": pid}))
        latest = latest.get("data", latest)
        if (FUNCTION_ID not in ((latest.get("meta") or {}).get("filterIds") or [])
                or group_acl_semantics(latest.get("access_grants")) !=
                group_acl_semantics(model["access_grants"])):
            raise ValueError("Native Filter binding/employee ACL verification failed")
    return {"profiles": sorted(enabled_profiles), "function": "active_non_global",
            "status": "CONFIGURED_EMPLOYEE_DELIVERY_E2E_NOT_VERIFIED"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", type=Path, required=True)
    ap.add_argument("--archive-config", type=Path, required=True)
    ap.add_argument("--secrets-dir", type=Path, required=True)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("File Delivery is draft qualification only")
    index = ROOT / "EAO-DISTRIBUTION.json"
    if not index.is_file():
        raise ValueError("Exported draft candidate required")
    meta = json.loads(index.read_text(encoding="utf-8"))
    if meta.get("production_install_authorized") is not False or meta.get("release_certification_status") != "draft":
        raise ValueError("Production File Delivery installation not certified")
    expected = (meta.get("files") or {}).get(
        "infrastructure/open-webui/eao_file_delivery_filter.py")
    actual = hashlib.sha256(FUNCTION_PATH.read_bytes()).hexdigest()
    if expected != actual:
        raise ValueError("Customer File Delivery Function source failed artifact hash verification")
    company_file = plan.external_regular_file(args.company)
    share_map = plan.external_regular_file(args.archive_config, protected=True)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    profiles, selected = selected_profiles(company)
    code, runtime = mount_paths(company, share_map)
    secrets = args.secrets_dir.resolve(strict=True)
    admin = api_mod.read_env(secrets / "open-webui.env")
    if not args.apply:
        print(json.dumps({"status": "PLAN_ONLY", "profiles": sorted(selected),
                          "requires_readonly_mounts": True, "no_runtime_mutations": True}))
        return
    verified_webui_container(admin, code, runtime)
    base = api_mod.safe_local_url(admin.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"),
                                  "Open WebUI")
    api = api_mod.Api(base)
    api.token = api_mod.token_of(api.request("/api/v1/auths/signin", method="POST",
        payload={"email": api_mod.required(admin.get("OPEN_WEBUI_ADMIN_EMAIL"), "admin email"),
                 "password": api_mod.required(admin.get("OPEN_WEBUI_ADMIN_PASSWORD"), "admin password")}),
        "Open WebUI")
    result = reconcile_native_function(api, company, profiles, selected, apply=True)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
