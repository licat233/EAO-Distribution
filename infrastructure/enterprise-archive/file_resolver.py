#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from catalog import allowed_shares, get_metadata
from file_ref import FileRefError, make_file_ref, normalize_relpath, parse_file_ref


class FileResolveError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResolvedFile:
    file_ref: str
    share: str
    relpath: str
    name: str
    ext: str
    size: int
    mtime_ns: int
    mime_type: str
    path: Path

    def public_metadata(self) -> dict[str, Any]:
        return {
            "file_ref": self.file_ref,
            "share": self.share,
            "relpath": self.relpath,
            "name": self.name,
            "ext": self.ext,
            "size": self.size,
            "mtime_ns": self.mtime_ns,
            "mime_type": self.mime_type,
        }


def _share_root(config: dict[str, Any], share: str) -> Path:
    share_cfg = config.get("shares", {}).get(share)
    if not isinstance(share_cfg, dict) or not isinstance(share_cfg.get("path"), str):
        raise FileResolveError("file is not available")
    try:
        root = Path(share_cfg["path"]).expanduser().resolve(strict=True)
    except OSError as exc:
        raise FileResolveError("source share is unavailable") from exc
    if not root.is_dir():
        raise FileResolveError("source share is unavailable")
    return root


def resolve_item_path(
    config: dict[str, Any],
    item: dict[str, Any],
    *,
    max_bytes: int | None = None,
) -> ResolvedFile:
    """Resolve one already-authorized Catalog item to a real NAS file.

    The caller owns business authorization. This function owns filesystem
    containment, symlink rejection, live-file verification, and optional size
    bounds. It never exposes the absolute NAS path through public_metadata().
    """
    try:
        share = str(item["share"])
        relpath = normalize_relpath(str(item["relpath"]))
    except (KeyError, FileRefError, ValueError) as exc:
        raise FileResolveError("file is not available") from exc

    root = _share_root(config, share)
    candidate = root / relpath

    probe = root
    for part in PurePosixPath(relpath).parts:
        probe = probe / part
        if probe.is_symlink():
            raise FileResolveError("file is not available")

    try:
        target = candidate.resolve(strict=True)
        target.relative_to(root)
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise FileResolveError("file is not available") from exc
    if not target.is_file():
        raise FileResolveError("file is not available")
    try:
        stat = target.stat()
    except (FileNotFoundError, PermissionError, OSError) as exc:
        raise FileResolveError("file is not available") from exc
    if max_bytes is not None and stat.st_size > int(max_bytes):
        raise FileResolveError("file exceeds allowed size")

    name = target.name
    ext = target.suffix.lower().lstrip(".")
    mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return ResolvedFile(
        file_ref=make_file_ref(share, relpath),
        share=share,
        relpath=relpath,
        name=name,
        ext=ext,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        mime_type=mime_type,
        path=target,
    )


def resolve_file_ref(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    *,
    profile: str,
    file_ref: str,
    max_bytes: int | None = None,
) -> ResolvedFile:
    """Authorize and resolve a stable file_ref against Catalog + live NAS.

    Authorization is checked before Catalog lookup, so a forged file_ref cannot
    reveal whether metadata exists in an unauthorized share.
    """
    try:
        share, relpath = parse_file_ref(file_ref)
    except FileRefError as exc:
        raise FileResolveError("file is not available") from exc
    if share not in allowed_shares(config, profile):
        raise FileResolveError("file is not available")
    item = get_metadata(
        conn,
        config,
        profile=profile,
        share=share,
        relpath=relpath,
    )
    if not item or item.get("is_dir"):
        raise FileResolveError("file is not available")
    return resolve_item_path(config, item, max_bytes=max_bytes)


DELIVERY_CACHE_TTL_SECONDS = 15 * 60


def _delivery_cache_key(file_ref: str) -> str:
    return hashlib.sha256(file_ref.encode("utf-8")).hexdigest()


def _delivery_cache_paths(cache_dir: Path, file_ref: str) -> tuple[Path, Path]:
    key = _delivery_cache_key(file_ref)
    return cache_dir / f"{key}.bin", cache_dir / f"{key}.json"


def cleanup_delivery_cache(
    cache_dir: Path,
    *,
    now: float | None = None,
) -> None:
    """Best-effort removal of expired delivery cache entries.

    Cleanup runs only on the host-side staging path. A malformed entry is never
    trusted; old malformed files are removed by mtime once they are older than
    the standard delivery TTL.
    """
    current = time.time() if now is None else float(now)
    try:
        entries = list(cache_dir.glob("*.json"))
    except OSError:
        return
    for meta_path in entries:
        payload_path = meta_path.with_suffix(".bin")
        expired = False
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expired = current > float(meta.get("expires_at", 0))
        except Exception:
            try:
                expired = current - meta_path.stat().st_mtime > DELIVERY_CACHE_TTL_SECONDS
            except OSError:
                expired = True
        if not expired:
            continue
        for candidate in (meta_path, payload_path):
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass


def stage_file_ref_for_delivery(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    *,
    profile: str,
    file_ref: str,
    cache_dir: Path,
    ttl_seconds: int = DELIVERY_CACHE_TTL_SECONDS,
) -> dict[str, Any]:
    """Authorize one NAS file and stage a short-lived local transport copy.

    The returned metadata never contains the NAS path or local cache path.
    File bytes are copied host-side and are not returned to the Agent/LLM.
    """
    if int(ttl_seconds) < 1:
        raise FileResolveError("invalid delivery ttl")
    resolved = resolve_file_ref(
        conn,
        config,
        profile=profile,
        file_ref=file_ref,
    )
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cleanup_delivery_cache(cache_dir)
        payload_path, meta_path = _delivery_cache_paths(cache_dir, resolved.file_ref)
        tmp_payload = payload_path.with_name(payload_path.name + f".tmp-{os.getpid()}")
        tmp_meta = meta_path.with_name(meta_path.name + f".tmp-{os.getpid()}")
        try:
            try:
                source = resolved.path.open("rb")
            except OSError as exc:
                raise FileResolveError(
                    f"delivery source read unavailable ({type(exc).__name__}, errno={getattr(exc, 'errno', None)})"
                ) from exc
            try:
                try:
                    target = tmp_payload.open("wb")
                except OSError as exc:
                    raise FileResolveError(
                        f"delivery cache write unavailable ({type(exc).__name__}, errno={getattr(exc, 'errno', None)})"
                    ) from exc
                with source, target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
            except FileResolveError:
                source.close()
                raise
            except OSError as exc:
                source.close()
                raise FileResolveError(
                    f"delivery copy unavailable ({type(exc).__name__}, errno={getattr(exc, 'errno', None)})"
                ) from exc
            copied = tmp_payload.stat()
            if copied.st_size != resolved.size:
                raise FileResolveError("file changed while staging")
            os.replace(tmp_payload, payload_path)
            staged_at = time.time()
            meta = {
                **resolved.public_metadata(),
                "staged_at": staged_at,
                "expires_at": staged_at + int(ttl_seconds),
            }
            tmp_meta.write_text(
                json.dumps(meta, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(tmp_meta, meta_path)
        finally:
            for candidate in (tmp_payload, tmp_meta):
                try:
                    candidate.unlink(missing_ok=True)
                except OSError:
                    pass
    except FileResolveError:
        raise
    except OSError as exc:
        raise FileResolveError("delivery staging unavailable") from exc
    return {
        "status": "READY",
        "file_ref": resolved.file_ref,
        "name": resolved.name,
        "size": resolved.size,
        "mime_type": resolved.mime_type,
        "expires_at": meta["expires_at"],
    }


def resolve_staged_file_ref(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    *,
    profile: str,
    file_ref: str,
    cache_dir: Path,
    now: float | None = None,
) -> ResolvedFile:
    """Re-authorize a staged delivery against Catalog + current Profile.

    This path deliberately does not touch the NAS. The host-side staging step
    already performed live NAS containment and file verification. The consumer
    sees only a short-lived local transport copy after Profile re-authorization.
    """
    try:
        share, relpath = parse_file_ref(file_ref)
    except FileRefError as exc:
        raise FileResolveError("file is not available") from exc
    if share not in allowed_shares(config, profile):
        raise FileResolveError("file is not available")
    item = get_metadata(
        conn,
        config,
        profile=profile,
        share=share,
        relpath=relpath,
    )
    if not item or item.get("is_dir"):
        raise FileResolveError("file is not available")

    payload_path, meta_path = _delivery_cache_paths(cache_dir, file_ref)
    try:
        if payload_path.is_symlink() or meta_path.is_symlink():
            raise FileResolveError("file is not available")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        current = time.time() if now is None else float(now)
        if current > float(meta.get("expires_at", 0)):
            raise FileResolveError("delivery staging expired")
        if str(meta.get("file_ref")) != file_ref:
            raise FileResolveError("file is not available")
        if str(meta.get("share")) != share or str(meta.get("relpath")) != relpath:
            raise FileResolveError("file is not available")
        if not payload_path.is_file():
            raise FileResolveError("file is not available")
        stat = payload_path.stat()
        if stat.st_size != int(meta.get("size", -1)):
            raise FileResolveError("file is not available")
        name = str(meta.get("name") or Path(relpath).name)
        ext = str(meta.get("ext") or Path(name).suffix.lower().lstrip("."))
        mime_type = str(meta.get("mime_type") or mimetypes.guess_type(name)[0] or "application/octet-stream")
        mtime_ns = int(meta.get("mtime_ns", 0))
    except FileResolveError:
        raise
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise FileResolveError("file is not available") from exc

    return ResolvedFile(
        file_ref=file_ref,
        share=share,
        relpath=relpath,
        name=name,
        ext=ext,
        size=stat.st_size,
        mtime_ns=mtime_ns,
        mime_type=mime_type,
        path=payload_path,
    )
