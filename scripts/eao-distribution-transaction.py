#!/usr/bin/env python3
"""Isolated EAO Distribution ARTIFACT transactions (not component upgrades).

Explicit draft-qualification operations only: stage, select, rollback, status.
Does not stop services, modify databases, migrate schemas, or restart a gateway.
Production upgrades remain with the existing per-component Upgrade Manager and
certified Release authority. The active artifact pointer is NOT Runtime State.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import uuid
from pathlib import Path

INDEX = "EAO-DISTRIBUTION.json"
KIND = "EAO-Distribution-Ubuntu-QUALIFICATION-CANDIDATE"
ID_RE = re.compile(r"^[0-9a-f]{64}$")
TX_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_FILES = 2000
MAX_TOTAL = 100 * 1024 * 1024


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def validated_bundle(source: Path) -> tuple[str, dict]:
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Source must be a regular directory")
    marker = source / INDEX
    if not regular_file(marker) or marker.stat().st_size > 2_000_000:
        raise ValueError("Missing/oversized EAO distribution index")
    raw = marker.read_bytes()
    obj = json.loads(raw)
    if (obj.get("artifact_kind") != KIND
            or obj.get("release_certification_status") != "draft"
            or obj.get("production_install_authorized") is not False):
        raise ValueError("Only explicit non-production draft candidates can be staged")
    files = obj.get("files")
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        raise ValueError("Invalid candidate file inventory")
    if ("install.sh" not in files or "upgrade.sh" not in files
            or "distribution/releases/2.0.0-ubuntu-26.04.yaml" not in files):
        raise ValueError("Required candidate artifacts missing")
    total = 0
    for name, expected in files.items():
        if (not isinstance(name, str) or name.startswith("/")
                or chr(92) in name or any(p in ("", ".", "..") for p in name.split("/"))
                or not isinstance(expected, str) or not ID_RE.fullmatch(expected)):
            raise ValueError("Unsafe file path/digest in candidate")
        path = source / name
        if not regular_file(path):
            raise ValueError("Missing, linked or nonregular artifact: " + name)
        if any(parent.is_symlink() for parent in path.parents if parent != source
               and source in parent.parents):
            raise ValueError("Symlink ancestor in candidate path")
        if path.stat().st_size > 10_000_000:
            raise ValueError("Oversized candidate member: " + name)
        body = path.read_bytes()
        total += len(body)
        if total > MAX_TOTAL or digest(body) != expected:
            raise ValueError("Bundle size/hash mismatch: " + name)
    members = list(source.rglob("*"))
    if any(p.is_symlink() for p in members):
        raise ValueError("Unlisted symlink in customer candidate tree")
    actual = {
        p.relative_to(source).as_posix()
        for p in members if not p.is_dir()
    }
    if actual != set(files) | {INDEX}:
        raise ValueError("Unexpected or missing customer distribution files")
    release = (source / "distribution/releases/2.0.0-ubuntu-26.04.yaml").read_text()
    if not re.search(r"(?m)^  certification_status:\s*draft\s*$", release):
        raise ValueError("Source Release Manifest is not an explicit draft")
    # Digest of the entire verified inventory, not a Git commit or machine identity.
    artifact_id = digest(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())
    return artifact_id, obj


def protected_store(store: Path, *, create: bool = False) -> Path:
    if store.is_symlink():
        raise ValueError("State store cannot be a symlink")
    store = store.resolve(strict=False)
    if store == Path("/") or store == Path.home():
        raise ValueError("Refusing dangerous state root")
    if create:
        store.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not store.is_dir():
        raise ValueError("State store does not exist")
    if stat.S_IMODE(store.stat().st_mode) & 0o077:
        raise ValueError("State store must be mode 0700")
    if not (store / "releases").exists() and create:
        (store / "releases").mkdir(mode=0o700)
    if not (store / "transactions").exists() and create:
        (store / "transactions").mkdir(mode=0o700)
    for sub in ("releases", "transactions"):
        p = store / sub
        if not p.is_dir() or p.is_symlink():
            raise ValueError("Protected state subdirectory unavailable")
    return store


@contextlib.contextmanager
def locked(store: Path):
    lockfile = store / ".lock"
    fd = os.open(lockfile, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def atomic_json(path: Path, value: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".eaio-")
    try:
        with os.fdopen(fd, "w") as file:
            json.dump(value, file, sort_keys=True, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def selected(store: Path) -> str | None:
    link = store / "selected"
    if not link.is_symlink():
        if link.exists():
            raise ValueError("Selection must be an owned symlink")
        return None
    raw = os.readlink(link)
    if not raw.startswith("releases/") or not ID_RE.fullmatch(raw[9:]):
        raise ValueError("Unexpected selected artifact link")
    candidate = store / raw
    if not candidate.is_dir() or candidate.is_symlink():
        raise ValueError("Selected artifact cannot be resolved safely")
    return raw[9:]


def swap_selection(store: Path, artifact: str | None) -> None:
    link = store / "selected"
    if artifact is None:
        if link.is_symlink():
            link.unlink()
        return
    if not ID_RE.fullmatch(artifact):
        raise ValueError("Invalid artifact selection ID")
    temp = store / (".new-selection-" + uuid.uuid4().hex)
    os.symlink("releases/" + artifact, temp)
    os.replace(temp, link)


def stage(store: Path, source: Path) -> str:
    ident, _ = validated_bundle(source)
    dest = store / "releases" / ident
    if dest.exists():
        verified, _ = validated_bundle(dest)
        if verified != ident:
            raise ValueError("Existing staged artifact drift detected")
        print("STAGED_ALREADY_PRESENT", ident)
        return ident
    scratch = Path(tempfile.mkdtemp(dir=store / "releases", prefix=".eao-staging-"))
    try:
        # Never copy a Git directory, runtime cache, or company private config.
        for file in source.rglob("*"):
            if not file.is_file():
                continue
            relative = file.relative_to(source)
            target = scratch / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target, follow_symlinks=False)
            target.chmod(0o700 if target.suffix == ".sh" else 0o600)
        inspected, _ = validated_bundle(scratch)
        if inspected != ident:
            raise ValueError("Staged copy failed identity validation")
        os.replace(scratch, dest)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)
    print("STAGED", ident)
    return ident


def select(store: Path, ident: str) -> str:
    if not ID_RE.fullmatch(ident):
        raise ValueError("Invalid target identity")
    target = store / "releases" / ident
    actual, _ = validated_bundle(target)
    if actual != ident:
        raise ValueError("Target artifact digest drift")
    previous = selected(store)
    if previous == ident:
        print("ALREADY_SELECTED", ident)
        return ""
    tid = uuid.uuid4().hex
    journal = store / "transactions" / (tid + ".json")
    record = {"transaction_id": tid, "before": previous, "after": ident,
              "status": "PREPARED", "scope": "artifact_pointer_only",
              "services_changed": False, "persistent_data_changed": False}
    atomic_json(journal, record)
    swap_selection(store, ident)
    record["status"] = "SELECTED"
    atomic_json(journal, record)
    print("QUALIFICATION_ARTIFACT_SELECTED", tid, ident)
    print("RUNTIME_NOT_UPGRADED; COMPONENT_UPGRADE_MANAGER_NOT_INVOKED")
    return tid


def rollback(store: Path, tid: str) -> None:
    if not TX_RE.fullmatch(tid):
        raise ValueError("Invalid transaction ID")
    path = store / "transactions" / (tid + ".json")
    if not regular_file(path):
        raise ValueError("Unknown rollback transaction")
    record = json.loads(path.read_text())
    if record.get("status") != "SELECTED" or record.get("scope") != "artifact_pointer_only":
        raise ValueError("Only previously selected artifact transactions can be rolled back")
    if selected(store) != record.get("after"):
        raise ValueError("Rollback blocked: another selection is active")
    old = record.get("before")
    if old is not None:
        if not ID_RE.fullmatch(old):
            raise ValueError("Unsafe recorded previous artifact")
        previous, _ = validated_bundle(store / "releases" / old)
        if previous != old:
            raise ValueError("Previous artifact checksum mismatch")
    swap_selection(store, old)
    record["status"] = "ROLLED_BACK"
    atomic_json(path, record)
    print("QUALIFICATION_ARTIFACT_ROLLBACK_COMPLETE", tid)
    print("RUNTIME_AND_DATABASES_NOT_RESTORED")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("stage", "select", "rollback", "status"))
    parser.add_argument("--qualification", action="store_true")
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--artifact-id")
    parser.add_argument("--transaction-id")
    args = parser.parse_args()
    if args.command != "status" and not args.qualification:
        raise ValueError("Draft qualification artifacts cannot modify release selection without --qualification")
    store = protected_store(args.state_root, create=args.command == "stage")
    with locked(store):
        if args.command == "stage":
            if args.source is None:
                raise ValueError("Stage requires --source")
            source = args.source.resolve(strict=True)
            if store in source.parents or source == store or source in store.parents:
                raise ValueError("Candidate and protected store cannot nest")
            stage(store, source)
        elif args.command == "select":
            select(store, args.artifact_id or "")
        elif args.command == "rollback":
            rollback(store, args.transaction_id or "")
        else:
            print("SELECTED_ARTIFACT", selected(store) or "none")
            print("SCOPE=artifact_pointer_only; RUNTIME_UNCHANGED")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print("BLOCKED:", str(exc), file=sys.stderr)
        sys.exit(2)
