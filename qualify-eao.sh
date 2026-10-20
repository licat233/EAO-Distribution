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
PROFILE='general'
ENTERPRISE_DATA=false
FILE_DELIVERY=false
ARCHIVE_CONFIG=''
OPTIONAL_RUNTIME_ROOT=''
WHEELHOUSE=''
WHEEL_INVENTORY=''
LEDGER_ADMIN_DSN=''
CREATE_NEW_LEDGER=false
RESUME_OPTIONAL=false
while (( $# )); do
  case "$1" in
    --company|--secrets-dir|--runtime-root|--question|--expected-marker|--phase|--profile|--archive-config|--optional-runtime-root|--wheelhouse|--wheelhouse-inventory|--ledger-admin-dsn)
      flag="$1"; [[ $# -ge 2 ]] || { echo "Missing value: $flag" >&2; exit 2; }
      case "$flag" in
        --company) COMPANY="$2";;
        --secrets-dir) SECRETS="$2";;
        --runtime-root) RUNTIME="$2";;
        --question) QUESTION="$2";;
        --expected-marker) MARKER="$2";;
        --phase) PHASE="$2";;
        --profile) PROFILE="$2";;
        --archive-config) ARCHIVE_CONFIG="$2";;
        --optional-runtime-root) OPTIONAL_RUNTIME_ROOT="$2";;
        --wheelhouse) WHEELHOUSE="$2";;
        --wheelhouse-inventory) WHEEL_INVENTORY="$2";;
        --ledger-admin-dsn) LEDGER_ADMIN_DSN="$2";;
      esac
      shift 2;;
    --qualification) shift;;
    --apply) APPLY=true; shift;;
    --allow-first-owner) FIRST_OWNER=true; shift;;
    --enterprise-data) ENTERPRISE_DATA=true; shift;;
    --create-new-ledger) CREATE_NEW_LEDGER=true; shift;;
    --resume-optional-bootstrap) RESUME_OPTIONAL=true; shift;;
    --file-delivery) FILE_DELIVERY=true; shift;;
    *) echo "Unsupported option: $1" >&2; exit 2;;
  esac
done
[[ "$PHASE" == "prepare" || "$PHASE" == "accept" ]] || {
  echo "Supported phases: prepare, accept" >&2; exit 2;
}
[[ -n "$COMPANY" && -n "$SECRETS" ]] || {
  echo "Required: --company and --secrets-dir" >&2; exit 2;
}
if [[ "$FILE_DELIVERY" == true ]]; then
  [[ "$ENTERPRISE_DATA" == true && -n "$ARCHIVE_CONFIG" ]] || {
    echo "--file-delivery requires --enterprise-data and --archive-config" >&2; exit 2;
  }
fi
optional_args=()
if [[ "$ENTERPRISE_DATA" == true ]]; then
  [[ -n "$OPTIONAL_RUNTIME_ROOT" && -n "$WHEELHOUSE" && -n "$WHEEL_INVENTORY" ]] || {
    echo "--enterprise-data requires --optional-runtime-root, --wheelhouse and --wheelhouse-inventory" >&2
    exit 2
  }
  optional_args=(--qualification --company "$COMPANY" --secrets-dir "$SECRETS"
    --runtime-root "$OPTIONAL_RUNTIME_ROOT" --wheelhouse "$WHEELHOUSE"
    --inventory "$WHEEL_INVENTORY")
  if [[ -n "$ARCHIVE_CONFIG" ]]; then optional_args+=(--archive-config "$ARCHIVE_CONFIG"); fi
  if [[ -n "$LEDGER_ADMIN_DSN" ]]; then optional_args+=(--admin-dsn "$LEDGER_ADMIN_DSN"); fi
  if [[ "$CREATE_NEW_LEDGER" == true ]]; then optional_args+=(--create-new-ledger); fi
  if [[ "$RESUME_OPTIONAL" == true ]]; then optional_args+=(--resume); fi
elif [[ -n "$OPTIONAL_RUNTIME_ROOT" || -n "$WHEELHOUSE" || -n "$WHEEL_INVENTORY" ||
        -n "$LEDGER_ADMIN_DSN" || "$CREATE_NEW_LEDGER" == true || "$RESUME_OPTIONAL" == true ]]; then
  echo "Optional bootstrap flags require --enterprise-data" >&2
  exit 2
fi
data_flags=()
archive_flags=()
if [[ "$ENTERPRISE_DATA" == true ]]; then data_flags+=(--enterprise-data); fi
if [[ -n "$ARCHIVE_CONFIG" ]]; then
  [[ "$ENTERPRISE_DATA" == true ]] || { echo "--archive-config requires --enterprise-data" >&2; exit 2; }
  archive_flags+=(--archive-config "$ARCHIVE_CONFIG")
fi
if [[ "$APPLY" != true ]]; then
  if [[ "$ENTERPRISE_DATA" == true ]]; then
    python3 "$ROOT/scripts/eao-optional-capabilities-bootstrap.py" "${optional_args[@]}"
  fi
  bash "$ROOT/install.sh" --plan
  bash "$ROOT/reconcile.sh" --company "$COMPANY" "${data_flags[@]}"
  echo "QUALIFICATION_PLAN_ONLY; NO_HOST_MUTATIONS"
  exit 0
fi
# Every requested employee test identity must be ready before Core mutation.
python3 "$ROOT/scripts/eao-test-employee.py" --qualification --all-profiles --company "$COMPANY" --secrets-dir "$SECRETS" "${data_flags[@]}"
if [[ "$PHASE" == "accept" ]]; then
  [[ -n "$QUESTION" && -n "$MARKER" ]] || {
    echo "Acceptance requires --question and --expected-marker from the indexed synthetic fixture" >&2
    exit 2
  }
  exec python3 "$ROOT/scripts/eao-integration-acceptance.py" --qualification --apply     --company "$COMPANY" --profile "$PROFILE" --secrets-dir "$SECRETS"     --question "$QUESTION" --expected-marker "$MARKER" "${data_flags[@]}"
fi
# Prepare phase configures this qualified empty host; acceptance is separate.
bash "$ROOT/install.sh" --qualification --secrets-dir "$SECRETS" --runtime-root "$RUNTIME"
owner_flags=()
if [[ "$FIRST_OWNER" == true ]]; then owner_flags+=(--allow-registration); fi
bash "$ROOT/bootstrap-weknora-owner.sh" --qualification --apply \
  --secrets-dir "$SECRETS" "${owner_flags[@]}"
bash "$ROOT/reconcile.sh" --qualification --apply --component weknora \
  --company "$COMPANY" --secrets-dir "$SECRETS" "${data_flags[@]}"
bash "$ROOT/bootstrap-weknora-read-key.sh" --qualification --apply \
  --company "$COMPANY" --secrets-dir "$SECRETS" "${data_flags[@]}"
# Explicit, journaled prerequisite preparation before employee MCP binding.
if [[ "$ENTERPRISE_DATA" == true ]]; then
  python3 "$ROOT/scripts/eao-optional-capabilities-bootstrap.py" "${optional_args[@]}" --apply
fi
bash "$ROOT/setup-hermes.sh" --qualification --apply --start-gateway \
  --company "$COMPANY" --secrets-dir "$SECRETS" --runtime-root "$RUNTIME" "${data_flags[@]}" "${archive_flags[@]}"
bash "$ROOT/reconcile.sh" --qualification --apply --component webui \
  --company "$COMPANY" --secrets-dir "$SECRETS" "${data_flags[@]}"
# Optional: only recreate the EAO-owned WebUI after Archive Catalog and
# Profile/Group bindings exist. The script verifies read-only mounts and uses
# native Function APIs; never mount original NAS shares in Open WebUI.
if [[ "$FILE_DELIVERY" == true ]]; then
  python3 "$ROOT/scripts/eao-file-delivery-enable.py"     --qualification --apply --company "$COMPANY"     --archive-config "$ARCHIVE_CONFIG" --secrets-dir "$SECRETS"
fi
python3 "$ROOT/scripts/eao-test-employee.py" --qualification --apply \
  --all-profiles --company "$COMPANY" --secrets-dir "$SECRETS" "${data_flags[@]}"
echo "QUALIFICATION_PREPARED; INGEST_SYNTHETIC_FIXTURE_THEN_RUN_PHASE_ACCEPT"
echo "CUSTOMER_RELEASE_STILL_DRAFT"
