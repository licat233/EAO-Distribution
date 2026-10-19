#!/usr/bin/env python3
from __future__ import annotations

import base64
import json
from pathlib import PurePosixPath

FILE_REF_PREFIX = "nas:v1:"


class FileRefError(ValueError):
    pass


def _simple_share_name(value: str) -> bool:
    return bool(value) and all(
        ord(ch) >= 32 and ch not in {"/", "\\"} for ch in value
    )


def normalize_relpath(relpath: str) -> str:
    raw = str(relpath).strip().replace("\\", "/")
    path = PurePosixPath(raw)
    if not raw or path.is_absolute() or ".." in path.parts:
        raise FileRefError("relpath must be a non-empty relative path inside the share")
    normalized = path.as_posix()
    if normalized in {"", "."}:
        raise FileRefError("relpath must identify one file")
    return normalized


def make_file_ref(share: str, relpath: str) -> str:
    share_name = str(share).strip()
    if not _simple_share_name(share_name):
        raise FileRefError("share must be a simple configured share name")
    payload = json.dumps(
        {"share": share_name, "relpath": normalize_relpath(relpath)},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    token = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    return f"{FILE_REF_PREFIX}{token}"


def parse_file_ref(file_ref: str) -> tuple[str, str]:
    value = str(file_ref).strip()
    if not value.startswith(FILE_REF_PREFIX):
        raise FileRefError("unsupported file_ref")
    token = value[len(FILE_REF_PREFIX):]
    if not token or len(token) > 8192:
        raise FileRefError("invalid file_ref")
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        )
    except Exception as exc:
        raise FileRefError("invalid file_ref") from exc
    if not isinstance(payload, dict) or set(payload) != {"share", "relpath"}:
        raise FileRefError("invalid file_ref")
    share = payload.get("share")
    relpath = payload.get("relpath")
    if not isinstance(share, str) or not isinstance(relpath, str):
        raise FileRefError("invalid file_ref")
    if not _simple_share_name(share):
        raise FileRefError("invalid file_ref")
    return share, normalize_relpath(relpath)
