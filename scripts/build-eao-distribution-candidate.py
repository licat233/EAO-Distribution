#!/usr/bin/env python3
"""Build an Ubuntu qualification candidate from explicitly committed source files.

Never bundle repository history, host secrets, or customer production state.
A draft release cannot be published as a production-ready installation.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

SECRETS = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{25,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{25,}\b"),
]
BINARY_TYPES = {".png", ".ico"}
MAX_SIZE = 2 * 1024 * 1024

def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    if result.returncode:
        raise RuntimeError("Git error: " + " ".join(args))
    return result.stdout

def bundle(root: Path, dest: Path, allowlist: Path) -> dict:
    root = root.resolve(strict=True)
    dest = dest.resolve(strict=False)
    allowlist = allowlist.resolve(strict=True)
    if dest == root or root in dest.parents:
        raise ValueError("Output must be outside source checkout")
    if dest.exists() and any(dest.iterdir()):
        raise ValueError("Output directory is not empty")
    if git(root, "status", "--porcelain", "--untracked-files=no").strip():
        raise ValueError("Tracked source contains uncommitted changes")
    tracked = set(git(root, "ls-files", "-z").decode("utf-8").split("\0"))
    if allowlist.relative_to(root).as_posix() not in tracked:
        raise ValueError("Allowlist is not committed")
    paths = []
    for line in allowlist.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = raw.split("/")
        if (raw.startswith("/") or "\\" in raw or any(x in ("", ".", "..") for x in parts)
            or any(x in raw for x in "*?[]")):
            raise ValueError("Unsafe allowlist path: " + raw)
        if raw.startswith("profiles/"):
            raise ValueError("Reference Profile templates cannot ship to customer artifacts")
        if raw not in tracked:
            raise ValueError("Missing committed file: " + raw)
        if raw in paths:
            raise ValueError("Duplicate file: " + raw)
        paths.append(raw)
    mandatory = {"install.sh", "upgrade.sh", "scripts/eao-customer-core.py",
                 "distribution/README.candidate.md",
                 "distribution/templates/profiles/general/SOUL.md",
                 "distribution/releases/2.0.0-ubuntu-26.04.yaml"}
    if not mandatory.issubset(paths):
        raise ValueError("Candidate lacks mandatory installer/manifest files")
    release = (root / "distribution/releases/2.0.0-ubuntu-26.04.yaml").read_text(encoding="utf-8")
    match = re.search(r"(?m)^\s*certification_status:\s*([\w-]+)\s*$", release)
    if not match or match.group(1) != "draft":
        raise ValueError("Qualification candidate must use explicit draft Release")
    staging = {}
    for relative in paths:
        path = root / relative
        if path.is_symlink() or not path.is_file() or root not in path.resolve().parents:
            raise ValueError("Unsafe file: " + relative)
        if path.stat().st_size > MAX_SIZE:
            raise ValueError("File exceeds size limit: " + relative)
        data = path.read_bytes()
        if path.suffix.lower() in BINARY_TYPES:
            if not relative.startswith("infrastructure/open-webui/branding/"):
                raise ValueError("Binary file outside controlled branding assets: " + relative)
            if path.suffix.lower() == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Malformed PNG: " + relative)
            if path.suffix.lower() == ".ico" and not data.startswith(b"\x00\x00\x01\x00"):
                raise ValueError("Malformed ICO: " + relative)
        else:
            try:
                plain = data.decode("utf-8")
            except UnicodeError as exc:
                raise ValueError("Binary data in text asset: " + relative) from exc
            if any(pattern.search(plain) for pattern in SECRETS):
                raise ValueError("Potential credential in: " + relative)
            # Customer packages cannot inherit reference-host paths, local
            # runtime snapshots or ARMOR-specific automation instructions.
            forbidden_reference = (
                "/users/" + "armor", "macstudio" + ".local",
                "armor" + "-mic", "reference/" + "armor/",
                "sanitized_" + "armor_reference_snapshot",
            )
            if any(token in plain.lower() for token in forbidden_reference):
                raise ValueError("Reference-only content in customer artifact: " + relative)
        output = "README.md" if relative == "distribution/README.candidate.md" else relative
        if relative.startswith("distribution/templates/profiles/"):
            parts = Path(relative).parts
            if len(parts) != 5 or parts[4] != "SOUL.md":
                raise ValueError("Unsupported customer Profile template path")
            output = "profiles/" + parts[3] + "/SOUL.md"
        if relative.startswith("distribution/templates/skills/department/"):
            parts = Path(relative).parts
            if len(parts) != 6 or parts[5] != "SKILL.md":
                raise ValueError("Unsupported customer department Skill template path")
            output = "skills/department/" + parts[4] + "/SKILL.md"
        if output in staging:
            raise ValueError("Duplicate output path: " + output)
        staging[output] = data
    source = git(root, "rev-parse", "HEAD").decode().strip()
    result = {
        "schema_version": 1,
        "artifact_kind": "EAO-Distribution-Ubuntu-QUALIFICATION-CANDIDATE",
        "production_install_authorized": False,
        "qualification_core_installer_available": True,
        "full_eao_configuration_accepted": False,
        "source_repository": "licat233/Enterprise-AI-Office",
        "export_source_commit": source,
        "release_manifest": "distribution/releases/2.0.0-ubuntu-26.04.yaml",
        "release_certification_status": "draft",
        "files": {k: hashlib.sha256(v).hexdigest() for k, v in sorted(staging.items())},
    }
    dest.mkdir(parents=True, exist_ok=True)
    for name, data in staging.items():
        p = dest / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        if p.suffix == ".sh" and p.parent == dest:
            p.chmod(0o755)
    (dest / "EAO-DISTRIBUTION.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.source.resolve()
    result = bundle(root, args.output, root / "distribution/candidate-allowlist.txt")
    print("CANDIDATE_ONLY files={} source={} production_allowed=false".format(
        len(result["files"]), result["export_source_commit"]))
