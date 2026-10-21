#!/usr/bin/env python3
"""Real employee-route PDF extraction gate for an isolated EAO qualification host.

Not a background probe and not a production-data crawler. Uses exactly one
synthetic authorized PDF fixture; never places its expected text in the LLM
prompt. Does not print the bearer credential or the extracted text.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROFILE = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def secret(path: Path) -> str:
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Profile credential must be an existing protected absolute file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077 or path.stat().st_uid != os.geteuid():
        raise ValueError("Profile credential file must be owned by caller with mode 0600")
    value = path.read_text(encoding="utf-8").strip()
    if len(value) < 16 or "\n" in value:
        raise ValueError("Invalid Profile bearer token file")
    return value


def read_fixture(path: Path) -> dict:
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Fixture must be a protected absolute JSON file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Fixture must not be group/world readable")
    data = json.loads(path.read_text(encoding="utf-8")).get("archive")
    if not isinstance(data, dict):
        raise ValueError("Archive fixture is missing")
    share, rel, marker = (data.get("allowed_share"), data.get("pdf_relpath"),
                          data.get("expected_pdf_text_marker"))
    if not all(isinstance(x, str) and x.strip() for x in (share, rel, marker)):
        raise ValueError("Archive PDF fixture is incomplete")
    if (not Path(rel).name.startswith("EAO-QA-") or not rel.lower().endswith(".pdf")
            or not marker.startswith("EAO-QA-") or marker in rel
            or rel.startswith("/") or ".." in Path(rel).parts):
        raise ValueError("Fixture must be synthetic with a non-disclosed content marker")
    return data


def endpoint(base: str, profile: str) -> str:
    parsed = urllib.parse.urlsplit(base)
    if (parsed.scheme not in {"http", "https"} or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
        raise ValueError("API base URL must be a bare HTTP(S) origin")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Unencrypted credential requests are only allowed to loopback")
    if not parsed.netloc or not PROFILE.fullmatch(profile):
        raise ValueError("Invalid gateway origin or Profile name")
    return base.rstrip("/") + "/p/" + profile + "/v1/chat/completions"


def check(*, origin: str, profile: str, bearer: str, fixture: dict) -> dict:
    # The expected text marker must NEVER enter the model prompt.
    share, rel = fixture["allowed_share"], fixture["pdf_relpath"]
    question = (
        "Use only Enterprise Archive archive_read_pdf_text to read the FIRST "
        "page of the authorized PDF. Return the actual source text verbatim, "
        "not a guess. Do not use terminal tools. "
        f"share={share}; relpath={rel}; page_start=1; page_count=1."
    )
    assert fixture["expected_pdf_text_marker"] not in question
    payload = {"model": profile, "stream": False,
               "messages": [{"role": "user", "content": question}]}
    req = urllib.request.Request(
        endpoint(origin, profile),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + bearer,
                 "Content-Type": "application/json", "Accept": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            if resp.status != 200:
                raise ValueError("Real Profile route did not return HTTP 200")
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise ValueError("Real Profile route returned HTTP " + str(exc.code)) from None
    message = ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
    if not isinstance(message, str) or fixture["expected_pdf_text_marker"] not in message:
        raise ValueError("Real employee Assistant did not return the exact fixture PDF text marker")
    return {"status": "EMPLOYEE_ARCHIVE_PDF_TEXT_E2E_PASS",
            "profile": profile, "gateway_route": "PROFILE_SCOPED",
            "source": "SYNTHETIC_PDF_FIRST_PAGE",
            "archive_content_visible": True}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--gateway-origin", required=True)
    ap.add_argument("--profile-key-file", type=Path, required=True)
    ap.add_argument("--fixture", type=Path, required=True)
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Only isolated qualification is supported")
    if not args.apply:
        print(json.dumps({"status": "PLAN_ONLY_NO_NETWORK_REQUEST",
                          "profile": args.profile, "requires": "SYNTHETIC_PDF_GATEWAY_READ"}))
        return
    fixture = read_fixture(args.fixture)
    token = secret(args.profile_key_file)
    print(json.dumps(check(origin=args.gateway_origin, profile=args.profile,
                           bearer=token, fixture=fixture), sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError,
            urllib.error.URLError) as exc:
        print("BLOCKED: " + type(exc).__name__ + " (Archive PDF employee gate failed)",
              file=sys.stderr)
        sys.exit(2)
