#!/usr/bin/env bash
# EAO Distribution qualification-only artifact transaction command.
# NOT a running-service or database upgrader.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$ROOT/scripts/eao-distribution-transaction.py" "$@"
