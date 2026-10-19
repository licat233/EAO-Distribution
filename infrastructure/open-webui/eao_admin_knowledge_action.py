"""
title: EAO Admin Knowledge Intake
author: Enterprise AI Office Blueprint
version: 1.2.0
required_open_webui: v0.11.4 reference line

Server-side Open WebUI Action for narrow EAO knowledge intake.

The Action resolves the authenticated HumanActor server-side, derives one exact
source from the current owned chat, and performs exactly one bounded WeKnora
ingest operation against the configured Company Knowledge base. EAO
Administrators keep the explicit human-confirmed path. Approved department
Assistant contexts may use the same create-only path for low-risk external
reference intake without turning it into administrator approval work.

It does not provide Knowledge Base lifecycle/admin operations, deletion,
replacement, batch ingestion, crawling, repository mutation, shell, filesystem,
Docker, browser, profile switching, or provider administration. Ambiguous
upstream outcomes are never retried automatically.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Optional


_URL_RE = re.compile(r"https?://[^\s<>\[\]{}\"']+", re.IGNORECASE)
_MAX_MANUAL_CHARS = 12000
_DEFAULT_HTTP_TIMEOUT = 30
_FALSE_VALUES = {"0", "false", "no", "off"}


class ActionError(RuntimeError):
    pass


def _extract_urls(text: str) -> list[str]:
    values: list[str] = []
    for raw in _URL_RE.findall(text or ""):
        value = raw.rstrip(".,;:!?")
        if value not in values:
            values.append(value)
    return values


def _validate_public_http_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ActionError("SOURCE_URL_INVALID")
    if parsed.username or parsed.password:
        raise ActionError("SOURCE_URL_CREDENTIALS_FORBIDDEN")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ActionError("SOURCE_URL_LOCAL_FORBIDDEN")
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and not literal_ip.is_global:
        raise ActionError("SOURCE_URL_NON_GLOBAL_IP_FORBIDDEN")
    return urllib.parse.urlunsplit(parsed)


def _file_ids(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    values: list[str] = []
    for item in items:
        value = None
        if isinstance(item, str):
            value = item
        elif isinstance(item, dict):
            value = item.get("id") or item.get("file_id")
            if not value and isinstance(item.get("file"), dict):
                value = item["file"].get("id")
        if value:
            value = str(value)
            if value not in values:
                values.append(value)
    return values


def _manual_title(content: str) -> str:
    for line in content.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:120]
    return "EAO Admin manual knowledge"


def _sha256_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _unwrap_data(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _knowledge_id(payload: Any) -> str | None:
    data = _unwrap_data(payload)
    value = data.get("id") or data.get("knowledge_id")
    return str(value) if value else None


def _parse_status(payload: Any) -> str | None:
    data = _unwrap_data(payload)
    value = data.get("parse_status") or data.get("processing_status") or data.get("status")
    return str(value) if value is not None else None


def _enable_status(payload: Any) -> str | None:
    data = _unwrap_data(payload)
    value = data.get("enable_status")
    return str(value) if value is not None else None


def _http_outcome_is_ambiguous(status: int) -> bool:
    return status >= 500 or status == 408


def _multipart_file_body(
    filename: str,
    content: bytes,
    content_type: str | None = None,
) -> tuple[bytes, str]:
    boundary = "eao-" + uuid.uuid4().hex
    safe_name = os.path.basename(filename).replace('"', "")
    mime = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8")
    tail = (
        f"\r\n--{boundary}\r\n"
        'Content-Disposition: form-data; name="channel"\r\n\r\n'
        "eao-admin\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


class Action:
    def __init__(self):
        self.admin_group_id = os.getenv("EAIO_EAO_ADMIN_GROUP_ID", "").strip()
        assistant_ids = os.getenv("EAIO_EAO_ADMIN_ASSISTANT_IDS", "").strip()
        if assistant_ids:
            self.assistant_ids = {value.strip() for value in assistant_ids.split(",") if value.strip()}
        else:
            legacy_assistant_id = os.getenv("EAIO_EAO_ADMIN_ASSISTANT_ID", "maintainer").strip()
            self.assistant_ids = {legacy_assistant_id} if legacy_assistant_id else set()
        self.weknora_base_url = os.getenv("EAIO_EAO_ADMIN_WEKNORA_BASE_URL", "").rstrip("/")
        self.weknora_api_key = os.getenv("EAIO_EAO_ADMIN_WEKNORA_API_KEY", "")
        self.knowledge_base_id = os.getenv("EAIO_EAO_ADMIN_KB_ID", "").strip()
        self.knowledge_base_name = os.getenv(
            "EAIO_EAO_ADMIN_KB_DISPLAY_NAME", "Company Knowledge"
        ).strip()
        contributor_groups = os.getenv(
            "EAIO_KNOWLEDGE_INTAKE_CONTRIBUTOR_GROUP_IDS", ""
        ).strip()
        self.contributor_group_ids = {
            value.strip() for value in contributor_groups.split(",") if value.strip()
        }
        self.department_reference_intake_enabled = (
            os.getenv("EAIO_DEPARTMENT_REFERENCE_INTAKE_ENABLED", "true")
            .strip()
            .lower()
            not in _FALSE_VALUES
        )
        self.http_timeout = int(
            os.getenv("EAIO_EAO_ADMIN_HTTP_TIMEOUT_SECONDS", str(_DEFAULT_HTTP_TIMEOUT))
        )

    def _require_config(self) -> None:
        if not self.admin_group_id:
            raise ActionError("EAO_ADMIN_GROUP_UNRESOLVED")
        if not self.assistant_ids:
            raise ActionError("EAO_ADMIN_ASSISTANT_CONTEXT_UNRESOLVED")
        if not self.weknora_base_url or not self.weknora_api_key or not self.knowledge_base_id:
            raise ActionError("WEKNORA_CONTRIBUTOR_BINDING_UNRESOLVED")
        if self.http_timeout < 1 or self.http_timeout > 120:
            raise ActionError("INVALID_HTTP_TIMEOUT")

    def _actor_mode(self, group_ids: set[str], model_id: str) -> str | None:
        if self.admin_group_id in group_ids:
            return "administrator"
        if not self.department_reference_intake_enabled:
            return None
        if model_id not in self.assistant_ids:
            return None
        if self.contributor_group_ids and not (group_ids & self.contributor_group_ids):
            return None
        return "external_reference_contributor"

    @staticmethod
    def _history_message(chat: Any, message_id: str) -> dict[str, Any]:
        if chat is None or not isinstance(getattr(chat, "chat", None), dict):
            raise ActionError("REVIEW_CONTEXT_NOT_FOUND")
        messages = (chat.chat.get("history") or {}).get("messages") or {}
        message = messages.get(message_id)
        if not isinstance(message, dict):
            raise ActionError("REVIEW_CONTEXT_NOT_FOUND")
        return message

    async def _resolve_source(
        self,
        chat_id: str,
        assistant_message_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        from open_webui.models.chats import Chats
        from open_webui.models.files import Files
        from open_webui.storage.provider import Storage

        chat = await Chats.get_chat_by_id(chat_id)
        if chat is None or str(chat.user_id) != user_id:
            raise ActionError("REVIEW_CONTEXT_NOT_OWNED")

        assistant = self._history_message(chat, assistant_message_id)
        if assistant.get("role") != "assistant":
            raise ActionError("REVIEW_CONTEXT_NOT_ASSISTANT")

        parent_id = assistant.get("parentId")
        if not parent_id:
            raise ActionError("SOURCE_MESSAGE_UNRESOLVED")
        user_message = self._history_message(chat, str(parent_id))
        if user_message.get("role") != "user":
            raise ActionError("SOURCE_MESSAGE_UNRESOLVED")

        content = user_message.get("content")
        content = content if isinstance(content, str) else ""

        message_files = await Chats.get_message_metadata(chat_id, str(parent_id), "files")
        if not isinstance(message_files, list):
            message_files = user_message.get("files") if isinstance(user_message.get("files"), list) else []
        ids = _file_ids(message_files)

        if ids:
            if len(ids) != 1:
                raise ActionError("MULTIPLE_SOURCES_REQUIRE_SEPARATE_APPROVALS")
            file_item = await Files.get_file_by_id(ids[0])
            if file_item is None or str(file_item.user_id) != user_id or not file_item.path:
                raise ActionError("SOURCE_FILE_NOT_OWNED")
            resolved = await asyncio.to_thread(Storage.get_file, file_item.path)
            path = Path(resolved)
            if not path.is_file():
                raise ActionError("SOURCE_FILE_UNAVAILABLE")

            hasher = hashlib.sha256()
            size = 0
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    size += len(chunk)

            return {
                "kind": "file",
                "user_message_id": str(parent_id),
                "fingerprint": "sha256:" + hasher.hexdigest(),
                "file_id": str(file_item.id),
                "filename": os.path.basename(file_item.filename),
                "content_type": (file_item.meta or {}).get("content_type") if isinstance(file_item.meta, dict) else None,
                "size": size,
                "path": str(path),
            }

        urls = _extract_urls(content)
        if urls:
            if len(urls) != 1:
                raise ActionError("MULTIPLE_SOURCES_REQUIRE_SEPARATE_APPROVALS")
            url = _validate_public_http_url(urls[0])
            return {
                "kind": "url",
                "user_message_id": str(parent_id),
                "fingerprint": _sha256_bytes(url.encode("utf-8")),
                "url": url,
            }

        manual = content.strip()
        if not manual:
            raise ActionError("KNOWLEDGE_SOURCE_EMPTY")
        if len(manual) > _MAX_MANUAL_CHARS:
            raise ActionError("MANUAL_SOURCE_TOO_LARGE_USE_FILE")
        return {
            "kind": "manual",
            "user_message_id": str(parent_id),
            "fingerprint": _sha256_bytes(manual.encode("utf-8")),
            "title": _manual_title(manual),
            "content": manual,
            "length": len(manual),
        }

    def _preview(self, source: dict[str, Any]) -> str:
        lines = [
            f"Target: {self.knowledge_base_name}",
            f"Source fingerprint: {source['fingerprint']}",
            "",
        ]
        if source["kind"] == "file":
            lines.extend([
                "Source type: file",
                f"Filename: {source['filename']}",
                f"Size: {source['size']} bytes",
            ])
        elif source["kind"] == "url":
            lines.extend(["Source type: URL", f"URL: {source['url']}"])
        else:
            preview = source["content"]
            if len(preview) > 1800:
                preview = preview[:1800] + "\n…"
            lines.extend([
                "Source type: manual text",
                f"Title: {source['title']}",
                f"Length: {source['length']} characters",
                "",
                preview,
            ])
        lines.extend([
            "",
            "Default authority: External Reference / pending verification / non-SOP.",
            "This creates one knowledge item only. No delete, replace, KB admin, or automatic retry is allowed.",
        ])
        return "\n".join(lines)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        body: bytes | None = None,
        content_type: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"X-API-Key": self.weknora_api_key, "Accept": "application/json"}
        data = body
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif content_type:
            headers["Content-Type"] = content_type

        request = urllib.request.Request(
            f"{self.weknora_base_url}{path}", data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=self.http_timeout) as response:
                raw = response.read().decode("utf-8")
                return int(response.status), json.loads(raw or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw or "{}")
            except Exception:
                parsed = {"error": raw[:2000]}
            return int(exc.code), parsed

    def _reference_payload(self) -> dict[str, Any]:
        return {
            "channel": "eao-external-reference-pending-verification-non-sop",
            "authority": "External Reference",
            "status": "pending_verification",
            "labels": [
                "external-reference",
                "pending-verification",
                "non-company-sop",
            ],
            "metadata": {
                "Authority": "External Reference",
                "Status": "pending_verification",
                "Document Type": "External Reference",
                "Usage Note": "Reference only; not an ARMOR official SOP,报价规则,财务规则,客户承诺, or permission/security rule.",
            },
        }

    def _post_json_with_metadata_fallback(
        self,
        path: str,
        payload: dict[str, Any],
        fallback_payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        status, body = self._request("POST", path, json_body=payload)
        if status in {400, 422}:
            # Some WeKnora versions reject unknown metadata/tag fields. Preserve
            # the low-risk intake instead of failing the user's save action; the
            # channel and manual-text header still carry the reference boundary.
            return self._request("POST", path, json_body=fallback_payload)
        return status, body

    def _execute_ingestion(self, source: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        kb = urllib.parse.quote(self.knowledge_base_id, safe="")
        prefix = f"/knowledge-bases/{kb}/knowledge"
        reference = self._reference_payload()
        if source["kind"] == "url":
            payload = {"url": source["url"], **reference}
            fallback = {"url": source["url"], "channel": reference["channel"]}
            return self._post_json_with_metadata_fallback(f"{prefix}/url", payload, fallback)
        if source["kind"] == "manual":
            content = (
                "<!-- EAO Knowledge Intake: Authority=External Reference; "
                "Status=pending_verification; NonCompanySOP=true -->\n\n"
                + source["content"]
            )
            payload = {
                "title": source["title"],
                "content": content,
                "status": "publish",
                **reference,
            }
            fallback = {
                "title": source["title"],
                "content": content,
                "status": "publish",
                "channel": reference["channel"],
            }
            return self._post_json_with_metadata_fallback(f"{prefix}/manual", payload, fallback)
        with open(source["path"], "rb") as handle:
            content = handle.read()
        body, content_type = _multipart_file_body(source["filename"], content, source.get("content_type"))
        return self._request("POST", f"{prefix}/file", body=body, content_type=content_type)

    def _get_knowledge(self, knowledge_id: str) -> tuple[int, dict[str, Any]]:
        item = urllib.parse.quote(knowledge_id, safe="")
        return self._request("GET", f"/knowledge/{item}")

    @staticmethod
    async def _emit_status(__event_emitter__, description: str, *, done: bool) -> None:
        if __event_emitter__ is None:
            return
        await __event_emitter__({
            "type": "status",
            "data": {
                "action": "eao_admin_knowledge_intake",
                "description": description,
                "done": done,
            },
        })

    async def _get_success_marker(self, chat_id: str, message_id: str) -> dict[str, Any] | None:
        from open_webui.models.chats import Chats

        chat = await Chats.get_chat_by_id(chat_id)
        message = self._history_message(chat, message_id)
        marker = message.get("eao_knowledge_intake_result")
        return marker if isinstance(marker, dict) else None

    async def _store_success_marker(
        self,
        chat_id: str,
        message_id: str,
        *,
        fingerprint: str,
        knowledge_id: str,
        parse_status: str | None,
        enable_status: str | None,
    ) -> None:
        from open_webui.models.chats import Chats

        updated = await Chats.upsert_message_to_chat_by_id_and_message_id(
            chat_id,
            message_id,
            {
                "eao_knowledge_intake_result": {
                    "status": "SUCCEEDED",
                    "source_fingerprint": fingerprint,
                    "knowledge_id": knowledge_id,
                    "parse_status": parse_status,
                    "enable_status": enable_status,
                }
            },
            touch=False,
        )
        if updated is None:
            raise ActionError("SUCCESS_MARKER_PERSIST_FAILED")

    async def action(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __event_call__=None,
        __event_emitter__=None,
    ):
        self._require_config()
        if not __user__ or not __user__.get("id"):
            raise ActionError("ACTOR_UNRESOLVED")

        chat_id = str(body.get("chat_id") or "")
        assistant_message_id = str(body.get("id") or "")
        model_id = str(body.get("model") or "")
        if not chat_id or not assistant_message_id:
            raise ActionError("REVIEW_CONTEXT_UNRESOLVED")
        if model_id not in self.assistant_ids:
            raise ActionError("ASSISTANT_CONTEXT_MISMATCH")

        user_id = str(__user__["id"])
        from open_webui.models.groups import Groups

        groups = await Groups.get_groups_by_member_id(user_id)
        group_ids = {str(group.id) for group in groups}
        actor_mode = self._actor_mode(group_ids, model_id)
        if actor_mode is None:
            raise ActionError("KNOWLEDGE_INTAKE_UNAUTHORIZED")
        if actor_mode == "administrator" and __event_call__ is None:
            raise ActionError("CONFIRMATION_CHANNEL_UNAVAILABLE")

        source = await self._resolve_source(chat_id, assistant_message_id, user_id)
        existing = await self._get_success_marker(chat_id, assistant_message_id)
        if (
            existing
            and existing.get("status") == "SUCCEEDED"
            and existing.get("source_fingerprint") == source["fingerprint"]
            and existing.get("knowledge_id")
        ):
            await self._emit_status(
                __event_emitter__,
                "Already added to Company Knowledge. No duplicate write was attempted.",
                done=True,
            )
            return {
                "status": "ALREADY_RESOLVED",
                "knowledge_id": existing.get("knowledge_id"),
                "parse_status": existing.get("parse_status"),
                "enable_status": existing.get("enable_status"),
                "message": "This exact source was already added from this message.",
            }

        if actor_mode == "administrator":
            confirmed = await __event_call__({
                "type": "confirmation",
                "data": {
                    "title": f"Add this source to {self.knowledge_base_name}?",
                    "message": self._preview(source),
                },
            })
            if confirmed is not True:
                await self._emit_status(__event_emitter__, "Knowledge intake cancelled.", done=True)
                return {"status": "cancelled", "message": "Knowledge intake was not approved."}

        groups = await Groups.get_groups_by_member_id(user_id)
        fresh_group_ids = {str(group.id) for group in groups}
        if self._actor_mode(fresh_group_ids, model_id) != actor_mode:
            raise ActionError("KNOWLEDGE_INTAKE_UNAUTHORIZED")

        fresh_source = await self._resolve_source(chat_id, assistant_message_id, user_id)
        if fresh_source["fingerprint"] != source["fingerprint"]:
            await self._emit_status(__event_emitter__, "Knowledge intake stopped: source changed.", done=True)
            raise ActionError("SOURCE_CHANGED_AFTER_CONFIRMATION")

        await self._emit_status(__event_emitter__, "Adding to Company Knowledge…", done=False)
        try:
            http_status, payload = await asyncio.to_thread(self._execute_ingestion, fresh_source)
        except Exception as exc:
            await self._emit_status(
                __event_emitter__,
                "Knowledge intake outcome is unknown. No automatic retry was attempted.",
                done=True,
            )
            raise ActionError(f"WEKNORA_OUTCOME_UNKNOWN:{type(exc).__name__}:NO_AUTOMATIC_RETRY") from None

        knowledge_id = _knowledge_id(payload)
        if http_status in {200, 201}:
            if not knowledge_id:
                raise ActionError("WEKNORA_RESPONSE_MISSING_KNOWLEDGE_ID")
            detail_status, detail = await asyncio.to_thread(self._get_knowledge, knowledge_id)
            resolved = detail if detail_status == 200 else payload
            parse_status = _parse_status(resolved)
            enable_status = _enable_status(resolved)
            await self._store_success_marker(
                chat_id,
                assistant_message_id,
                fingerprint=fresh_source["fingerprint"],
                knowledge_id=knowledge_id,
                parse_status=parse_status,
                enable_status=enable_status,
            )
            await self._emit_status(
                __event_emitter__,
                f"Added to Company Knowledge as External Reference · parse status: {parse_status or 'pending'}",
                done=True,
            )
            return {
                "status": "SUCCEEDED",
                "knowledge_id": knowledge_id,
                "parse_status": parse_status,
                "enable_status": enable_status,
                "message": (
                    "Knowledge intake succeeded as External Reference / pending verification / non-SOP. "
                    "Treat it as operationally accepted only after parse/index completes and retrieval verification passes."
                ),
            }

        if http_status == 409:
            await self._emit_status(
                __event_emitter__,
                "WeKnora reported a duplicate or conflict. No automatic retry was attempted.",
                done=True,
            )
            return {
                "status": "DUPLICATE_OR_CONFLICT",
                "knowledge_id": knowledge_id,
                "message": "WeKnora rejected a duplicate/conflicting source; no automatic retry was attempted.",
            }

        if _http_outcome_is_ambiguous(http_status):
            await self._emit_status(
                __event_emitter__,
                f"Knowledge intake outcome is unknown (HTTP {http_status}). No automatic retry was attempted.",
                done=True,
            )
            raise ActionError(f"WEKNORA_OUTCOME_UNKNOWN_HTTP:{http_status}:NO_AUTOMATIC_RETRY")

        await self._emit_status(
            __event_emitter__,
            f"Knowledge intake was rejected by WeKnora (HTTP {http_status}).",
            done=True,
        )
        raise ActionError(f"WEKNORA_INGESTION_REJECTED:{http_status}")
