#!/usr/bin/env python3
"""Create one authorized synthetic employee account for isolated EAO qualification."""
from __future__ import annotations
import argparse
import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eao_config", ROOT / "scripts/eao-company-reconcile.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only explicit Ubuntu qualification lane can create test employees")
    identity = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if identity.get("production_install_authorized") is not False:
        raise ValueError("This operation requires a non-production candidate")
    path = args.company.resolve(strict=True)
    if ROOT in path.parents:
        raise ValueError("Company Pack must stay outside repository")
    company = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(company, dict):
        raise ValueError("Company Pack required")
    groups = company.get("employee_access", {}).get("web", {}).get("groups", [])
    declared = [g for g in groups if g.get("id") == "all-employees"]
    if len(declared) != 1:
        raise ValueError("Ambiguous or missing all-employees group")
    group_name = mod.required(declared[0].get("display_name"), "all-employees name")
    if not args.apply:
        print("PLAN_ONLY: create one test employee with user role, assign declared group")
        return
    secrets = args.secrets_dir.resolve(strict=True)
    admin = mod.read_env(secrets / "open-webui.env")
    employee = mod.read_env(secrets / "employee-test.env")
    api = mod.Api(mod.safe_local_url(admin.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "Open WebUI"))
    api.token = mod.token_of(api.request("/api/v1/auths/signin", method="POST",
        payload={"email": mod.required(admin.get("OPEN_WEBUI_ADMIN_EMAIL"), "admin email"),
                 "password": mod.required(admin.get("OPEN_WEBUI_ADMIN_PASSWORD"), "admin password")}), "Open WebUI")
    email = mod.required(employee.get("WEBUI_EMPLOYEE_EMAIL"), "test employee email")
    passwd = mod.required(employee.get("WEBUI_EMPLOYEE_PASSWORD"), "test employee password")
    name = mod.required(employee.get("WEBUI_EMPLOYEE_NAME"), "test employee name")
    user_rows = mod.collection(api.request("/api/v1/users/"), "Open WebUI users", ("users", "items"))
    matches = [row for row in user_rows if row.get("email", "").lower() == email.lower()]
    if len(matches) > 1:
        raise ValueError("Ambiguous existing employee email")
    if matches:
        user = matches[0]
        if user.get("role") != "user":
            raise ValueError("Matching account is not a normal employee")
    else:
        created = api.request("/api/v1/auths/add", method="POST",
            payload={"email": email, "password": passwd, "name": name, "role": "user"})
        user = created.get("data", created)
        if not isinstance(user, dict) or user.get("email", "").lower() != email.lower():
            raise ValueError("Unexpected employee creation response")
    user_id = mod.required(user.get("id"), "employee user id")
    existing_groups = mod.collection(api.request("/api/v1/groups/"), "Open WebUI groups", ("groups",))
    matching_groups = [g for g in existing_groups if g.get("name") == group_name]
    if len(matching_groups) != 1:
        raise ValueError("No unique authorized employee group")
    group = matching_groups[0]
    group_id = mod.required(group.get("id"), "group ID")
    # Membership operation is additive; do not alter or remove other users.
    api.request("/api/v1/groups/id/" + group_id + "/users/add", method="POST",
                payload={"user_ids": [user_id]})
    print("SYNTHETIC_EMPLOYEE_PROVISIONED; AUTH_ACCEPTANCE_PENDING")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as e:
        print("BLOCKED: " + type(e).__name__, file=sys.stderr)
        sys.exit(2)
