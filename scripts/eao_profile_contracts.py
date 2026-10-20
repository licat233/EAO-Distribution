"""Bounded employee Profile contract for the draft EAO Distribution qualification lane.

This is not a Company Pack compiler or an authority for product capabilities.
Only one explicitly scoped WeKnora KB and bundled SOUL per employee Profile
are supported in this first batch. Unsupported permissions must fail closed.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

PROFILE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
RESERVED = {"default", "maintainer"}
# Any enabled capability must have a separately accepted provisioner; no
# feature is activated merely by putting an arbitrary true key in Company Pack.
SAFE_DISABLED_CAPABILITIES = {
    "terminal", "code_execution", "coding_delegation", "hermes_delegation",
    "self_evolution_v2", "web_search",
}


def _unique_definitions(rows, label: str) -> dict:
    if not isinstance(rows, list):
        raise ValueError(label + " must be a list")
    index = {}
    for item in rows:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("Invalid " + label + " definition")
        key = item["id"]
        if key in index:
            raise ValueError("Duplicate " + label + " ID: " + key)
        index[key] = item
    return index


def employee_profiles(company: dict, root: Path) -> list[dict]:
    """Validate complete employee routing before any provisioning mutation."""
    if not isinstance(company, dict):
        raise ValueError("Company Pack is not a mapping")
    profiles = company.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        raise ValueError("At least one employee Profile is required")
    group_defs = _unique_definitions(
        ((company.get("employee_access") or {}).get("web") or {}).get("groups", []),
        "employee group",
    )
    kb_defs = _unique_definitions(
        (company.get("knowledge") or {}).get("knowledge_bases", []), "Knowledge Base"
    )
    result = []
    seen = set()
    for profile in profiles:
        if not isinstance(profile, dict):
            raise ValueError("Invalid Profile definition")
        pid = profile.get("id")
        if not isinstance(pid, str) or not PROFILE_ID.fullmatch(pid) or pid in RESERVED:
            raise ValueError("Unsafe or privileged employee Profile ID")
        if pid in seen:
            raise ValueError("Duplicate employee Profile ID: " + pid)
        seen.add(pid)
        # Never read a caller-controlled filesystem path as a Profile template.
        template = "profiles/" + pid + "/SOUL.md"
        if profile.get("template") != template or not (root / template).is_file():
            raise ValueError("Unbundled employee Profile template: " + pid)
        groups = profile.get("employee_groups")
        if (not isinstance(groups, list) or not groups
                or any(not isinstance(g, str) or g not in group_defs for g in groups)
                or len(set(groups)) != len(groups)):
            raise ValueError("Unknown/duplicate employee group for Profile: " + pid)
        kb_ids = profile.get("knowledge_bases")
        if (not isinstance(kb_ids, list) or len(kb_ids) != 1
                or not isinstance(kb_ids[0], str) or kb_ids[0] not in kb_defs):
            raise ValueError("Profile must select exactly one defined Knowledge Base: " + pid)
        kb_def = kb_defs[kb_ids[0]]
        if not set(groups).issubset(set(kb_def.get("allowed_groups") or [])):
            raise ValueError("Knowledge Base group boundary conflicts with Profile: " + pid)
        if not isinstance(kb_def.get("name"), str) or not kb_def["name"].strip():
            raise ValueError("Knowledge Base display name is missing: " + pid)
        if profile.get("memory_policy") not in (
                None, "disabled", "disabled-until-isolation-validated"):
            raise ValueError("Employee Hermes Memory is not supported by this candidate: " + pid)
        caps = profile.get("capabilities") or {}
        if not isinstance(caps, dict) or any(
            value is not False and value is not None for value in caps.values()
        ):
            raise ValueError("Unsupported employee capability requires separate provisioning: " + pid)
        # This knowledge-only lane permits *exactly* one WeKnora retrieval MCP;
        # arbitrary plugin IDs / implicit permissions are not acceptable.
        allowlists = ((company.get("mcp_control_plane") or {})
                      .get("profile_allowlists") or {})
        if not isinstance(allowlists, dict):
            raise ValueError("Profile MCP allowlists must be explicit")
        requested = allowlists.get(pid)
        if not isinstance(requested, list) or not requested or requested[0] != "weknora":
            raise ValueError("Profile requires exact approved WeKnora MCP allowlist: " + pid)
        if len(requested) != len(set(requested)) or any(
            item not in ("weknora", "enterprise-archive", "eao-ledger") for item in requested
        ):
            raise ValueError("Unknown or duplicate employee MCP allowlist capability: " + pid)
        grants = (company.get("capabilities") or {})
        for server, capability in (("enterprise-archive", "enterprise_archive"),
                                   ("eao-ledger", "eao_ledger")):
            permitted = pid in (grants.get(capability) or {}).get("allowed_profiles", [])
            enabled = (grants.get(capability) or {}).get("enabled") is True
            if server in requested and not (enabled and permitted):
                raise ValueError("Employee MCP access disagrees with declared capability grant: " + pid)
        skills = profile.get("skills", ["company-knowledge"])
        permitted = {"company-knowledge"}
        if pid != "general":
            permitted.add("department-" + pid)
        if (not isinstance(skills, list) or not skills
                or any(not isinstance(x, str) for x in skills)
                or len(skills) != len(set(skills)) or not set(skills) <= permitted):
            raise ValueError("Unapproved employee Skill selection: " + pid)
        for skill in skills:
            if skill.startswith("department-"):
                skill_file = (root / "skills/department" / pid / "SKILL.md")
            else:
                skill_file = root / "skills/shared/company-knowledge/SKILL.md"
            if not skill_file.is_file() and not (
                (root / "distribution/templates/skills/department" / pid / "SKILL.md").is_file()
                if skill.startswith("department-") else False):
                raise ValueError("Missing bundled employee Skill: " + skill)
        result.append(profile)
    return result


def credential_prefix(pid: str) -> str:
    if not PROFILE_ID.fullmatch(pid) or pid in RESERVED:
        raise ValueError("Unsafe Profile credential identity")
    return "HERMES_" + pid.upper().replace("-", "_")


def knowledge_paths(secrets_dir: Path, pid: str) -> tuple[Path, Path]:
    if not PROFILE_ID.fullmatch(pid) or pid in RESERVED:
        raise ValueError("Unsafe Profile knowledge identity")
    return secrets_dir / ("weknora-" + pid + "-key"), secrets_dir / ("weknora-" + pid + "-kb-id")



def profile_skill_dirs(profile: dict, root: Path) -> list[str]:
    """Only deterministic, known, package-owned Skill directories."""
    pid = profile["id"]
    skills = profile.get("skills", ["company-knowledge"])
    dirs = []
    for skill in skills:
        if skill == "company-knowledge":
            directory = root / "skills/shared/company-knowledge"
        elif pid != "general" and skill == "department-" + pid:
            directory = root / "skills/department" / pid
        else:
            raise ValueError("Unapproved employee Skill: " + str(skill))
        if not (directory / "SKILL.md").is_file():
            raise ValueError("Employee Skill missing from runtime bundle: " + skill)
        dirs.append(str(directory))
    return dirs


def validate_company_pack(company: dict, root: Path, *, ready: bool = True,
                          allowed_enabled: frozenset[str] = frozenset()) -> list[dict]:
    """One canonical executable Distribution Company Pack v2 preflight.

    Uses the packaged Authority schema and existing employee Profile contract;
    this is NOT a second Company Pack renderer. Fail before API mutations.
    """
    schema_file = root / "distribution/company-pack.schema.yaml"
    if not schema_file.is_file():
        raise ValueError("Canonical Company Pack schema missing")
    schema = yaml.safe_load(schema_file.read_text(encoding="utf-8"))
    if not isinstance(company, dict) or company.get("schema_version") != 2:
        raise ValueError("Executable EAO Company Pack requires schema_version: 2")
    if schema.get("schema_version") != 2 or schema.get("contract_kind") != "eao_company_pack":
        raise ValueError("Unsupported or missing Company Pack authority")
    required_fields = set(schema["required_top_level"])
    allowed_fields = set(schema["allowed_top_level"])
    if required_fields - set(company) or set(company) - allowed_fields:
        raise ValueError("Company Pack missing required or contains unknown top-level fields")
    identity = company.get("company")
    if not isinstance(identity, dict):
        raise ValueError("Company identity is missing")
    for field in ("id", "name", "display_name", "timezone", "primary_language"):
        value = identity.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Missing company identity: " + field)
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,60}", identity["id"]):
        raise ValueError("Unsafe company logical ID")
    if company.get("agent_runtime", {}).get("platform") != "hermes-agent":
        raise ValueError("Unsupported agent runtime for Ubuntu Core")
    if company.get("knowledge", {}).get("platform") != "weknora":
        raise ValueError("Unsupported knowledge platform for Ubuntu Core")
    if ((company.get("employee_access") or {}).get("web") or {}).get("platform") != "open-webui":
        raise ValueError("Unsupported employee interface for Ubuntu Core")
    profiles = employee_profiles(company, root)
    model = (company.get("models") or {}).get("hermes") or {}
    tiers = model.get("model_tiers") or {}
    main = (model.get("role_tiers") or {}).get("MAIN")
    selected = tiers.get(main) if isinstance(tiers, dict) else None
    if not isinstance(selected, dict):
        raise ValueError("MAIN model tier not bound in Company Pack")
    for field in ("provider", "model"):
        value = selected.get(field)
        if not isinstance(value, str) or not value.strip() or value.startswith("<"):
            raise ValueError("MAIN model " + field + " not selected")
    embedding = (company.get("models") or {}).get("weknora") or {}
    if (embedding.get("embedding_source") not in ("local", "remote")
            or not isinstance(embedding.get("embedding_model"), str)
            or not embedding["embedding_model"].strip()
            or embedding["embedding_model"].startswith("<")
            or type(embedding.get("embedding_dimension")) is not int
            or embedding["embedding_dimension"] <= 0):
        raise ValueError("Incomplete WeKnora embedding Desired State")
    # Knowledge-only qualification does not silently activate other connectors.
    caps = company.get("capabilities")
    if not isinstance(caps, dict) or any(
        not isinstance(value, dict) or
        (value.get("enabled", False) is not False and name not in allowed_enabled)
        for name, value in caps.items()
    ):
        raise ValueError("Enabled enterprise capability needs separate accepted provisioner")
    if ready:
        if any("synthetic-" in str(v) or "qualification-default" in str(v)
               for v in (selected["model"], embedding["embedding_model"])):
            raise ValueError("Synthetic Company Pack model requires a real company binding")
    # Neither Company Pack nor its private overlay may own release/runtime facts.
    prohibited = {"source_commit", "certification_status", "container_id",
                  "installed_version", "runtime_uuid", "api_key", "password", "token"}
    def check_fields(obj, parent=""):
        if isinstance(obj, dict):
            for key, val in obj.items():
                if key in prohibited and not key.endswith("_ref"):
                    raise ValueError("Secret or release/runtime fact in Company Pack: " + parent + key)
                check_fields(val, parent + key + ".")
        elif isinstance(obj, list):
            for val in obj:
                check_fields(val, parent)
    check_fields(company)
    return profiles
