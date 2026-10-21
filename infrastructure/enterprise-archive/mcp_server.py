#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from catalog import allowed_shares, get_metadata, list_directory, load_config, refresh_path, search
from document_reader import DocumentReadError
from pdf_read_helper import read_pdf_in_session
from file_resolver import FileResolveError, stage_file_ref_for_delivery

MCP_NAME = "eao-enterprise-archive"
mcp = MCPServer(MCP_NAME)


def _profile() -> str:
    value = os.getenv("EAIO_ARCHIVE_PROFILE", "").strip()
    if not value:
        raise RuntimeError("EAIO_ARCHIVE_PROFILE is required")
    return value


def _config_path() -> str:
    value = os.getenv("EAIO_ARCHIVE_CONFIG_FILE", "").strip()
    if not value:
        raise RuntimeError("EAIO_ARCHIVE_CONFIG_FILE is required")
    return value


def _db_path() -> str:
    value = os.getenv("EAIO_ARCHIVE_DB", "").strip()
    if not value:
        raise RuntimeError("EAIO_ARCHIVE_DB is required")
    return value


def _connect_readonly() -> sqlite3.Connection:
    uri = f"file:{_db_path()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _connect_readwrite() -> sqlite3.Connection:
    uri = f"file:{_db_path()}?mode=rw"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _unavailable(reason: str = "ARCHIVE_UNAVAILABLE") -> dict[str, Any]:
    return {
        "status": "UNAVAILABLE",
        "reason": reason,
        "message": "Enterprise Archive metadata is temporarily unavailable.",
    }


def _stage_delivery(
    conn: sqlite3.Connection,
    config: dict,
    *,
    profile: str,
    file_ref: str,
) -> dict:
    cache_dir = Path(_db_path()).resolve().parent / "delivery-cache"
    if sys.platform != "darwin":
        return stage_file_ref_for_delivery(
            conn,
            config,
            profile=profile,
            file_ref=file_ref,
            cache_dir=cache_dir,
        )

    request_id = uuid.uuid4().hex
    label = f"ai.eao.archive-delivery.{request_id}"
    temp_root = Path(tempfile.gettempdir())
    request_path = temp_root / f"eao-archive-delivery-{request_id}.request.json"
    result_path = temp_root / f"eao-archive-delivery-{request_id}.result.json"
    request_path.write_text(
        json.dumps(
            {
                "profile": profile,
                "file_ref": file_ref,
                "config": _config_path(),
                "db": _db_path(),
                "cache_dir": str(cache_dir),
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    os.chmod(request_path, 0o600)
    helper_path = Path(__file__).with_name("delivery_stage_helper.py")
    command = [
        "/bin/launchctl",
        "submit",
        "-l",
        label,
        "--",
        sys.executable,
        str(helper_path),
        "--request",
        str(request_path),
        "--result",
        str(result_path),
    ]
    try:
        subprocess.run(
            command,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        deadline = time.monotonic() + 20.0
        payload = None
        while time.monotonic() < deadline:
            if result_path.is_file():
                try:
                    payload = json.loads(
                        result_path.read_text(encoding="utf-8")
                    )
                    break
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.05)
        if not isinstance(payload, dict):
            raise FileResolveError("delivery helper timed out")
        if payload.get("status") != "SUCCESS":
            detail = str(
                payload.get("detail")
                or payload.get("reason")
                or "unavailable"
            )
            raise FileResolveError(f"delivery helper failed: {detail}")
        delivery = payload.get("delivery")
        if not isinstance(delivery, dict) or delivery.get("status") != "READY":
            raise FileResolveError("delivery helper returned invalid result")
        return delivery
    except (subprocess.SubprocessError, OSError) as exc:
        raise FileResolveError(
            f"delivery helper unavailable ({type(exc).__name__})"
        ) from exc
    finally:
        try:
            subprocess.run(
                ["/bin/launchctl", "remove", label],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
        except Exception:
            pass
        for path in (request_path, result_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


@mcp.tool()
def archive_list_directory(
    share: str,
    relpath: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List immediate indexed children of one authorized NAS directory. Pass the full share-relative path when known, or a folder name/ending path when only that is known: a unique authorized match is resolved automatically. AMBIGUOUS returns candidate full paths to choose from; NOT_FOUND means no Catalog match, not a missing NAS folder. Paginate via next_offset. This never walks NAS or reads document bodies. share must be visible to this Profile; relpath='' lists share root."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        with _connect_readonly() as conn:
            return list_directory(
                conn, config, profile=profile, share=share,
                relpath=relpath, limit=limit, offset=offset,
            )
    except ValueError:
        return {"status": "INVALID_REQUEST", "message": "Provide an authorized share, relative directory path, and valid pagination."}
    except (OSError, RuntimeError, sqlite3.Error):
        return _unavailable()


@mcp.tool()
def archive_search(
    query: str = "",
    share: str = "",
    file_type: str = "",
    limit: int = 20,
) -> dict:
    """Primary NAS file-discovery tool. Search the authorized derived Catalog instead of traversing /Volumes or using generic shell/filesystem search. Returns Profile-filtered share + relative-path candidates for follow-up metadata or PDF reads."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        with _connect_readonly() as conn:
            results = search(
                conn,
                config,
                profile=profile,
                query=query,
                share=share,
                ext=file_type,
                limit=limit,
            )
        payload = {
            "status": "SUCCESS",
            "profile": profile,
            "count": len(results),
            "results": results,
        }
        if not results:
            payload["catalog_miss"] = True
            payload["message"] = (
                "No current Catalog match. This does not prove the NAS file "
                "does not exist because Catalog freshness is bounded."
            )
        return payload
    except (OSError, RuntimeError, sqlite3.Error, ValueError):
        return _unavailable()


@mcp.tool()
def archive_refresh_path(share: str, relpath: str) -> dict:
    """Refresh one exact authorized NAS file into the Catalog after a Catalog miss. Use only when the user explicitly says a newly added/moved file exists and provides its exact share + relative path. This verifies only that path, never walks or searches directories, and cannot cross the runtime Profile's share permissions."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        with _connect_readwrite() as conn:
            return refresh_path(
                conn,
                config,
                profile=profile,
                share=share,
                relpath=relpath,
            )
    except ValueError:
        return {
            "status": "INVALID_REQUEST",
            "message": "An exact relative file path inside an authorized share is required.",
        }
    except (OSError, RuntimeError, sqlite3.Error):
        return _unavailable("REFRESH_UNAVAILABLE")


@mcp.tool()
def archive_get_metadata(
    share: str,
    relpath: str,
    prepare_delivery: bool = False,
) -> dict:
    """Read metadata for one Catalog-resolved authorized NAS file. Use archive_search first when the exact share + relative path is unknown. Set prepare_delivery=true only when the user explicitly asks to attach/send exactly this one authorized file to the current EAO chat; this stages a short-lived local transport copy but never returns file bytes or a filesystem path."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        with _connect_readonly() as conn:
            item = get_metadata(
                conn,
                config,
                profile=profile,
                share=share,
                relpath=relpath,
            )
            if item is None:
                return {"status": "NOT_FOUND"}
            payload = {"status": "SUCCESS", "item": item}
            if prepare_delivery:
                payload["delivery"] = _stage_delivery(
                    conn,
                    config,
                    profile=profile,
                    file_ref=item["file_ref"],
                )
            return payload
    except FileResolveError as exc:
        print(
            f"[enterprise-archive] delivery preparation failed: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return {
            "status": "ERROR",
            "reason": "DELIVERY_PREPARATION_FAILED",
            "message": "The authorized file could not be prepared for current-chat delivery.",
        }
    except (OSError, RuntimeError, sqlite3.Error, ValueError):
        return _unavailable()


@mcp.tool()
def archive_read_pdf_text(
    share: str,
    relpath: str,
    page_start: int = 1,
    page_count: int = 5,
    max_chars: int = 12000,
) -> dict:
    """Read text from one authorized PDF after its share + relative path has been resolved through the Catalog. Do not use generic shell/filesystem traversal as a substitute for NAS discovery."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        with _connect_readonly() as conn:
            item = get_metadata(
                conn,
                config,
                profile=profile,
                share=share,
                relpath=relpath,
            )
        if item is None:
            return {"status": "NOT_FOUND"}
        return read_pdf_in_session(
            config,
            item,
            page_start=page_start,
            page_count=page_count,
            max_chars=max_chars,
        )
    except DocumentReadError as exc:
        cause = exc.__cause__
        print(
            f"[enterprise-archive] pdf read failed: code={exc.code} "
            f"cause={type(cause).__name__ if cause else 'none'} "
            f"errno={getattr(cause, 'errno', None)}",
            file=sys.stderr, flush=True,
        )
        return {
            "status": "ERROR",
            "reason": "DOCUMENT_READ_FAILED",
            "detail_code": exc.code,
            "message": "The authorized PDF could not be read; check the failure category and runtime permissions before requesting a re-upload.",
        }
    except (OSError, RuntimeError, sqlite3.Error, ValueError):
        return _unavailable()


@mcp.tool()
def archive_visible_shares() -> dict:
    """List NAS share names visible to this runtime-bound Hermes Profile."""
    try:
        config = load_config(_config_path())
        profile = _profile()
        return {
            "status": "SUCCESS",
            "profile": profile,
            "shares": allowed_shares(config, profile),
        }
    except (OSError, RuntimeError, ValueError):
        return _unavailable()


if __name__ == "__main__":
    mcp.run()
