#!/usr/bin/env python3
"""Non-mutating, real stdio MCP acceptance probe using isolated MCP Python.

This runs only on an explicitly qualified customer fixture. It is NOT
permission to query ARMOR/Sunylive company records or perform Ledger writes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


def structured(result):
    if getattr(result, "isError", False):
        raise ValueError("Native MCP tool returned protocol error")
    value = getattr(result, "structuredContent", None)
    if isinstance(value, dict):
        return value.get("result", value) if set(value) == {"result"} else value
    for block in getattr(result, "content", []) or []:
        item = getattr(block, "text", None)
        if isinstance(item, str):
            try:
                payload = json.loads(item)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                continue
    raise ValueError("MCP result has no structured JSON response")


def validate_archive(visible: dict, found: dict, denied: dict, metadata: dict,
                     *, allowed_share: str, denied_share: str, marker: str,
                     pdf: dict | None = None, expected_pdf_marker: str | None = None,
                     denied_pdf: dict | None = None) -> dict:
    if (visible.get("status") != "SUCCESS"
            or allowed_share not in visible.get("shares", [])
            or denied_share in visible.get("shares", [])):
        raise ValueError("Archive Profile share ACL or visibility invalid")
    if (found.get("status") != "SUCCESS"
            or found.get("profile") != os.environ["EAIO_ARCHIVE_PROFILE"]
            or found.get("count", 0) < 1
            or not any(marker in str(item.get("name", ""))
                       for item in found.get("results", []))):
        raise ValueError("Approved fixture was not retrieved via native MCP")
    if (denied.get("status") != "SUCCESS" or denied.get("count") != 0
            or denied.get("results")):
        raise ValueError("Cross-share search disclosed a forbidden result")
    if metadata.get("status") != "NOT_FOUND":
        raise ValueError("Cross-share metadata lookup did not refuse access")
    checks = {"archive_native_read": "PASS", "archive_cross_share_denial": "PASS"}
    if expected_pdf_marker is not None:
        if (not isinstance(pdf, dict)
                or pdf.get("status") != "SUCCESS"
                or not isinstance(pdf.get("text"), str)
                or expected_pdf_marker not in pdf["text"]
                or pdf.get("truncated") is True
                or pdf.get("page_start") != 1):
            raise ValueError("Authorized PDF text extraction from the real MCP runtime failed")
        checks["archive_pdf_text_read"] = "PASS"
        if not isinstance(denied_pdf, dict) or denied_pdf.get("status") != "NOT_FOUND":
            raise ValueError("Cross-share PDF body read did not enforce Profile denial")
        checks["archive_pdf_cross_share_denial"] = "PASS"
    return checks


def validate_ledger(result: dict, *, content_id: str, marker: str) -> dict:
    item = result.get("content")
    if (result.get("status") != "SUCCESS" or not isinstance(item, dict)
            or item.get("content_id") != content_id
            or marker not in str(item.get("title", ""))):
        raise ValueError("Dedicated company Ledger fixture read did not match")
    return {"ledger_native_read": "PASS", "ledger_fixture_grounding": "PASS"}


async def run(component: str, script: Path, expected: list[str], fixture: dict):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if component not in ("archive", "ledger"):
        raise ValueError("Unknown native capability")
    names = {
        "archive": ("archive_visible_shares", "archive_search", "archive_get_metadata"),
        "ledger": ("ledger_get_content",),
    }[component]
    if not set(names).issubset(set(expected)):
        raise ValueError("Acceptance probes must be explicitly granted by this Profile")
    env = dict(os.environ)
    server = StdioServerParameters(command=sys.executable, args=[str(script)], env=env)
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            available = {item.name for item in (await client.list_tools()).tools}
            if not set(expected).issubset(available):
                raise ValueError("Expected native MCP implementation tools missing")
            # The unmediated stdio server may advertise more tools. Employee
            # exposure must be proven separately from Hermes Profile config.
            if component == "archive":
                share = fixture["allowed_share"]
                denied_share = fixture["denied_share"]
                query = fixture["query"]
                marker = fixture["expected_filename_marker"]
                relpath = fixture["denied_relpath"]
                a = structured(await client.call_tool("archive_visible_shares", {}))
                b = structured(await client.call_tool(
                    "archive_search", {"share": share, "query": query, "limit": 8}))
                c = structured(await client.call_tool(
                    "archive_search", {"share": denied_share, "query": "", "limit": 8}))
                d = structured(await client.call_tool(
                    "archive_get_metadata",
                    {"share": denied_share, "relpath": relpath}))
                pdf = None
                denied_pdf = None
                expected_pdf_marker = fixture.get("expected_pdf_text_marker")
                if "archive_read_pdf_text" in expected:
                    if not fixture.get("pdf_relpath") or not expected_pdf_marker:
                        raise ValueError("PDF tool requires a known authorized PDF fixture")
                    pdf = structured(await client.call_tool(
                        "archive_read_pdf_text",
                        {"share": share, "relpath": fixture["pdf_relpath"],
                         "page_start": 1, "page_count": 1, "max_chars": 12000}))
                    denied_pdf = structured(await client.call_tool(
                        "archive_read_pdf_text",
                        {"share": denied_share, "relpath": relpath,
                         "page_start": 1, "page_count": 1, "max_chars": 12000}))
                return validate_archive(
                    a, b, c, d, allowed_share=share,
                    denied_share=denied_share, marker=marker,
                    pdf=pdf, expected_pdf_marker=expected_pdf_marker,
                    denied_pdf=denied_pdf)
            result = structured(await client.call_tool(
                "ledger_get_content", {"content_id": fixture["content_id"]}))
            return validate_ledger(
                result, content_id=fixture["content_id"],
                marker=fixture["expected_title_marker"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--component", choices=("archive", "ledger"), required=True)
    ap.add_argument("--server-script", type=Path, required=True)
    ap.add_argument("--expected-tools", required=True)
    ap.add_argument("--fixture", type=Path, required=True)
    args = ap.parse_args()
    # Never allow arbitrary script execution through this qualified helper.
    base = Path(__file__).resolve().parents[1]
    expected_script = base / ("infrastructure/enterprise-archive/mcp_server.py"
                              if args.component == "archive"
                              else "infrastructure/ledger/adapter.py")
    if args.server_script != expected_script or args.server_script.is_symlink():
        raise ValueError("Unexpected native MCP implementation path")
    if not args.fixture.is_absolute() or args.fixture.is_symlink():
        raise ValueError("Expected protected absolute fixture")
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))[args.component]
    names = args.expected_tools.split(",")
    if len(names) != len(set(names)) or not names:
        raise ValueError("Duplicate or missing Profile MCP grants")
    outcome = asyncio.run(run(args.component, args.server_script, names, fixture))
    print(json.dumps({"component": args.component, "checks": outcome,
                      "status": "NATIVE_MCP_PROBES_PASS_HERMES_E2E_PENDING"},
                     sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
