"""
title: EAO Assistant Progress
author: Enterprise AI Office Blueprint
version: 1.2.1
required_open_webui: v0.11.4 reference line

Scoped Open WebUI stream filter for safe Hermes operational progress metadata
and a bounded execution trace.

This filter does not display Hermes arguments, outputs, private chain-of-thought, prompts,
paths, or URLs. It keeps upstream Chat Completions events unchanged (including native
reasoning_content when the provider supplies a reasoning summary) and uses Open WebUI's
native collapsible status history as a safe assistant execution trace.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit


log = logging.getLogger(__name__)

StatusEmitter = Callable[[dict[str, Any]], Awaitable[Any]]

THINKING = "Assistant is working…"
PREPARING_RESPONSE = "Preparing final response…"
COMPLETE = "Execution complete"
REQUEST_ERROR = "Execution could not be completed"
SKILL_LOADED = "loaded"
UNKNOWN_KNOWLEDGE = "Knowledge Base"

_SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SENSITIVE_TEXT_MARKERS = (
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "password",
    "secret",
    "token",
)
_INTERNAL_TOOL_MARKERS = (
    "api",
    "auth",
    "credential",
    "internal",
    "password",
    "secret",
    "token",
)
_SKILL_TOOLS = {"skill_view"}
_NON_TRACE_TOOL_NAMES = {"skills_list", "tool_describe", "tool_search"}
_KNOWLEDGE_TOOL_MARKERS = ("weknora",)
_KNOWLEDGE_OPERATIONS = {
    "get_knowledge",
    "get_knowledge_base",
    "hybrid_search",
    "list_chunks",
    "list_knowledge",
    "list_knowledge_bases",
}
_SOURCE_CONTAINER_KEYS = {"citations", "sources"}
_URL_CITATION_TYPE = "url_citation"


class _TurnState:
    """Ephemeral state for one assistant turn, keyed by Open WebUI message ID."""

    def __init__(self, started_at: float):
        self.started_at = started_at
        self.response_started = False
        self.trace_rows: set[str] = set()
        self.source_keys: set[str] = set()
        self.duration_emitted = False

_KNOWLEDGE_MARKERS = ("weknora", "knowledge", "retriev")
_WEB_MARKERS = (
    "enterprise-web-research",
    "web_search",
    "websearch",
    "web_fetch",
    "browser",
    "firecrawl",
    "research",
)
_TOOLSCOUT_MARKERS = (
    "toolscout",
    "tool_scout",
    "tool_discover",
    "advise_tool_use",
    "query_registry",
    "detect_candidates",
)
_SKILL_MARKERS = ("skill",)
_LEDGER_MARKERS = (
    "eao-ledger",
    "ledger_search_content",
    "ledger_get_content",
    "ledger_record_content",
    "ledger_update_content_status",
)
_APPROVED_TOOL_MARKERS = (
    "department-reconciler",
    "department_reconciler",
    "email-governance",
    "email_governance",
)
_START_STATES = {"running", "started", "in_progress", "in-progress"}
_TERMINAL_FINISH_REASONS = {"stop", "length", "content_filter"}


def _tool_status_label(tool: Any) -> str:
    """Map a Hermes tool identifier to a fixed, user-safe label."""

    if not isinstance(tool, str):
        return "Working…"

    name = tool[:256].lower()
    if any(marker in name for marker in _KNOWLEDGE_MARKERS):
        return "Searching Company Knowledge…"
    if any(marker in name for marker in _TOOLSCOUT_MARKERS):
        return "Finding an approved tool…"
    if any(marker in name for marker in _SKILL_MARKERS):
        return "Running a skill…"
    if any(marker in name for marker in _LEDGER_MARKERS):
        return "Checking work history…"
    if any(marker in name for marker in _WEB_MARKERS):
        return "Researching the web…"
    if any(marker in name for marker in _APPROVED_TOOL_MARKERS):
        return "Using an approved tool…"
    return "Working…"


def _tool_leaf(tool: Any) -> str:
    """Return only the final component of a tool identifier."""

    if not isinstance(tool, str):
        return ""
    return re.split(r"__|[/.:]", tool.strip().lower())[-1]


def _safe_identifier(value: Any) -> str | None:
    """Accept a short identifier, never a path, prose label, or payload."""

    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or _CONTROL_RE.search(candidate) or not _SAFE_IDENTIFIER_RE.fullmatch(candidate):
        return None
    if ".." in candidate:
        return None
    return candidate


def _safe_text(value: Any, *, max_length: int = 256) -> str | None:
    """Accept safe display metadata without accepting secrets or internal paths."""

    if not isinstance(value, str):
        return None
    candidate = value.strip()
    lowered = candidate.lower()
    if (
        not candidate
        or len(candidate) > max_length
        or _CONTROL_RE.search(candidate)
        or any(marker in lowered for marker in _SENSITIVE_TEXT_MARKERS)
        or "://" in candidate
        or candidate.startswith(("/", "\\"))
    ):
        return None
    return candidate


def _is_skill_tool(tool: Any) -> bool:
    return _tool_leaf(tool) in _SKILL_TOOLS


def _skill_trace_name(event: dict[str, Any]) -> str:
    """Use only Hermes' structured skill label; otherwise use the safe fallback."""

    for key in ("skill_name", "skill", "label"):
        identifier = _safe_identifier(event.get(key))
        if identifier:
            return identifier
    return SKILL_LOADED


def _knowledge_source_label(event: dict[str, Any]) -> str | None:
    """Map an observed EAO WeKnora call using explicit friendly-name metadata.

    Tool namespace, Profile, and scoped KB visibility do not prove which KB a
    request used. Without an explicit approved friendly name in the event,
    keep the trace truthful and use the generic fallback.
    """

    tool = event.get("tool")
    if not isinstance(tool, str):
        return None
    normalized = tool.strip().lower()
    leaf = _tool_leaf(normalized)
    if leaf not in _KNOWLEDGE_OPERATIONS or not any(marker in normalized for marker in _KNOWLEDGE_TOOL_MARKERS):
        return None

    approved_names = {
        "company knowledge": "Company Knowledge",
        "management knowledge": "Management Knowledge",
    }
    for key in ("knowledge_base_name", "knowledge_base"):
        value = event.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("display_name")
        friendly = _safe_text(value, max_length=128)
        if friendly and friendly.casefold() in approved_names:
            return approved_names[friendly.casefold()]

    return UNKNOWN_KNOWLEDGE


def _tool_trace_label(tool: Any) -> str | None:
    """Map an observed tool start to a concise safe trace label."""

    if not isinstance(tool, str):
        return None
    normalized = tool.strip().lower()
    leaf = _tool_leaf(normalized)
    if not leaf or leaf in _NON_TRACE_TOOL_NAMES or _is_skill_tool(normalized):
        return None
    if any(marker in normalized for marker in ("enterprise-web-research", "enterprise_web_research")) or any(
        marker in normalized for marker in ("web_search", "websearch", "web_fetch", "firecrawl")
    ):
        return "Web Research"
    if any(marker in normalized for marker in _TOOLSCOUT_MARKERS):
        return "ToolScout"
    if any(marker in normalized for marker in ("code_execution", "execute_code", "python")):
        return "Code Execution"
    if any(marker in normalized for marker in ("file_reader", "read_file", "file_read")):
        return "File Reader"
    if any(marker in normalized for marker in _APPROVED_TOOL_MARKERS):
        return "Approved EAO Tool"

    identifier = _safe_identifier(leaf)
    if not identifier or any(marker in identifier.lower() for marker in _INTERNAL_TOOL_MARKERS):
        return "Internal Tool"
    return identifier.replace("_", " ").replace("-", " ").title()


def _safe_url(value: Any) -> str | None:
    """Build a credential-free source key; URLs are never emitted by this filter."""

    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    try:
        host = parsed.hostname
        if not host:
            return None
        port = parsed.port
    except ValueError:
        return None
    netloc = host.lower()
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or (parsed.scheme.lower() == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", "", ""))


def _source_key(item: Any, *, allow_direct_metadata: bool = False) -> str | None:
    """Return a non-reversible deduplication key for safe source metadata."""

    if not isinstance(item, dict):
        if allow_direct_metadata:
            title = _safe_text(item)
            if title:
                return hashlib.sha256(f"title:{title.casefold()}".encode()).hexdigest()
        return None

    if item.get("type") == _URL_CITATION_TYPE:
        citation = item.get("url_citation") if isinstance(item.get("url_citation"), dict) else item
        url = _safe_url(citation.get("url")) if isinstance(citation, dict) else None
        title = _safe_text(citation.get("title")) if isinstance(citation, dict) else None
    else:
        nested = item.get("source")
        source = nested if isinstance(nested, dict) else item if allow_direct_metadata else None
        url = _safe_url(source.get("url")) if isinstance(source, dict) else None
        title = None
        if isinstance(source, dict):
            for key in ("name", "title", "source"):
                title = _safe_text(source.get(key))
                if title:
                    break

        citation = item.get("citation")
        if isinstance(citation, dict):
            url = url or _safe_url(citation.get("url"))
            title = title or _safe_text(citation.get("title") or citation.get("name"))

    identity = f"url:{url}" if url else f"title:{title.casefold()}" if title else None
    return hashlib.sha256(identity.encode()).hexdigest() if identity else None


def _source_keys(event: Any) -> set[str]:
    """Extract only explicit source/citation metadata; ignore raw documents/chunks."""

    if not isinstance(event, dict):
        return set()
    keys: set[str] = set()

    def add(value: Any, *, allow_direct_metadata: bool = False) -> None:
        if isinstance(value, list):
            for item in value:
                add(item, allow_direct_metadata=allow_direct_metadata)
            return
        key = _source_key(value, allow_direct_metadata=allow_direct_metadata)
        if key:
            keys.add(key)

    for container_key in _SOURCE_CONTAINER_KEYS:
        if container_key in event:
            add(event[container_key], allow_direct_metadata=True)
    for direct_key in ("source", "citation"):
        if direct_key in event:
            add(event[direct_key], allow_direct_metadata=True)

    annotations = []
    if isinstance(event.get("annotations"), list):
        annotations.extend(event["annotations"])
    choices = event.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("annotations"), list):
            annotations.extend(delta["annotations"])
    for annotation in annotations:
        if isinstance(annotation, dict) and annotation.get("type") == _URL_CITATION_TYPE:
            add(annotation)

    nested_event = event.get("event")
    if isinstance(nested_event, dict) and isinstance(nested_event.get("data"), dict):
        keys.update(_source_keys(nested_event["data"]))
    return keys


def _is_tool_progress(event: Any) -> bool:
    """Recognize the JSON body paired with Hermes' custom SSE event."""

    return (
        isinstance(event, dict)
        and "choices" not in event
        and isinstance(event.get("tool"), str)
        and isinstance(event.get("status"), str)
    )


def _tool_progress_event(event: Any) -> dict[str, Any] | None:
    """Return a Hermes progress payload without changing the incoming event."""

    if _is_tool_progress(event):
        return event
    if not isinstance(event, dict) or event.get("type") != "hermes.tool.progress":
        return None
    payload = event.get("data")
    return payload if _is_tool_progress(payload) else None


def _is_started_progress(event: dict[str, Any]) -> bool:
    return event.get("status", "").lower() in _START_STATES


def _has_visible_text(event: Any) -> bool:
    if not isinstance(event, dict):
        return False
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return False
    delta = choices[0].get("delta")
    return isinstance(delta, dict) and bool(delta.get("content"))


def _finish_reason(event: Any) -> str | None:
    if not isinstance(event, dict):
        return None
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    reason = choices[0].get("finish_reason")
    return reason.lower() if isinstance(reason, str) else None


def _turn_key(message_id: Any, metadata: Any) -> str | None:
    if message_id:
        return str(message_id)
    if isinstance(metadata, dict) and metadata.get("message_id"):
        return str(metadata["message_id"])
    return None


def _close_completed_statuses(statuses: Any) -> tuple[list[Any], bool]:
    """Settle recorded progress only after the assistant message is complete.

    Keep tool/skill/knowledge rows for auditing. The generic starting indicator
    is hidden, not discarded, so it cannot appear to be still running.
    """
    if not isinstance(statuses, list):
        return [], False
    changed = False
    result = []
    for item in statuses:
        if not isinstance(item, dict):
            # Preserve malformed historical entries; never infer status facts.
            result.append(item)
            continue
        next_item = dict(item)
        if next_item.get("done") is not True:
            next_item["done"] = True
            changed = True
        if next_item.get("description") == THINKING and next_item.get("hidden") is not True:
            next_item["hidden"] = True
            changed = True
        result.append(next_item)
    return result, changed


class Filter:
    """Emit safe progress statuses while leaving the assistant stream intact."""

    def __init__(self):
        # Filter modules are cached by Open WebUI and serve concurrent chats.
        # Keep only bounded, ephemeral per-turn state keyed by opaque message IDs.
        self._turns: dict[str, _TurnState] = {}

    async def _emit(
        self,
        emitter: StatusEmitter | None,
        description: str,
        done: bool,
    ) -> None:
        if emitter is None:
            return
        try:
            await emitter(
                {
                    "type": "status",
                    "data": {
                        "description": description,
                        "done": done,
                        "hidden": False,
                    },
                }
            )
        except Exception:
            # Progress is best-effort and must never interrupt answer streaming.
            log.debug("EAO progress status emission failed", exc_info=True)

    def _forget(self, key: str | None) -> None:
        if key:
            self._turns.pop(key, None)

    def _remember(self, key: str | None, started_at: float | None = None) -> _TurnState | None:
        if not key:
            return None
        state = _TurnState(started_at if started_at is not None else time.monotonic())
        self._turns[key] = state
        if len(self._turns) > 2048:
            self._turns.pop(next(iter(self._turns)))
        return state

    def _state_for_stream(self, key: str | None) -> _TurnState | None:
        if not key:
            return None
        # Duration starts at inlet, where the native Thinking status begins.
        # Do not silently invent a start time for a stream-only invocation.
        return self._turns.get(key)

    async def _emit_trace_row(
        self,
        emitter: StatusEmitter | None,
        state: _TurnState | None,
        category: str,
        value: str,
    ) -> None:
        if state is None:
            return
        description = f"{category} · {value}"
        if description in state.trace_rows:
            return
        state.trace_rows.add(description)
        await self._emit(emitter, description, done=False)

    async def _record_tool_trace(
        self,
        event: dict[str, Any],
        emitter: StatusEmitter | None,
        state: _TurnState | None,
    ) -> None:
        tool = event.get("tool")
        if _is_skill_tool(tool):
            await self._emit_trace_row(emitter, state, "Skill", _skill_trace_name(event))
            return

        knowledge_name = _knowledge_source_label(event)
        if knowledge_name:
            await self._emit_trace_row(emitter, state, "Knowledge", knowledge_name)
            return

        tool_name = _tool_trace_label(tool)
        if tool_name:
            await self._emit_trace_row(emitter, state, "Tool", tool_name)

    async def _finish_trace(
        self,
        emitter: StatusEmitter | None,
        state: _TurnState | None,
    ) -> None:
        if state is None:
            return
        if state.source_keys:
            await self._emit_trace_row(emitter, state, "Sources", str(len(state.source_keys)))
        if not state.duration_emitted:
            elapsed = max(0.1, time.monotonic() - state.started_at)
            await self._emit_trace_row(emitter, state, "Duration", f"{elapsed:.1f}s")
            state.duration_emitted = True

    async def inlet(
        self,
        body: dict[str, Any],
        __event_emitter__: StatusEmitter | None = None,
        __message_id__: str | None = None,
        __metadata__: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Give the user immediate feedback before Hermes starts work."""

        key = _turn_key(__message_id__, __metadata__)
        self._remember(key, time.monotonic())
        await self._emit(__event_emitter__, THINKING, done=False)
        return body

    async def stream(
        self,
        event: Any,
        __event_emitter__: StatusEmitter | None = None,
        __message_id__: str | None = None,
        __metadata__: dict[str, Any] | None = None,
    ) -> Any:
        """Handle Hermes progress/error metadata without touching the stream."""

        try:
            key = _turn_key(__message_id__, __metadata__)
            state = self._state_for_stream(key)

            if state is not None:
                state.source_keys.update(_source_keys(event))

            progress_event = _tool_progress_event(event)
            if progress_event is not None:
                if _is_started_progress(progress_event):
                    await self._emit(__event_emitter__, _tool_status_label(progress_event.get("tool")), done=False)
                    await self._record_tool_trace(progress_event, __event_emitter__, state)
                return event

            if isinstance(event, dict) and event.get("error"):
                await self._finish_trace(__event_emitter__, state)
                await self._emit(__event_emitter__, REQUEST_ERROR, done=True)
                self._forget(key)
                return event

            if _has_visible_text(event):
                if state is None or not state.response_started:
                    await self._emit(__event_emitter__, PREPARING_RESPONSE, done=False)
                    if state is not None:
                        state.response_started = True

            if _finish_reason(event) in _TERMINAL_FINISH_REASONS:
                await self._finish_trace(__event_emitter__, state)
                await self._emit(__event_emitter__, COMPLETE, done=True)
                self._forget(key)
        except Exception:
            # Trace observation is strictly best-effort. Never suppress or
            # replace an upstream event when parsing, state, or telemetry fails.
            log.debug("EAO stream observation failed; passing event through", exc_info=True)
        return event


    async def outlet(
        self,
        body: dict[str, Any],
        __event_emitter__: StatusEmitter | None = None,
        __message_id__: str | None = None,
        __metadata__: dict[str, Any] | None = None,
        __user__: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Close progress as a last-resort terminal gate for saved completed turns.

        Some Hermes responses bypass the stream finish_reason observer. Open
        WebUI only *appends* status events; it does not settle prior rows.
        Normalize server-persisted history after the authoritative done=True,
        without modifying reasoning/output or pretending an interrupted turn
        completed. Never mutate a different employee's chat.
        """
        try:
            metadata = __metadata__ if isinstance(__metadata__, dict) else {}
            key = _turn_key(__message_id__, metadata)
            chat_id = metadata.get("chat_id")
            user_id = __user__.get("id") if isinstance(__user__, dict) else None
            if not key or not isinstance(chat_id, str) or not chat_id or not user_id:
                return body

            from open_webui.models.chats import Chats

            owned = await Chats.get_chat_by_id_and_user_id(chat_id, user_id)
            if owned is None:
                return body
            message = await Chats.get_message_by_id_and_message_id(chat_id, key)
            if not message or message.get("role") != "assistant" or message.get("done") is not True:
                return body

            state = self._state_for_stream(key)
            if state is not None:
                await self._finish_trace(__event_emitter__, state)
            message = await Chats.get_message_by_id_and_message_id(chat_id, key)
            statuses = message.get("statusHistory") if isinstance(message, dict) else None
            if not isinstance(statuses, list):
                self._forget(key)
                return body

            # Only emit a missing terminal event for a turn that actually had
            # our starting indicator. Stream-completed turns already have it.
            started = any(isinstance(x, dict) and x.get("description") == THINKING for x in statuses)
            has_terminal = any(isinstance(x, dict) and x.get("done") is True for x in statuses)
            if started and not has_terminal:
                await self._emit(__event_emitter__, COMPLETE, done=True)
                message = await Chats.get_message_by_id_and_message_id(chat_id, key)
                statuses = message.get("statusHistory") if isinstance(message, dict) else statuses
                # The native status emitter saves to the legacy chat JSON but
                # may not dual-write chat_message. Preserve the terminal marker
                # when this fast-path read has not observed it yet.
                if not any(
                    isinstance(x, dict) and x.get("description") == COMPLETE and x.get("done") is True
                    for x in statuses
                ):
                    statuses = [*statuses, {"description": COMPLETE, "done": True, "hidden": False}]

            finished, changed = _close_completed_statuses(statuses)
            if changed:
                result = await Chats.upsert_message_to_chat_by_id_and_message_id(
                    chat_id, key, {"statusHistory": finished}, touch=False,
                )
                if result is None:
                    log.warning("EAO completed assistant status reconciliation failed")
            self._forget(key)
        except Exception:
            # Progress failures must never suppress the completed answer.
            log.warning("EAO completed assistant status reconciliation unavailable", exc_info=True)
        return body
