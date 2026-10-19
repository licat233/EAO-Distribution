#!/usr/bin/env bash
# Roll back one exact, recorded qualification ARTIFACT selection only.
# Stateful component rollback remains delegated to the existing Upgrade Manager.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$ROOT/scripts/eao-distribution-transaction.py" rollback "$@"
