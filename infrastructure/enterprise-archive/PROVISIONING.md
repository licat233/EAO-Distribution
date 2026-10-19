# Enterprise Archive Provisioning

Use together with `docs/ENTERPRISE-ARCHIVE.md`.

## ARMOR target

Host:

```text
armor@MacStudio.local
/Users/armor/Enterprise-AI-Office
```

Runtime:

```text
/Users/Shared/enterprise-ai-office/enterprise-archive
```

NAS:

```text
OpenMediaVault
armor-nas.local
SMB/CIFS
```

## 1. Prerequisites

Before production enablement:

1. create an OMV technical service user for EAO Archive;
2. grant it read-only access through a dedicated OMV group to all seven business shares;
3. do not use `nas_admins` as the collector identity;
4. mount each required share on Mac Studio using that service identity;
5. keep the password out of Git and public config.

Recommended logical identity:

```text
user: eaoarchive
group: eao_archive_readers
```

The exact password is operator-created protected input.

On the ARMOR macOS reference, after the operator stores the SMB credential in the normal macOS credential flow, the no-secret helper may mount all seven known shares:

```bash
infrastructure/enterprise-archive/mount-shares-macos.sh
```

The helper contains no password. Its server and user defaults can be overridden with `EAIO_ARCHIVE_SMB_SERVER` and `EAIO_ARCHIVE_SMB_USER`.

## 2. Runtime files

Create:

```text
/Users/Shared/enterprise-ai-office/enterprise-archive/
├── catalog.sqlite
└── config.json
```

Start from:

```text
infrastructure/enterprise-archive/config.example.json
```

Adjust only mount paths if macOS assigns different volume names.

Protect the derived catalog because filenames and paths may themselves be sensitive:

```bash
chmod 700 /Users/Shared/enterprise-ai-office/enterprise-archive
chmod 600 /Users/Shared/enterprise-ai-office/enterprise-archive/config.json
```

Keep the SQLite database and its WAL/SHM files readable/writable only by the EAO runtime user. The MCP needs Catalog write access only for the bounded exact-path freshness refresh; the NAS source mounts remain read-only.

## 3. Initialize

```bash
python3 infrastructure/enterprise-archive/catalog.py \
  --db /Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite \
  --config /Users/Shared/enterprise-ai-office/enterprise-archive/config.json \
  init
```

## 4. Reconciliation scan

Full scan:

```bash
python3 infrastructure/enterprise-archive/catalog.py \
  --db /Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite \
  --config /Users/Shared/enterprise-ai-office/enterprise-archive/config.json \
  scan
```

Single share:

```bash
python3 infrastructure/enterprise-archive/catalog.py \
  --db /Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite \
  --config /Users/Shared/enterprise-ai-office/enterprise-archive/config.json \
  scan --share Work
```

V1 scans metadata only. It does not open document bodies.

## 5. Operator smoke tests

General:

```bash
python3 infrastructure/enterprise-archive/catalog.py \
  --db /Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite \
  --config /Users/Shared/enterprise-ai-office/enterprise-archive/config.json \
  search --profile general --query quotation
```

Sales:

```bash
python3 infrastructure/enterprise-archive/catalog.py \
  --db /Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite \
  --config /Users/Shared/enterprise-ai-office/enterprise-archive/config.json \
  search --profile sales --query quotation
```

A query cannot override the share authorization map.

## 6. MCP runtime

Install the query-time PDF reader dependency into the same Python environment used by the Archive MCP:

```bash
${EAIO_HERMES_PYTHON:-python3} -m pip install -r \
  infrastructure/enterprise-archive/requirements.txt
```

### macOS Network Volumes permission

When Hermes Gateway runs under launchd, macOS TCC treats the managed Python runtime as the responsible process for SMB volume reads. A PDF read can therefore succeed from an interactive shell but fail from OpenWebUI/Gateway with `Operation not permitted`.

Grant **Privacy & Security → Files and Folders → Network Volumes** to the Hermes managed Python runtime used by the Gateway. On the ARMOR reference host that runtime is:

```text
/Users/armor/.hermes/hermes-agent/venv/bin/python
```

Prefer the narrow Network Volumes permission. Use Full Disk Access only when the narrower control is unavailable. Production acceptance must include a real authenticated request through `/p/<profile>/v1/chat/completions`; a foreground CLI test alone is insufficient.

#### Diagnostic rule learned from ARMOR acceptance

On macOS, treat **interactive-shell access** and **launchd/Gateway access** as two separate acceptance checks.

If an exact NAS file can be opened from a foreground shell but the same Hermes-managed Python runtime returns `Operation not permitted` when launched by `launchctl`, the evidence points to macOS TCC/Network Volumes attribution rather than SMB credentials, OMV ACLs, or Enterprise Archive RBAC.

Use this order:

1. open the exact file from the logged-in shell;
2. run the same Hermes Python executable under `launchctl` and open the same file;
3. when foreground passes but launchd fails, grant Network Volumes permission to that managed Python runtime;
4. restart Hermes Gateway so the authorized process context is recreated;
5. validate with a real authenticated `/p/<profile>/v1/chat/completions` request;
6. repeat a negative cross-Profile test against a hidden share and require `NOT_FOUND`.

Do **not** solve this class of failure by giving employee Profiles generic `/Volumes`, shell, or filesystem access. The SMB service identity may be physically able to read every source share; Enterprise Archive's runtime-bound Profile-to-Share check is the business authorization boundary that prevents that technical reach from becoming employee access.

macOS privacy grants are host state, not repository state, and ordinary deployment scripts must not claim to grant them automatically. The installer/runbook should surface the required one-time human authorization and verify it explicitly.

Required environment per Hermes Profile:

```text
EAIO_ARCHIVE_DB=/Users/Shared/enterprise-ai-office/enterprise-archive/catalog.sqlite
EAIO_ARCHIVE_CONFIG_FILE=/Users/Shared/enterprise-ai-office/enterprise-archive/config.json
EAIO_ARCHIVE_PROFILE=<profile-id>
EAIO_ARCHIVE_PYTHON=<Hermes Python, optional when EAIO_HERMES_PYTHON exists>
```

Run:

```text
infrastructure/enterprise-archive/run-mcp.sh
```

Every MCP process is bound to exactly one Profile. Do not accept a model-supplied Profile argument.

## 7. Scheduling

ARMOR deliberately uses one full metadata reconciliation per day as the only Catalog freshness mechanism.

```text
daily full metadata reconciliation
```

Canonical command:

```bash
infrastructure/enterprise-archive/reconcile.sh
```

The wrapper refuses concurrent runs and checks all configured mount points before scanning. `catalog.py` also fails closed on Share enumeration errors and suspicious zero-entry scans, preventing a transient SMB visibility problem from mass-deleting Catalog state.

ARMOR now runs this through Hermes no-agent Cron when the logged-in user-session SMB mounts are readable from the Hermes Gateway context:

```text
job:      eao-archive-reconcile
schedule: 30 3 * * *
script:   ~/.hermes/scripts/eao-archive-reconcile.sh
mode:     no-agent
```

The cron wrapper captures `reconcile.sh` output to `/Users/Shared/enterprise-ai-office/enterprise-archive/logs/`, writes `last-reconcile-status.json`, emits empty stdout on success, and emits an alert only on failure. It uses zero LLM tokens.

If a deployment cannot read SMB mounts from the approved scheduler context, keep the same `reconcile.sh` as a logged-in operator command rather than adding new credentials, SSH services, or event pipelines.

Expected ARMOR cost is approximately 8–10 minutes per full scan and zero LLM tokens. A missed day only increases temporary Catalog drift; the next successful full reconciliation self-corrects it.

## 8. Rollback

Employee exposure can be removed by disabling the Archive MCP entry from Profile configuration.

The derived SQLite database can be deleted and rebuilt without changing NAS files.

No rollback step should modify or delete original NAS data.
