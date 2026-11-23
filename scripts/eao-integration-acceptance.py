#!/usr/bin/env python3
"""Employee → Open WebUI → Hermes → WeKnora acceptance on an isolated host.

One benign seeded question, with exact expected marker. No company data is printed.
"""
from __future__ import annotations
import argparse
import ipaddress
import importlib.util
import json
import stat
import sys

import yaml
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eao_profile_contracts import employee_profiles, credential_prefix, knowledge_paths, validate_company_pack
spec = importlib.util.spec_from_file_location("eao_company_api", ROOT / "scripts/eao-company-reconcile.py")
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


def request(url: str, token: str = "", payload=None, *, key_header: bool = False):
    headers = {"Accept": "application/json"}
    if token:
        headers["X-API-Key" if key_header else "Authorization"] = (
            token if key_header else "Bearer " + token
        )
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    try:
        with urlopen(Request(url, data=body, headers=headers,
                             method="POST" if body is not None else "GET"), timeout=90) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        if e.code in (401, 403, 404):
            return e.code, {}
        raise ValueError("Unexpected HTTP " + str(e.code)) from None
    except URLError:
        raise ValueError("Endpoint unreachable") from None


def expect(test: bool, label: str):
    print(("PASS " if test else "FAIL ") + label, flush=True)
    if not test:
        raise ValueError("Acceptance failed: " + label)


def response_content(result: dict) -> str:
    choices = result.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    text = message.get("content")
    return text if isinstance(text, str) else ""


def run(env: dict, query: str, marker: str, profile_id: str = "general",
        other_profiles: tuple[str, ...] = (),
        other_kbs: tuple[str, ...] = (),
        hidden_profiles: tuple[str, ...] | None = None):
    """Prove the employee-facing path and explicit denied cross-Profile routes.

    Inputs must originate in validated Company Pack and protected profile files.
    No successful read via another Profile key or out-of-scope KB may count PASS.
    """
    web = config.safe_local_url(env.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "Open WebUI")
    bind_host = config.required(env.get("API_SERVER_HOST"), "Hermes Gateway bind host")
    bind_port = config.required(env.get("API_SERVER_PORT"), "Hermes Gateway port")
    address = ipaddress.ip_address(bind_host)
    if not address.is_private or address.is_unspecified or address.is_loopback:
        raise ValueError("Hermes must use its approved private network bind")
    if not bind_port.isdigit() or not 1 <= int(bind_port) <= 65535:
        raise ValueError("Invalid Hermes Gateway port")
    hermes = f"http://{bind_host}:{bind_port}"
    knora = config.safe_local_url(env.get("WEKNORA_BASE_URL", "http://127.0.0.1:18081/api/v1"), "WeKnora")
    email = config.required(env.get("WEBUI_EMPLOYEE_EMAIL"), "employee email")
    passwd = config.required(env.get("WEBUI_EMPLOYEE_PASSWORD"), "employee password")
    prefix = credential_prefix(profile_id)
    profile_key = config.required(env.get(prefix + "_API_KEY"), "Profile API key")
    retrieval_key = config.required(env.get("WEKNORA_READ_API_KEY"), "WeKnora retrieval key")
    kb = config.required(env.get("WEKNORA_PROFILE_KB_ID"), "Profile scoped KB")
    expect(bool(query.strip()) and bool(marker.strip()), "synthetic_test_inputs_present")

    status, user = request(web + "/api/v1/auths/signin",
                           payload={"email": email, "password": passwd})
    expect(status == 200, "employee_openwebui_login")
    token = config.token_of(user, "employee")
    status, visible = request(web + "/api/models", token)
    expect(status == 200, "employee_model_catalog")
    models = config.collection(visible, "employee models", ("models",))
    visible_ids = [m.get("id") for m in models if isinstance(m, dict)]
    expect(profile_id in visible_ids, "selected_employee_assistant_visible")
    # These are *only* the profiles with no authorized overlapping employee group.
    if hidden_profiles is None:
        hidden_profiles = other_profiles
    for other in hidden_profiles:
        expect(other not in visible_ids, "unauthorized_employee_model_hidden_" + other)

    url = hermes + "/p/" + profile_id + "/v1"
    status, _ = request(url + "/models", "deliberately-invalid-test-key")
    expect(status in (401, 403), "hermes_wrong_key_denied")
    status, catalog = request(url + "/models", profile_key)
    expect(status == 200, "hermes_profile_auth")
    hmodels = config.collection(catalog, "Hermes models", ("models",))
    expect(any(m.get("id") == profile_id for m in hmodels), "hermes_selected_model_advertised")
    # A Profile-specific key must not grant access to another employee Profile.
    for other in other_profiles:
        status, _ = request(hermes + "/p/" + other + "/v1/models", profile_key)
        expect(status in (401, 403), "hermes_cross_profile_key_denied_" + other)

    query_body = {"query_text": query, "match_count": 8,
                  "vector_threshold": 0.0, "keyword_threshold": 0.0}
    status, found = request(knora + "/knowledge-bases/" + kb + "/hybrid-search",
                            retrieval_key, key_header=True, payload=query_body)
    expect(status == 200, "weknora_scoped_key_hybrid_search")
    expect(marker in json.dumps(found, ensure_ascii=False),
           "weknora_synthetic_marker_retrieved")
    for other_kb in other_kbs:
        if other_kb == kb:
            continue
        status, _ = request(knora + "/knowledge-bases/" + other_kb + "/hybrid-search",
                            retrieval_key, key_header=True, payload=query_body)
        expect(status in (401, 403, 404), "weknora_cross_kb_denied")

    prompt = ("Use the company knowledge hybrid_search tool. "
              "Give the exact marker from the retrieved source. " + query)
    body = {"model": profile_id, "stream": False,
            "messages": [{"role": "user", "content": prompt}]}
    status, hermes_answer = request(url + "/chat/completions", profile_key, payload=body)
    expect(status == 200, "hermes_profile_chat")
    expect(marker in response_content(hermes_answer), "hermes_answer_grounded_in_knowledge")
    status, webui_answer = request(web + "/api/chat/completions", token, payload=body)
    expect(status == 200, "employee_openwebui_chat")
    expect(marker in response_content(webui_answer), "employee_e2e_grounded_answer")
    print("PROFILE_KNOWLEDGE_CHAIN_ACCEPTED profile=" + profile_id +
          "; BROWSER_SAVED_CHAT_UNVERIFIED")


def protected_text(path: Path, label: str) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Protected " + label + " unavailable")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Protected " + label + " is not owner-only")
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise ValueError("Empty protected " + label)
    return value


def load_profile_env(folder: Path, profile_id: str) -> dict:
    env = {}
    for name in ("open-webui.env", "hermes.env", "provision.env"):
        if (folder / name).exists():
            env.update(config.read_env(folder / name))
    employee = folder / ("employee-test-" + profile_id + ".env")
    if profile_id == "general" and not employee.is_file():
        employee = folder / "employee-test.env"
    env.update(config.read_env(employee))
    key_file, kb_file = knowledge_paths(folder, profile_id)
    env["WEKNORA_READ_API_KEY"] = protected_text(key_file, "Profile WeKnora retrieval key")
    env["WEKNORA_PROFILE_KB_ID"] = protected_text(kb_file, "Profile WeKnora KB identity")
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--company", required=True, type=Path)
    parser.add_argument("--profile", default="general")
    parser.add_argument("--secrets-dir", type=Path, required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--expected-marker", required=True)
    parser.add_argument("--enterprise-data", action="store_true")
    args = parser.parse_args()
    if not args.qualification:
        raise ValueError("Only the isolated qualification lane is supported")
    meta = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text())
    if (meta.get("production_install_authorized") is not False
            or meta.get("release_certification_status") != "draft"):
        raise ValueError("Invalid nonproduction candidate")
    company_file = args.company.resolve(strict=True)
    if ROOT in company_file.parents:
        raise ValueError("Qualification Company Pack must remain outside Git")
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    selected_data = any((company.get("capabilities") or {}).get(name, {}).get("enabled") is True
                        for name in ("enterprise_archive", "eao_ledger"))
    if selected_data != args.enterprise_data:
        raise ValueError("Enterprise Data capability selection requires explicit --enterprise-data")
    profiles = validate_company_pack(company, ROOT,
        allowed_enabled=frozenset({"enterprise_archive", "eao_ledger", "private_drive"})
        if args.enterprise_data else frozenset({"private_drive"}))
    selected = next((p for p in profiles if p["id"] == args.profile), None)
    if selected is None:
        raise ValueError("Requested Profile not declared")
    if not args.apply:
        print("PLAN_ONLY: selected employee -> WebUI -> Hermes -> WeKnora, "
              "cross-Profile denial; NO REQUESTS")
        return
    folder = args.secrets_dir.resolve(strict=True)
    env = load_profile_env(folder, args.profile)
    own_groups = set(selected["employee_groups"])
    other_profiles = tuple(p["id"] for p in profiles if p["id"] != args.profile)
    hidden_profiles = tuple(p["id"] for p in profiles
                            if p["id"] != args.profile
                            and own_groups.isdisjoint(p["employee_groups"]))
    other_kbs = tuple(protected_text(knowledge_paths(folder, p["id"])[1],
                                     "other Profile KB identity")
                      for p in profiles if p["id"] != args.profile)
    run(env, args.question, args.expected_marker, args.profile,
        other_profiles, other_kbs, hidden_profiles)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as e:
        print("BLOCKED: " + type(e).__name__, file=sys.stderr)
        sys.exit(2)
