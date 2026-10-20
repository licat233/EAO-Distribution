#!/usr/bin/env python3
"""Verify a real current-employee Open WebUI file-delivery receipt.

After an isolated synthetic employee chat creates one attachment, this
read-only verifier checks its native chat message/file ownership, authenticated
content and denial to an unrelated synthetic employee. No raw bytes emitted.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import stat
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eao_profile_contracts import validate_company_pack

spec = importlib.util.spec_from_file_location(
    "eao_file_acceptance_client", ROOT / "scripts/eao-integration-acceptance.py")
client = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(client)
spec = importlib.util.spec_from_file_location(
    "eao_file_acceptance_config", ROOT / "scripts/eao-file-delivery-reconcile.py")
config = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(config)


def guard_receipt(chat: dict, file_record: dict, *, user_id: str,
                  chat_id: str, message_id: str, file_id: str,
                  expected_file_ref: str | None = None) -> dict:
    if (not isinstance(chat, dict) or chat.get("id") != chat_id
            or chat.get("user_id") != user_id):
        raise ValueError("Saved chat not owned by the current synthetic employee")
    data = chat.get("chat")
    if not isinstance(data, dict):
        raise ValueError("Missing persisted Open WebUI chat JSON")
    history = (data.get("history") or {}).get("messages") or {}
    message = (history.get(message_id) if isinstance(history, dict) else
               next((m for m in history if isinstance(m, dict)
                     and m.get("id") == message_id), None))
    if (not isinstance(message, dict) or message.get("role") != "assistant"):
        raise ValueError("Delivered assistant message absent from saved history")
    files = message.get("files")
    if (not isinstance(files, list)
            or not any(isinstance(f, dict) and f.get("id") == file_id
                       and f.get("url") == "/api/v1/files/" + file_id + "/content"
                       for f in files)):
        raise ValueError("Attachment missing from saved assistant message")
    if "EAO_FILE_DELIVERY:" in json.dumps(message, ensure_ascii=False):
        raise ValueError("Private delivery transport marker leaked to saved chat")
    if (not isinstance(file_record, dict) or file_record.get("id") != file_id
            or file_record.get("user_id") != user_id):
        raise ValueError("Native File record not owned by current employee")
    meta = file_record.get("meta") or {}
    if (meta.get("eao_delivery") is not True
            or not isinstance(meta.get("eao_source"), str)
            or not re.fullmatch(r"nas:v1:[A-Za-z0-9_-]+", meta["eao_source"])):
        raise ValueError("Native File provenance is not a verified Archive ref")
    if expected_file_ref is not None and meta["eao_source"] != expected_file_ref:
        raise ValueError("Saved attachment source differs from synthetic fixture")
    return {"chat_owner": "PASS", "persisted_attachment": "PASS",
            "file_owner": "PASS", "archive_provenance": "PASS"}


def authenticated_content_byte(base: str, file_id: str, token: str) -> bool:
    # Read just one byte: no attachment bytes are logged or saved by this probe.
    url = base + "/api/v1/files/" + file_id + "/content"
    try:
        with urlopen(Request(url, headers={
            "Authorization": "Bearer " + token}), timeout=30) as response:
            return response.status == 200 and bool(response.read(1))
    except HTTPError:
        return False
    except URLError:
        raise ValueError("Employee File Delivery content endpoint unreachable") from None


def verify_receipt(base: str, actor: dict, outsider: dict, *,
                   chat_id: str, message_id: str, file_id: str,
                  expected_file_ref: str | None = None) -> dict:
    actor_token = client.config.token_of(actor, "employee")
    outsider_token = client.config.token_of(outsider, "other employee")
    actor_id = actor.get("id")
    outsider_id = outsider.get("id")
    if (not isinstance(actor_id, str) or not actor_id
            or not isinstance(outsider_id, str) or not outsider_id
            or actor_id == outsider_id):
        raise ValueError("Must authenticate two different ordinary employees")
    for person in (actor, outsider):
        if person.get("role") != "user":
            raise ValueError("File Delivery acceptance requires ordinary employee accounts")
    status, chat = client.request(base + "/api/v1/chats/" + chat_id, actor_token)
    if status != 200:
        raise ValueError("Current employee cannot fetch saved chat")
    status, file = client.request(base + "/api/v1/files/" + file_id, actor_token)
    if status != 200:
        raise ValueError("Current employee cannot fetch owned File metadata")
    checks = guard_receipt(chat, file, user_id=actor_id,
                           chat_id=chat_id, message_id=message_id, file_id=file_id,
                           expected_file_ref=expected_file_ref)
    if not authenticated_content_byte(base, file_id, actor_token):
        raise ValueError("Current employee cannot download native File content")
    checks["current_user_download"] = "PASS"
    status, _ = client.request(base + "/api/v1/files/" + file_id, outsider_token)
    if status not in (401, 403, 404):
        raise ValueError("Other employee can access private delivered File")
    checks["other_user_file_denial"] = "PASS"
    status, _ = client.request(base + "/api/v1/chats/" + chat_id, outsider_token)
    if status not in (401, 403, 404):
        raise ValueError("Other employee can access private saved chat")
    checks["other_user_chat_denial"] = "PASS"
    return checks


def load_employee(folder: Path, profile: str) -> dict:
    filename = "employee-test-" + profile + ".env"
    path = folder / filename
    if profile == "general" and not path.exists():
        path = folder / "employee-test.env"
    return client.config.read_env(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--other-profile", required=True)
    ap.add_argument("--chat-id", required=True)
    ap.add_argument("--message-id", required=True)
    ap.add_argument("--file-id", required=True)
    ap.add_argument("--expected-file-ref", required=True)
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only isolated synthetic employee qualification supported")
    manifest = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if (manifest.get("production_install_authorized") is not False
            or manifest.get("release_certification_status") != "draft"):
        raise ValueError("Nonproduction candidate required")
    company_file = config.plan.external_regular_file(args.company, protected=True)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    profiles, delivery_enabled = config.selected_profiles(company)
    ids = {p["id"] for p in profiles}
    if (args.profile not in delivery_enabled
            or args.other_profile not in ids
            or args.other_profile == args.profile):
        raise ValueError("Receipt Profiles not valid or not delivery-enabled")
    other = next(p for p in profiles if p["id"] == args.other_profile)
    owner = next(p for p in profiles if p["id"] == args.profile)
    if not set(other["employee_groups"]).isdisjoint(owner["employee_groups"]):
        raise ValueError("Negative-control employees must have disjoint group membership")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", val)
           for val in (args.chat_id, args.message_id, args.file_id)):
        raise ValueError("Synthetic receipt identifiers are malformed")
    if not re.fullmatch(r"nas:v1:[A-Za-z0-9_-]+", args.expected_file_ref):
        raise ValueError("Expected synthetic staged Archive file_ref is invalid")
    if not args.apply:
        print(json.dumps({"status": "PLAN_ONLY_NO_EMPLOYEE_REQUESTS",
                          "profile": args.profile, "cross_profile": args.other_profile}))
        return
    secrets = args.secrets_dir.resolve(strict=True)
    admin = client.config.read_env(secrets / "open-webui.env")
    base = client.config.safe_local_url(
        admin.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "Open WebUI")
    tokens = []
    for pid in (args.profile, args.other_profile):
        cred = load_employee(secrets, pid)
        code, response = client.request(base + "/api/v1/auths/signin", payload={
            "email": client.config.required(cred.get("WEBUI_EMPLOYEE_EMAIL"), "employee email"),
            "password": client.config.required(cred.get("WEBUI_EMPLOYEE_PASSWORD"), "employee password"),
        })
        if code != 200:
            raise ValueError("Employee login failed")
        tokens.append(response)
    result = verify_receipt(base, tokens[0], tokens[1],
                            chat_id=args.chat_id, message_id=args.message_id,
                            file_id=args.file_id,
                            expected_file_ref=args.expected_file_ref)
    print(json.dumps({"status": "SYNTHETIC_EMPLOYEE_FILE_RECEIPT_ACCEPTED",
                      "checks": sorted(result), "profile": args.profile,
                      "production_accepted": False}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
