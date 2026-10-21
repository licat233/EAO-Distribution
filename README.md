# EAO Distribution — Ubuntu Qualification Candidate

This repository contains a trimmed Ubuntu 26.04 amd64 EAO candidate from
`licat233/Enterprise-AI-Office`. It contains real components, manifests,
scripts and branding assets. No ARMOR company documents, secrets or Git history
are copied into it.

**NOT PRODUCTION INSTALLABLE.** The selected Linux Release Manifest is still
`draft`; only an explicitly authorized, empty qualification host is permitted.

## Qualification Core startup

Have Docker Engine / Compose v2, Git and Python 3 available. Create protected,
mode-0600 local files outside this Git checkout:

- `open-webui.env`: `EAIO_EMPLOYEE_URL`, `OPEN_WEBUI_SECRET_KEY`,
  `OPEN_WEBUI_ADMIN_EMAIL`, `OPEN_WEBUI_ADMIN_PASSWORD` and optional bind IP.
- `weknora.env`: `DB_PASSWORD`, `REDIS_PASSWORD`, `JWT_SECRET`,
  `SYSTEM_AES_KEY`, `WEKNORA_VERSION=v0.8.3`,
  `FRONTEND_PORT=127.0.0.1:8088`, `APP_PORT=127.0.0.1:18081`.

For the installer plan: `bash install.sh --plan`.

For an explicitly authorized **empty qualification** Ubuntu 26.04 amd64 host:

```bash
bash install.sh --qualification \
  --runtime-root /opt/eao-distribution \
  --secrets-dir /etc/eao/credentials
```

The bounded first-stage installer pins upstream WeKnora, starts its official
containers, and builds the existing version-pinned EAO Open WebUI adapter.
It fails on an occupied runtime directory and verifies file digests.

**Service startup is NOT a completed EAO installation.** Hermes Profiles,
WeKnora knowledge/model provisioning, Open WebUI users/Groups/ACL, Skills,
file delivery and functional acceptance are separate unfinished work. Do not
call this ready for employees merely because containers start.

`upgrade.sh` blocks until a certified, non-destructive upgrade path exists.

## API provisioning (next stage)

Once the host-native Hermes employee Profile is running and both container
services are healthy, prepare a company-owned YAML file **outside the repository**
using `config/company.example.yaml`. Provide locally protected, mode-0600
`weknora-owner.env` (owner email/password), `open-webui.env` (admin
email/password), and `provision.env` (profile-specific Hermes URL/API keys,
and any required embedding model endpoint/credential).

Inspect non-destructively with:
```bash
./reconcile.sh --company /etc/eao/company.yaml
```

For an explicitly authorized qualification instance only:
```bash
./reconcile.sh --apply --qualification --component both \
  --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials
```

This reconciles WeKnora embedding and Knowledge Base records plus Open WebUI
Groups, Hermes connection records and Assistant ACL through supported APIs.
It does not create real employees, grant cross-Profile privileges, ingest
company files or declare end-to-end acceptance. Model/API schemas must be
confirmed against the pinned runtime before customer certification.

## Hermes native and WeKnora owner bootstrap

The first Linux Core is still a non-production `draft`; it must not be
installed into an existing company host by these qualification scripts.

On an **empty, explicitly authorized qualification host** only:

1. Set `/etc/eao/credentials/weknora-owner.env` (mode 0600):
   `WEKNORA_OWNER_EMAIL`, `WEKNORA_OWNER_PASSWORD`,
   `WEKNORA_OWNER_DISPLAY_NAME`, `WEKNORA_BASE_URL`.
2. Bootstrap or adopt the WeKnora owner through its supported API:
   `./bootstrap-weknora-owner.sh --qualification --apply --secrets-dir /etc/eao/credentials`.
   Supply `--allow-registration` **only** when fresh account registration is
   explicitly permitted on this isolated host. An existing valid owner never
   needs that flag.
3. Configure a distinct, mode-0600 `hermes.env` with
   `HERMES_CONTROL_API_KEY`, `HERMES_GENERAL_API_KEY`,
   `HERMES_MODEL_ID`, `HERMES_MODEL_PROVIDER`,
   `API_SERVER_HOST` (an approved private bridge-reachable address),
   `API_SERVER_PORT`, `WEKNORA_BASE_URL`, and a WeKnora-scoped read-only
   `WEKNORA_READ_API_KEY` issued through the authorized WeKnora key API.
4. Inspect the intended work: `./setup-hermes.sh --qualification --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials`.
5. On the same fresh qualification host, explicitly execute
   `./setup-hermes.sh --qualification --apply --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials --runtime-root /opt/eao-distribution`.
   This calls **the official Hermes installer** at the exact pinned commit,
   provisions the protected default control-plane and named `general`
   Profile, and retains existing Hermes systemd ownership. A separate
   `--start-gateway` is needed to install/start the upstream systemd service.
6. Use `reconcile.sh` to bind company-defined WeKnora KBs and employee
   Open WebUI Assistants to that named Profile. Real model credentials,
   authorized key provisioning, active bridge reachability, login and
   end-to-end isolation/knowledge acceptance remain qualification requirements.

**Do not place Company Pack or .env files inside this Git repository.**
Do not use the default/privileged Hermes control-plane key as an employee
Profile key. These scripts refuse to overwrite an existing Hermes Home.

The current release is **not certified**; starting containers or registering
the first account does not certify a complete customer deployment.

### Retrieve-only key handoff (Sunylive-proven scoped WeKnora API)

After the WeKnora embedding model and the company Knowledge Base exist, use:

```bash
./bootstrap-weknora-read-key.sh --qualification --apply \
  --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials
```

The script identifies the General Profile's company-selected KB, scopes one
tenant API key to `capabilities: [retrieve]` and `full_access: false`,
and stores the one-time token only as a protected mode-0600
`/etc/eao/credentials/weknora-general-key` file. Repeated runs adopt a
matching key but refuse incompatible permissions, missing local token material,
or a duplicate identity. The Hermes setup reads that local key instead of
copying it into Git. Never use the WeKnora owner's administrator token as
the Hermes retrieval credential.

The order for a fresh, explicitly authorized qualification instance is:
Core containers → Owner → WeKnora model/KB → scoped retrieval key →
Hermes native Profile/Gateway → Open WebUI employee group/model binding →
functional acceptance. Current draft does not certify that sequence as
production-ready.

## Portable employee Profiles (development batch)

The candidate now bundles **generic distribution SOUL templates**, not ARMOR
reference/production Profile instructions. config/company.example.yaml is the
reusable schema_version 2 Company Pack shape; the canonical authority schema is
distribution/company-pack.schema.yaml. A v1 Company Pack is not executable.
Synthetic contract fixtures cannot be used for a real qualification deployment
until real company/model bindings are selected and approved.

For each employee Profile selected in the protected runtime Company Pack:

- Use a bundled Profile SOUL template. Only the named employee groups can reach
  that Profile through the corresponding Open WebUI route.
- Declare exactly one Knowledge Base whose allowed_groups includes every
  employee group assigned to the Profile. Multiple KBs and advanced tools are
  not silently enabled by this draft.
- In protected hermes.env, supply a distinct HERMES_<PROFILE>_API_KEY,
  alongside the separate control-plane key and authorized provider credentials.
- In protected provision.env, supply HERMES_<PROFILE>_BASE_URL at
  http://host.docker.internal:<port>/p/<id>/v1.
- Retrieval bootstrap creates/adopts a separate retrieve-only WeKnora key and
  protected runtime KB ID as weknora-<id>-key and weknora-<id>-kb-id.
  Hermes binds each Profile only to its own scoped retrieval key and KB.

The selected Profile now requires an explicit
mcp_control_plane.profile_allowlists.<profile-id> entry beginning with
[weknora]. Optional Archive/Ledger MCPs may be added only when their matching
capability is explicitly enabled, their allowed_profiles includes that Profile
and its separately audited tool_grants are valid. Optionally declare Profile-
specific approved Skills:
[company-knowledge, department-sales] for Sales, replacing sales with the
matching department name for any of the other bundled department templates.
Only the listed, package-owned Skill directories are loaded. Memory stays off.
Any active terminal, code, delegation, Web or Self-Evolution request fails
closed until an independently accepted capability provisioner exists.

For an isolated synthetic qualification host, provide unique mode-0600
employee-test-<profile-id>.env for each enabled Profile, with
WEBUI_EMPLOYEE_EMAIL, WEBUI_EMPLOYEE_PASSWORD and WEBUI_EMPLOYEE_NAME.
The General Profile may still use the legacy employee-test.env filename.
The qualification prepare phase provisions these synthetic employee identities
and only their declared group memberships; it never creates real employees.

After each Profile's synthetic document is ingested, indexed and verified,
run the per-Profile accept phase separately:

    ./qualify-eao.sh --qualification --apply --phase accept --profile sales \
      --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials \
      --question "synthetic approved question" --expected-marker "fixture marker"

The acceptance program checks the employee's authorized Assistant, denies
unrelated visible Assistants, checks Hermes cross-Profile key rejection, verifies
Profile-scoped WeKnora search and other-KB denial, and requires a grounded
marker in both Hermes and employee Open WebUI answers. Repeating this for each
Profile with independent markers is required for qualification.
This lane does not automate fixture ingestion or certify browser/saved-chat flow.

**Development status:** only offline fixture/permission tests exist for this
multi-Profile path. No real multi-Profile employee E2E has been accepted.
Department-specific Skills are currently knowledge-only guidance, not their
ARMOR production capabilities; NAS, Ledger, voice, image, file delivery and
other advanced functionality remain separate unfinished development work.
Do not call a customer install READY based on Profile creation.

## Employee-to-knowledge qualification entry

Run \`./qualify-eao.sh --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials\`
for a **non-mutating plan**. The full qualification-only \`--apply\` lane is
allowed only on an authorized **empty** Ubuntu 26.04 amd64 host, and runs:
WeKnora and WebUI Core → WeKnora owner → embedding and KB → scoped retrieval
key/KB runtime ID → official pinned Hermes + General profile → native Gateway →
Open WebUI groups/Profile ACL → one isolated test employee → synthetic chat
with sourced WeKnora marker.

The protected \`hermes.env\` file requires an authorized API-key provider:
\`HERMES_MODEL_PROVIDER\` (currently \`openai-api\`, \`openrouter\` or
\`anthropic\`), \`HERMES_MODEL_ID\`, and \`HERMES_PROVIDER_API_KEY\`.
Unsupported OAuth/custom-provider setup is not silently marked ready.
It also requires distinct \`HERMES_CONTROL_API_KEY\` and
\`HERMES_GENERAL_API_KEY\` values, \`API_SERVER_HOST\` (an approved private
bridge-reachable IP), \`API_SERVER_PORT\` and \`WEKNORA_BASE_URL\`.
The protected \`provision.env\` must set \`HERMES_GENERAL_BASE_URL\` to
\`http://host.docker.internal:<the-gateway-port>/p/general/v1\`.

The protected \`employee-test.env\` must contain
\`WEBUI_EMPLOYEE_EMAIL\`, \`WEBUI_EMPLOYEE_PASSWORD\`,
\`WEBUI_EMPLOYEE_NAME\`. The employee account is created only on an authorized
qualification host, with the ordinary \`user\` role; no wildcard Model grants.
The real company must separately authorize its own identity management.

Run the \`--phase prepare --apply\` qualification lane on the authorized,
empty host to bring up the platform and employee test account. **After** the
Company Knowledge KB exists, ingest and index a harmless synthetic document
containing a unique non-secret marker. Then invoke
\`./qualify-eao.sh --qualification --apply --phase accept --company
/etc/eao/company.yaml --secrets-dir /etc/eao/credentials --question
"<synthetic question>" --expected-marker "<synthetic marker>"\`.
This sends the same benign question through employee Open WebUI/Hermes
and the scoped WeKnora hybrid-search endpoint. It does **not** declare
production certification, browser rendering, or saved-chat attachment
acceptance. In a future certified customer installer the synthetic fixture
and its bounded cleanup can be fully automated; it must not be simulated.

The new \`infrastructure/weknora/retrieval_mcp.py\` exposes **only**
\`hybrid_search\`, always restricts queries to the one verified runtime KB ID,
and authenticates with a per-profile \`retrieve\`-only WeKnora key. It has no
create/update/delete knowledge tools. Both the key and KB ID remain outside
Git, in mode-0600 local files. This is a bounded, reuse-oriented adapter, not
a parallel enterprise knowledge store.

## Ledger database and isolated MCP prerequisite preparation (draft only)

Before activating optional Archive/Ledger Profile grants on a new isolated
qualification host, use two explicit, nonproduction preparation utilities:

- scripts/eao-mcp-runtime-install.py: isolated Python runtime for archive or
  ledger from an operator-approved local SHA-256 wheelhouse inventory
  (schema_version=1; wheels contain filename and sha256). Uses pip --no-index,
  does not replace existing runtimes, and requires --qualification --apply.
- scripts/eao-ledger-bootstrap.py: separate admin and employee PostgreSQL
  credential files (0600), dedicated new database, restricted app role, Ledger
  schema and table grants. The default plan does not connect to PostgreSQL.
  Creation requires --qualification --apply --create-new-database and rejects
  pre-existing DB/roles rather than silently adopting/replacing them.

On fresh Hermes employee Profile installation, an optional read-only database
identity/schema/table-permission probe blocks invalid Ledger credentials.
Database bootstrap failures can leave a partial new DB/role requiring manual
review; no destructive automatic rollback is performed. Neither utility
is automatically orchestrated by the Core installer yet. No real PostgreSQL
installation or live employee MCP acceptance is claimed by the offline tests.

## Employee evidence checks for optional enterprise capabilities (draft)

On a separately authorized **isolated qualification host**, first create
synthetic Archive and Ledger fixtures. The Archive file name and Ledger title
must contain a unique `EAO-QA-` marker. Archive must have an allowed share
and a DIFFERENT share explicitly denied to the employee's Profile. The
owner-only external fixture JSON uses this shape (omit unselected components):

    {
      "archive": {
        "allowed_share": "Synthetic-Public",
        "denied_share": "Synthetic-Finance",
        "query": "EAO-QA-CASE1",
        "expected_filename_marker": "EAO-QA-CASE1",
        "denied_relpath": "synthetic-no-access.pdf",
        "pdf_relpath": "fixtures/EAO-QA-PDF-CASE1.pdf",
        "expected_pdf_text_marker": "EAO-QA-PAGE-CONTENT-CASE1"
      },
      "ledger": {
        "content_id": "EAO-QA-CONTENT-CASE1",
        "expected_title_marker": "EAO-QA-CASE1"
      }
    }

`scripts/eao-enterprise-employee-acceptance.py --qualification` accepts
`--company`, `--secrets-dir`, `--runtime-root`, `--profile`, `--fixture` and
`--archive-config` if Archive is enabled. Default is plan-only. With `--apply`
it checks the actual Hermes Profile MCP/toolset configuration and performs
native read-only stdio MCP Archive/Ledger calls via company-scoped isolated
Python environments. It requires synthetic allowed-file/record results and
cross-share Archive search+metadata denial. Output is PASS labels only, never
company file/record bodies. This confirms native services and configured
Hermes employee grants; actual LLM-driven tool calls are separately unaccepted.

**Archive PDF must be read, not merely found.** When a Profile grants
`archive_read_pdf_text`, its synthetic fixture must include both a real
authorized `pdf_relpath` (basename `EAO-QA-*.pdf`) and a **different**
`expected_pdf_text_marker` embedded in its first page. The native MCP
qualification now fails if it returns `FILE_TOO_LARGE`, `PERMISSION_DENIED`,
a catalog-only result, or incorrect first-page text. Never put the expected
page marker in the Assistant prompt.

After the Profile actually runs under Hermes, perform the separate
employee-route verification with its **own Profile bearer key** in a protected,
mode-0600 plain-text file outside the checkout (no control-plane key):

```bash
python3 scripts/eao-archive-pdf-employee-acceptance.py \
  --qualification --apply --profile general \
  --gateway-origin http://127.0.0.1:8642 \
  --profile-key-file /etc/eao/credentials/general-api-key \
  --fixture /etc/eao/credentials/enterprise-qa-fixture.json
```

This makes one authenticated `/p/general/v1/chat/completions` call asking
the Assistant to read the synthetic page via Enterprise Archive. It requires
the **actual** returned text to contain the independently held page marker,
or reports BLOCKED. Plan-only (omit `--apply`) sends no request. L4/L5
Archive PDF acceptance remains pending until the real employee route passes.
Ubuntu uses ordinary service-user/read-only mount permissions; the macOS
launchd/TCC fallback never activates on Linux.

**Avoid repeating the Sunylive PDF timeout:** the Distribution Hermes
employee installer automatically switches to eager tool visibility
(\`tools.tool_search.enabled: false\`) **only** for Profiles explicitly
allowed to call \`archive_read_pdf_text\`. This removes \`tool_search\` /
\`tool_describe\` model round trips without changing MCP access grants or NAS
permissions. For the synthetic PDF employee gate, the script now uses
streamed authenticated responses, requires \`[DONE]\` plus the undisclosed
PDF content marker, and reports first-content / total latency with a
finite 180-second ceiling. It does **not** claim a fast UX merely because
the response eventually succeeds. More up-front tool schemas can increase
per-call tokens, so compare real usage before applying this policy to
other capabilities. See \`distribution/INSTALL.md\` for Sunylive's
6→3-model-call incident, acceptance and rollback boundaries.

For File Delivery, an authorized synthetic employee must first actually create
an attachment in a saved Open WebUI chat. Record chat ID, assistant message ID,
file ID and the exact staged `nas:v1:...` file ref. Then run
`scripts/eao-file-delivery-acceptance.py --qualification --apply` with
`--company`, `--secrets-dir`, `--profile`, `--other-profile`, `--chat-id`,
`--message-id`, `--file-id` and `--expected-file-ref`. This **read-only** check
requires a distinct ordinary synthetic employee in disjoint groups as a
negative control. It verifies current-user chat ownership, native File record,
source-ref provenance, persisted message link and authenticated content access,
plus rejection of both File and chat for the unrelated employee. The script
does not fabricate user conversations or import test records; no real employee
acceptance is claimed until actual evidence exists.

## Company-scoped optional prerequisites and recovery (draft only)

The optional prerequisite orchestrator installs only explicitly selected
Archive/Ledger features on a new, authorized qualification instance. Its inputs
are the protected external Company Pack v2, owner-only credential directory,
owner-only runtime root (mode 0700), a complete **offline** wheelhouse, and a
SHA-256 inventory listing every wheel. Enabled Ledger also requires protected
runtime and migration-admin DSN files. No password is written to the Company
Pack, Git, Hermes model config or step journal.

Plan first using scripts/eao-optional-capabilities-bootstrap.py with explicit
--qualification, --company, --secrets-dir, --runtime-root, --wheelhouse and
--inventory inputs. Supply --archive-config for Archive and --admin-dsn for
Ledger. Plan mode makes no database/network or runtime changes. Applying an
empty-host Ledger selection additionally requires --apply --create-new-ledger.
The existing qualify-eao.sh now accepts --enterprise-data,
--optional-runtime-root, --wheelhouse, --wheelhouse-inventory,
--ledger-admin-dsn, --archive-config and --create-new-ledger; all optional
features stay disabled in the default Core flow.

A 0600 step journal records the candidate source commit, Company Pack digest,
wheelhouse inventory digest and stage state. A rerun must supply --resume
(or --resume-optional-bootstrap via qualify-eao.sh) and must pass the same
identity and postcondition checks; completed stages are not silently repeated.
If a stage is marked started (including interrupted database creation), the
script refuses automatic retry, deletion and destructive rollback. An operator
must investigate and explicitly reconcile the actual state. This is safe,
**bounded** continuation, not unattended repair or certified production
recovery. Per-Profile real MCP calls and file delivery still need acceptance.

## Optional native Enterprise Data / File Delivery qualification wiring

The draft Core path now supports **explicitly selected**, company-scoped,
Profile-specific runtime bindings without a new control daemon:

- Enterprise Archive: existing Catalog MCP via a company-selected isolated
  Python environment, existing protected SQLite Catalog and share map. The
  process identity is bound to one employee Profile and its explicitly permitted
  tool set. The corresponding NAS shares must already be mounted **read-only**.
- EAO Ledger: existing native PostgreSQL MCP adapter via a separately installed
  restricted Python interpreter. The protected ledger-dsn file must be 0600.
  Its actual URL database name must match the explicit company-bound database
  name in the Company Pack. Neither raw DSN nor database grants belong in YAML.
  Docker socket access is NOT granted to Hermes or employees for Ledger.
- File Delivery: optional Open WebUI Docker Compose **overlay**, retaining its
  existing persistent data volume, with read-only mounts of only the Archive
  resolver code and metadata/cache runtime. It never mounts raw NAS shares in
  the WebUI container. A bounded native Admin Function reconciler keeps the
  Filter non-global and attaches it only to approved employee Models while
  preserving existing Filter IDs, group read grants, and model parameters.

Example protected Company Pack selection (illustrative, not ready to apply):

    capabilities:
      enterprise_archive:
        enabled: true
        allowed_profiles: [general]
        catalog_path: /srv/company-eao/archive/catalog.sqlite
        config_path: /srv/company-eao/archive/config.json
        source_credential_ref: company-nas-readonly
        tool_grants:
          general: [archive_visible_shares, archive_search,
                    archive_list_directory, archive_get_metadata,
                    archive_read_pdf_text]
        file_delivery:
          enabled: true
          allowed_profiles: [general]
      eao_ledger:
        enabled: true
        allowed_profiles: [general]
        storage_scope: dedicated-company
        database_company_id: example-company
        database_name: eao_example_company
        dsn_ref: example-company-ledger
        access: read-write-audited
        tool_grants:
          general: [ledger_search_content, ledger_get_content]
    mcp_control_plane:
      profile_allowlists:
        general: [weknora, enterprise-archive, eao-ledger]

When enabled, the protected hermes.env must also select the two isolated,
dependency-complete executables EAIO_ARCHIVE_PYTHON and EAIO_LEDGER_PYTHON,
and EAIO_LEDGER_DSN_REF matching the symbolic Company Pack dsn_ref.
Use separate native Python environments with the declared Archive requirements
(mcp, pypdf) and Ledger requirements (mcp, psycopg); do NOT grant Docker
administration privileges to employee Profiles. A dedicated-company
PostgreSQL database and its existing migration schema must be prepared by
the responsible authorized operator separately; this draft does not create
accounts or databases implicitly.

For a **new, isolated qualification instance**, after mounting authorized NAS
shares read-only and creating an external mode-0600 Archive share map, use
the optional --enterprise-data and --archive-config flags with qualify-eao.sh.
The prepare phase initializes the local Catalog (not NAS content), sets up
optional per-Profile native MCPs and existing Core APIs. The optional
--file-delivery flag additionally authorizes the bounded WebUI-only Compose
mount overlay and native File Delivery Filter activation. File Delivery requires
Archive file_delivery.enabled=true and an authorized Profile grant including
archive_get_metadata; the overlay is not part of default Core installation.

For an existing Catalog, the initializer **reuses** it without a scan unless
--refresh is explicitly selected. The scan code refuses root and refuses
unmounted or writable NAS shares. Missing Catalog, missing DSN, stale
credentials, unowned WebUI container, invalid mounts, existing conflicting
native Functions or changed model group permissions block activation.

**Important:** Native configuration generation, controlled bootstrap, and
offline tests exist. This is not a certified runtime or proof of a user
receiving an attachment. Per-Profile live MCP responses, a real Ledger
database, a real indexed NAS, saved chat file relation, the actual current
user receiving the file, and negative cross-department cases still require
independent qualification acceptance evidence. No production changes are
authorized from this README.

## Optional Enterprise Data capability planning (no runtime activation)

The current candidate includes a separate **read-only planning** check for
NAS Catalog and EAO Ledger selections:

    python3 scripts/eao-enterprise-data-plan.py       --company /etc/eao/company.yaml       --archive-config /etc/eao/archive-shares.json

The standalone Archive access map must be owner-only (mode 0600) and declare
company-local absolute paths, logical shares and exact employee Profile grants.
Each share grant must be a subset of enterprise_archive.allowed_profiles.
The Company Pack also declares the external Archive Catalog and config paths
and a symbolic NAS read-only credential reference; no SMB username, password
or NAS file content is emitted by the planner.

For Ledger, declare eao_ledger.allowed_profiles, a dedicated-company storage
scope, database_company_id matching company.id, a symbolic dsn_ref and an
explicit read-write-audited access mode. The current native Ledger MCP offers
record/update operations, so it is **not** a read-only search adapter; a
separate company-owned database and access review are essential.

Output deliberately reports PLAN_ONLY_NOT_PROVISIONED. No share mount scan,
catalog build, database connection, credential read, MCP registration, File
Delivery binding, or employee tool grant happens in this step.
The Core provisioners continue refusing enabled Archive/Ledger capabilities
until these runtime adapters and tests are implemented and accepted. The
File Delivery eligibility list is not an assertion that delivery is available.
These checks must never be mistaken for finished Distribution integration.

## Customer artifact portability rule

This draft customer artifact excludes ARMOR reference-host configuration and
provisioning playbooks that contain company-specific paths or runtime snapshots.
They remain in the source repository for maintainer use only. The candidate
builder explicitly rejects reference-host paths, ARMOR-specific MIC automation
and unlisted files. Distribution capabilities and MCP configuration must come
from a selected Company Pack and separately implemented portable adapters,
not inherited from ARMOR reference runtime snapshots.
The absence of reference-only files does not certify Archive, Ledger or
future full-Distribution functionality.

## Exact artifact staging, selection and rollback (qualification only)

\`upgrade.sh\` is now a bounded **distribution artifact** transaction entry
for approved, isolated Ubuntu qualification work. It does **not** upgrade or
restart running containers, gateways, databases, employee roles, or Skills.
There is no production runtime upgrade authority in this draft release.

The dedicated \`--state-root\` must be an owner-only, mode-0700 directory
**outside the distribution checkout**, e.g. \`/home/eao/qual-release-state\`.
Choose one stable state root for all commands. Never point it at a NAS share
or a production data directory.

\`\`\`bash
./upgrade.sh stage --qualification \
  --state-root /home/eao/qual-release-state --source "$PWD"
./upgrade.sh status --state-root /home/eao/qual-release-state
./upgrade.sh select --qualification \
  --state-root /home/eao/qual-release-state --artifact-id <64-char-staged-id>
./rollback.sh --qualification \
  --state-root /home/eao/qual-release-state --transaction-id <recorded-32-char-id>
\`\`\`

Staging rejects extra files, symlinks, changed hashes, uncertified claims, and
secret-adjacent unlisted payloads. Selection atomically changes only
\`state-root/selected\`, never the running runtime. The transaction records the
original artifact and only permits rollback while the target transaction is
still the selected one. \`rollback.sh\` does not restore an application data
backup. For real service upgrades use the existing version-specific EAO
Upgrade Manager and the exact certified Release A → B contract, with
migration-safe component snapshots, post-upgrade acceptance and rollback.

**This is intentionally not a fake production upgrader.** The Ubuntu Release
Manifest is still \`draft\`; the manager must not silently select upstream
\`latest\`, or modify an existing ARMOR/Sunylive production deployment.

## Certified component upgrade bridge (not enabled for this draft)

\`runtime-upgrade.sh\` is **separate** from \`upgrade.sh\`: the latter stages
and switches immutable **files only**. The former delegates actual service and
data upgrades to the existing bounded Upgrade Manager modules for Open WebUI,
WeKnora and Hermes. Unlike ARMOR's reference maintenance mode, the customer
bridge reads both the **active** and **target certified** EAO Release Manifests
plus their expected SHA-256 hashes; each component must match its exact pinned
tag/version/commit. The bridge refuses any \`draft\` manifest.

The customer workflow is \`plan → prepare → apply → verify → rollback\`, one
component at a time. The existing managers own temporary candidate rehearsal,
cold database/data-volume snapshots, container upgrade, verification and
application-data rollback. The bridge records the exact manager transaction
backup ID, refuses a retry after an ambiguous failure, and leaves overall
EAO Runtime State acceptance open until employees pass the end-to-end suite.
Hermes **live apply and rollback remain restricted to the existing detached
Maintainer MCP approval gate**; customer mode can prepare/verify an exact commit
but may not bypass that boundary through a CLI shortcut.

Example read-only customer Release comparison, after two real certified
manifests have been provided (this repository DOES NOT contain one yet):

\`\`\`bash
./runtime-upgrade.sh plan --component weknora \
  --active-manifest /etc/eao/releases/active.yaml \
  --target-manifest /etc/eao/releases/target.yaml \
  --active-sha256 <active-release-sha256> \
  --target-sha256 <target-release-sha256>
\`\`\`

For actual mutation, the authorized operator must first configure the
deployment-specific \`EAIO_*\` runtime locations accepted by the existing
Upgrade Manager, supply a mode-0700 upgrade state directory, obtain a
successful exact-commit prepare receipt and explicitly confirm mutation.
There is **no** certification of the current Ubuntu adapter as an upgrade
target: the existing Open WebUI compatibility assertions originate in ARMOR's
reference runtime, and current Docker paths/state may differ on Linux.
Certification must include real frozen-target rehearsal, database/volume
restore, Hermes multiplex Gateway and employee RAG end-to-end acceptance.

**Not production-ready:** the current selected Ubuntu 26.04 Release is still
\`draft\`; changing a YAML status flag is not a substitute for signed-off
acceptance. No ARMOR or Sunylive production environment is modified by the
distribution publication.

## Additional EAO instance on an isolated Ubuntu qualification host

The Ubuntu Core Compose adapters now allow an explicit instance identity.
This matters whenever the qualification host already runs any WebUI or
WeKnora containers; never reuse the same ports or Docker container names.

Store the following non-secret settings in the local protected env files
outside this Git repository:

- \`open-webui.env\`: \`EAIO_OPENWEBUI_PROJECT\`,
  \`EAIO_OPENWEBUI_CONTAINER\`, \`EAIO_OPENWEBUI_IMAGE\`,
  \`EAIO_WEBUI_BIND_IP=127.0.0.1\`, \`EAIO_WEBUI_PORT\`.
- \`weknora.env\`: \`EAIO_WEKNORA_PROJECT\`, and distinct
  \`EAIO_WEKNORA_{FRONTEND,APP,DOCREADER,POSTGRES,REDIS}_CONTAINER\`.
  The existing \`FRONTEND_PORT\` and \`APP_PORT\` must also be unique
  loopback host port mappings, e.g. \`127.0.0.1:18088\` and
  \`127.0.0.1:19081\`.

Only the customer-owned instance should be started, stopped, or upgraded.
The reference ARMOR/Sunylive container names remain supported by default
for fresh single-instance hosts. Any instance-specific paths and names
must also be explicitly mapped into the native Upgrade Manager configuration.

### Failure recovery on the same candidate

The Ubuntu Core installer writes an owner-only
\`<runtime-root>/.eao-core-bootstrap.json\` marker before cloning
WeKnora. A rerun after a partial failure can continue **only** when
the source commit, Release manifest digest, protected credential
directory, pinned upstream WeKnora commit and EAO adapter contents
still match. If any identity differs, it refuses to adopt or overwrite
the runtime. For the OrbStack Ubuntu 26.04 amd64 qualification guest,
put \`EAIO_WEBUI_BUILD_MODE=classic\` in its local protected
\`open-webui.env\` before running the installer; this selects
\`DOCKER_BUILDKIT=0\` only for that isolated WebUI build. Normal
Docker Engine hosts continue using BuildKit by default.

A first-owner WeKnora password must be 8–32 characters with ASCII
letters and digits; when the configured policy is complex, add an
uppercase character and a permitted special character. Credentials
belong outside this Git repository and must not appear in logs.

### First startup resource and recovery evidence (Ubuntu qualification)

On an isolated Ubuntu 26.04 amd64 qualification instance, WeKnora can still be
initializing its database when Docker Compose first reports an unhealthy app.
The Core installer permits at most one retry **only** after the specifically
named app belongs to this Compose project and has become healthy within a
bounded warmup interval. A missing, foreign-owned, or persistently unhealthy
app still blocks the install. This does not certify any customer deployment.

A 2026-10-19 OrbStack qualification VM was originally constrained to 3 GiB
of actual cgroup RAM. A second Open WebUI instance was OOM-killed during its
initial model/cache download despite a larger guest-reported memory total.
At an isolated 8 GiB cgroup limit, the synthetic Core became healthy. For
qualification, inspect the **effective** cgroup memory budget rather than
trusting `free -h` alone. This is a reported qualification observation, **not**
a certified minimum memory requirement for full EAO with Hermes and models.
