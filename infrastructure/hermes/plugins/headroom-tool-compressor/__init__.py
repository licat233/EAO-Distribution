"""EAO Headroom tool-result compressor."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

_DEFAULT_SKIP = {
    "terminal", "execute_code",
    "memory", "skill_manage", "skill_view", "skills_list",
    "read_file", "write_file", "patch",
}


def _skip_compression(tool_name: str) -> bool:
    if tool_name in _DEFAULT_SKIP:
        return True
    # Wiki page reads are exact authority retrieval, not summarization. Headroom
    # can preserve success-like metadata while dropping the page body, which
    # breaks downstream fail-closed Skills. Keep these results verbatim; normal
    # Hermes result spillover still protects the context from oversized output.
    return tool_name == "wiki_read_page" or tool_name.endswith("__wiki_read_page")


def _get(ctx: Any, key: str, default: Any) -> Any:
    try:
        return ctx.get_config(key, default)
    except Exception:
        return default


def register(ctx: Any) -> None:
    endpoint = str(_get(ctx, "endpoint", "http://127.0.0.1:8788")).rstrip("/")
    compression_model = str(_get(ctx, "compression_model", "")).strip()
    min_chars = int(_get(ctx, "min_chars", 12000))
    min_saved_tokens = int(_get(ctx, "min_saved_tokens", 256))
    timeout = max(0.1, float(_get(ctx, "timeout_seconds", 1.0)))
    target_ratio = float(_get(ctx, "target_ratio", 0.5))

    def transform_tool_result(
        tool_name: str = "",
        result: Any = None,
        status: str = "ok",
        tool_call_id: str | None = None,
        **_: Any,
    ) -> str | None:
        if status != "ok" or _skip_compression(tool_name):
            return None
        if not compression_model:
            return None
        if not isinstance(result, str) or len(result) < min_chars:
            return None

        body = {
            "messages": [{
                "role": "tool",
                "tool_call_id": tool_call_id or "eao-headroom",
                "content": result,
            }],
            "model": compression_model,
            "config": {"protect_recent": 0, "target_ratio": target_ratio},
        }
        req = urllib.request.Request(
            endpoint + "/v1/compress",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                payload = json.loads(response.read())
        except Exception:
            return None

        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            return None
        compressed = messages[0].get("content") if isinstance(messages[0], dict) else None
        saved = payload.get("tokens_saved", 0)
        if not isinstance(compressed, str) or not isinstance(saved, (int, float)):
            return None
        if saved < min_saved_tokens or len(compressed) >= len(result):
            return None
        return compressed

    ctx.register_hook("transform_tool_result", transform_tool_result)
