#!/usr/bin/env python3
"""Read-only Company Knowledge MCP. One approved WeKnora KB; no mutation tools."""
from __future__ import annotations
import os
import re
from urllib.parse import urlsplit
from typing import Any
import requests
from mcp.server import MCPServer

server = MCPServer("eao-company-knowledge")


def settings() -> tuple[str, str, str]:
    base = os.environ.get("WEKNORA_BASE_URL", "").rstrip("/")
    key = os.environ.get("WEKNORA_API_KEY", "")
    kb = os.environ.get("EAIO_WEKNORA_KB_ID", "")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Invalid WeKnora API endpoint")
    if not base.endswith("/api/v1") or parsed.query or parsed.fragment:
        raise ValueError("WeKnora API URL must point to /api/v1")
    if len(key) < 12 or not re.fullmatch(r"[A-Za-z0-9-]{8,128}", kb):
        raise ValueError("Missing scoped API key or bound Knowledge Base ID")
    return base, key, kb


def search_knowledge(query: str, limit: int = 8) -> dict[str, Any]:
    if not query.strip() or len(query) > 1000:
        raise ValueError("Search text must contain 1–1000 characters")
    count = max(1, min(int(limit), 25))
    base, key, kb = settings()
    response = requests.post(
        f"{base}/knowledge-bases/{kb}/hybrid-search",
        headers={"X-API-Key": key, "Accept": "application/json"},
        json={"query_text": query.strip(), "match_count": count,
              "vector_threshold": 0.0, "keyword_threshold": 0.0},
        timeout=20,
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Unexpected WeKnora response")
    if isinstance(result.get("data"), list):
        result["data"] = result["data"][:count]
    return result


@server.tool()
def hybrid_search(query: str, limit: int = 8) -> dict:
    """Retrieve cited company facts from the sole authorized WeKnora KB.

    Only repeat facts supported by the returned sources; never invent details.
    """
    return search_knowledge(query, limit)


if __name__ == "__main__":
    server.run()
