#!/usr/bin/env python3
"""Create/adopt independently scoped WeKnora retrieve-only API keys per Profile.

Bounded by the company-owned KB, owner token and private mode-0600 store.
Derived from Sunylive's accepted native WeKnora tenant API-key workflow.
Never print a token or widen an existing key's permissions.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eao_profile_contracts import employee_profiles, knowledge_paths, validate_company_pack

import yaml

SOURCE = Path(__file__).resolve().parent / "eao-company-reconcile.py"
spec = importlib.util.spec_from_file_location("eao_company_reconcile_for_keys", SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def exact_one(rows: list[dict], name: str, label: str) -> dict:
    matches = [x for x in rows if x.get("name") == name]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching " + label + ": " + name)
    return matches[0]


def read_owner(api, email: str, password: str):
    response = api.request("/auth/login", method="POST",
                           payload={"email": email, "password": password})
    api.token = mod.token_of(response, "WeKnora")
    body = response.get("data", response)
    if not isinstance(body, dict):
        body = {}
    active = body.get("active_tenant") or {}
    if isinstance(active, dict) and active.get("id"):
        return str(active["id"])
    # A shared owner must unambiguously select the active tenant.
    rows = mod.collection(api.request("/tenants"), "WeKnora tenants",
                          ("tenants", "items", "list"))
    if len(rows) != 1 or not rows[0].get("id"):
        raise ValueError("Tenant/owner workspace is ambiguous")
    return str(rows[0]["id"])


def provision(api, tenant_id: str, kb_id: str, name: str, secret_file: Path,
              *, apply: bool) -> str:
    endpoint = "/tenants/" + tenant_id + "/api-keys"
    existing = mod.collection(api.request(endpoint), "WeKnora API keys",
                              ("keys", "api_keys", "items"))
    matches = [x for x in existing if x.get("name") == name]
    if len(matches) > 1:
        raise ValueError("Duplicate EAO retrieval key identities")
    if matches:
        key = matches[0]
        if (key.get("full_access") or
            sorted(key.get("knowledge_base_ids") or []) != [kb_id] or
            sorted(key.get("capabilities") or []) != ["retrieve"]):
            raise ValueError("Existing key has incompatible privileges: refuse reuse")
        if not secret_file.is_file() or secret_file.is_symlink():
            raise ValueError("Existing WeKnora key token is unavailable locally")
        if stat.S_IMODE(secret_file.stat().st_mode) & 0o077:
            raise ValueError("Stored API key is not owner-only")
        secret = secret_file.read_text(encoding="utf-8").strip()
        if len(secret) < 12:
            raise ValueError("Existing WeKnora key material is empty")
        print("WEKNORA_READ_KEY_ADOPTED id=" + str(key.get("id", "unknown")))
        return secret
    if secret_file.exists() or secret_file.is_symlink():
        raise ValueError("Unowned existing key file; refuse overwrite")
    if not apply:
        print("PLAN_WEKNORA_READ_KEY_CREATE name=" + name)
        return ""
    result = api.request(endpoint, method="POST", payload={
        "name": name, "full_access": False,
        "knowledge_base_ids": [kb_id], "capabilities": ["retrieve"]})
    result = result.get("data", result)
    if not isinstance(result, dict):
        raise ValueError("Unexpected created-key response")
    secret = result.get("token")
    if not isinstance(secret, str) or len(secret) < 12:
        raise ValueError("Created key did not return token; manual resolution required")
    secret_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(secret_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(secret + "\n")
    print("WEKNORA_READ_KEY_CREATED id=" + str(result.get("id", "unknown")))
    return secret


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", type=Path, required=True)
    ap.add_argument("--secrets-dir", type=Path, required=True)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--enterprise-data", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Draft release: --qualification is required")
    root = Path(__file__).resolve().parents[1]
    identity = root / "EAO-DISTRIBUTION.json"
    if not identity.is_file():
        raise ValueError("Qualification requires a generated distribution candidate")
    candidate = json.loads(identity.read_text(encoding="utf-8"))
    if (candidate.get("production_install_authorized") is not False
            or candidate.get("release_certification_status") != "draft"):
        raise ValueError("Invalid distribution qualification identity")
    company_file = args.company.resolve(strict=True)
    if Path(__file__).resolve().parents[1] in company_file.parents:
        raise ValueError("Company Pack must be external to Git checkout")
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    if not isinstance(company, dict):
        raise ValueError("Invalid Company Pack")
    selected_data = any((company.get("capabilities") or {}).get(name, {}).get("enabled") is True
                        for name in ("enterprise_archive", "eao_ledger"))
    if selected_data != args.enterprise_data:
        raise ValueError("Enterprise Data capability selection requires explicit --enterprise-data")
    profiles = validate_company_pack(company, root,
        allowed_enabled=frozenset({"enterprise_archive", "eao_ledger", "private_drive"})
        if args.enterprise_data else frozenset({"private_drive"}))
    company_id = mod.required(company.get("company", {}).get("id"), "Company ID")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", company_id):
        raise ValueError("Company ID is not safe for key naming")
    credentials = args.secrets_dir.resolve(strict=True)
    owner = mod.read_env(credentials / "weknora-owner.env")
    api = mod.Api(mod.safe_local_url(
        owner.get("WEKNORA_BASE_URL", "http://127.0.0.1:18081/api/v1"),
        "WEKNORA_BASE_URL"))
    tenant = read_owner(api,
        mod.required(owner.get("WEKNORA_OWNER_EMAIL"), "WEKNORA_OWNER_EMAIL"),
        mod.required(owner.get("WEKNORA_OWNER_PASSWORD"), "WEKNORA_OWNER_PASSWORD"))
    knowledge_bases = mod.collection(api.request("/knowledge-bases"), "WeKnora KBs",
                                     ("knowledge_bases", "items", "list"))
    defs = {row["id"]: row for row in company["knowledge"]["knowledge_bases"]}
    resolved = []
    # Resolve *all* keys and known local bindings before creating any new key.
    for profile in profiles:
        pid = profile["id"]
        kb_def = defs[profile["knowledge_bases"][0]]
        kb = exact_one(knowledge_bases, kb_def["name"], "company Knowledge Base")
        kb_id = str(mod.required(kb.get("id"), "Runtime KB id"))
        if not re.fullmatch(r"[A-Za-z0-9-]{8,128}", kb_id):
            raise ValueError("Invalid runtime Knowledge Base ID: " + pid)
        key_path, kb_path = knowledge_paths(credentials, pid)
        if kb_path.is_symlink() or (kb_path.exists() and (
                not kb_path.is_file()
                or stat.S_IMODE(kb_path.stat().st_mode) & 0o077
                or kb_path.read_text(encoding="utf-8").strip() != kb_id)):
            raise ValueError("Existing KB identity conflicts with Profile: " + pid)
        resolved.append((pid, kb_id, key_path, kb_path))
    for pid, kb_id, key_path, kb_path in resolved:
        key_name = "eao-" + company_id + "-" + pid + "-retrieve"
        provision(api, tenant, kb_id, key_name, key_path, apply=args.apply)
        if args.apply and not kb_path.exists():
            fd = os.open(str(kb_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(kb_id + chr(10))
    print("PROFILE_KB_KEYS_SCOPED profiles=" + str(len(profiles)) +
          "; CHAT_INTEGRATION_STILL_PENDING")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print("BLOCKED:", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
