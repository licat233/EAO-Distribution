#!/usr/bin/env bash
# Certified customer component upgrade. Does not use upstream "latest".
# Requires authorized active and target Release manifests and digests.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$ROOT/scripts/eao-certified-runtime-upgrade.py" "$@"
