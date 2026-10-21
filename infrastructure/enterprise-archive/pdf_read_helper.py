#!/usr/bin/env python3
"""Bounded macOS PDF reader in launchd's NAS-capable user session.

The MCP service has already authorized the Catalog item. The helper independently
checks the same Profile/file_ref against the read-only Catalog and the live
NAS path. It accepts no arbitrary source filesystem path.
"""
from __future__ import annotations

import argparse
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

from catalog import get_metadata, load_config
from document_reader import DocumentReadError, read_pdf_text
from file_ref import FileRefError, parse_file_ref


def _write_result(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(path.name + f".tmp-{os.getpid()}")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            os.chmod(temp, 0o600)
            json.dump(payload, stream, ensure_ascii=False)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _helper(request_path: Path, result_path: Path) -> int:
    try:
        req = json.loads(request_path.read_text(encoding="utf-8"))
        expected = {"profile", "file_ref", "config", "db", "page_start", "page_count", "max_chars"}
        if not isinstance(req, dict) or set(req) != expected:
            raise ValueError("invalid PDF read request")
        if not all(isinstance(req[k], str) and req[k] for k in ("profile", "file_ref", "config", "db")):
            raise ValueError("invalid PDF read request")
        if not all(type(req[k]) is int for k in ("page_start", "page_count", "max_chars")):
            raise ValueError("invalid PDF read limits")
        share, relpath = parse_file_ref(req["file_ref"])
        config = load_config(req["config"])
        with sqlite3.connect(f"file:{Path(req['db'])}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            item = get_metadata(conn, config, profile=req["profile"], share=share, relpath=relpath)
        if not item or item.get("is_dir") or item.get("file_ref") != req["file_ref"]:
            raise DocumentReadError("authorized PDF unavailable", "FILE_ACCESS_FAILED")
        result = read_pdf_text(config, item, page_start=req["page_start"],
                               page_count=req["page_count"], max_chars=req["max_chars"])
        _write_result(result_path, {"status": "SUCCESS", "result": result})
        return 0
    except DocumentReadError as exc:
        _write_result(result_path, {"status": "ERROR", "detail_code": exc.code})
        return 2
    except (OSError, ValueError, sqlite3.Error, RuntimeError, FileRefError) as exc:
        _write_result(result_path, {"status": "ERROR", "detail_code": "READ_CONTEXT_UNAVAILABLE",
                                    "cause": type(exc).__name__})
        return 2


def read_pdf_in_session(config: dict, item: dict, *, page_start: int, page_count: int,
                        max_chars: int) -> dict:
    """Normal MCP read first; on macOS EPERM retry in the existing launchd user session."""
    try:
        return read_pdf_text(config, item, page_start=page_start, page_count=page_count,
                             max_chars=max_chars)
    except DocumentReadError as exc:
        if sys.platform != "darwin" or exc.code != "PERMISSION_DENIED":
            raise

    profile = os.environ.get("EAIO_ARCHIVE_PROFILE", "").strip()
    db = os.environ.get("EAIO_ARCHIVE_DB", "").strip()
    cfg = os.environ.get("EAIO_ARCHIVE_CONFIG_FILE", "").strip()
    if not profile or not db or not cfg or not item.get("file_ref"):
        raise DocumentReadError("Archive runtime configuration unavailable", "READ_CONTEXT_UNAVAILABLE")

    token = uuid.uuid4().hex
    temp_root = Path(tempfile.gettempdir())
    request_path = temp_root / f"eao-archive-pdf-{token}.request.json"
    result_path = temp_root / f"eao-archive-pdf-{token}.result.json"
    label = f"ai.eao.archive-pdf.{token}"
    try:
        with request_path.open("x", encoding="utf-8") as stream:
            os.chmod(request_path, 0o600)
            json.dump({"profile": profile, "file_ref": item["file_ref"], "config": cfg, "db": db,
                       "page_start": int(page_start), "page_count": int(page_count),
                       "max_chars": int(max_chars)}, stream, ensure_ascii=False)
        command = ["/bin/launchctl", "submit", "-l", label, "--",
                   sys.executable, str(Path(__file__).resolve()), "--request", str(request_path),
                   "--result", str(result_path)]
        subprocess.run(command, check=True, timeout=3, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 22
        while time.monotonic() < deadline:
            if result_path.is_file():
                try:
                    reply = json.loads(result_path.read_text(encoding="utf-8"))
                    if reply.get("status") == "SUCCESS" and isinstance(reply.get("result"), dict):
                        return reply["result"]
                    raise DocumentReadError("session PDF read failed",
                                            str(reply.get("detail_code") or "READ_CONTEXT_UNAVAILABLE"))
                except json.JSONDecodeError:
                    pass
            time.sleep(0.05)
        raise DocumentReadError("session PDF reader timed out", "READ_CONTEXT_UNAVAILABLE")
    except (subprocess.SubprocessError, OSError) as exc:
        raise DocumentReadError("session PDF reader unavailable", "READ_CONTEXT_UNAVAILABLE") from exc
    finally:
        try:
            subprocess.run(["/bin/launchctl", "remove", label], timeout=2, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
        for path in (request_path, result_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(_helper(args.request, args.result))
