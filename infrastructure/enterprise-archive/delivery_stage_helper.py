#!/usr/bin/env python3
"""macOS one-shot delivery staging helper.

This helper is launched by launchd only after the MCP process has already
resolved an authorized Catalog item. It accepts no arbitrary source path:
Profile + file_ref are re-authorized against the same read-only Catalog before
one source file is copied into the bounded local delivery cache.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

from catalog import load_config
from file_resolver import FileResolveError, stage_file_ref_for_delivery


def _write_result(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args()

    result_path = Path(args.result)
    try:
        request = json.loads(Path(args.request).read_text(encoding="utf-8"))
        expected = {"profile", "file_ref", "config", "db", "cache_dir"}
        if not isinstance(request, dict) or set(request) != expected:
            raise ValueError("invalid delivery request")
        if not all(isinstance(request[key], str) and request[key] for key in expected):
            raise ValueError("invalid delivery request")
        config = load_config(request["config"])
        conn = sqlite3.connect(f"file:{Path(request['db'])}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            delivery = stage_file_ref_for_delivery(
                conn,
                config,
                profile=request["profile"],
                file_ref=request["file_ref"],
                cache_dir=Path(request["cache_dir"]),
            )
        finally:
            conn.close()
        _write_result(result_path, {"status": "SUCCESS", "delivery": delivery})
        return 0
    except FileResolveError as exc:
        _write_result(
            result_path,
            {
                "status": "ERROR",
                "reason": "DELIVERY_PREPARATION_FAILED",
                "detail": str(exc),
            },
        )
        return 2
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        _write_result(
            result_path,
            {
                "status": "ERROR",
                "reason": "DELIVERY_HELPER_UNAVAILABLE",
                "detail": type(exc).__name__,
            },
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
