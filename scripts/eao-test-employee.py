#!/usr/bin/env python3
"""Create one authorized synthetic employee account for isolated EAO qualification."""
from __future__ import annotations
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eao_profile_contracts import employee_profiles, validate_company_pack

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eao_config", ROOT / "scripts/eao-company-reconcile.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def employee_credentials(folder: Path, pid: str) -> dict:
    file = folder / ("employee-test-" + pid + ".env")
    if pid == "general" and not file.exists():
        file = folder / "employee-test.env"
    return mod.read_env(file)


def provision_employee(api, *, email: str, password: str, name: str,
                       group_names: tuple[str, ...], existing_groups: list[dict]):
    users = mod.collection(api.request("/api/v1/users/"), "Open WebUI users", ("users", "items"))
    matches = [row for row in users if row.get("email", "").lower() == email.lower()]
    if len(matches) > 1:
        raise ValueError("Ambiguous existing test employee email")
    if matches:
        user = matches[0]
        if user.get("role") != "user":
            raise ValueError("Matching test account is not an ordinary user")
    else:
        created = api.request("/api/v1/auths/add", method="POST",
                             payload={"email": email, "password": password,
                                      "name": name, "role": "user"})
        user = created.get("data", created)
        if not isinstance(user, dict) or user.get("email", "").lower() != email.lower():
            raise ValueError("Unexpected test employee creation response")
    user_id = mod.required(user.get("id"), "employee user ID")
    group_ids = []
    for display_name in group_names:
        matches = [row for row in existing_groups if row.get("name") == display_name]
        if len(matches) != 1:
            raise ValueError("No unique authorized test group: " + display_name)
        group_id = mod.required(matches[0].get("id"), "group ID")
        if not isinstance(group_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{6,128}", group_id):
            raise ValueError("Invalid runtime test group identity")
        group_ids.append(group_id)
    for group_id in group_ids:
        # Only additive test membership; never delete user accounts or grants.
        api.request("/api/v1/groups/id/" + group_id + "/users/add",
                    method="POST", payload={"user_ids": [user_id]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--profile", default="general")
    ap.add_argument("--all-profiles", action="store_true")
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--enterprise-data", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only explicit Ubuntu qualification lane can create test employees")
    identity = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if (identity.get("production_install_authorized") is not False
            or identity.get("release_certification_status") != "draft"):
        raise ValueError("This operation requires a non-production draft candidate")
    path = args.company.resolve(strict=True)
    if ROOT in path.parents:
        raise ValueError("Company Pack must stay outside repository")
    company = yaml.safe_load(path.read_text(encoding="utf-8"))
    selected_data = any((company.get("capabilities") or {}).get(name, {}).get("enabled") is True
                        for name in ("enterprise_archive", "eao_ledger"))
    if selected_data != args.enterprise_data:
        raise ValueError("Enterprise Data capability selection requires explicit --enterprise-data")
    profiles = validate_company_pack(company, ROOT,
        allowed_enabled=frozenset({"enterprise_archive", "eao_ledger"})
        if args.enterprise_data else frozenset())
    if args.all_profiles and args.profile != "general":
        raise ValueError("--all-profiles and --profile cannot select different scopes")
    selected = profiles if args.all_profiles else [
        p for p in profiles if p["id"] == args.profile]
    if not selected:
        raise ValueError("Requested test employee Profile not found")
    groups = {x["id"]: x["display_name"]
              for x in company["employee_access"]["web"]["groups"]}
    secret_dir = args.secrets_dir.resolve(strict=True)
    configs = []
    seen = set()
    # Validate every synthetic credential and declared group before any user write.
    for profile in selected:
        employee = employee_credentials(secret_dir, profile["id"])
        email = mod.required(employee.get("WEBUI_EMPLOYEE_EMAIL"), "test employee email")
        passwd = mod.required(employee.get("WEBUI_EMPLOYEE_PASSWORD"), "test employee password")
        name = mod.required(employee.get("WEBUI_EMPLOYEE_NAME"), "test employee name")
        if not isinstance(email, str) or "@" not in email or email.lower() in seen:
            raise ValueError("Duplicate or invalid isolated test employee identity")
        seen.add(email.lower())
        group_names = tuple(groups[g] for g in profile["employee_groups"])
        configs.append((profile["id"], email, passwd, name, group_names))
    if not args.apply:
        print("PLAN_ONLY: prepare " + str(len(configs)) +
              " isolated test employees with exact declared group grants")
        return
    admin = mod.read_env(secret_dir / "open-webui.env")
    api = mod.Api(mod.safe_local_url(
        admin.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "Open WebUI"))
    api.token = mod.token_of(api.request("/api/v1/auths/signin", method="POST",
        payload={"email": mod.required(admin.get("OPEN_WEBUI_ADMIN_EMAIL"), "admin email"),
                 "password": mod.required(admin.get("OPEN_WEBUI_ADMIN_PASSWORD"), "admin password")}),
        "Open WebUI")
    existing_groups = mod.collection(api.request("/api/v1/groups/"), "Open WebUI groups", ("groups",))
    for pid, email, passwd, name, group_names in configs:
        provision_employee(api, email=email, password=passwd, name=name,
                           group_names=group_names, existing_groups=existing_groups)
        print("SYNTHETIC_EMPLOYEE_PROFILE_PROVISIONED profile=" + pid)
    print("AUTH_ACCEPTANCE_PENDING count=" + str(len(configs)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as e:
        print("BLOCKED: " + type(e).__name__, file=sys.stderr)
        sys.exit(2)
