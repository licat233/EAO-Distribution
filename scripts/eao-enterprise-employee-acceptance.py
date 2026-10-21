#!/usr/bin/env python3
"""Draft employee-scoped Archive/Ledger native MCP qualification.

Verifies REAL Hermes Profile tool grants, then runs safe stdio read/deny probes
through the component's isolated Python env. Does not write enterprise data,
open raw files, or claim WebUI saved-chat/File Delivery acceptance.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eao_profile_contracts import validate_company_pack
from eao_enterprise_data_runtime import runtime_mcp_servers, plan

spec = importlib.util.spec_from_file_location(
    "eao_accept_hermes", ROOT / "scripts/eao-hermes-qualification.py")
hermes = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(hermes)
PROBE = ROOT / "scripts/eao-enterprise-mcp-probe.py"


def qualified_file(path: Path) -> Path:
    return plan.external_regular_file(path, protected=True)


def guard_fixture(company: dict, profile: str, fixture: dict, components: dict):
    if not isinstance(fixture, dict) or set(fixture) != set(components):
        raise ValueError("Fixture must exactly match this employee's optional tools")
    for name, grants in components.items():
        data = fixture[name]
        if not isinstance(data, dict):
            raise ValueError("Fixture must declare a structured synthetic test")
        if name == "archive":
            if not {"archive_visible_shares", "archive_search", "archive_get_metadata"} <= set(
                    grants["tools"]["include"]):
                raise ValueError("Archive Profile lacks acceptance tool grants")
            required = {"allowed_share", "denied_share", "query",
                        "expected_filename_marker", "denied_relpath"}
            if "archive_read_pdf_text" in grants["tools"]["include"]:
                required |= {"pdf_relpath", "expected_pdf_text_marker"}
            if set(data) != required or any(
                    not isinstance(data[k], str) or not data[k].strip() for k in required):
                raise ValueError("Archive synthetic fixture fields incomplete")
            if "pdf_relpath" in required:
                pdf_name = Path(data["pdf_relpath"]).name
                if (not pdf_name.startswith("EAO-QA-") or not pdf_name.endswith(".pdf")
                        or not data["expected_pdf_text_marker"].startswith("EAO-QA-")
                        or data["expected_pdf_text_marker"] in data["pdf_relpath"]):
                    raise ValueError("PDF acceptance requires a distinct synthetic text fixture")
            if (not data["expected_filename_marker"].startswith("EAO-QA-")
                    or data["expected_filename_marker"].casefold()
                    not in data["query"].casefold()):
                raise ValueError("Archive acceptance requires a distinct synthetic QA filename/query")
            if data["allowed_share"] == data["denied_share"]:
                raise ValueError("Archive denied share must differ from allowed share")
            raw_map = json.loads(Path(company["capabilities"]["enterprise_archive"]["config_path"])
                                 .read_text(encoding="utf-8"))
            shares = raw_map["shares"]
            if (data["allowed_share"] not in shares
                    or profile not in shares[data["allowed_share"]].get("profiles", [])
                    or data["denied_share"] not in shares
                    or profile in shares[data["denied_share"]].get("profiles", [])):
                raise ValueError("Synthetic share fixture does not prove a real denied boundary")
        elif name == "ledger":
            if "ledger_get_content" not in grants["tools"]["include"]:
                raise ValueError("Ledger Profile lacks read-only acceptance tool")
            required = {"content_id", "expected_title_marker"}
            if set(data) != required or any(
                    not isinstance(data[k], str) or not data[k].strip() for k in required):
                raise ValueError("Ledger synthetic fixture fields incomplete")
            if not data["expected_title_marker"].startswith("EAO-QA-"):
                raise ValueError("Ledger acceptance requires a synthetic QA title marker")
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", data["content_id"]):
                raise ValueError("Ledger synthetic fixture ID invalid")
        else:
            raise ValueError("Unsupported optional MCP fixture")


def verify_hermes_profile(home: Path, profile: str,
                          bindings: dict[str, dict]) -> dict:
    path = home / "profiles" / profile / "config.yaml"
    if (not home.is_absolute() or ROOT in home.parents or path.is_symlink()
            or not path.is_file()):
        raise ValueError("Actual isolated Hermes Profile config missing")
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    actual = config.get("mcp_servers") or {}
    baseline = {"weknora"}
    if set(actual) != baseline | set(bindings):
        raise ValueError("Hermes exposed unexpected or missing MCP servers")
    api = (config.get("platform_toolsets") or {}).get("api_server")
    expected_api = {"skills", "mcp-weknora"} | {"mcp-" + name for name in bindings}
    if not isinstance(api, list) or set(api) != expected_api or len(api) != len(expected_api):
        raise ValueError("Hermes employee toolsets differ from authorized Company Pack")
    for name, expected in bindings.items():
        if actual.get(name) != expected:
            raise ValueError("Actual Hermes MCP tools, commands or env disagree with Company Pack")
    # Prevent a "metadata works, employee PDF times out" configuration regression.
    # This is a visibility-only switch: tool grants remain independently checked above.
    archive = bindings.get("enterprise-archive") or {}
    if "archive_read_pdf_text" in archive.get("tools", {}).get("include", []):
        search = ((config.get("tools") or {}).get("tool_search") or {})
        if not isinstance(search, dict) or search.get("enabled") not in (False, "off"):
            raise ValueError("Archive PDF employee Profile must disable deferred tool_search")
    return {name: list(setting["tools"]["include"]) for name, setting in bindings.items()}


def verify_all_profile_boundaries(home: Path, bindings: dict[str, dict],
                                  selected_profile: str) -> dict[str, list[str]]:
    if selected_profile not in bindings:
        raise ValueError("Requested employee not present in canonical Profile bindings")
    selected = {}
    for pid, servers in bindings.items():
        effective = verify_hermes_profile(home, pid, servers)
        if pid == selected_profile:
            selected = effective
    return selected


def probe_commands(bindings: dict[str, dict], fixture: Path) -> list[tuple[str, list[str], dict]]:
    commands = []
    for name in sorted(bindings):
        setting = bindings[name]
        component = "archive" if name == "enterprise-archive" else "ledger"
        if name not in ("enterprise-archive", "eao-ledger"):
            raise ValueError("Unexpected enterprise MCP")
        cmd = [setting["command"], str(PROBE), "--component", component,
               "--server-script", setting["args"][0],
               "--expected-tools", ",".join(setting["tools"]["include"]),
               "--fixture", str(fixture)]
        commands.append((component, cmd, setting["env"]))
    return commands


def run_probes(bindings: dict[str, dict], fixture: Path) -> dict:
    result = {}
    for component, argv, values in probe_commands(bindings, fixture):
        env = dict(os.environ)
        env.update(values)
        completed = subprocess.run(
            argv, env=env, capture_output=True, text=True,
            check=True, timeout=75)
        try:
            output = json.loads(completed.stdout)
        except json.JSONDecodeError:
            raise ValueError("Native MCP probe returned unparseable evidence") from None
        if (output.get("component") != component
                or output.get("status") != "NATIVE_MCP_PROBES_PASS_HERMES_E2E_PENDING"
                or not output.get("checks")
                or any(v != "PASS" for v in output["checks"].values())):
            raise ValueError("Native enterprise MCP probes did not all pass")
        result[component] = sorted(output["checks"])
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--runtime-root", required=True, type=Path)
    ap.add_argument("--archive-config", type=Path)
    ap.add_argument("--fixture", required=True, type=Path)
    ap.add_argument("--profile", required=True)
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Enterprise MCP acceptance only on draft qualification")
    marker = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text(encoding="utf-8"))
    if (marker.get("production_install_authorized") is not False
            or marker.get("release_certification_status") != "draft"
            or (marker.get("files") or {}).get("scripts/eao-enterprise-mcp-probe.py")
            != hashlib.sha256(PROBE.read_bytes()).hexdigest()):
        raise ValueError("Unsealed or non-draft enterprise MCP acceptance")
    company = yaml.safe_load(qualified_file(args.company).read_text(encoding="utf-8"))
    profiles = validate_company_pack(company, ROOT, allowed_enabled=plan.DATA_CAPS)
    if args.profile not in {p["id"] for p in profiles}:
        raise ValueError("Employee Profile is not defined in Company Pack")
    fixture_file = qualified_file(args.fixture)
    secrets = args.secrets_dir.resolve(strict=True)
    settings = hermes.merge_optional_settings(
        hermes.protected_file(secrets / "hermes.env"), secrets,
        company, enabled=True)
    bindings = runtime_mcp_servers(
        company, secrets_dir=secrets, settings=settings,
        archive_config=args.archive_config, probe_ledger=args.apply)
    active = bindings.get(args.profile) or {}
    if not active:
        raise ValueError("No explicitly granted enterprise MCP for employee")
    fixture = json.loads(fixture_file.read_text(encoding="utf-8"))
    # Fixture format keys use public component names, not private host paths.
    logical = {("archive" if name == "enterprise-archive" else "ledger"): val
               for name, val in active.items()}
    guard_fixture(company, args.profile, fixture, logical)
    granted = verify_all_profile_boundaries(
        args.runtime_root.resolve(strict=True) / "hermes-home", bindings,
        args.profile)
    if not args.apply:
        print(json.dumps({"status": "PLAN_ONLY_NO_MCP_CALLS",
                          "profile": args.profile, "expected_tools": granted},
                         sort_keys=True))
        return
    outcomes = run_probes(active, fixture_file)
    print(json.dumps({"status": "NATIVE_MCP_PROFILE_PROBES_PASS",
                      "profile": args.profile, "checks": outcomes,
                      "hermes_employee_chat_e2e": "NOT_TESTED",
                      "other_profiles_mcp_scope": "VERIFIED",
                      "production_accepted": False}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
