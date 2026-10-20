#!/usr/bin/env python3
"""Draft-only, bounded Archive/Ledger prerequisites with durable step journal.

Orchestrates existing bounded installers. No rollback of a PostgreSQL creation
or NAS scan: ambiguous interrupted steps stop for operator review. Never run
on production. Neither this script nor journal stores credential values.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(relative: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / relative)
    obj = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(obj)
    return obj


plan = load("eao-enterprise-data-plan.py", "optional_plan")
venv = load("eao-mcp-runtime-install.py", "optional_venv")
ledger = load("eao-ledger-bootstrap.py", "optional_ledger")
catalog = load("eao-archive-catalog-init.py", "optional_catalog")
from eao_enterprise_data_runtime import verify_ledger_runtime_access

JOURNAL_NAME = "optional-capability-bootstrap.json"
ENV_NAME = "enterprise-capabilities.env"
ROOT_FIELDS = ("EAIO_ARCHIVE_PYTHON", "EAIO_LEDGER_PYTHON", "EAIO_LEDGER_DSN_REF")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def draft_artifact() -> dict:
    identity_file = ROOT / "EAO-DISTRIBUTION.json"
    if not identity_file.is_file():
        raise ValueError("Published draft candidate artifact required")
    identity = json.loads(identity_file.read_text(encoding="utf-8"))
    if (identity.get("production_install_authorized") is not False
            or identity.get("release_certification_status") != "draft"):
        raise ValueError("Optional bootstrap not permitted on production releases")
    for relative in (
        "infrastructure/ledger/schema.sql",
        "infrastructure/ledger/requirements.txt",
        "infrastructure/enterprise-archive/requirements.txt",
    ):
        if (identity.get("files") or {}).get(relative) != sha256(ROOT / relative):
            raise ValueError("Optional installer inputs do not match sealed artifact")
    return identity


def verify_private_root(directory: Path) -> Path:
    venv.protected_directory(directory)
    return directory


def steps_for(company: dict) -> list[str]:
    caps = company["capabilities"]
    selected = []
    if caps.get("enterprise_archive", {}).get("enabled") is True:
        selected.extend(["archive-venv", "archive-catalog"])
    if caps.get("eao_ledger", {}).get("enabled") is True:
        selected.extend(["ledger-venv", "ledger-database", "ledger-readiness"])
    if not selected:
        raise ValueError("No Archive/Ledger capabilities to bootstrap")
    return selected + ["hermes-env"]


def protected_file(path: Path) -> Path:
    return plan.external_regular_file(path, protected=True)


def selected_env(company: dict, runtime_root: Path) -> dict[str, str]:
    caps = company["capabilities"]
    values = {}
    if caps.get("enterprise_archive", {}).get("enabled") is True:
        values["EAIO_ARCHIVE_PYTHON"] = str(runtime_root / "mcp-archive/bin/python")
    if caps.get("eao_ledger", {}).get("enabled") is True:
        values["EAIO_LEDGER_PYTHON"] = str(runtime_root / "mcp-ledger/bin/python")
        values["EAIO_LEDGER_DSN_REF"] = caps["eao_ledger"]["dsn_ref"]
    if set(values) - set(ROOT_FIELDS):
        raise ValueError("Unknown optional runtime setting")
    return values


def safe_state_file(root: Path) -> Path:
    journal = root / JOURNAL_NAME
    if journal.is_symlink() or (journal.exists() and
            (not journal.is_file() or stat.S_IMODE(journal.stat().st_mode) & 0o077)):
        raise ValueError("Unsafe prior optional bootstrap state")
    return journal


def read_state(path: Path) -> dict:
    state = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not isinstance(state.get("steps"), dict)):
        raise ValueError("Corrupt optional bootstrap journal")
    if any(value not in ("completed", "started") for value in state["steps"].values()):
        raise ValueError("Unrecognized optional bootstrap journal state")
    return state


def write_state(path: Path, value: dict) -> None:
    if path.is_symlink():
        raise ValueError("Refuse journal symlink")
    descriptor, temporary = tempfile.mkstemp(prefix=".eao-journal-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(value, handle, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        parent_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def exclusive_state(root: Path):
    lock_path = root / "optional-capability-bootstrap.lock"
    if lock_path.is_symlink():
        raise ValueError("Refuse bootstrap lock symlink")
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.fstat(descriptor).st_mode & 0o077:
            raise ValueError("Unsafe bootstrap lock permissions")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def reconcile_env(path: Path, entries: dict[str, str], *, apply: bool) -> None:
    wanted = "".join(key + "=" + entries[key] + "\n" for key in sorted(entries))
    if path.is_symlink():
        raise ValueError("Refuse optional environment symlink")
    if path.exists():
        protected_file(path)
        if path.read_text(encoding="utf-8") != wanted:
            raise ValueError("Existing optional runtime environment differs; manual review")
        return
    if not apply:
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(wanted)
        out.flush()
        os.fsync(out.fileno())


def context(company_file: Path, *, secrets_dir: Path, runtime_root: Path,
            wheelhouse: Path, inventory: Path, archive_config: Path | None,
            admin_dsn: Path | None) -> dict:
    artifact = draft_artifact()
    protected_file(company_file)
    venv.protected_directory(secrets_dir)
    verify_private_root(runtime_root)
    company = yaml.safe_load(company_file.read_text(encoding="utf-8"))
    plan.enterprise_data_plan(company, archive_config=archive_config)
    selected = steps_for(company)
    # The inventory and all wheels are verified before any filesystem or DB change.
    venv.verified_wheelhouse(wheelhouse, inventory)
    if "ledger-venv" in selected:
        if admin_dsn is None:
            raise ValueError("Ledger requires protected migration/admin DSN")
        ledger.qualified_inputs(company, secrets_dir / "ledger-dsn", admin_dsn)
    if "archive-catalog" in selected and archive_config is None:
        raise ValueError("Archive requires protected share map")
    if (archive_config is not None and
            "archive-catalog" not in selected):
        raise ValueError("Unexpected Archive map for disabled capability")
    identity = {
        "company_sha256": sha256(company_file),
        "inventory_sha256": sha256(inventory),
        "source_commit": artifact.get("export_source_commit"),
        "steps_selected": selected,
    }
    return {"company": company, "steps": selected, "identity": identity,
            "credentials": secrets_dir, "runtime": runtime_root,
            "wheels": wheelhouse, "inventory": inventory,
            "archive_config": archive_config, "admin_dsn": admin_dsn}


def verify_completed_step(step: str, ctx: dict) -> None:
    root, company, credentials = ctx["runtime"], ctx["company"], ctx["credentials"]
    if step in ("archive-venv", "ledger-venv"):
        component = step.split("-")[0]
        interpreter = root / ("mcp-" + component) / "bin/python"
        if not interpreter.is_file():
            raise ValueError("Previously completed Python environment missing")
        import subprocess
        check = ("from mcp.server import MCPServer; import pypdf" if component == "archive"
                 else "from mcp.server import MCPServer; import psycopg")
        subprocess.run([str(interpreter), "-c", check], check=True,
                       capture_output=True, timeout=15)
    elif step == "archive-catalog":
        catalog.verify_existing_catalog(
            Path(company["capabilities"]["enterprise_archive"]["catalog_path"]))
    elif step in ("ledger-database", "ledger-readiness"):
        from urllib.parse import unquote, urlsplit
        dsn = credentials / "ledger-dsn"
        role = unquote(urlsplit(dsn.read_text(encoding="utf-8").strip()).username or "")
        verify_ledger_runtime_access(
            str(root / "mcp-ledger/bin/python"), dsn,
            company["capabilities"]["eao_ledger"]["database_name"], role)
    elif step == "hermes-env":
        env_path = credentials / ENV_NAME
        if not env_path.is_file():
            raise ValueError("Completed Hermes capability environment is missing")
        reconcile_env(env_path, selected_env(company, root), apply=False)
    else:
        raise ValueError("Unknown completed step")


def run_step(step: str, ctx: dict, *, create_new_ledger: bool) -> None:
    root, company, credentials = ctx["runtime"], ctx["company"], ctx["credentials"]
    if step in ("archive-venv", "ledger-venv"):
        component = step.split("-")[0]
        venv.install(component, runtime_root=root, wheelhouse=ctx["wheels"],
                     inventory=ctx["inventory"], apply=True)
    elif step == "archive-catalog":
        catalog.setup(company, archive_config=ctx["archive_config"], apply=True)
    elif step == "ledger-database":
        if not create_new_ledger:
            raise ValueError("Creating a new Ledger DB requires --create-new-ledger")
        ledger.execute(company, runtime_dsn=credentials / "ledger-dsn",
                       admin_dsn=ctx["admin_dsn"], apply=True)
    elif step == "ledger-readiness":
        verify_completed_step("ledger-database", ctx)
    elif step == "hermes-env":
        reconcile_env(credentials / ENV_NAME, selected_env(company, root), apply=True)
    else:
        raise ValueError("Unknown optional bootstrap step")


def prepare(ctx: dict, *, apply: bool = False, resume: bool = False,
            create_new_ledger: bool = False) -> dict:
    state_path = safe_state_file(ctx["runtime"])
    sequence = ctx["steps"]
    if not apply:
        return {"status": "PLAN_ONLY_NO_MUTATION", "steps": sequence,
                "resume_required": state_path.exists(),
                "production_install_authorized": False}
    if os.geteuid() == 0:
        raise ValueError("Optional employee bootstrap must not run as root")
    if "ledger-database" in sequence and not create_new_ledger:
        # This must be checked *before* creating the journal or changing any
        # dependency. Recovered done steps still require explicit approval.
        raise ValueError("Explicit --create-new-ledger required for selected Ledger")
    with exclusive_state(ctx["runtime"]):
        if state_path.exists():
            if not resume:
                raise ValueError("Existing bootstrap journal requires explicit --resume")
            state = read_state(state_path)
            if state.get("identity") != ctx["identity"]:
                raise ValueError("Company/artifact/wheelhouse identity changed; do not resume")
        else:
            if resume:
                raise ValueError("No interrupted bootstrap journal to resume")
            state = {"schema_version": 1, "identity": ctx["identity"], "steps": {}}
            write_state(state_path, state)

        for step in sequence:
            recorded = state["steps"].get(step)
            if recorded == "started":
                raise ValueError("Interrupted step requires operator reconciliation: " + step)
            if recorded == "completed":
                verify_completed_step(step, ctx)
                continue
            state["steps"][step] = "started"
            write_state(state_path, state)
            # Crash/exception leaves 'started': never auto-retry unknown DB
            # mutations, catalog enumeration or half-created dependencies.
            run_step(step, ctx, create_new_ledger=create_new_ledger)
            verify_completed_step(step, ctx)
            state["steps"][step] = "completed"
            write_state(state_path, state)
    return {"status": "PREREQUISITES_CONFIGURED_EMPLOYEE_E2E_PENDING",
            "completed_steps": sequence, "production_install_authorized": False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qualification", action="store_true")
    ap.add_argument("--company", required=True, type=Path)
    ap.add_argument("--secrets-dir", required=True, type=Path)
    ap.add_argument("--runtime-root", required=True, type=Path)
    ap.add_argument("--wheelhouse", required=True, type=Path)
    ap.add_argument("--inventory", required=True, type=Path)
    ap.add_argument("--archive-config", type=Path)
    ap.add_argument("--admin-dsn", type=Path)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--create-new-ledger", action="store_true")
    args = ap.parse_args()
    if not args.qualification:
        raise ValueError("Draft, explicit qualification lane only")
    ctx = context(args.company, secrets_dir=args.secrets_dir,
                  runtime_root=args.runtime_root, wheelhouse=args.wheelhouse,
                  inventory=args.inventory, archive_config=args.archive_config,
                  admin_dsn=args.admin_dsn)
    result = prepare(ctx, apply=args.apply, resume=args.resume,
                     create_new_ledger=args.create_new_ledger)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # PostgreSQL and package installers may include DSNs in exception text.
        # Expose only the error class; the owner-only stage journal identifies
        # the interrupted operation for the authorized site administrator.
        print("BLOCKED: " + type(exc).__name__ +
              "; inspect owner-only optional bootstrap journal", file=sys.stderr)
        sys.exit(2)
