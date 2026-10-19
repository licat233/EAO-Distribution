#!/usr/bin/env python3
from __future__ import annotations
import os, pathlib, re
from typing import Any
import requests
from mcp.server import MCPServer

MCP_NAME = "eaio-weknora-wiki"
DEFAULT_TIMEOUT = 20
MAX_CONTENT_CHARS = 250_000
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
mcp = MCPServer(MCP_NAME)

def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value

def _load_api_key() -> str:
    key_file = os.getenv("EAIO_WEKNORA_WIKI_API_KEY_FILE", "").strip()
    if key_file:
        value = pathlib.Path(key_file).expanduser().read_text(encoding="utf-8").strip()
        if not value:
            raise RuntimeError("EAIO_WEKNORA_WIKI_API_KEY_FILE is empty")
        return value
    return _required_env("WEKNORA_API_KEY")

def _allowed_prefixes() -> tuple[str, ...]:
    raw = os.getenv("EAIO_WEKNORA_WIKI_ALLOWED_PREFIXES", "").strip()
    if not raw:
        return ()
    out = []
    for item in raw.split(","):
        prefix = item.strip().strip("/")
        if prefix:
            out.append(prefix + "/")
    return tuple(out)

def _mutation_mode() -> str:
    mode = os.getenv("EAIO_WEKNORA_WIKI_MUTATIONS", "none").strip().lower()
    if mode not in {"none", "create", "append", "full"}:
        raise RuntimeError("EAIO_WEKNORA_WIKI_MUTATIONS must be none, create, append, or full")
    return mode

def _require_mutation(required: str) -> None:
    mode = _mutation_mode()
    if required == "create" and mode in {"create", "full"}:
        return
    if required == "append" and mode in {"append", "full"}:
        return
    if required == "full" and mode == "full":
        return
    raise PermissionError(f"Wiki mutation disabled (mode={mode}, required={required})")

def _normalize_slug(slug: str, *, write: bool = False) -> str:
    value = slug.strip().strip("/")
    if not value or len(value) > 240:
        raise ValueError("slug must be 1-240 characters")
    if not SLUG_RE.fullmatch(value) or ".." in value.split("/"):
        raise ValueError("slug contains unsupported characters or path traversal")
    if write:
        prefixes = _allowed_prefixes()
        if prefixes and not any((value + "/").startswith(p) for p in prefixes):
            raise PermissionError("slug is outside EAIO_WEKNORA_WIKI_ALLOWED_PREFIXES")
    return value

def _validate_content(content: str) -> str:
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    if len(content) > MAX_CONTENT_CHARS:
        raise ValueError(f"content exceeds {MAX_CONTENT_CHARS} characters")
    return content

class WikiClient:
    def __init__(self) -> None:
        self.base_url = _required_env("WEKNORA_BASE_URL").rstrip("/")
        self.kb_id = _required_env("EAIO_WEKNORA_WIKI_KB_ID")
        self.session = requests.Session()
        self.session.headers.update({
            "X-API-Key": _load_api_key(),
            "Accept": "application/json",
            "Content-Type": "application/json",
        })

    def _url(self, suffix: str) -> str:
        return f"{self.base_url}/knowledgebase/{self.kb_id}/wiki/{suffix.lstrip('/')}"

    def _api_url(self, suffix: str) -> str:
        return f"{self.base_url}/{suffix.lstrip('/')}"

    @staticmethod
    def _body(response: requests.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            return {"raw": response.text[:1000]}

    def _get(self, suffix: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.session.get(self._url(suffix), params=params, timeout=DEFAULT_TIMEOUT)
        r.raise_for_status()
        body = self._body(r)
        if not isinstance(body, dict):
            raise RuntimeError("unexpected Wiki response")
        return body

    def get_page(self, slug: str) -> dict[str, Any] | None:
        r = self.session.get(self._url(f"pages/{slug}"), timeout=DEFAULT_TIMEOUT)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        body = self._body(r)
        if not isinstance(body, dict):
            raise RuntimeError("unexpected Wiki page response")
        return body

    def search(self, query: str, limit: int) -> dict[str, Any]:
        return self._get("search", {"q": query, "limit": limit})

    def index(self, limit: int) -> dict[str, Any]:
        return self._get("index", {"limit": limit})

    def _resolve_knowledge_titles(self, titles: list[str]) -> list[str]:
        wanted = {title.strip(): None for title in titles if title.strip()}
        if not wanted:
            return []
        page = 1
        page_size = 100
        while True:
            r = self.session.get(
                self._api_url(f"knowledge-bases/{self.kb_id}/knowledge"),
                params={"page": page, "page_size": page_size},
                timeout=DEFAULT_TIMEOUT,
            )
            r.raise_for_status()
            body = self._body(r)
            if not isinstance(body, dict):
                raise RuntimeError("unexpected knowledge-list response")
            rows = body.get("data") or []
            if not isinstance(rows, list):
                raise RuntimeError("unexpected knowledge-list data")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                title = str(row.get("title") or row.get("file_name") or "").strip()
                if title in wanted and wanted[title] is None:
                    wanted[title] = str(row.get("id") or "").strip()
            if all(wanted.values()):
                break
            total = int(body.get("total") or 0)
            if not rows or page * page_size >= total:
                break
            page += 1
        missing = [title for title, knowledge_id in wanted.items() if not knowledge_id]
        if missing:
            raise ValueError(f"knowledge title not found in configured Company Knowledge: {missing}")
        return [str(wanted[title]) for title in wanted]

    def knowledge_search(
        self,
        query: str,
        knowledge_titles: list[str] | None = None,
        knowledge_ids: list[str] | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        ids = [item.strip() for item in (knowledge_ids or []) if item.strip()]
        if knowledge_titles:
            ids.extend(self._resolve_knowledge_titles(knowledge_titles))
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise ValueError("knowledge_search requires knowledge_titles or knowledge_ids")
        match_count = max(1, min(int(limit), 50))
        payload: dict[str, Any] = {
            "query_text": query,
            "vector_threshold": 0.0,
            "keyword_threshold": 0.0,
            "match_count": match_count,
            "knowledge_ids": ids,
        }
        r = self.session.post(
            self._api_url(f"knowledge-bases/{self.kb_id}/hybrid-search"),
            json=payload,
            timeout=DEFAULT_TIMEOUT,
        )
        r.raise_for_status()
        body = self._body(r)
        if not isinstance(body, dict):
            raise RuntimeError("unexpected scoped hybrid-search response")
        rows = body.get("data")
        if isinstance(rows, list):
            body["data"] = rows[:match_count]
        return body

    def create_page(self, payload: dict[str, Any]) -> dict[str, Any]:
        slug = str(payload.get("slug") or "").strip()
        if not slug:
            raise ValueError("create payload requires slug")

        # WeKnora v0.8.0 currently surfaces duplicate-slug INSERT violations as
        # HTTP 500 instead of 409. Preflight the slug so normal duplicate
        # creation is deterministic, then re-read after a 5xx to normalize the
        # remaining concurrent-create race without hiding unrelated server errors.
        existing = self.get_page(slug)
        if existing is not None:
            return {
                "status": "CONFLICT",
                "http_status": 409,
                "current_version": existing.get("version"),
                "response": {"error": "Wiki page already exists"},
            }

        r = self.session.post(self._url("pages"), json=payload, timeout=DEFAULT_TIMEOUT)
        body = self._body(r)
        if r.status_code == 409:
            return {"status": "CONFLICT", "http_status": 409, "response": body}
        if r.status_code >= 500:
            existing = self.get_page(slug)
            if existing is not None:
                return {
                    "status": "CONFLICT",
                    "http_status": 409,
                    "upstream_status": r.status_code,
                    "current_version": existing.get("version"),
                    "response": {"error": "Wiki page already exists"},
                }
        r.raise_for_status()
        return {"status": "SUCCESS", "http_status": r.status_code, "page": body}

    def update_page(self, slug: str, expected_version: int, payload: dict[str, Any]) -> dict[str, Any]:
        r = self.session.put(
            self._url(f"pages/{slug}"),
            json={"version": expected_version, **payload},
            timeout=DEFAULT_TIMEOUT,
        )
        body = self._body(r)
        if r.status_code == 409:
            current = body.get("current_version") if isinstance(body, dict) else None
            return {"status": "CONFLICT", "http_status": 409, "current_version": current, "response": body}
        r.raise_for_status()
        return {"status": "SUCCESS", "http_status": r.status_code, "page": body}

def _client() -> WikiClient:
    return WikiClient()

@mcp.tool()
def wiki_search(query: str, limit: int = 10) -> dict:
    """Search the configured Company Knowledge Wiki."""
    if not query.strip():
        raise ValueError("query must not be empty")
    return _client().search(query.strip(), max(1, min(int(limit), 50)))

@mcp.tool()
def wiki_read_page(slug: str) -> dict:
    """Read one authorized Company Knowledge Wiki page by slug.

    A resolved page is not considered readable unless the upstream detail
    response contains a non-empty Markdown body. This prevents metadata-only
    responses from masquerading as successful authoritative reads.
    """
    safe_slug = _normalize_slug(slug)
    page = _client().get_page(safe_slug)
    if page is None:
        return {"status": "NOT_FOUND", "slug": safe_slug}

    content = page.get("content")
    if not isinstance(content, str):
        raise RuntimeError("WIKI_PAGE_BODY_UNAVAILABLE")
    if not content.strip():
        raise RuntimeError("WIKI_PAGE_BODY_EMPTY")
    _validate_content(content)
    return page

@mcp.tool()
def wiki_index_view(limit: int = 50) -> dict:
    """Read the structured Company Knowledge Wiki index."""
    return _client().index(max(1, min(int(limit), 200)))

@mcp.tool()
def knowledge_search(
    query: str,
    knowledge_titles: list[str] | None = None,
    knowledge_ids: list[str] | None = None,
    limit: int = 10,
) -> dict:
    """Search exact Company Knowledge documents by stable title or runtime ID.

    A document scope is required. Use this for structured datasets so unrelated Company
    Knowledge documents cannot outrank the intended source. Stable knowledge_titles are
    preferred over runtime IDs.
    """
    if not query.strip():
        raise ValueError("query must not be empty")
    return _client().knowledge_search(
        query.strip(),
        knowledge_titles=knowledge_titles,
        knowledge_ids=knowledge_ids,
        limit=max(1, min(int(limit), 50)),
    )

@mcp.tool()
def wiki_create_page(slug: str, title: str, content: str, summary: str = "", page_type: str = "concept", status: str = "published") -> dict:
    """Create a Wiki page. Requires mutation mode create or full."""
    _require_mutation("create")
    payload = {
        "slug": _normalize_slug(slug, write=True),
        "title": title.strip(),
        "content": _validate_content(content),
        "summary": summary.strip(),
        "page_type": page_type.strip() or "concept",
        "status": status.strip() or "published",
    }
    return _client().create_page(payload)

@mcp.tool()
def wiki_update_page(slug: str, expected_version: int, content: str, title: str = "", summary: str = "") -> dict:
    """Update a Wiki page with optimistic concurrency. Requires full mode."""
    _require_mutation("full")
    if expected_version < 1:
        raise ValueError("expected_version must be >= 1")
    payload: dict[str, Any] = {"content": _validate_content(content)}
    if title.strip():
        payload["title"] = title.strip()
    if summary.strip():
        payload["summary"] = summary.strip()
    return _client().update_page(_normalize_slug(slug, write=True), expected_version, payload)

@mcp.tool()
def wiki_append_page(slug: str, markdown: str) -> dict:
    """Append Markdown without blind overwrite. Requires append or full mode."""
    _require_mutation("append")
    safe_slug = _normalize_slug(slug, write=True)
    addition = _validate_content(markdown).strip()
    if not addition:
        raise ValueError("markdown must not be empty")
    client = _client()
    page = client.get_page(safe_slug)
    if page is None:
        return {"status": "NOT_FOUND", "message": "page does not exist; maintainer must create it first"}
    version = int(page.get("version") or 0)
    if version < 1:
        raise RuntimeError("existing page has no usable version")
    current = str(page.get("content") or "").rstrip()
    merged = f"{current}\n\n{addition}\n" if current else f"{addition}\n"
    _validate_content(merged)
    return client.update_page(safe_slug, version, {"content": merged})

def main() -> None:
    mcp.run()

if __name__ == "__main__":
    main()
