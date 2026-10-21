#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from file_resolver import FileResolveError, resolve_item_path

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PAGES_PER_CALL = 10
MAX_CHARS_PER_CALL = 30_000


class DocumentReadError(RuntimeError):
    def __init__(self, message: str, code: str = "READ_FAILED") -> None:
        super().__init__(message)
        self.code = code


def _authorized_path(config: dict[str, Any], item: dict[str, Any]) -> Path:
    try:
        return resolve_item_path(
            config,
            item,
            max_bytes=MAX_FILE_BYTES,
        ).path
    except FileResolveError as exc:
        code = "FILE_TOO_LARGE" if "exceeds allowed size" in str(exc) else "FILE_ACCESS_FAILED"
        raise DocumentReadError(str(exc), code) from exc


def read_pdf_text(
    config: dict[str, Any],
    item: dict[str, Any],
    *,
    page_start: int = 1,
    page_count: int = 5,
    max_chars: int = 12_000,
) -> dict[str, Any]:
    if str(item.get("ext", "")).lower() != "pdf":
        raise DocumentReadError("only PDF is supported by this reader", "UNSUPPORTED_FORMAT")

    target = _authorized_path(config, item)
    start = max(1, int(page_start))
    count = max(1, min(int(page_count), MAX_PAGES_PER_CALL))
    char_limit = max(1_000, min(int(max_chars), MAX_CHARS_PER_CALL))

    try:
        reader = PdfReader(str(target), strict=False)
        total_pages = len(reader.pages)
    except Exception as exc:
        code = "PERMISSION_DENIED" if isinstance(exc, PermissionError) else "PDF_OPEN_FAILED"
        raise DocumentReadError("PDF could not be opened", code) from exc
    if start > total_pages:
        return {
            "status": "SUCCESS",
            "share": item["share"],
            "relpath": item["relpath"],
            "page_start": start,
            "page_end": start - 1,
            "total_pages": total_pages,
            "text": "",
            "truncated": False,
        }

    end = min(total_pages, start + count - 1)
    chunks: list[str] = []
    for page_number in range(start, end + 1):
        try:
            page_text = reader.pages[page_number - 1].extract_text() or ""
        except Exception as exc:
            raise DocumentReadError(
                f"PDF page {page_number} could not be extracted", "PDF_EXTRACTION_FAILED"
            ) from exc
        chunks.append(f"[Page {page_number}]\n{page_text.strip()}")

    joined = "\n\n".join(chunks).strip()
    truncated = len(joined) > char_limit
    if truncated:
        joined = joined[:char_limit]
    return {
        "status": "SUCCESS",
        "share": item["share"],
        "relpath": item["relpath"],
        "page_start": start,
        "page_end": end,
        "total_pages": total_pages,
        "text": joined,
        "truncated": truncated,
    }
