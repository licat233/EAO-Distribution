#!/usr/bin/env bash
set -euo pipefail

HERMES_REPO="${1:-}"
PATCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PATCH_FILE="$PATCH_DIR/profile-skill-mutation-lock.patch"

if [[ -z "$HERMES_REPO" || ! -f "$HERMES_REPO/tools/skill_manager_tool.py" ]]; then
  echo "usage: $0 /path/to/hermes-agent" >&2
  exit 2
fi

cd "$HERMES_REPO"

if git apply --unidiff-zero --reverse --check "$PATCH_FILE" >/dev/null 2>&1; then
  echo "profile-skill-mutation-lock: already applied"
  exit 0
fi

git apply --unidiff-zero --check "$PATCH_FILE"
git apply --unidiff-zero "$PATCH_FILE"

PYTHON="$HERMES_REPO/venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3)"
fi
"$PYTHON" -m py_compile tools/skill_manager_tool.py

echo "profile-skill-mutation-lock: applied"
