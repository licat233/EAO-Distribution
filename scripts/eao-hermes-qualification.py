#!/usr/bin/env python3
"""Install pinned Hermes and provision isolated employee profiles on an EMPTY host.

Uses the official pinned source installer and profile CLI, never a custom daemon.
Qualification only. Does not restart or alter an existing Hermes installation.
"""
from __future__ import annotations
import argparse
import ipaddress
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eao_profile_contracts import employee_profiles, credential_prefix, knowledge_paths, profile_skill_dirs, validate_company_pack
from eao_enterprise_data_runtime import runtime_mcp_servers

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "distribution/releases/2.0.0-ubuntu-26.04.yaml"
INDEX = ROOT / "EAO-DISTRIBUTION.json"
COMMIT = "71d34bad1045610252eda02ee79549436896e784"


def protected_file(path: Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Protected input must be a regular file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Protected input must have owner-only permissions")
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, sep, val = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", k):
            raise ValueError("Invalid protected env file")
        data[k] = val.strip().strip("'\"")
    return data


def merge_optional_settings(settings: dict[str, str], secrets_dir: Path,
                            company: dict, enabled: bool) -> dict[str, str]:
    """Load only generated non-secret bindings; never override model or keys."""
    file = secrets_dir / "enterprise-capabilities.env"
    selected = {"enterprise_archive", "eao_ledger"}
    if not enabled:
        if file.exists() or file.is_symlink():
            raise ValueError("Stale Enterprise Data binding for disabled Company Pack")
        return settings
    bindings = protected_file(file)
    permitted = {"EAIO_ARCHIVE_PYTHON", "EAIO_LEDGER_PYTHON", "EAIO_LEDGER_DSN_REF"}
    expected = set()
    for name, var in (("enterprise_archive", "EAIO_ARCHIVE_PYTHON"),
                      ("eao_ledger", "EAIO_LEDGER_PYTHON")):
        if (company.get("capabilities") or {}).get(name, {}).get("enabled") is True:
            expected.add(var)
    if "EAIO_LEDGER_PYTHON" in expected:
        expected.add("EAIO_LEDGER_DSN_REF")
        if bindings.get("EAIO_LEDGER_DSN_REF") != company["capabilities"]["eao_ledger"]["dsn_ref"]:
            raise ValueError("Ledger symbolic DSN reference differs from Company Pack")
    if set(bindings) != expected or set(bindings) - permitted:
        raise ValueError("Missing/extra generated Enterprise Data runtime bindings")
    for name, value in bindings.items():
        if not value or (name in settings and settings[name] != value):
            raise ValueError("Conflicting Enterprise Data runtime binding: " + name)
    return {**settings, **bindings}


def required(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or value.startswith("<"):
        raise ValueError("Missing qualified deployment input: " + name)
    return value


def subprocess_checked(command: list[str], *, env: dict | None = None) -> None:
    # Do not print protected environment values or command output from secrets.
    subprocess.run(command, check=True, env=env)


def atomic_secrets(path: Path, data: dict[str, str]) -> None:
    if path.exists() or path.is_symlink():
        raise ValueError("Refusing to overwrite existing Hermes credential file")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for k, val in data.items():
            if "\n" in val or "\r" in val or not re.fullmatch(r"[A-Z][A-Z0-9_]*", k):
                raise ValueError("Invalid credential value/binding")
            f.write(k + "=" + val + "\n")


def safe_config(path: Path, model: str, provider: str, *, mcp_python: Path | None = None,
                skill_dirs: list[str] | None = None,
                extra_mcp: dict[str, dict] | None = None) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected Hermes generated config file missing")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(cfg, dict):
        raise ValueError("Unexpected Hermes config")
    current = dict(cfg.get("model") or {})
    current.update(default=model, provider=provider)
    cfg["model"] = current
    cfg["memory"] = {**(cfg.get("memory") or {}),
                     "memory_enabled": False, "user_profile_enabled": False}
    cfg["platform_toolsets"] = {"api_server": ["skills"]}
    if mcp_python is not None:
        cfg["platform_toolsets"] = {"api_server": ["skills", "mcp-weknora"]}
        cfg["mcp_servers"] = {
            "weknora": {
                "command": str(mcp_python),
                "args": [str(ROOT / "infrastructure/weknora/retrieval_mcp.py")],
                "env": {
                    "WEKNORA_BASE_URL": "${WEKNORA_BASE_URL}",
                    "WEKNORA_API_KEY": "${WEKNORA_API_KEY}",
                    "EAIO_WEKNORA_KB_ID": "${EAIO_WEKNORA_KB_ID}",
                },
                "tools": {
                    "include": ["hybrid_search"],
                    "resources": False,
                    "prompts": False,
                },
            }
        }
        if not skill_dirs or any(not (Path(directory) / "SKILL.md").is_file()
                                 for directory in skill_dirs):
            raise ValueError("Profile Skill directories must be explicitly approved and bundled")
        cfg["skills"] = {
            "external_dirs": skill_dirs,
            "project_discovery": False,
        }
        for name, setting in (extra_mcp or {}).items():
            if name not in ("enterprise-archive", "eao-ledger"):
                raise ValueError("Unsupported optional MCP target")
            if not isinstance(setting, dict) or not setting.get("tools", {}).get("include"):
                raise ValueError("Optional MCP must have bounded tool grants")
            cfg["mcp_servers"][name] = setting
            cfg["platform_toolsets"]["api_server"].append("mcp-" + name)
    elif extra_mcp:
        raise ValueError("Optional MCPs require scoped WeKnora Profile baseline")
    # For employee Profiles authorized to read Archive PDF bodies, expose the
    # *already-granted* tool schemas eagerly. Avoid a model round trip for each
    # tool_search/tool_describe operation. No tools or shares are newly granted.
    # Other employees and the control/default Profile retain Hermes defaults.
    archive_grant = ((extra_mcp or {}).get("enterprise-archive") or {}).get("tools", {}).get("include", [])
    if "archive_read_pdf_text" in archive_grant:
        tools = cfg.setdefault("tools", {})
        if not isinstance(tools, dict):
            raise ValueError("Hermes tools configuration must be a mapping")
        search = tools.setdefault("tool_search", {})
        if not isinstance(search, dict):
            raise ValueError("Hermes tool_search configuration must be a mapping")
        search["enabled"] = False
    # Only the trusted Profile API is exposed to Open WebUI.
    # Do not automatically grant terminal, coding or unapproved MCP tools.
    tmp = path.with_name(path.name + ".eaio-tmp")
    with tmp.open("x", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    tmp.replace(path)


def resolve_profile_bindings(profiles, settings, secrets_dir: Path):
    """Inspect every protected per-Profile binding before installation."""
    key_default = required(settings, "HERMES_CONTROL_API_KEY")
    if len(key_default) < 24:
        raise ValueError("Hermes control API key must be at least 24 characters")
    keys = [key_default]
    bindings = {}
    # Resolve every Profile and scoped WeKnora binding before installing Hermes.
    for profile in profiles:
        pid = profile["id"]
        key = required(settings, credential_prefix(pid) + "_API_KEY")
        if len(key) < 24:
            raise ValueError("Hermes Profile API key must be at least 24 characters: " + pid)
        keys.append(key)
        retrieval_file, kb_file = knowledge_paths(secrets_dir, pid)
        for file in (retrieval_file, kb_file):
            if file.is_symlink() or not file.is_file():
                raise ValueError("Profile scoped knowledge binding unavailable: " + pid)
            if stat.S_IMODE(file.stat().st_mode) & 0o077:
                raise ValueError("Profile knowledge binding must be owner-only: " + pid)
        token = retrieval_file.read_text(encoding="utf-8").strip()
        kb_id = kb_file.read_text(encoding="utf-8").strip()
        if len(token) < 12 or not re.fullmatch(r"[A-Za-z0-9-]{8,128}", kb_id):
            raise ValueError("Invalid scoped knowledge binding: " + pid)
        if pid == "general" and settings.get("WEKNORA_READ_API_KEY") and settings["WEKNORA_READ_API_KEY"] != token:
            raise ValueError("Conflicting General retrieval credentials")
        bindings[pid] = (key, token, kb_id)
    if len(keys) != len(set(keys)):
        raise ValueError("Control and employee Profile API keys must all be distinct")
    retrieval_keys = [item[1] for item in bindings.values()]
    if len(retrieval_keys) != len(set(retrieval_keys)):
        raise ValueError("Employee WeKnora retrieval keys must be distinct per Profile")
    return key_default, bindings


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--runtime-root", type=Path, default=Path("/opt/eao-distribution"))
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--start-gateway", action="store_true")
    ap.add_argument("--enterprise-data", action="store_true",
                    help="Explicitly bind authorized native Archive/Ledger MCPs on a fresh host")
    ap.add_argument("--archive-config", type=Path)
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Draft Ubuntu release: --qualification required")
    if not INDEX.is_file():
        raise ValueError("Must run from an exported EAO Distribution candidate")
    meta = json.loads(INDEX.read_text(encoding="utf-8"))
    if meta.get("production_install_authorized") is not False or meta.get("release_certification_status") != "draft":
        raise ValueError("Not an approved qualification candidate")
    expected = (re.search(r"(?ms)^  hermes:\s*\n(.*?)(?=^  \w|\Z)",
                          RELEASE.read_text(encoding="utf-8")) or [None, ""])[1]
    if COMMIT not in expected:
        raise ValueError("Hermes pin conflicts with Release Manifest")
    company_file = args.company.resolve(strict=True)
    if ROOT in company_file.parents:
        raise ValueError("Company Pack must be stored outside the repository")
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    if not isinstance(company, dict) or not isinstance(company.get("profiles"), list):
        raise ValueError("Company Pack must declare employee Profiles")
    selected_data = any((company.get("capabilities") or {}).get(name, {}).get("enabled") is True
                        for name in ("enterprise_archive", "eao_ledger"))
    if selected_data != args.enterprise_data:
        raise ValueError("Selected Enterprise Data capabilities require explicit --enterprise-data")
    if args.archive_config and not args.enterprise_data:
        raise ValueError("--archive-config requires --enterprise-data")
    profiles = validate_company_pack(
        company, ROOT,
        allowed_enabled=frozenset({"enterprise_archive", "eao_ledger"})
        if args.enterprise_data else frozenset())
    secrets_dir = args.secrets_dir.resolve(strict=True)
    settings = merge_optional_settings(
        protected_file(secrets_dir / "hermes.env"), secrets_dir,
        company, args.enterprise_data)
    optional_mcp = runtime_mcp_servers(
        company, secrets_dir=secrets_dir, settings=settings,
        archive_config=args.archive_config, probe_ledger=args.apply) if args.enterprise_data else {}
    key_default, bindings = resolve_profile_bindings(profiles, settings, secrets_dir)
    model = required(settings, "HERMES_MODEL_ID")
    provider = required(settings, "HERMES_MODEL_PROVIDER")
    # The Company Pack defines Desired State. Secret input may carry the
    # provider credential, but must not silently select a different model.
    desired = company.get("models", {}).get("hermes", {})
    role = (desired.get("role_tiers") or {}).get("MAIN")
    tier = (desired.get("model_tiers") or {}).get(role)
    if not isinstance(tier, dict):
        raise ValueError("Missing MAIN model tier in the Company Pack")
    if tier.get("model") != model or tier.get("provider") != provider:
        raise ValueError("Hermes model/provider conflicts with Company Pack desired state")
    network = company.get("core_network", {}).get("hermes", {}).get("shared_listener", {})
    if network.get("bind_host") not in (None, host := settings.get("API_SERVER_HOST")):
        raise ValueError("Hermes bind IP conflicts with Company Pack")
    if network.get("port") not in (None, int(settings.get("API_SERVER_PORT", "0"))):
        raise ValueError("Hermes port conflicts with Company Pack")
    provider_vars = {
        "openai-api": "OPENAI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
    }
    if provider not in provider_vars:
        raise ValueError(
            "This noninteractive candidate supports only explicit API-key providers; "
            "native OAuth/custom providers require a separately accepted auth adapter"
        )
    provider_key = required(settings, "HERMES_PROVIDER_API_KEY")
    if len(provider_key) < 16:
        raise ValueError("Missing authorized provider API credential")
    host = required(settings, "API_SERVER_HOST")
    port = required(settings, "API_SERVER_PORT")
    if not re.fullmatch(r"\d{2,5}", port) or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid API_SERVER_PORT")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("API_SERVER_HOST must be an explicit private IP address") from None
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise ValueError("Use an authorized private Docker bridge-accessible API_SERVER_HOST")
    if args.start_gateway and not args.apply:
        raise ValueError("--start-gateway requires --apply")
    home = (args.runtime_root / "hermes-home").resolve(strict=False)
    checkout = (args.runtime_root / "upstream/hermes-agent").resolve(strict=False)
    if home.exists() or checkout.exists():
        raise ValueError("Existing Hermes home/checkout detected: refuse overwrite")
    service_user = pwd.getpwuid(os.getuid()).pw_name
    if os.geteuid() == 0:
        raise ValueError("Run as the intended unprivileged service account, never root")
    print("HERMES_PLAN commit=" + COMMIT + " service_user=" + service_user +
          " profiles=" + ",".join(p["id"] for p in profiles) +
          " gateway_systemd=" + str(args.start_gateway) +
          " enterprise_data=" + str(args.enterprise_data))
    if not args.apply:
        return
    url = ("https://raw.githubusercontent.com/NousResearch/hermes-agent/" + COMMIT
           + "/scripts/install.sh")
    with urlopen(url, timeout=30) as r:
        installer = r.read(1_000_001)
    if not installer.startswith(b"#!/") or len(installer) > 1_000_000:
        raise ValueError("Unexpected upstream installer payload")
    env = dict(os.environ)
    env["HERMES_HOME"] = str(home)
    with tempfile.TemporaryDirectory(prefix="eao-hermes-") as folder:
        entry = Path(folder) / "install.sh"
        entry.write_bytes(installer)
        subprocess_checked(["bash", str(entry), "--commit", COMMIT, "--dir",
            str(checkout), "--hermes-home", str(home), "--skip-setup",
            "--skip-browser", "--skip-computer-use"], env=env)
    actual = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                                      text=True).strip()
    if actual != COMMIT:
        raise ValueError("Hermes source commit mismatch after official install")
    hermes = checkout / ".hermes/bin/hermes"
    if not hermes.is_file():
        raise ValueError("Official Hermes launcher not installed")
    # Official installer creates default .env; replace only on this fresh,
    # dedicated home after proving it is the expected newly installed tree.
    default = home / ".env"
    if not default.is_file() or default.is_symlink():
        raise ValueError("Hermes default env file was not created")
    default.unlink()
    atomic_secrets(default, {"API_SERVER_ENABLED": "true",
        "API_SERVER_KEY": key_default, "API_SERVER_HOST": host,
        "API_SERVER_PORT": port, "HERMES_CODEX_EVENT_STALE_TIMEOUT_SECONDS": "120"})
    safe_config(home / "config.yaml", model, provider)
    runtime_python = checkout / ".hermes/bin/python"
    if not runtime_python.is_file():
        raise ValueError("Pinned Hermes runtime Python unavailable for WeKnora MCP")
    for profile in profiles:
        pid = profile["id"]
        subprocess_checked([str(hermes), "profile", "create", pid, "--no-skills"], env=env)
        target = home / "profiles" / pid
        # Official Hermes creates a placeholder .env for every new Profile.
        profile_env = target / ".env"
        if not profile_env.is_file() or profile_env.is_symlink():
            raise ValueError("Hermes did not create expected Profile credential placeholder")
        profile_env.unlink()
        key, token, kb_id = bindings[pid]
        atomic_secrets(profile_env, {"API_SERVER_KEY": key,
            provider_vars[provider]: provider_key,
            "EAIO_WEKNORA_KB_ID": kb_id,
            "WEKNORA_BASE_URL": required(settings, "WEKNORA_BASE_URL"),
            "WEKNORA_API_KEY": token})
        safe_config(target / "config.yaml", model, provider, mcp_python=runtime_python,
                    skill_dirs=profile_skill_dirs(profile, ROOT),
                    extra_mcp=optional_mcp.get(pid, {}))
        soul = ROOT / profile["template"]
        dest = target / "SOUL.md"
        if dest.is_symlink():
            raise ValueError("Unexpected Hermes Profile SOUL symlink")
        if dest.exists():
            dest.unlink()
        shutil.copyfile(soul, dest)
    if args.start_gateway:
        subprocess_checked([str(hermes), "gateway", "install", "--system",
            "--run-as-user", service_user, "--if-missing", "--start-now"], env=env)
    print("HERMES_PINNED_PROFILES_CONFIGURED count=" + str(len(profiles)) +
          "; EACH_PROFILE_E2E_ACCEPTANCE_NOT_PROVEN")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("BLOCKED:", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
