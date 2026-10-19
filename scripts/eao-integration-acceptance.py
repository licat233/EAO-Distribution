#!/usr/bin/env python3
"""Employee → Open WebUI → Hermes → WeKnora acceptance on an isolated host.

One benign seeded question, with exact expected marker. No company data is printed.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import stat
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
# Logical Open WebUI/Hermes Profile routing ID, not a provider/model tier.
GENERAL_ASSISTANT_ID = "general"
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


def run(env: dict, query: str, marker: str):
    web = config.safe_local_url(env.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"), "Open WebUI")
    # Hermes binds the exact approved private Docker bridge host, not
    # necessarily loopback: loopback would fail on the qualified host.
    import ipaddress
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
    profile_key = config.required(env.get("HERMES_GENERAL_API_KEY"), "General Profile API key")
    retrieval_key = config.required(env.get("WEKNORA_READ_API_KEY"), "WeKnora retrieval key")
    kb = config.required(env.get("WEKNORA_GENERAL_KB_ID"), "WeKnora General KB ID")
    expect(bool(query.strip()) and bool(marker.strip()), "synthetic_test_inputs_present")

    status, user = request(web + "/api/v1/auths/signin",
                           payload={"email": email, "password": passwd})
    expect(status == 200, "employee_openwebui_login")
    token = config.token_of(user, "employee")

    status, visible = request(web + "/api/models", token)
    expect(status == 200, "employee_model_catalog")
    models = config.collection(visible, "employee models", ("models",))
    expect(any(isinstance(m, dict) and m.get("id") == GENERAL_ASSISTANT_ID for m in models),
           "employee_general_assistant_visible")

    status, _ = request(hermes + "/p/general/v1/models", "deliberately-invalid-test-key")
    expect(status in (401, 403), "hermes_profile_wrong_key_denied")
    status, catalog = request(hermes + "/p/general/v1/models", profile_key)
    expect(status == 200, "hermes_general_profile_auth")
    hmodels = config.collection(catalog, "Hermes models", ("models",))
    expect(any(m.get("id") == GENERAL_ASSISTANT_ID for m in hmodels), "hermes_model_advertised")

    status, found = request(knora + "/knowledge-bases/" + kb + "/hybrid-search",
                            retrieval_key, key_header=True,
                            payload={"query_text": query, "match_count": 8,
                                     "vector_threshold": 0.0, "keyword_threshold": 0.0})
    expect(status == 200, "weknora_scoped_key_hybrid_search")
    expect(marker in json.dumps(found, ensure_ascii=False),
           "weknora_synthetic_marker_retrieved")

    prompt = "Use the company knowledge hybrid_search tool. Give the exact marker from the retrieved source. " + query
    body = {"model": GENERAL_ASSISTANT_ID, "stream": False,
            "messages": [{"role": "user", "content": prompt}]}
    status, hermes_answer = request(hermes + "/p/general/v1/chat/completions",
                                    profile_key, payload=body)
    expect(status == 200, "hermes_general_chat")
    expect(marker in response_content(hermes_answer), "hermes_answer_grounded_in_knowledge")

    status, webui_answer = request(web + "/api/chat/completions", token, payload=body)
    expect(status == 200, "employee_openwebui_chat")
    expect(marker in response_content(webui_answer), "employee_e2e_grounded_answer")
    print("EMPLOYEE_KNOWLEDGE_CHAIN_ACCEPTED; BROWSER_SAVED_CHAT_UNVERIFIED")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--secrets-dir", type=Path, required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--expected-marker", required=True)
    args = parser.parse_args()
    if not args.qualification:
        raise ValueError("Only the isolated qualification lane is supported")
    meta = json.loads((ROOT / "EAO-DISTRIBUTION.json").read_text())
    if meta.get("production_install_authorized") is not False:
        raise ValueError("Invalid nonproduction candidate")
    if not args.apply:
        print("PLAN_ONLY: employee → Open WebUI → Hermes → WeKnora; NO REQUESTS")
        return
    folder = args.secrets_dir.resolve(strict=True)
    env = {}
    for name in ("open-webui.env", "hermes.env", "employee-test.env", "provision.env"):
        if (folder / name).exists():
            env.update(config.read_env(folder / name))
    for name, variable in (("weknora-general-key", "WEKNORA_READ_API_KEY"),
                           ("weknora-general-kb-id", "WEKNORA_GENERAL_KB_ID")):
        file = folder / name
        if not file.is_file() or file.is_symlink() or stat.S_IMODE(file.stat().st_mode) & 0o077:
            raise ValueError("Protected WeKnora scoped credential/KB file unavailable")
        env[variable] = file.read_text().strip()
    run(env, args.question, args.expected_marker)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as e:
        print("BLOCKED: " + type(e).__name__, file=sys.stderr)
        sys.exit(2)
