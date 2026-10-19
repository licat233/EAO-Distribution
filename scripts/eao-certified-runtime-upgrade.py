#!/usr/bin/env python3
"""EAO certified component upgrade bridge; delegates data backup to Upgrade Manager.

Never applies draft releases or unpinned targets. Deployments must configure
EAIO_* runtime paths for the existing manager. This is NOT a new migration
engine. Hermes Gateway mutation stays behind the Maintainer MCP approval gate.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infrastructure/upgrade-manager"))
import release_pins

ALLOWED = {"weknora", "open_webui", "hermes"}
PROG = {
    "weknora": ROOT / "scripts/eao-weknora-upgrade",
    "open_webui": ROOT / "scripts/eao-openwebui-upgrade",
    "hermes": ROOT / "scripts/eao-hermes-upgrade",
}


def guarded_folder(root: Path) -> Path:
    if root.is_symlink() or not root.is_dir() or stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise ValueError("Protected upgrade state directory must exist with mode 0700")
    return root.resolve(strict=True)


def save_receipt(path: Path, report: dict) -> None:
    if path.is_symlink():
        raise ValueError("Receipt symlinks prohibited")
    temp = path.parent / ("." + uuid.uuid4().hex)
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(report, f, sort_keys=True, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def load_receipt(root: Path, path: Path) -> dict:
    path = path.resolve(strict=True)
    if path.parent != root or not path.is_file():
        raise ValueError("Receipt must belong to protected state directory")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Receipt is not protected")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("Invalid upgrade receipt")
    return obj


def manager(component: str, args: list[str], env: dict) -> dict:
    cli = PROG[component]
    if not cli.is_file():
        raise ValueError("Release-pinned Upgrade Manager component unavailable")
    p = subprocess.run([str(cli), *args], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, timeout=3600)
    if p.returncode != 0:
        raise ValueError(f"Existing Upgrade Manager {component} failed ({p.returncode})")
    try:
        result = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("Upgrade Manager response is not JSON") from exc
    if not isinstance(result, dict):
        raise ValueError("Unexpected Upgrade Manager result")
    return result


def cli_args(component: str, command: str, target: dict, *, backup_id="") -> list[str]:
    version = target["version"]
    if command == "prepare":
        return ["prepare", "--target-commit", target["commit"]] if component == "hermes" else [
            "prepare", "--target", version]
    if command == "verify":
        return ["verify", "--expected-commit", target["commit"]] if component == "hermes" else [
            "verify", "--target", version]
    if command == "apply":
        if component == "hermes":
            raise ValueError("Hermes apply requires existing detached MCP approval gate")
        return ["apply", "--target", version, "--confirm-production-upgrade"]
    if command == "rollback":
        if component == "hermes":
            raise ValueError("Hermes rollback requires existing detached MCP approval gate")
        if not backup_id or not re.fullmatch(r"pre-[A-Za-z0-9._-]{1,150}", backup_id):
            raise ValueError("No exact previous Upgrade Manager backup ID")
        return ["rollback", "--backup-id", backup_id, "--confirm-rollback"]
    if command == "check":
        return ["check"]
    raise ValueError("Unsupported upgrade operation")


def execute(args: argparse.Namespace) -> dict:
    if args.component not in ALLOWED:
        raise ValueError("Unsupported component")
    # Both sides and both hashes must be supplied by an authorized operator.
    env = dict(os.environ)
    active = args.active_manifest.resolve(strict=True)
    target_file = args.target_manifest.resolve(strict=True)
    env.update({
        "EAIO_ACTIVE_CERTIFIED_RELEASE": str(active),
        "EAIO_TARGET_CERTIFIED_RELEASE": str(target_file),
        "EAIO_ACTIVE_RELEASE_SHA256": args.active_sha256,
        "EAIO_TARGET_RELEASE_SHA256": args.target_sha256,
        "EAIO_REPO_ROOT": str(ROOT),
    })
    saved = dict(os.environ)
    try:
        os.environ.update(env)
        releases = release_pins.pair()
        before = release_pins.pin(args.component, target=False)
        after = release_pins.pin(args.component, target=True)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    if releases is None or before is None or after is None:
        raise ValueError("Missing authoritative pair of certified Releases")
    # Existing manager handles a single component transaction at a time.
    if args.command == "plan":
        return {
            "status": "PLAN_ONLY", "component": args.component,
            "from_eao": before["eao_version"], "to_eao": after["eao_version"],
            "from_commit": before["commit"], "to_commit": after["commit"],
            "requires_database_backup": args.component in ("weknora", "open_webui"),
            "hermes_mcp_approval_required": args.component == "hermes",
            "runtime_changed": False,
        }
    state = guarded_folder(args.state_root)
    if args.command not in ("prepare", "verify", "apply", "rollback"):
        raise ValueError("Invalid requested operation")
    fd = os.open(state / ".component-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if args.command == "prepare":
            outcome = manager(args.component, cli_args(args.component, "prepare", after), env)
            if outcome.get("status") != "READY_FOR_UPGRADE":
                return {"status": "NOT_PREPARED", "manager_status": outcome.get("status")}
            if outcome.get("target_commit") != after["commit"]:
                raise ValueError("Prepared source commit differs from certified Release")
            if (str(outcome.get("target_version") or "").removeprefix("v")
                    != after["version"].removeprefix("v")):
                raise ValueError("Prepared component version differs from certified Release")
            transaction_id = uuid.uuid4().hex
            receipt = {
                "transaction_id": transaction_id, "status": "PREPARED",
                "component": args.component, "from_commit": before["commit"],
                "to_commit": after["commit"], "target_version": after["version"],
                "active_sha256": args.active_sha256, "target_sha256": args.target_sha256,
                "manager_prepare_status": outcome["status"],
                "backup_id": None, "runtime_state_accepted": False,
            }
            save_receipt(state / (transaction_id + ".json"), receipt)
            return {"status": "PREPARED", "transaction_id": transaction_id,
                    "component": args.component, "data_backup": "manager_on_apply"}
        if args.command == "verify":
            result = manager(args.component, cli_args(args.component, "verify", after), env)
            return {"status": result.get("status"), "component": args.component,
                    "release_commit": after["commit"], "manager_verification": result.get("status")}
        if not args.confirm_runtime_mutation:
            raise ValueError("Live runtime change needs explicit --confirm-runtime-mutation")
        if not re.fullmatch(r"[0-9a-f]{32}", args.transaction_id or ""):
            raise ValueError("Exact component transaction required")
        receipt_path = state / (args.transaction_id + ".json")
        receipt = load_receipt(state, receipt_path)
        for key, value in {
            "component": args.component, "from_commit": before["commit"],
            "to_commit": after["commit"], "active_sha256": args.active_sha256,
            "target_sha256": args.target_sha256}.items():
            if receipt.get(key) != value:
                raise ValueError("Release/receipt authority mismatch: " + key)
        if args.command == "apply":
            if receipt.get("status") != "PREPARED":
                raise ValueError("Upgrade transaction not in PREPARED state")
            if args.component == "hermes":
                raise ValueError("Hermes live apply must use native detached MCP approval gate")
            # Mark in-flight *before* invoking an existing manager that stops services.
            receipt["status"] = "APPLY_IN_PROGRESS"
            save_receipt(receipt_path, receipt)
            try:
                result = manager(args.component, cli_args(args.component, "apply", after), env)
                if result.get("status") not in ("UPGRADED", "OVERLAY_APPLIED"):
                    raise ValueError("Existing Upgrade Manager reported non-success")
                backup = result.get("backup_id")
                if not isinstance(backup, str) or not backup.startswith("pre-"):
                    raise ValueError("Existing Upgrade Manager did not record a bounded backup")
                receipt["backup_id"] = backup
                verified = manager(args.component, cli_args(args.component, "verify", after), env)
                if verified.get("status") != "PASS":
                    raise ValueError("Post-upgrade verification did not pass")
                receipt["status"] = "APPLIED_VERIFY_PASS"
                receipt["runtime_state_accepted"] = False
                save_receipt(receipt_path, receipt)
                return {"status": "UPGRADED_VERIFY_PASS", "transaction_id": args.transaction_id,
                        "backup_id": backup, "business_acceptance_pending": True}
            except Exception:
                receipt["status"] = "NEEDS_MANAGER_STATE_RECONCILIATION"
                save_receipt(receipt_path, receipt)
                raise
        if receipt.get("status") != "APPLIED_VERIFY_PASS":
            raise ValueError("Rollback permitted only for accepted manager upgrade transaction")
        if args.component == "hermes":
            raise ValueError("Hermes rollback requires native detached MCP approval gate")
        # The underlying Upgrade Manager validates backup IDs and performs data restore.
        receipt["status"] = "ROLLBACK_IN_PROGRESS"
        save_receipt(receipt_path, receipt)
        try:
            outcome = manager(args.component, cli_args(args.component, "rollback", after,
                                                      backup_id=receipt.get("backup_id")), env)
            if outcome.get("status") != "ROLLED_BACK":
                raise ValueError("Manager did not verify restoration")
            receipt["status"] = "ROLLED_BACK"
            save_receipt(receipt_path, receipt)
            return {"status": "ROLLED_BACK", "component": args.component,
                    "transaction_id": args.transaction_id}
        except Exception:
            receipt["status"] = "NEEDS_MANAGER_STATE_RECONCILIATION"
            save_receipt(receipt_path, receipt)
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("plan", "prepare", "verify", "apply", "rollback"))
    p.add_argument("--component", choices=sorted(ALLOWED), required=True)
    p.add_argument("--active-manifest", required=True, type=Path)
    p.add_argument("--target-manifest", required=True, type=Path)
    p.add_argument("--active-sha256", required=True)
    p.add_argument("--target-sha256", required=True)
    p.add_argument("--state-root", type=Path)
    p.add_argument("--transaction-id")
    p.add_argument("--confirm-runtime-mutation", action="store_true")
    a = p.parse_args()
    if a.command != "plan" and a.state_root is None:
        raise ValueError("Protected component state-root is required")
    try:
        print(json.dumps(execute(a), sort_keys=True, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print("BLOCKED:", type(exc).__name__, file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
