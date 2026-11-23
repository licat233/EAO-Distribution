"""Scoped optional Enterprise Data MCP bindings for a FRESH Hermes Distribution home.

Only generates native Hermes profile configs. It does not install DB, create NAS
mounts, import data or enable File Delivery. Tool selections are fail-closed.
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import stat
import sqlite3
from urllib.parse import unquote, urlsplit
from pathlib import Path

from eao_profile_contracts import validate_company_pack

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eao_enterprise_data_plan", ROOT / "scripts/eao-enterprise-data-plan.py")
plan = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(plan)

ARCHIVE_TOOLS = frozenset({
    "archive_visible_shares", "archive_search", "archive_list_directory",
    "archive_get_metadata", "archive_read_pdf_text", "archive_refresh_path",
})
LEDGER_TOOLS = frozenset({
    "ledger_search_content", "ledger_get_content",
    "ledger_record_content", "ledger_update_content_status",
})


def _protected(path: Path, *, executable: bool = False) -> Path:
    # A Python venv/bin/python is commonly a symlink to its base interpreter.
    # Symlinks remain forbidden for secrets, but an explicit executable venv
    # path may resolve to a trusted installed interpreter outside the source tree.
    if (not path.is_absolute() or not path.is_file()
            or ROOT in path.resolve().parents or ROOT in path.parents
            or (not executable and path.is_symlink())):
        raise ValueError("Optional MCP runtime input must be external regular file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if executable:
        if not mode & 0o111:
            raise ValueError("Optional MCP Python is not executable")
    elif mode & 0o077:
        raise ValueError("Optional MCP secret/data configuration not owner-only")
    return path


def _runtime_python(settings: dict, key: str) -> str:
    value = settings.get(key)
    if not isinstance(value, str) or not value.startswith("/"):
        raise ValueError("Explicit isolated MCP Python required: " + key)
    return str(_protected(Path(value), executable=True))


def _profile_grants(capability: dict, profile: str, allow: frozenset[str],
                    label: str) -> list[str]:
    grants = capability.get("tool_grants")
    if not isinstance(grants, dict):
        raise ValueError(label + " requires per-Profile tool_grants")
    # Reject unknown target Profile at the caller level as well.
    actual = grants.get(profile)
    if (not isinstance(actual, list) or not actual
            or len(actual) != len(set(actual))
            or any(not isinstance(t, str) or t not in allow for t in actual)):
        raise ValueError(label + " tool_grants are not bounded: " + profile)
    return actual


LEDGER_PROBE_CODE = """\
import os
from pathlib import Path
import psycopg

dsn = Path(os.environ["EAIO_LEDGER_DSN_FILE"]).read_text().strip()
with psycopg.connect(dsn, connect_timeout=4) as db:
    with db.cursor() as cur:
        cur.execute("SELECT current_database(), current_user")
        if cur.fetchone() != (
            os.environ["EAIO_LEDGER_EXPECT_DB"], os.environ["EAIO_LEDGER_EXPECT_ROLE"]
        ):
            raise RuntimeError("Ledger database or role identity mismatch")
        cur.execute("SELECT to_regclass('ledger.ledger_events'), to_regclass('ledger.content_index')")
        if not all(cur.fetchone()):
            raise RuntimeError("Ledger tables missing")
        cur.execute(
            "SELECT "
            "has_schema_privilege(current_user, 'ledger', 'USAGE'), "
            "has_table_privilege(current_user, 'ledger.ledger_events', 'SELECT'), "
            "has_table_privilege(current_user, 'ledger.ledger_events', 'INSERT'), "
            "has_table_privilege(current_user, 'ledger.content_index', 'SELECT'), "
            "has_table_privilege(current_user, 'ledger.content_index', 'INSERT'), "
            "has_table_privilege(current_user, 'ledger.content_index', 'UPDATE'), "
            "has_table_privilege(current_user, 'ledger.ledger_events', 'UPDATE'), "
            "has_table_privilege(current_user, 'ledger.content_index', 'DELETE')"
        )
        grants = cur.fetchone()
        if not all(grants[:6]) or any(grants[6:]):
            raise RuntimeError("Ledger grants mismatch")
        cur.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication "
            "FROM pg_roles WHERE rolname = current_user"
        )
        elevated = cur.fetchone()
        if elevated is None or any(elevated):
            raise RuntimeError("Ledger runtime role has privileged account attributes")
        cur.execute(
            "SELECT has_schema_privilege(current_user, 'ledger', 'CREATE'), "
            "has_database_privilege(current_database(), 'CREATE')"
        )
        if any(cur.fetchone()):
            raise RuntimeError("Ledger runtime role has DDL privileges")
"""


def verify_ledger_runtime_access(python: str, dsn_file: Path,
                                 database: str, role: str) -> None:
    """Read-only schema and privilege check before an employee MCP is enabled.

    No credential is interpolated into code, process arguments or logs.
    """
    env = {
        "EAIO_LEDGER_DSN_FILE": str(dsn_file),
        "EAIO_LEDGER_EXPECT_DB": database,
        "EAIO_LEDGER_EXPECT_ROLE": role,
    }
    subprocess.run(
        [python, "-c", LEDGER_PROBE_CODE],
        env={**os.environ, **env}, check=True, timeout=12, capture_output=True
    )


def runtime_mcp_servers(company: dict, *, secrets_dir: Path, settings: dict,
                        archive_config: Path | None = None,
                        probe_ledger: bool = False) -> dict[str, dict]:
    """Validate optional runtime inputs and return only declared Profile MCPs."""
    profiles = validate_company_pack(
        company, ROOT, allowed_enabled=plan.ALLOWED_ENABLED_CAPS)
    selected = {p["id"]: p for p in profiles}
    caps = company["capabilities"]
    active = {name for name in ("enterprise_archive", "eao_ledger")
              if caps.get(name, {}).get("enabled") is True}
    if not active:
        return {pid: {} for pid in selected}
    # Existing read-only Company Pack plan validates per-company scope, share map,
    # symbolic DSN, and permitted profile groups before any runtime attachment.
    plan.enterprise_data_plan(company, archive_config=archive_config)

    for key, name in (("enterprise_archive", "enterprise-archive"),
                      ("eao_ledger", "eao-ledger")):
        if key not in active:
            continue
        spec_cap = caps[key]
        declared = set(spec_cap["allowed_profiles"])
        grants = spec_cap.get("tool_grants")
        if not isinstance(grants, dict) or set(grants) != declared:
            raise ValueError("MCP tool grants must exactly match permitted Profiles: " + name)
        for pid in declared:
            requested = company["mcp_control_plane"]["profile_allowlists"][pid]
            if name not in requested:
                raise ValueError("Enabled MCP missing explicit Profile allowlist: " + pid)
            _profile_grants(spec_cap, pid, ARCHIVE_TOOLS if key == "enterprise_archive"
                            else LEDGER_TOOLS, name)
        for pid in selected:
            if pid not in declared and name in company["mcp_control_plane"]["profile_allowlists"][pid]:
                raise ValueError("Unpermitted Profile attempted to inherit MCP: " + pid)

    archive_binary = ledger_binary = None
    archive_db = None
    ledger_dsn = None
    if "enterprise_archive" in active:
        archive_binary = _runtime_python(settings, "EAIO_ARCHIVE_PYTHON")
        archive_db = Path(caps["enterprise_archive"]["catalog_path"])
        # Requiring a real indexed Catalog prevents an empty/new database from
        # being mistaken for an operational NAS file map.
        if (not archive_db.is_absolute() or archive_db.is_symlink()
                or not archive_db.is_file() or ROOT in archive_db.resolve().parents):
            raise ValueError("Existing company Catalog SQLite required")
        _protected(archive_config)
        try:
            with sqlite3.connect("file:" + str(archive_db) + "?mode=ro", uri=True) as db:
                version = db.execute(
                    "SELECT value FROM catalog_meta WHERE key='schema_version'").fetchone()
                has_files = db.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='files'").fetchone()
                if version != ("1",) or has_files != (1,):
                    raise ValueError("Existing company Archive Catalog schema mismatch")
        except sqlite3.Error as exc:
            raise ValueError("Existing company Archive Catalog is not readable/initialized") from exc
    if "eao_ledger" in active:
        ledger_binary = _runtime_python(settings, "EAIO_LEDGER_PYTHON")
        ledger_dsn = _protected(secrets_dir / "ledger-dsn")
        if settings.get("EAIO_LEDGER_DSN_REF") != caps["eao_ledger"]["dsn_ref"]:
            raise ValueError("Protected Ledger DSN reference mismatch")
        dsn_value = ledger_dsn.read_text(encoding="utf-8").strip()
        if not dsn_value:
            raise ValueError("Protected Ledger DSN is empty")
        parts = urlsplit(dsn_value)
        expected_name = caps["eao_ledger"]["database_name"]
        if (parts.scheme not in ("postgres", "postgresql")
                or not parts.hostname or not parts.path.startswith("/")
                or unquote(parts.path[1:]) != expected_name):
            raise ValueError("Ledger DSN database target differs from isolated Company Pack")
        if probe_ledger:
            try:
                verify_ledger_runtime_access(
                    ledger_binary, ledger_dsn, expected_name, unquote(parts.username or ""))
            except (subprocess.SubprocessError, OSError, AssertionError) as exc:
                raise ValueError("Ledger DB schema/permissions readiness check failed") from None

    bindings = {pid: {} for pid in selected}
    for pid, profile in selected.items():
        if "enterprise_archive" in active and pid in caps["enterprise_archive"]["allowed_profiles"]:
            bindings[pid]["enterprise-archive"] = {
                "command": archive_binary,
                "args": [str(ROOT / "infrastructure/enterprise-archive/mcp_server.py")],
                "env": {
                    "EAIO_ARCHIVE_DB": str(archive_db),
                    "EAIO_ARCHIVE_CONFIG_FILE": str(archive_config),
                    "EAIO_ARCHIVE_PROFILE": pid,
                },
                "tools": {"include": _profile_grants(
                    caps["enterprise_archive"], pid, ARCHIVE_TOOLS, "Archive"),
                    "resources": False, "prompts": False},
            }
        if "eao_ledger" in active and pid in caps["eao_ledger"]["allowed_profiles"]:
            bindings[pid]["eao-ledger"] = {
                # Never grant employee Hermes a Docker socket just to call Ledger.
                "command": ledger_binary,
                "args": [str(ROOT / "infrastructure/ledger/adapter.py")],
                "env": {
                    "EAIO_LEDGER_DSN_FILE": str(ledger_dsn),
                    "EAIO_LEDGER_ACTOR_PROFILE": pid,
                },
                "tools": {"include": _profile_grants(
                    caps["eao_ledger"], pid, LEDGER_TOOLS, "Ledger"),
                    "resources": False, "prompts": False},
            }
    return bindings
