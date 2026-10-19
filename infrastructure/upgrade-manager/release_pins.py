"""Certified Release pin authority for customer-mode EAO Upgrade Manager.

This module is deliberately independent of reference/maintainer latest-release
selection. Explicit deployment-owned ACTIVE and TARGET manifests must agree with
the selected runtime. The draft Ubuntu candidate cannot enable this mode.
"""
from __future__ import annotations

import os
import hashlib
import re
from pathlib import Path

import yaml

SHA = re.compile(r"^[0-9a-f]{40}$")
VERSION = re.compile(r"^v?\d+\.\d+\.\d+$")
COMPONENTS = ("open_webui", "weknora", "hermes")


class FrozenReleaseError(ValueError):
    pass


def configured() -> bool:
    active = os.environ.get("EAIO_ACTIVE_CERTIFIED_RELEASE", "").strip()
    target = os.environ.get("EAIO_TARGET_CERTIFIED_RELEASE", "").strip()
    if bool(active) != bool(target):
        raise FrozenReleaseError("Both active and target certified Release paths are required")
    return bool(active)


def read_release(path: str, expected_sha256: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise FrozenReleaseError("Expected certified Release digest must be SHA-256")
    p = Path(path).expanduser()
    if p.is_symlink() or not p.is_file():
        raise FrozenReleaseError("Release manifest must be a regular file")
    blob = p.read_bytes()
    if hashlib.sha256(blob).hexdigest() != expected_sha256:
        raise FrozenReleaseError("Release manifest checksum mismatch")
    data = yaml.safe_load(blob.decode("utf-8"))
    if not isinstance(data, dict):
        raise FrozenReleaseError("Invalid EAO Release YAML")
    meta = data.get("release", {})
    if not isinstance(meta, dict) or meta.get("certification_status") != "certified":
        raise FrozenReleaseError("Only certified Releases may authorize running component changes")
    if not isinstance(meta.get("eao_version"), str) or not meta.get("certified_at"):
        raise FrozenReleaseError("Missing EAO version or signed-off certification date")
    items = data.get("components", {})
    if not isinstance(items, dict):
        raise FrozenReleaseError("Missing pinned components")
    for comp in COMPONENTS:
        entry = items.get(comp)
        if not isinstance(entry, dict):
            raise FrozenReleaseError("Missing component pin: " + comp)
        if not VERSION.fullmatch(str(entry.get("version") or "")):
            raise FrozenReleaseError("Invalid component version: " + comp)
        if not SHA.fullmatch(str(entry.get("commit") or "")):
            raise FrozenReleaseError("Invalid exact component commit: " + comp)
    return data


def pair() -> tuple[dict, dict] | None:
    if not configured():
        return None
    return (
        read_release(os.environ["EAIO_ACTIVE_CERTIFIED_RELEASE"],
                     os.environ.get("EAIO_ACTIVE_RELEASE_SHA256", "")),
        read_release(os.environ["EAIO_TARGET_CERTIFIED_RELEASE"],
                     os.environ.get("EAIO_TARGET_RELEASE_SHA256", "")),
    )


def pin(component: str, *, target: bool) -> dict | None:
    releases = pair()
    if releases is None:
        return None
    if component not in COMPONENTS:
        raise FrozenReleaseError("Unsupported Release component")
    manifest = releases[1 if target else 0]
    result = manifest["components"][component]
    return {
        "version": str(result["version"]),
        "commit": str(result["commit"]),
        "tag": str(result.get("tag") or ""),
        "artifact": str(result.get("artifact") or ""),
        "eao_version": str(manifest["release"]["eao_version"]),
    }


def assert_commit(component: str, commit: str) -> None:
    wanted = pin(component, target=True)
    if wanted is not None and commit != wanted["commit"]:
        raise FrozenReleaseError(
            "Frozen Release commit mismatch for " + component
        )


def assert_version(component: str, version: str) -> None:
    wanted = pin(component, target=True)
    if wanted is not None and str(version).removeprefix("v") != wanted["version"].removeprefix("v"):
        raise FrozenReleaseError(
            "Frozen Release version mismatch for " + component
        )
