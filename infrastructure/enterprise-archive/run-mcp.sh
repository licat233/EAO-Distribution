#!/usr/bin/env bash
set -euo pipefail

PYTHON="${EAIO_ARCHIVE_PYTHON:-${EAIO_HERMES_PYTHON:-python3}}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

: "${EAIO_ARCHIVE_DB:?EAIO_ARCHIVE_DB is required}"
: "${EAIO_ARCHIVE_CONFIG_FILE:?EAIO_ARCHIVE_CONFIG_FILE is required}"
: "${EAIO_ARCHIVE_PROFILE:?EAIO_ARCHIVE_PROFILE is required}"

if [[ ! -r "$EAIO_ARCHIVE_DB" ]]; then
  echo "EAIO_ARCHIVE_DB is not readable" >&2
  exit 78
fi
if [[ ! -w "$EAIO_ARCHIVE_DB" ]]; then
  echo "EAIO_ARCHIVE_DB is not writable for bounded path refresh" >&2
  exit 78
fi
if [[ ! -r "$EAIO_ARCHIVE_CONFIG_FILE" ]]; then
  echo "EAIO_ARCHIVE_CONFIG_FILE is not readable" >&2
  exit 78
fi
if ! "$PYTHON" -c 'import pypdf' >/dev/null 2>&1; then
  echo "Enterprise Archive PDF dependency missing; install requirements.txt" >&2
  exit 78
fi

exec "$PYTHON" "$HERE/mcp_server.py"
