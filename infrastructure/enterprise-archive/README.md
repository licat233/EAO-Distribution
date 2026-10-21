# Enterprise Archive

Thin, read-only NAS metadata discovery layer for Enterprise AI Office.

It does not replace the NAS, WeKnora, or Ledger.

## Files

- `catalog.py` — derived SQLite catalog initialization, full metadata reconciliation, fail-closed scan protection, and RBAC-filtered metadata search.
- `file_ref.py` — versioned NAS `file_ref` creation/parsing without absolute host paths.
- `file_resolver.py` — backend-only Profile re-authorization plus live NAS containment/symlink/file verification for delivery-capable consumers.
  It also owns 15-minute host-side delivery staging and staged-file re-authorization; staged metadata never exposes a NAS or cache path.
- `pdf_read_helper.py` — macOS-only PDF EPERM fallback using ephemeral `launchctl` session execution; it independently re-authorizes Profile + `file_ref` and preserves all reader limits. Linux keeps ordinary permission failure semantics.
- `delivery_stage_helper.py` — macOS one-shot launchd staging helper. It accepts only Profile + `file_ref`, re-authorizes both against the same Catalog, and exists to cross the Network Volumes/TCC attribution boundary without creating a persistent service.
- `reconcile.sh` — operator-side full reconciliation wrapper with fail-closed mount checks.
- `mcp_server.py` — bounded employee MCP surface.
- `document_reader.py` — size/page/character-bounded PDF text reader reusing the shared live-file resolver after Profile authorization.
- `run-mcp.sh` — runtime launcher with Profile identity bound from environment.
- `config.example.json` — share-to-Profile visibility example.
- `test_catalog.py` — offline authorization, lifecycle, and reconciliation safety tests.
- `test_file_resolver.py` — stable file-reference, authorization, containment, symlink, stale-live-file, and size-bound tests.
- `test_document_reader.py` — offline path-containment and PDF reader boundary tests.
- `smoke_mcp.py` — real stdio MCP smoke test against a staged catalog.
- `PROVISIONING.md` — ARMOR provisioning/runbook.

Canonical design: `docs/ENTERPRISE-ARCHIVE.md`.

The catalog remains metadata-only. `archive_list_directory` lists only immediate indexed children of an authorized share-relative directory (max 50 per page). It accepts the full path or a unique folder name/ending path resolved within the authorized Catalog share, returning `AMBIGUOUS` and candidate paths when names repeat. It does not walk mounted NAS shares or read file bodies. The employee MCP can also extract text from a specifically requested, Profile-authorized PDF at query time, returning a sanitized `detail_code` when extraction fails; it does not bulk-index or copy NAS document bodies.
