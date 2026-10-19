#!/usr/bin/env python3
from __future__ import annotations

import os
import pathlib
import re
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from mcp.server import MCPServer

MCP_NAME = "eao-ledger"
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")
TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
STATUSES = {"drafted", "approved", "published", "rejected", "superseded", "cancelled"}
MAX_LIST_ITEMS = 24
MAX_QUERY = 500
mcp = MCPServer(MCP_NAME)


def _env_ms(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < 100 or value > 30_000:
        raise RuntimeError(f"{name} must be between 100 and 30000 ms")
    return value


def _load_dsn() -> str:
    path = os.getenv("EAIO_LEDGER_DSN_FILE", "").strip()
    if not path:
        raise RuntimeError("EAIO_LEDGER_DSN_FILE is required")
    value = pathlib.Path(path).expanduser().read_text(encoding="utf-8").strip()
    if not value:
        raise RuntimeError("EAIO_LEDGER_DSN_FILE is empty")
    return value


def _runtime_actor_profile() -> str:
    raw = os.getenv("EAIO_LEDGER_ACTOR_PROFILE", "").strip()
    if not raw:
        raise RuntimeError("EAIO_LEDGER_ACTOR_PROFILE is required")
    return _token(raw, "EAIO_LEDGER_ACTOR_PROFILE")


def _text(value: str, name: str, maximum: int, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    out = " ".join(value.strip().split())
    if required and not out:
        raise ValueError(f"{name} is required")
    if len(out) > maximum:
        raise ValueError(f"{name} exceeds {maximum} characters")
    return out


def _token(value: str, name: str, *, type_token: bool = False) -> str:
    out = _text(value, name, 160, required=True)
    pattern = TYPE_RE if type_token else TOKEN_RE
    if not pattern.fullmatch(out):
        raise ValueError(f"{name} has an unsupported format")
    return out


def _status(value: str) -> str:
    out = _text(value, "status", 32, required=True).lower()
    if out not in STATUSES:
        raise ValueError(f"status must be one of {sorted(STATUSES)}")
    return out


def _items(values: list[str] | None, name: str) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > MAX_LIST_ITEMS:
        raise ValueError(f"{name} must be a list with at most {MAX_LIST_ITEMS} items")
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = _text(raw, name, 160, required=True)
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _time(value: str, *, default_now: bool = False) -> datetime:
    raw = value.strip() if isinstance(value, str) else ""
    if not raw:
        if default_now:
            return datetime.now(timezone.utc)
        raise ValueError("timestamp is required")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("timestamp must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed


def _search_text(*parts: Any) -> str:
    flattened: list[str] = []
    for part in parts:
        if isinstance(part, list):
            flattened.extend(str(x) for x in part if str(x).strip())
        elif part is not None and str(part).strip():
            flattened.append(str(part))
    return " ".join(" ".join(flattened).split())


def _public_content(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("created_at", "published_at", "updated_at"):
        value = out.get(key)
        if isinstance(value, datetime):
            out[key] = value.isoformat()
    for key in ("created_event_id", "last_event_id"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    out.pop("search_text", None)
    return out


class LedgerStore:
    def __init__(self) -> None:
        self.dsn = _load_dsn()
        self.connect_timeout_ms = _env_ms("EAIO_LEDGER_CONNECT_TIMEOUT_MS", 1500)
        self.statement_timeout_ms = _env_ms("EAIO_LEDGER_STATEMENT_TIMEOUT_MS", 1500)

    def _connect(self):
        return psycopg.connect(
            self.dsn,
            connect_timeout=max(1, (self.connect_timeout_ms + 999) // 1000),
            options=f"-c statement_timeout={self.statement_timeout_ms}",
            application_name="eao-ledger-mcp",
        )

    def search_content(
        self,
        *,
        query: str,
        content_type: str,
        channel: str,
        status: str,
        product: str,
        application: str,
        audience: str,
        since: datetime | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        clauses = ["TRUE"]
        params: list[Any] = []
        rank_params: list[Any] = []
        if query:
            clauses.append("to_tsvector('simple', c.search_text) @@ websearch_to_tsquery('simple', %s)")
            params.append(query)
            rank_sql = "ts_rank(to_tsvector('simple', c.search_text), websearch_to_tsquery('simple', %s))"
            rank_params.append(query)
        else:
            rank_sql = "0::real"
        if content_type:
            clauses.append("c.content_type = %s")
            params.append(content_type)
        if channel:
            clauses.append("lower(c.channel) = lower(%s)")
            params.append(channel)
        if status:
            clauses.append("c.status = %s")
            params.append(status)
        if product:
            clauses.append("EXISTS (SELECT 1 FROM unnest(c.products) x WHERE lower(x) = lower(%s))")
            params.append(product)
        if application:
            clauses.append("EXISTS (SELECT 1 FROM unnest(c.applications) x WHERE lower(x) = lower(%s))")
            params.append(application)
        if audience:
            clauses.append("EXISTS (SELECT 1 FROM unnest(c.audience) x WHERE lower(x) = lower(%s))")
            params.append(audience)
        if since is not None:
            clauses.append("c.updated_at >= %s")
            params.append(since)
        sql = f"""
            SELECT c.content_id, c.content_type, c.title, c.topic, c.angle, c.purpose,
                   c.brand, c.channel, c.language, c.products, c.applications, c.audience,
                   c.status, c.created_at, c.published_at, c.updated_at, c.reference_url,
                   {rank_sql} AS relevance
            FROM ledger.content_index c
            WHERE {' AND '.join(clauses)}
            ORDER BY relevance DESC, c.updated_at DESC
            LIMIT %s
        """
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, rank_params + params + [limit])
            return [_public_content(dict(row)) or {} for row in cur.fetchall()]

    def get_content(self, content_id: str) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT * FROM ledger.content_index WHERE content_id = %s""",
                (content_id,),
            )
            row = cur.fetchone()
            return _public_content(dict(row)) if row else None

    def record_content(
        self,
        *,
        content_id: str,
        content_type: str,
        title: str,
        topic: str,
        angle: str,
        purpose: str,
        brand: str,
        channel: str,
        language: str,
        products: list[str],
        applications: list[str],
        audience: list[str],
        status: str,
        reference_url: str,
        actor_profile: str,
        occurred_at: datetime,
        idempotency_key: str,
    ) -> dict[str, Any]:
        search_text = _search_text(
            title, topic, angle, purpose, brand, channel, products, applications, audience
        )
        payload = {
            "content_type": content_type,
            "title": title,
            "topic": topic,
            "angle": angle,
            "purpose": purpose,
            "brand": brand,
            "channel": channel,
            "language": language,
            "products": products,
            "applications": applications,
            "audience": audience,
            "status": status,
            "reference_url": reference_url,
        }
        event_type = f"content.{status}"
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT event_id, subject_id FROM ledger.ledger_events WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            prior = cur.fetchone()
            if prior:
                if str(prior["subject_id"]) != content_id:
                    return {
                        "status": "CONFLICT",
                        "reason": "IDEMPOTENCY_KEY_REUSED",
                        "content_id": content_id,
                    }
                return {
                    "status": "ALREADY_RECORDED",
                    "event_id": str(prior["event_id"]),
                    "content_id": prior["subject_id"],
                }
            cur.execute(
                "SELECT content_id FROM ledger.content_index WHERE content_id = %s",
                (content_id,),
            )
            if cur.fetchone():
                return {"status": "CONFLICT", "reason": "CONTENT_ID_EXISTS", "content_id": content_id}
            cur.execute(
                """
                INSERT INTO ledger.ledger_events
                    (event_type, subject_type, subject_id, actor_profile, occurred_at,
                     visibility_scope, payload, idempotency_key)
                VALUES (%s, 'content', %s, %s, %s, 'company', %s, %s)
                RETURNING event_id, recorded_at
                """,
                (event_type, content_id, actor_profile, occurred_at, Jsonb(payload), idempotency_key),
            )
            event = cur.fetchone()
            event_id = event["event_id"]
            published_at = occurred_at if status == "published" else None
            cur.execute(
                """
                INSERT INTO ledger.content_index
                    (content_id, content_type, title, topic, angle, purpose, brand, channel,
                     language, products, applications, audience, status, created_at,
                     published_at, updated_at, reference_url, search_text,
                     created_event_id, last_event_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    content_id, content_type, title, topic, angle, purpose, brand, channel,
                    language, products, applications, audience, status, occurred_at,
                    published_at, occurred_at, reference_url, search_text, event_id, event_id,
                ),
            )
            return {
                "status": "RECORDED",
                "event_id": str(event_id),
                "content_id": content_id,
                "recorded_at": event["recorded_at"].isoformat(),
            }

    def update_content_status(
        self,
        *,
        content_id: str,
        new_status: str,
        expected_status: str,
        reason: str,
        actor_profile: str,
        occurred_at: datetime,
        idempotency_key: str,
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT event_id, subject_id FROM ledger.ledger_events WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            prior = cur.fetchone()
            if prior:
                if str(prior["subject_id"]) != content_id:
                    return {
                        "status": "CONFLICT",
                        "reason": "IDEMPOTENCY_KEY_REUSED",
                        "content_id": content_id,
                    }
                return {
                    "status": "ALREADY_RECORDED",
                    "event_id": str(prior["event_id"]),
                    "content_id": prior["subject_id"],
                }
            cur.execute(
                "SELECT status FROM ledger.content_index WHERE content_id = %s FOR UPDATE",
                (content_id,),
            )
            current = cur.fetchone()
            if not current:
                return {"status": "NOT_FOUND", "content_id": content_id}
            old_status = str(current["status"])
            if expected_status and old_status != expected_status:
                return {
                    "status": "CONFLICT",
                    "reason": "STATUS_CHANGED",
                    "content_id": content_id,
                    "current_status": old_status,
                }
            payload = {"from_status": old_status, "to_status": new_status, "reason": reason}
            cur.execute(
                """
                INSERT INTO ledger.ledger_events
                    (event_type, subject_type, subject_id, actor_profile, occurred_at,
                     visibility_scope, payload, idempotency_key)
                VALUES (%s, 'content', %s, %s, %s, 'company', %s, %s)
                RETURNING event_id, recorded_at
                """,
                (
                    f"content.{new_status}", content_id, actor_profile, occurred_at,
                    Jsonb(payload), idempotency_key,
                ),
            )
            event = cur.fetchone()
            cur.execute(
                """
                UPDATE ledger.content_index
                SET status = %s,
                    published_at = CASE
                        WHEN %s = 'published' AND published_at IS NULL THEN %s
                        ELSE published_at
                    END,
                    updated_at = %s,
                    last_event_id = %s
                WHERE content_id = %s
                """,
                (new_status, new_status, occurred_at, occurred_at, event["event_id"], content_id),
            )
            return {
                "status": "RECORDED",
                "event_id": str(event["event_id"]),
                "content_id": content_id,
                "from_status": old_status,
                "to_status": new_status,
                "recorded_at": event["recorded_at"].isoformat(),
            }


def _store() -> LedgerStore:
    return LedgerStore()


def _unavailable() -> dict[str, Any]:
    return {
        "status": "UNAVAILABLE",
        "reason": "LEDGER_UNAVAILABLE",
        "message": "Ledger history is temporarily unavailable; do not block the parent task.",
    }


@mcp.tool()
def ledger_search_content(
    query: str = "",
    content_type: str = "",
    channel: str = "",
    status: str = "",
    product: str = "",
    application: str = "",
    audience: str = "",
    since: str = "",
    limit: int = 10,
) -> dict:
    """Search prior content/work history. Database failures fail open as LEDGER_UNAVAILABLE."""
    query_v = _text(query, "query", MAX_QUERY)
    content_type_v = _token(content_type, "content_type", type_token=True) if content_type else ""
    channel_v = _text(channel, "channel", 300)
    status_v = _status(status) if status else ""
    product_v = _text(product, "product", 160)
    application_v = _text(application, "application", 160)
    audience_v = _text(audience, "audience", 160)
    since_v = _time(since) if since else None
    limit_v = max(1, min(int(limit), 25))
    try:
        results = _store().search_content(
            query=query_v,
            content_type=content_type_v,
            channel=channel_v,
            status=status_v,
            product=product_v,
            application=application_v,
            audience=audience_v,
            since=since_v,
            limit=limit_v,
        )
        return {"status": "SUCCESS", "count": len(results), "results": results}
    except (psycopg.Error, OSError, RuntimeError):
        return _unavailable()


@mcp.tool()
def ledger_get_content(content_id: str) -> dict:
    """Read one current content-history projection by content_id."""
    content_id_v = _token(content_id, "content_id")
    try:
        row = _store().get_content(content_id_v)
        return {"status": "SUCCESS", "content": row} if row else {"status": "NOT_FOUND", "content_id": content_id_v}
    except (psycopg.Error, OSError, RuntimeError):
        return _unavailable()


@mcp.tool()
def ledger_record_content(
    content_id: str,
    content_type: str,
    title: str,
    topic: str,
    idempotency_key: str,
    status: str = "drafted",
    angle: str = "",
    purpose: str = "",
    brand: str = "",
    channel: str = "",
    language: str = "en",
    products: list[str] | None = None,
    applications: list[str] | None = None,
    audience: list[str] | None = None,
    reference_url: str = "",
    occurred_at: str = "",
) -> dict:
    """Append a content event and create its current projection. Writes are idempotent."""
    args = {
        "content_id": _token(content_id, "content_id"),
        "content_type": _token(content_type, "content_type", type_token=True),
        "title": _text(title, "title", 600, required=True),
        "topic": _text(topic, "topic", 600, required=True),
        "angle": _text(angle, "angle", 1200),
        "purpose": _text(purpose, "purpose", 1200),
        "brand": _text(brand, "brand", 200),
        "channel": _text(channel, "channel", 300),
        "language": _text(language, "language", 32, required=True),
        "products": _items(products, "products"),
        "applications": _items(applications, "applications"),
        "audience": _items(audience, "audience"),
        "status": _status(status),
        "reference_url": _text(reference_url, "reference_url", 2000),
        "actor_profile": _runtime_actor_profile(),
        "occurred_at": _time(occurred_at, default_now=True),
        "idempotency_key": _text(idempotency_key, "idempotency_key", 240, required=True),
    }
    try:
        return _store().record_content(**args)
    except (psycopg.Error, OSError, RuntimeError):
        return _unavailable()


@mcp.tool()
def ledger_update_content_status(
    content_id: str,
    new_status: str,
    idempotency_key: str,
    expected_status: str = "",
    reason: str = "",
    occurred_at: str = "",
) -> dict:
    """Append a lifecycle event and update the query projection with optimistic status checking."""
    args = {
        "content_id": _token(content_id, "content_id"),
        "new_status": _status(new_status),
        "expected_status": _status(expected_status) if expected_status else "",
        "reason": _text(reason, "reason", 1200),
        "actor_profile": _runtime_actor_profile(),
        "occurred_at": _time(occurred_at, default_now=True),
        "idempotency_key": _text(idempotency_key, "idempotency_key", 240, required=True),
    }
    try:
        return _store().update_content_status(**args)
    except (psycopg.Error, OSError, RuntimeError):
        return _unavailable()


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
