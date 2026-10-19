#!/usr/bin/env bash
set -euo pipefail

REPO="${EAIO_REPO:-/Users/armor/Enterprise-AI-Office}"
RUNTIME="${EAIO_ARCHIVE_RUNTIME:-/Users/Shared/enterprise-ai-office/enterprise-archive}"
PYTHON="${EAIO_ARCHIVE_PYTHON:-/usr/bin/python3}"
DB="${EAIO_ARCHIVE_DB:-$RUNTIME/catalog.sqlite}"
CONFIG="${EAIO_ARCHIVE_CONFIG_FILE:-$RUNTIME/config.json}"
LOCK_DIR="$RUNTIME/reconcile.lock"

mkdir -p "$RUNTIME"

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  printf 'RECONCILE_SKIPPED reason=already_running\n'
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT
"$PYTHON" - "$CONFIG" <<'PY'
import json
import os
import sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
missing = []
for share, item in cfg["shares"].items():
    path = Path(item["path"])
    if not path.is_dir() or not os.path.ismount(path):
        missing.append(share)
if missing:
    print("RECONCILE_BLOCKED missing_mounts=" + ",".join(sorted(missing)))
    raise SystemExit(75)
print("RECONCILE_MOUNTS=PASS count=" + str(len(cfg["shares"])))
PY

start_epoch="$(date +%s)"
printf 'RECONCILE_START epoch=%s\n' "$start_epoch"

"$PYTHON" "$REPO/infrastructure/enterprise-archive/catalog.py" \
  --db "$DB" \
  --config "$CONFIG" \
  scan

end_epoch="$(date +%s)"
printf 'RECONCILE_DONE epoch=%s duration_seconds=%s\n' \
  "$end_epoch" "$((end_epoch - start_epoch))"
