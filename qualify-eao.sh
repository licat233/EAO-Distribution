#!/usr/bin/env bash
# Single command for an explicitly authorized, EMPTY Ubuntu 26.04 qualification host.
# NOT approved for production. Runs only existing component owners and native APIs.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPANY=''
SECRETS=''
RUNTIME='/opt/eao-distribution'
QUESTION=''
MARKER=''
APPLY=false
FIRST_OWNER=false
PHASE='prepare'
while (( $# )); do
  case "$1" in
    --company|--secrets-dir|--runtime-root|--question|--expected-marker|--phase)
      flag="$1"; [[ $# -ge 2 ]] || { echo "Missing value: $flag" >&2; exit 2; }
      case "$flag" in
        --company) COMPANY="$2";;
        --secrets-dir) SECRETS="$2";;
        --runtime-root) RUNTIME="$2";;
        --question) QUESTION="$2";;
        --expected-marker) MARKER="$2";;
        --phase) PHASE="$2";;
      esac
      shift 2;;
    --qualification) shift;;
    --apply) APPLY=true; shift;;
    --allow-first-owner) FIRST_OWNER=true; shift;;
    *) echo "Unsupported option: $1" >&2; exit 2;;
  esac
done
[[ "$PHASE" == "prepare" || "$PHASE" == "accept" ]] || {
  echo "Supported phases: prepare, accept" >&2; exit 2;
}
[[ -n "$COMPANY" && -n "$SECRETS" ]] || {
  echo "Required: --company and --secrets-dir" >&2; exit 2;
}
if [[ "$APPLY" != true ]]; then
  bash "$ROOT/install.sh" --plan
  bash "$ROOT/reconcile.sh" --company "$COMPANY"
  echo "QUALIFICATION_PLAN_ONLY; NO_HOST_MUTATIONS"
  exit 0
fi
[[ -f "$SECRETS/employee-test.env" ]] || {
  echo "Missing protected synthetic employee-test.env" >&2; exit 2;
}
if [[ "$PHASE" == "accept" ]]; then
  [[ -n "$QUESTION" && -n "$MARKER" ]] || {
    echo "Acceptance requires --question and --expected-marker from the indexed synthetic fixture" >&2
    exit 2
  }
  exec python3 "$ROOT/scripts/eao-integration-acceptance.py" --qualification --apply     --secrets-dir "$SECRETS" --question "$QUESTION" --expected-marker "$MARKER"
fi
# Prepare phase configures this qualified empty host; acceptance is separate.
bash "$ROOT/install.sh" --qualification --secrets-dir "$SECRETS" --runtime-root "$RUNTIME"
owner_flags=()
if [[ "$FIRST_OWNER" == true ]]; then owner_flags+=(--allow-registration); fi
bash "$ROOT/bootstrap-weknora-owner.sh" --qualification --apply \
  --secrets-dir "$SECRETS" "${owner_flags[@]}"
bash "$ROOT/reconcile.sh" --qualification --apply --component weknora \
  --company "$COMPANY" --secrets-dir "$SECRETS"
bash "$ROOT/bootstrap-weknora-read-key.sh" --qualification --apply \
  --company "$COMPANY" --secrets-dir "$SECRETS"
bash "$ROOT/setup-hermes.sh" --qualification --apply --start-gateway \
  --company "$COMPANY" --secrets-dir "$SECRETS" --runtime-root "$RUNTIME"
bash "$ROOT/reconcile.sh" --qualification --apply --component webui \
  --company "$COMPANY" --secrets-dir "$SECRETS"
python3 "$ROOT/scripts/eao-test-employee.py" --qualification --apply \
  --company "$COMPANY" --secrets-dir "$SECRETS"
echo "QUALIFICATION_PREPARED; INGEST_SYNTHETIC_FIXTURE_THEN_RUN_PHASE_ACCEPT"
echo "CUSTOMER_RELEASE_STILL_DRAFT"
