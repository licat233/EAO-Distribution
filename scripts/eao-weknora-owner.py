#!/usr/bin/env python3
"""First-owner bootstrap for an expressly authorized empty WeKnora workspace.

Login-first; register only when explicitly authorized. Never change an existing
workspace registration policy or overwrite a legitimate owner's credential.
"""
from __future__ import annotations
import argparse
import importlib.util
import os
import re
import sys
from pathlib import Path

CURRENT = Path(__file__).resolve().parent / "eao-company-reconcile.py"
spec = importlib.util.spec_from_file_location("eao_company", CURRENT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def bootstrap(api, email: str, password: str, display: str,
              *, apply: bool, allow_register: bool) -> str:
    try:
        login = api.request("/auth/login", method="POST",
                            payload={"email": email, "password": password})
        token = mod.token_of(login, "WeKnora")
        print("WEKNORA_OWNER_ALREADY_ACCESSIBLE")
        return token
    except ValueError as exc:
        if "HTTP 401" not in str(exc) and "HTTP 404" not in str(exc):
            raise
        if not apply or not allow_register:
            raise ValueError("Existing owner login unavailable; registration not authorized")
    # Never call registration just to guess if an existing tenant exists.
    api.request("/auth/config")
    api.request("/auth/register", method="POST", payload={
        "email": email, "password": password, "username": display})
    login = api.request("/auth/login", method="POST",
                        payload={"email": email, "password": password})
    print("WEKNORA_OWNER_REGISTERED")
    return mod.token_of(login, "WeKnora")


def validate_owner_password(value: str) -> None:
    # WeKnora v0.8.3 registration contract: 8-32 characters, at least one
    # ASCII letter and one digit (the more stringent deployment policy may
    # additionally require uppercase and a special character).
    if not (8 <= len(value) <= 32 and re.search(r"[A-Za-z]", value)
            and re.search(r"[0-9]", value)):
        raise ValueError("WeKnora initial owner credential violates the 8-32 character letter/digit policy")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--secrets-dir", type=Path, required=True)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--allow-registration", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Draft release requires --qualification")
    import json
    root = Path(__file__).resolve().parents[1]
    identity = root / "EAO-DISTRIBUTION.json"
    if not identity.is_file():
        raise ValueError("Qualification requires a generated distribution candidate")
    candidate = json.loads(identity.read_text(encoding="utf-8"))
    if (candidate.get("production_install_authorized") is not False
            or candidate.get("release_certification_status") != "draft"):
        raise ValueError("Invalid distribution qualification identity")
    if args.allow_registration and not args.apply:
        raise ValueError("--allow-registration requires --apply")
    creds = mod.read_env(args.secrets_dir.resolve(strict=True) / "weknora-owner.env")
    email = mod.required(creds.get("WEKNORA_OWNER_EMAIL"), "WEKNORA_OWNER_EMAIL")
    password = mod.required(creds.get("WEKNORA_OWNER_PASSWORD"), "WEKNORA_OWNER_PASSWORD")
    validate_owner_password(password)
    display = mod.required(creds.get("WEKNORA_OWNER_DISPLAY_NAME"), "WEKNORA_OWNER_DISPLAY_NAME")
    api = mod.Api(mod.safe_local_url(
        creds.get("WEKNORA_BASE_URL", "http://127.0.0.1:18081/api/v1"),
        "WEKNORA_BASE_URL"))
    if not args.apply:
        print("PLAN_WEKNORA_OWNER_LOGIN_THEN_EXPLICIT_REGISTRATION")
        return
    api.token = bootstrap(api, email, password, display, apply=True,
                          allow_register=args.allow_registration)
    tenants = mod.collection(api.request("/tenants"), "WeKnora tenants",
                             ("tenants", "items", "list"))
    if len(tenants) != 1:
        raise ValueError("Tenant/workspace ambiguous after owner login")
    print("WEKNORA_OWNER_WORKSPACE_ACCESSIBLE; MODEL_AND_RETRIEVAL_PENDING")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print("BLOCKED:", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
