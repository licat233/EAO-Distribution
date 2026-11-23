#!/usr/bin/env python3
"""Reconcile baseline EAO WeKnora/Open WebUI configuration via supported APIs.

No direct DB mutation, no secrets in Git, and no destructive drift repair.
Draft Linux release: explicit --qualification required for --apply.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eao_profile_contracts import employee_profiles, credential_prefix, validate_company_pack

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[1]


def required(value, label):
    if value is None or value == "" or isinstance(value, str) and (
        value.startswith("<") or value.strip().lower() in ("null", "none")
    ):
        raise ValueError("REQUIRED INPUT: " + label)
    return value


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file() or path.is_symlink():
        raise ValueError("Credential file not found: " + str(path))
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Credential file must have owner-only permissions: " + str(path))
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        val = line.strip()
        if not val or val.startswith("#"):
            continue
        name, sep, raw = val.partition("=")
        if sep != "=" or not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            raise ValueError("Invalid protected env file syntax")
        value = raw.strip()
        if value.startswith(("'", '"')) and len(value) >= 2 and value.endswith(value[0]):
            value = value[1:-1]
        data[name] = value
    return data


def safe_local_url(raw: str, name: str) -> str:
    p = urlsplit(required(raw, name))
    if p.scheme != "http" or p.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Local-only http://127.0.0.1 endpoint required: " + name)
    if p.username or p.password or p.query or p.fragment:
        raise ValueError("URL must not contain credentials/query: " + name)
    return raw.rstrip("/")


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = None

    def request(self, path: str, method="GET", payload=None, missing_ok=False):
        headers = {"Accept": "application/json"}
        body = None
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        request = Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urlopen(request, timeout=20) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except HTTPError as e:
            if missing_ok and e.code == 404:
                return None
            # Do not echo provider responses: those can contain sensitive details.
            raise ValueError(f"API {method} {path.split('?')[0]} failed with HTTP {e.code}") from None
        except URLError:
            raise ValueError(f"API endpoint unavailable: {method} {path.split('?')[0]}") from None


def collection(obj, label: str, names: tuple[str, ...]) -> list[dict]:
    current = obj
    for _ in range(3):
        if isinstance(current, list):
            return current
        if not isinstance(current, dict):
            break
        next_value = next((current[key] for key in names + ("list", "items", "records", "data")
                           if isinstance(current.get(key), (list, dict))), None)
        if next_value is None:
            break
        current = next_value
    raise ValueError("Unrecognized " + label + " API response shape")


def token_of(payload, label):
    current = payload
    for _ in range(3):
        if isinstance(current, dict):
            for name in ("token", "access_token"):
                val = current.get(name)
                if isinstance(val, str) and val:
                    return val
            current = current.get("data")
    raise ValueError("No access token in " + label + " login response")


def profile_route_bindings(profiles, env):
    """Reject ambiguous or cross-Profile employee routes before mutation."""
    results = {}
    urls, keys = set(), set()
    for profile in profiles:
        pid = profile["id"]
        prefix = credential_prefix(pid)
        url_name, key_name = prefix + "_BASE_URL", prefix + "_API_KEY"
        target_url = required(env.get(url_name), url_name).rstrip("/")
        parsed = urlsplit(target_url)
        if (parsed.scheme != "http" or parsed.hostname != "host.docker.internal"
                or not parsed.port or parsed.path != "/p/" + pid + "/v1"
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Invalid employee Hermes Profile route: " + pid)
        key = required(env.get(key_name), key_name)
        if not isinstance(key, str) or len(key) < 24:
            raise ValueError("Missing or weak employee Hermes Profile API key: " + pid)
        if target_url in urls or key in keys:
            raise ValueError("Duplicated employee Hermes Profile route/key")
        urls.add(target_url)
        keys.add(key)
        results[pid] = (target_url, key)
    return results


def webui_reconcile(company, env, *, apply: bool):
    profiles = employee_profiles(company, ROOT)
    routes = profile_route_bindings(profiles, env)
    base = safe_local_url(env.get("OPEN_WEBUI_BASE_URL", "http://127.0.0.1:3000"),
                          "OPEN_WEBUI_BASE_URL")
    api = Api(base)
    api.token = token_of(api.request("/api/v1/auths/signin", method="POST",
        payload={"email": required(env.get("OPEN_WEBUI_ADMIN_EMAIL"), "OPEN_WEBUI_ADMIN_EMAIL"),
                 "password": required(env.get("OPEN_WEBUI_ADMIN_PASSWORD"), "OPEN_WEBUI_ADMIN_PASSWORD")}),
        "Open WebUI")
    groups = company.get("employee_access", {}).get("web", {}).get("groups", [])
    existing = collection(api.request("/api/v1/groups/"), "Open WebUI groups", ("groups",))
    mapping = {}
    for group in groups:
        logical_id = required(group.get("id"), "employee group ID")
        display_name = required(group.get("display_name"), "employee group name")
        hits = [g for g in existing if g.get("name") == display_name]
        if len(hits) > 1:
            raise ValueError("AMBIGUOUS STATE: duplicate group " + display_name)
        if not hits:
            if not apply:
                print("PLAN_WEBUI_GROUP_CREATE", logical_id)
                continue
            created = api.request("/api/v1/groups/create", method="POST",
                payload={"name": display_name, "description": "EAO employee access group",
                         "permissions": {}, "data": {}})
            hits = [created.get("data", created) if isinstance(created, dict) else created]
        mapping[logical_id] = required(hits[0].get("id"), "created group UUID")
    if not apply:
        print("PLAN_WEBUI_PROFILES", ",".join(p["id"] for p in profiles))
        return

    current = api.request("/openai/config")
    if not isinstance(current, dict) or "OPENAI_API_BASE_URLS" not in current:
        raise ValueError("Open WebUI OpenAI config schema mismatch")
    urls = list(current.get("OPENAI_API_BASE_URLS") or [])
    keys = list(current.get("OPENAI_API_KEYS") or [])
    configs = dict(current.get("OPENAI_API_CONFIGS") or {})
    if len(urls) != len(keys):
        raise ValueError("Open WebUI OpenAI connections/key arrays not aligned")
    planned = []
    for profile in profiles:
        pid = required(profile.get("id"), "Profile id")
        # Privileged Maintainer is not automatically exposed as an employee.
        if pid in ("default", "maintainer"):
            raise ValueError("Privileged Profile cannot use employee model provisioning")
        target_url, key = routes[pid]
        matching = [i for i, value in enumerate(urls) if value.rstrip("/") == target_url]
        if len(matching) > 1:
            raise ValueError("AMBIGUOUS STATE: duplicated Hermes connection " + pid)
        if len(matching) == 1:
            idx = matching[0]
            keys[idx] = key
        else:
            idx = len(urls)
            urls.append(target_url)
            keys.append(key)
        existing_cfg = configs.get(str(idx), {})
        if not isinstance(existing_cfg, dict):
            raise ValueError("Connection config is not a mapping")
        configs[str(idx)] = {**existing_cfg, "enable": True, "model_ids": [pid]}
        employee_groups = profile.get("employee_groups", [])
        if not employee_groups:
            raise ValueError("No employee groups declared for Profile " + pid)
        ids = []
        for logical in employee_groups:
            ids.append(required(mapping.get(logical), "Group runtime mapping: " + logical))
        planned.append((profile, pid, ids, idx))
    # Read-first, smallest-change reconciliation. Retain unrelated connections.
    updated = dict(current)
    updated.update(OPENAI_API_BASE_URLS=urls, OPENAI_API_KEYS=keys,
                   OPENAI_API_CONFIGS=configs, ENABLE_OPENAI_API=True)
    api.request("/openai/config/update", method="POST", payload=updated)
    # A visible Assistant must route to exactly the intended Hermes Profile;
    # creating ACLs first would risk authorizing a duplicate upstream model.
    merged_models = collection(api.request("/openai/models"),
                               "Open WebUI merged models", ("models",))
    for profile, pid, group_ids, idx in planned:
        matching = [m for m in merged_models if m.get("id") == pid]
        if len(matching) != 1:
            raise ValueError("AMBIGUOUS STATE: advertised model missing/duplicate: " + pid)
        route = matching[0].get("urlIdx")
        if route is None or str(route) != str(idx):
            raise ValueError("AMBIGUOUS STATE: model is not routed to intended Hermes Profile: " + pid)
    for profile, pid, group_ids, idx in planned:
        name = required(profile.get("display_name"), "Profile display name: " + pid)
        desired = {
            "id": pid, "base_model_id": None, "name": name,
            "meta": {"description": "Enterprise AI Office managed employee assistant"},
            "params": {},
            "access_grants": [{"principal_type": "group", "principal_id": gid,
                               "permission": "read"} for gid in group_ids],
            "is_active": True,
        }
        existing_model = api.request("/api/v1/models/model?" + urlencode({"id": pid}),
                                     missing_ok=True)
        if existing_model:
            original = existing_model.get("data", existing_model)
            if not isinstance(original, dict) or original.get("base_model_id") is not None:
                raise ValueError("AMBIGUOUS STATE: model ID already owned by a preset " + pid)
            # Preserve unrelated descriptive metadata, but set explicit group ACLs.
            desired["meta"] = {**(original.get("meta") or {}), **desired["meta"]}
            api.request("/api/v1/models/model/update", method="POST", payload=desired)
        else:
            api.request("/api/v1/models/create", method="POST", payload=desired)
    print("WEBUI_CONFIG_RECONCILED profiles=" + str(len(planned)) +
          " groups=" + str(len(mapping)) + " (functional acceptance still required)")


def weknora_reconcile(company, env, *, apply: bool):
    base = safe_local_url(env.get("WEKNORA_BASE_URL", "http://127.0.0.1:18081/api/v1"),
                          "WEKNORA_BASE_URL")
    api = Api(base)
    api.token = token_of(api.request("/auth/login", method="POST",
        payload={"email": required(env.get("WEKNORA_OWNER_EMAIL"), "WEKNORA_OWNER_EMAIL"),
                 "password": required(env.get("WEKNORA_OWNER_PASSWORD"), "WEKNORA_OWNER_PASSWORD")}),
        "WeKnora")
    model_cfg = company.get("models", {}).get("weknora", {})
    wanted_name = required(model_cfg.get("embedding_model"), "models.weknora.embedding_model")
    wanted_source = required(model_cfg.get("embedding_source"), "models.weknora.embedding_source")
    wanted_provider = model_cfg.get("embedding_provider")
    dimension = int(required(model_cfg.get("embedding_dimension"),
                             "models.weknora.embedding_dimension"))
    if dimension <= 0:
        raise ValueError("Embedding dimension must be positive")
    models = collection(api.request("/models"), "WeKnora models", ("models",))
    matches = [m for m in models if m.get("name") == wanted_name
               and m.get("source") == wanted_source
               and str(m.get("type", "")).lower() == "embedding"]
    if len(matches) > 1:
        raise ValueError("AMBIGUOUS STATE: multiple matching embedding models")
    model_id = matches[0].get("id") if matches else None
    if matches:
        parameters = matches[0].get("parameters") or {}
        existing_provider = parameters.get("provider")
        if wanted_provider and not str(wanted_provider).startswith("<") and existing_provider and existing_provider != wanted_provider:
            raise ValueError("MIGRATION REQUIRED: embedding provider mismatch")
        existing_dimension = (parameters.get("embedding_parameters") or {}).get("dimension")
        if existing_dimension is not None and int(existing_dimension) != dimension:
            raise ValueError("MIGRATION REQUIRED: embedding dimension mismatch")
    if not matches:
        if not apply:
            print("PLAN_WEKNORA_EMBEDDING_CREATE", wanted_name)
        else:
            parameters = {"embedding_parameters": {"dimension": dimension,
                                                    "truncate_prompt_tokens": 0}}
            if wanted_provider and not str(wanted_provider).startswith("<"):
                parameters["provider"] = wanted_provider
            if wanted_source == "remote":
                parameters["base_url"] = required(
                    env.get("WEKNORA_EMBEDDING_BASE_URL"), "WEKNORA_EMBEDDING_BASE_URL")
                parameters["api_key"] = required(
                    env.get("WEKNORA_EMBEDDING_API_KEY"), "WEKNORA_EMBEDDING_API_KEY")
            result = api.request("/models", method="POST",
                payload={"name": wanted_name, "type": "Embedding",
                         "source": wanted_source, "parameters": parameters,
                         "description": "EAO managed embedding model"})
            body = result.get("data", result)
            model_id = required(body.get("id"), "WeKnora embedding model runtime id")
    kb_list = collection(api.request("/knowledge-bases"), "WeKnora knowledge bases",
                         ("knowledge_bases", "knowledgeBases", "list", "items"))
    for kb in company.get("knowledge", {}).get("knowledge_bases", []):
        logical = required(kb.get("id"), "Knowledge Base logical ID")
        display = required(kb.get("name"), "Knowledge Base name")
        matches = [item for item in kb_list if item.get("name") == display]
        if len(matches) > 1:
            raise ValueError("AMBIGUOUS STATE: duplicated Knowledge Base " + display)
        if matches:
            bound = matches[0].get("embedding_model_id")
            if model_id and bound and bound != model_id:
                raise ValueError("MIGRATION REQUIRED: Knowledge Base embedding drift " + logical)
        elif apply:
            api.request("/knowledge-bases", method="POST", payload={
                "name": display, "description": kb.get("description") or "",
                "type": "document", "is_temporary": False,
                "embedding_model_id": required(model_id, "Embedding model runtime id"),
            })
        else:
            print("PLAN_WEKNORA_KB_CREATE", logical)
    print("WEKNORA_KB_RECONCILED" if apply else "WEKNORA_PLAN_COMPLETE")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--company", type=Path, required=True,
                        help="Company-owned config/company.yaml OUTSIDE Git")
    parser.add_argument("--secrets-dir", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--component", choices=("webui", "weknora", "both"), default="both")
    parser.add_argument("--enterprise-data", action="store_true")
    args = parser.parse_args()
    if yaml is None:
        raise ValueError("Install python3-yaml / PyYAML to parse the existing EAO Company Pack")
    data = yaml.safe_load(args.company.read_text(encoding="utf-8"))
    selected_data = any((data.get("capabilities") or {}).get(name, {}).get("enabled") is True
                        for name in ("enterprise_archive", "eao_ledger"))
    if selected_data != args.enterprise_data:
        raise ValueError("Enterprise Data capability selection requires explicit --enterprise-data")
    _profiles = validate_company_pack(data, ROOT,
        allowed_enabled=frozenset({"enterprise_archive", "eao_ledger", "private_drive"})
        if args.enterprise_data else frozenset({"private_drive"}))
    if not args.apply:
        print("COMPANY_PLAN id=" + str(data["company"].get("id")))
        print("WEBUI_GROUPS=" + str(len(data.get("employee_access", {}).get("web", {}).get("groups", []))))
        print("EMPLOYEE_PROFILES=" + str(len(data.get("profiles", []))))
        print("KNOWLEDGE_BASES=" + str(len(data.get("knowledge", {}).get("knowledge_bases", []))))
        print("NO_RUNTIME_CHANGES")
        return
    if not args.qualification:
        raise ValueError("No certified Release: --qualification required to apply")
    if args.secrets_dir is None:
        raise ValueError("--secrets-dir required for API configuration")
    marker = ROOT / "EAO-DISTRIBUTION.json"
    if not marker.is_file():
        raise ValueError("Apply is allowed only from a generated distribution candidate")
    identity = json.loads(marker.read_text(encoding="utf-8"))
    if (identity.get("artifact_kind") != "EAO-Distribution-Ubuntu-QUALIFICATION-CANDIDATE"
            or identity.get("release_certification_status") != "draft"
            or identity.get("production_install_authorized") is not False):
        raise ValueError("Distribution candidate identity/status mismatch")
    if args.company.resolve(strict=True).is_relative_to(ROOT):
        raise ValueError("Company Pack must be protected outside the distribution checkout")
    secrets = args.secrets_dir.resolve(strict=True)
    env = {}
    for name in ("open-webui.env", "weknora-owner.env", "provision.env", "hermes.env"):
        if (secrets / name).exists():
            env.update(read_env(secrets / name))
    if args.component in ("weknora", "both"):
        weknora_reconcile(data, env, apply=True)
    if args.component in ("webui", "both"):
        webui_reconcile(data, env, apply=True)
    print("CONFIG_RECONCILED; NOT_E2E_ACCEPTED")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        print("BLOCKED:", exc, file=sys.stderr)
        sys.exit(2)
