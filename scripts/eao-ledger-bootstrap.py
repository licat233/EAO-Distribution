#!/usr/bin/env python3
"""Non-destructive PostgreSQL Ledger v1 bootstrap for an isolated company DB.

Only the explicitly authorized draft qualification path can mutate a database.
Inputs are owner-only external files. No superuser credentials are handed to
employee Hermes profiles. No drop, overwrite, implicit adoption or migration
of an existing unknown database.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import stat
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit, quote

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eao_data_plan", ROOT / "scripts/eao-enterprise-data-plan.py")
plan = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(plan)

ROLE_ID = re.compile(r"[a-z][a-z0-9_]{2,62}\Z")
SCHEMA_FILE = ROOT / "infrastructure/ledger/schema.sql"


def local_postgres_url(file: Path, database: str, *, require_app: bool = False):
    plan.external_regular_file(file, protected=True)
    value = file.read_text(encoding="utf-8").strip()
    url = urlsplit(value)
    if (url.scheme not in ("postgresql", "postgres")
            or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is None or not url.password
            or not url.path.startswith("/") or unquote(url.path[1:]) != database
            or url.fragment or url.query or (url.port is not None and not 1 <= url.port <= 65535)):
        raise ValueError("Ledger PostgreSQL URL must target the exact local database")
    role = unquote(url.username)
    if not ROLE_ID.fullmatch(role):
        raise ValueError("Invalid isolated PostgreSQL role")
    if require_app and not role.startswith("eao_"):
        raise ValueError("Ledger runtime account must use a dedicated eao_ role")
    return value, role, unquote(url.password), url.hostname, url.port or 5432


def qualified_inputs(company: dict, runtime_dsn_file: Path, admin_dsn_file: Path) -> dict:
    profiles = plan.validate_company_pack(
        company, ROOT, allowed_enabled=plan.ALLOWED_ENABLED_CAPS)
    cap = (company.get("capabilities") or {}).get("eao_ledger") or {}
    if cap.get("enabled") is not True:
        raise ValueError("Ledger not selected by this Company Pack")
    plan.ledger_plan(cap, {p["id"] for p in profiles}, company["company"]["id"])
    name = cap["database_name"]
    if not ROLE_ID.fullmatch(name):
        raise ValueError("Unsafe Ledger database identifier")
    runtime, app_role, app_password, host, port = local_postgres_url(
        runtime_dsn_file, name, require_app=True)
    admin, owner, _, admin_host, admin_port = local_postgres_url(
        admin_dsn_file, "postgres")
    if (app_role == owner or (host, port) != (admin_host, admin_port)):
        raise ValueError("App and admin PostgreSQL principals/endpoints must be distinct")
    if app_role == name:
        raise ValueError("Ledger role must differ from its database name")
    return {"database": name, "role": app_role, "owner": owner,
            "app_password": app_password, "admin_dsn": admin,
            "runtime_dsn": runtime, "host": host, "port": port}


def quoted_ident(value: str) -> str:
    """Strict PostgreSQL identifier for qualified database/role names."""
    if not ROLE_ID.fullmatch(value):
        raise ValueError("Unsafe PostgreSQL identifier")
    return '"' + value + '"'


def schema_sha256() -> str:
    data = SCHEMA_FILE.read_bytes()
    if b"CREATE TABLE IF NOT EXISTS ledger.ledger_events" not in data or len(data) < 1000:
        raise ValueError("Unexpected Ledger schema revision")
    return hashlib.sha256(data).hexdigest()


def create_statements(*, database: str, role: str, owner: str) -> list[str]:
    # PostgreSQL DDL identifiers are never interpolated without allowlist checks.
    return [
        "CREATE ROLE " + quoted_ident(role) +
        " LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION",
        "CREATE DATABASE " + quoted_ident(database) + " OWNER " + quoted_ident(owner),
        "REVOKE ALL ON DATABASE " + quoted_ident(database) + " FROM PUBLIC",
        "GRANT CONNECT ON DATABASE " + quoted_ident(database) + " TO " + quoted_ident(role),
    ]


def grant_statements(role: str) -> list[str]:
    r = quoted_ident(role)
    return [
        "REVOKE ALL ON SCHEMA ledger FROM PUBLIC",
        "GRANT USAGE ON SCHEMA ledger TO " + r,
        "REVOKE ALL ON ALL TABLES IN SCHEMA ledger FROM PUBLIC",
        "GRANT SELECT, INSERT ON ledger.ledger_events TO " + r,
        "GRANT SELECT, INSERT, UPDATE ON ledger.content_index TO " + r,
    ]


def connect_kwargs(dsn: str):
    return {"conninfo": dsn, "connect_timeout": 5}


def _fetch_cluster_state(cursor, database: str, role: str):
    cursor.execute("SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication "
                   "FROM pg_roles WHERE rolname = %s", (role,))
    found_role = cursor.fetchone()
    cursor.execute("SELECT datname, pg_get_userbyid(datdba) "
                   "FROM pg_database WHERE datname = %s", (database,))
    found_database = cursor.fetchone()
    return found_role, found_database


def apply_new_company_database(inputs: dict) -> dict:
    """Only creates an entirely absent database and role; never edits preexisting."""
    try:
        import psycopg
        from psycopg import sql
    except ImportError as e:
        raise ValueError("Approved psycopg dependency runtime not installed") from e
    name, role, owner = inputs["database"], inputs["role"], inputs["owner"]
    with psycopg.connect(**connect_kwargs(inputs["admin_dsn"]), autocommit=True) as cluster:
        with cluster.cursor() as cur:
            found_role, found_database = _fetch_cluster_state(cur, name, role)
            if found_role or found_database:
                raise ValueError("Existing Ledger role/database requires manual ownership review")
            cur.execute("SELECT current_user")
            identity = cur.fetchone()
            if identity != (owner,):
                raise ValueError("Administrator database identity mismatch")
            # Never pass passwords through a shell or CLI process list.
            cur.execute(sql.SQL(
                "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}"
            ).format(sql.Identifier(role), sql.Literal(inputs["app_password"])))
            try:
                cur.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(name), sql.Identifier(owner)))
            except BaseException:
                # Role creation is transactional, DB creation isn't. Defer manual
                # recovery rather than deleting a possibly modified DB/role.
                raise ValueError("Database creation failed; partial role may need manual recovery") from None
            cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(name)))
            cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(name), sql.Identifier(role)))
    # Explicit schema.sql has BEGIN/COMMIT. Run as the migration admin only.
    parts = urlsplit(inputs["admin_dsn"])
    database_dsn = urlunsplit(
        (parts.scheme, parts.netloc, "/" + quote(name, safe=""), parts.query, ""))
    with psycopg.connect(**connect_kwargs(database_dsn), autocommit=True) as db:
        with db.cursor() as cur:
            cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"), prepare=False)
            # Permissions change atomically; the schema migration itself
            # already owns the explicit BEGIN/COMMIT in schema.sql.
            with db.transaction():
                for statement in grant_statements(role):
                    cur.execute(statement)
            cur.execute("SELECT to_regclass('ledger.ledger_events'), "
                        "to_regclass('ledger.content_index')")
            exists = cur.fetchone()
            if any(x is None for x in exists):
                raise ValueError("Ledger expected tables missing after schema install")
    return {"status": "LEDGER_DB_CREATED_SCHEMA_AND_ACL_CONFIGURED",
            "database": name, "role": role,
            "schema_sha256": schema_sha256(),
            "mcp_employee_access_accepted": False}


def execute(company: dict, *, runtime_dsn: Path, admin_dsn: Path,
            apply: bool = False) -> dict:
    inputs = qualified_inputs(company, runtime_dsn, admin_dsn)
    if not apply:
        return {"status": "PLAN_ONLY_NO_DB_CONNECTION", "database": inputs["database"],
                "role": inputs["role"], "schema_sha256": schema_sha256(),
                "never_overwrite_existing": True}
    return apply_new_company_database(inputs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--runtime-dsn-file", required=True, type=Path)
    ap.add_argument("--admin-dsn-file", required=True, type=Path)
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--create-new-database", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Ledger database bootstrap requires isolated draft qualification")
    if args.apply and not args.create_new_database:
        raise ValueError("Explicit --create-new-database required for database creation")
    marker = ROOT / "EAO-DISTRIBUTION.json"
    if not marker.is_file():
        raise ValueError("Exported nonproduction artifact required")
    manifest = json.loads(marker.read_text(encoding="utf-8"))
    if (manifest.get("production_install_authorized") is not False
            or manifest.get("release_certification_status") != "draft"):
        raise ValueError("Certified production Ledger installer unavailable")
    if (manifest.get("files") or {}).get("infrastructure/ledger/schema.sql") != schema_sha256():
        raise ValueError("Ledger schema is not the sealed draft artifact revision")
    company_file = plan.external_regular_file(args.company, protected=True)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    print(json.dumps(execute(company, runtime_dsn=args.runtime_dsn_file,
                             admin_dsn=args.admin_dsn_file, apply=args.apply),
                     sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Database server errors can include credentials or connection strings.
        # Detailed evidence remains in restricted local operator logs, not stderr.
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
