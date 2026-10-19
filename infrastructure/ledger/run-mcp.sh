#!/usr/bin/env bash
set -euo pipefail

IMAGE="${EAIO_LEDGER_IMAGE:-eao-ledger-mcp:1.1.0}"
NETWORK="${EAIO_LEDGER_DOCKER_NETWORK:-weknora_WeKnora-network}"
DSN_FILE="${EAIO_LEDGER_DSN_FILE_HOST:-}"
ACTOR_PROFILE="${EAIO_LEDGER_ACTOR_PROFILE:-}"

if [[ -z "$DSN_FILE" || ! -f "$DSN_FILE" ]]; then
  echo "EAIO_LEDGER_DSN_FILE_HOST must point to a readable Ledger DSN secret file" >&2
  exit 78
fi
if [[ -z "$ACTOR_PROFILE" ]]; then
  echo "EAIO_LEDGER_ACTOR_PROFILE must bind this MCP process to one Hermes Profile" >&2
  exit 78
fi

exec docker run --rm -i \
  --network "$NETWORK" \
  --user "$(id -u):$(id -g)" \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=16m \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --pids-limit 64 \
  --memory 192m \
  --mount "type=bind,src=$DSN_FILE,dst=/run/secrets/eao-ledger-dsn,readonly" \
  -e HOME=/tmp \
  -e EAIO_LEDGER_DSN_FILE=/run/secrets/eao-ledger-dsn \
  -e EAIO_LEDGER_ACTOR_PROFILE="$ACTOR_PROFILE" \
  -e EAIO_LEDGER_CONNECT_TIMEOUT_MS="${EAIO_LEDGER_CONNECT_TIMEOUT_MS:-1500}" \
  -e EAIO_LEDGER_STATEMENT_TIMEOUT_MS="${EAIO_LEDGER_STATEMENT_TIMEOUT_MS:-1500}" \
  "$IMAGE"
