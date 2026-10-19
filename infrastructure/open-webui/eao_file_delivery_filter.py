"""
title: EAO File Delivery
author: Enterprise AI Office Blueprint
version: 1.0.5
validated_open_webui: v0.12.3 (Sunylive Ubuntu technical acceptance)
original_reference: v0.11.4 (historical; not a current compatibility limit)

Server-side inlet/outlet Filter for bounded current-chat delivery of an already
resolved Enterprise Archive file_ref.

The model never supplies an absolute path or recipient. The Filter derives the
Hermes Profile from the trusted Open WebUI model context, re-authorizes the
file_ref against the Archive Catalog, verifies the short-lived staged transport
copy, and creates a native Open WebUI File owned by the current authenticated
user.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_DIRECTIVE_RE = re.compile(
    r"<!--EAO_FILE_DELIVERY:(nas:v1:[A-Za-z0-9_-]+)-->",
)
_ALLOWED_PROFILES = {
    "general",
    "operations",
    "sales",
    "procurement",
    "finance",
    "management",
}
_ARCHIVE_SOURCE = Path("/eao/enterprise-archive")
_ARCHIVE_RUNTIME = Path("/eao/archive")
_MAX_TURN_CACHE = 2048


class DeliveryError(RuntimeError):
    pass


def _delivery_refs(content: Any) -> list[str]:
    if not isinstance(content, str):
        return []
    return _DIRECTIVE_RE.findall(content)


def _strip_delivery_directives(content: Any) -> Any:
    if not isinstance(content, str):
        return content
    if _DIRECTIVE_RE.search(content) is None:
        return content
    cleaned = _DIRECTIVE_RE.sub("", content)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _strip_delivery_directives_deep(value: Any) -> Any:
    """Remove only EAO delivery directives from nested response structures."""
    if isinstance(value, str):
        return _strip_delivery_directives(value)
    if isinstance(value, list):
        return [_strip_delivery_directives_deep(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _strip_delivery_directives_deep(item)
            for key, item in value.items()
        }
    return value


def _sanitize_assistant_message(message: dict[str, Any]) -> None:
    """Sanitize every Open WebUI response representation used by the UI."""
    for key in ("content", "originalContent", "output"):
        if key in message:
            message[key] = _strip_delivery_directives_deep(message[key])


def _model_profile(model: Any) -> str:
    if not isinstance(model, dict):
        raise DeliveryError("MODEL_CONTEXT_UNRESOLVED")
    value = str(model.get("id") or "").strip()
    if value not in _ALLOWED_PROFILES:
        raise DeliveryError("MODEL_CONTEXT_UNAUTHORIZED")
    return value


def _last_assistant_message(body: dict[str, Any]) -> dict[str, Any] | None:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "assistant":
            return message
    return None


def _load_archive_runtime(profile: str, file_ref: str):
    if str(_ARCHIVE_SOURCE) not in sys.path:
        sys.path.insert(0, str(_ARCHIVE_SOURCE))
    from catalog import load_config
    from file_resolver import FileResolveError, resolve_staged_file_ref

    config = load_config(str(_ARCHIVE_RUNTIME / "config.json"))
    db_path = _ARCHIVE_RUNTIME / "catalog.sqlite"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return resolve_staged_file_ref(
                conn,
                config,
                profile=profile,
                file_ref=file_ref,
                cache_dir=_ARCHIVE_RUNTIME / "delivery-cache",
            )
        finally:
            conn.close()
    except FileResolveError as exc:
        raise DeliveryError("FILE_NOT_AVAILABLE") from exc
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        raise DeliveryError("ARCHIVE_UNAVAILABLE") from exc

def _append_delivery_status(content: str, message: str) -> str:
    base = _strip_delivery_directives(content)
    return f"{base}\n\n{message}".strip() if base else message


def _file_attachment(file_id: str, name: str, size: int, mime_type: str) -> dict[str, Any]:
    """Use the native Open WebUI chat-file presentation contract (also verified on v0.12.3).

    Image attachments are rendered with item.url; a missing URL produces a
    broken image even when the native File and chat_file relation are valid.
    The content endpoint is authenticated/owner-scoped, not a public NAS URL.
    """
    return {
        "type": "file",
        "id": file_id,
        "name": name,
        "size": size,
        "content_type": mime_type,
        "url": f"/api/v1/files/{file_id}/content",
        "status": "uploaded",
    }


def _fail_delivery(message: dict[str, Any], reason: str) -> None:
    """Replace unverified model delivery claims in every visible representation."""
    message["content"] = reason
    if "originalContent" in message:
        message["originalContent"] = reason
    output = message.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "assistant":
                continue
            segments = item.get("content")
            if isinstance(segments, list):
                item["content"] = [{"type": "output_text", "text": reason}]
            elif isinstance(segments, str):
                item["content"] = reason


class Filter:
    async def inlet(self, body: dict, __model__: dict | None = None) -> dict:
        """v0.12.3: brief the model on the established staging/ref marker protocol.
        Does not select files, grant access, or execute transfer; outlet still reauthorizes.
        """
        try:
            _model_profile(__model__)
        except DeliveryError:
            return body
        messages = body.get("messages")
        if not isinstance(messages, list):
            return body
        latest = next(
            (m.get("content") for m in reversed(messages)
             if isinstance(m, dict) and m.get("role") == "user"),
            None,
        )
        if not isinstance(latest, str):
            return body
        wants_attachment = (
            any(k in latest.lower() for k in ("附件", "下载", "attach", "download"))
            and any(k in latest.lower() for k in ("文件", "pdf", "发", "send", "发送"))
        )
        if not wants_attachment:
            return body
        instruction = (
            "EAO internal file-delivery contract for this turn ONLY: "
            "If the user asks to deliver exactly one NAS file to this chat, "
            "first locate it using archive_search, then use "
            "archive_get_metadata(share, relpath, prepare_delivery=true) "
            "after checking current Profile permission. "
            "Only when delivery.status is READY, use delivery.file_ref to "
            "append this exact private transport marker to your final answer: "
            "<!--EAO_FILE_DELIVERY:{file_ref}--> (substitute the real nas:v1:... "
            "ref, with no spaces). Never invent a file_ref, skip staging, "
            "or claim attachment success yourself. "
            "The server-side outlet Filter performs the actual identity-bound "
            "file attachment, removes the private marker and states verified success. "
            "For missing/denied files, provide an accurate failure message "
            "without any marker. "
            "This internal transport instruction never authorizes NAS access."
        )
        messages.insert(0, {"role": "system", "content": instruction})
        return body

    def __init__(self):
        self._delivered: dict[str, bool] = {}

    def _remember(self, key: str) -> None:
        self._delivered[key] = True
        if len(self._delivered) > _MAX_TURN_CACHE:
            self._delivered.pop(next(iter(self._delivered)))

    async def _create_user_file(
        self,
        resolved,
        *,
        request,
        user_data: dict[str, Any],
        chat_id: str,
        message_id: str,
        event_emitter,
        assistant_message_patch: dict[str, Any],
    ) -> dict[str, Any]:
        from fastapi import UploadFile
        from starlette.datastructures import Headers
        from open_webui.models.chats import Chats
        from open_webui.models.files import Files
        from open_webui.models.users import UserModel
        from open_webui.routers.files import upload_file_handler
        from open_webui.storage.provider import Storage

        user = UserModel(**user_data)
        handle = resolved.path.open("rb")
        try:
            upload = UploadFile(
                file=handle,
                filename=resolved.name,
                headers=Headers({"content-type": resolved.mime_type}),
            )
            file_item = await upload_file_handler(
                request,
                file=upload,
                metadata={
                    "eao_delivery": True,
                    "eao_source": resolved.file_ref,
                },
                process=False,
                process_in_background=False,
                user=user,
                background_tasks=None,
            )
        finally:
            handle.close()

        file_entry = _file_attachment(
            str(file_item.id),
            resolved.name,
            int(resolved.size),
            resolved.mime_type,
        )

        persisted = False
        event_sent = False
        if chat_id and message_id:
            try:
                current = await Chats.get_message_by_id_and_message_id(
                    chat_id,
                    message_id,
                )
                existing_files = (
                    current.get("files", [])
                    if isinstance(current, dict)
                    and isinstance(current.get("files", []), list)
                    else []
                )
                next_files = existing_files + [file_entry]
                saved = await Chats.upsert_message_to_chat_by_id_and_message_id(
                    chat_id,
                    message_id,
                    {
                        "files": next_files,
                        **assistant_message_patch,
                    },
                    touch=False,
                )
                links = await Chats.insert_chat_files(
                    chat_id,
                    message_id,
                    [str(file_item.id)],
                    user.id,
                )
                linked = await Chats.get_chat_files_by_chat_id_and_message_id(
                    chat_id,
                    message_id,
                )
                persisted = bool(saved) and any(
                    str(item.file_id) == str(file_item.id) for item in linked
                )
                if links is None and not persisted:
                    log.warning("EAO file delivery chat_file link failed")
            except Exception:
                log.warning("EAO file delivery chat persistence failed")

        if event_emitter is not None:
            try:
                await event_emitter(
                    {
                        "type": "chat:message:files",
                        "data": {"files": [file_entry]},
                    }
                )
                event_sent = True
            except Exception:
                log.warning("EAO file delivery UI event failed")

        attached = persisted if (chat_id and message_id) else event_sent
        if not attached:
            try:
                await Files.delete_file_by_id(str(file_item.id))
            except Exception:
                log.warning("EAO file delivery orphan DB cleanup failed")
            try:
                await asyncio.to_thread(Storage.delete_file, file_item.path)
            except Exception:
                log.warning("EAO file delivery orphan storage cleanup failed")
            raise DeliveryError("CHAT_ATTACHMENT_FAILED")
        return file_entry

    async def outlet(
        self,
        body: dict[str, Any],
        __user__: dict[str, Any] | None = None,
        __model__: dict[str, Any] | None = None,
        __request__=None,
        __event_emitter__=None,
    ) -> dict[str, Any]:
        message = _last_assistant_message(body)
        if message is None:
            return body

        content = message.get("content")
        refs = _delivery_refs(content)
        if not refs:
            return body

        # Internal directives are never user-facing or durable. Open WebUI
        # Some versions render structured output/originalContent instead of the
        # compatibility content field, so sanitize every representation.
        _sanitize_assistant_message(message)

        if len(refs) != 1:
            _fail_delivery(message, "文件交付未执行：一次只能交付一个已解析文件。")
            return body

        if (
            __request__ is None
            or not isinstance(__user__, dict)
            or not __user__.get("id")
        ):
            _fail_delivery(message, "文件交付失败：当前用户身份不可用。")
            return body

        file_ref = refs[0]
        message_id = str(body.get("id") or message.get("id") or "")
        chat_id = str(body.get("chat_id") or "")
        delivery_key = f"{message_id}:{file_ref}"

        if delivery_key in self._delivered:
            return body

        try:
            profile = _model_profile(__model__)
            resolved = _load_archive_runtime(profile, file_ref)
            success_content = _append_delivery_status(
                message["content"],
                "文件已附加到当前消息。",
            )
            assistant_message_patch = {"content": success_content}
            for key in ("originalContent", "output"):
                if key in message:
                    assistant_message_patch[key] = message[key]
            await self._create_user_file(
                resolved,
                request=__request__,
                user_data=__user__,
                chat_id=chat_id,
                message_id=message_id,
                event_emitter=__event_emitter__,
                assistant_message_patch=assistant_message_patch,
            )
            self._remember(delivery_key)
            message["content"] = success_content
        except Exception as exc:
            log.warning(
                "EAO current-chat file delivery failed (%s)",
                type(exc).__name__,
            )
            _fail_delivery(
                message,
                "文件交付失败：当前文件不可用或当前 Assistant 无权访问。",
            )
        return body
