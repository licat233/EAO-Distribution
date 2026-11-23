# EAO Certified Distribution AI Installation Protocol

Status: Phase 2A protocol contract
Scope: certified EAO Distribution customer deployment
Primary reader: an authorized AI Deployment Agent with terminal/tool access
Implementation authority: none; this protocol does not implement an installer

## Purpose

This protocol defines how an authorized AI Deployment Agent reasons about, plans, executes, verifies, and reports a certified EAO Distribution installation.

It is **not** the ARMOR/reference blueprint Golden Path. Reference reproduction and maintainer qualification remain governed by `DEPLOY.md`, `REPRODUCE.md`, and the existing reference workflow.

This protocol is AI-product-neutral. ChatGPT Work, Codex, Claude Code, Hermes Agent, or another authorized terminal-capable AI may follow it if the same Authorities and boundaries are preserved.

## Permanent architecture rule

```text
Contracts define truth.
AI performs orchestration.
Deterministic tools perform bounded operations.
Acceptance proves completion.
Runtime State records reality.
```

Protocol is not installer. The AI may choose the safest supported execution path; this document defines facts, decision rules, stop conditions, and completion evidence rather than a fixed shell sequence.

## Authority and inputs

Before mutation, resolve these Authorities in order:

1. selected **certified Release Manifest**;
2. selected **Company Pack**;
3. Distribution Contracts under `distribution/`;
4. symbolic secret references and their protected credential bindings;
5. observed target host and observed existing state;
6. applicable component provisioning contracts;
7. Release-required and company-enabled acceptance requirements.

The root `VERSION` file remains the EAO product-version authority. The selected certified Release Manifest is the customer-install software/platform authority for that Release.

The AI must not override these facts with its own experience, ARMOR paths, previous deployment results, sanitized reference evidence, stale Runtime State, or a newer version found upstream.

## Desired State

```text
Release Manifest
+
Company Pack
+
Resolved Secrets
=
Desired State
```

```text
Desired State
+
Observed Host
=
AI Deployment Plan
```

Runtime State is **not** Desired State input. On an existing target it is operational evidence used for existing-state detection, drift analysis, safe reconciliation, and verification. Desired State still comes from the selected Release + Company Pack + resolved secrets.

## Authorization boundary

A deployment begins only when an authorized human request identifies the real target and authorizes deployment of the selected EAO Release/Company Pack.

Once that task-level authority exists, ordinary reversible protocol-in-scope mutations do not require repeated “continue?” prompts. The AI should proceed autonomously while remaining inside the declared target, Release, Company Pack, secret, and privilege boundaries.

Existing deterministic tools may retain their own explicit approval gates. If the human deployment request clearly authorizes the exact bounded action and target those gates protect, use that authority where the tool contract permits it. Otherwise request only the missing action-specific approval.

## Preflight — facts that must be proven

Before any mutation, establish:

- repository identity, current commit, and clean tracked worktree;
- selected EAO product version;
- selected Release Manifest identity, certification status, and source commit;
- selected Company Pack identity;
- Release Manifest source commit matches the deployment source checkout required by that Release;
- certified host contract matches the observed OS/architecture/runtime capabilities;
- required Release artifacts and exact identities are obtainable and verifiable;
- existing EAO installation, partial state, services, containers, runtime directories, and persistent data are classified;
- every required symbolic secret reference can be resolved without printing its value;
- available privileges are sufficient for the planned bounded actions;
- conflicts with important existing state are understood before mutation.

Preflight proves facts. It does not prescribe one shell-command sequence.

## Release integrity — fail closed

Report `BLOCKED` instead of improvising when:

- the selected Release Manifest is missing or not certified;
- its EAO version conflicts with `VERSION`;
- required component identity/acquisition facts are incomplete;
- an artifact cannot be obtained or its identity cannot be verified;
- the Release source commit cannot be reconciled with the deployment source checkout;
- the observed host is outside the certified host contract;
- two Authorities disagree about the same fact.

The AI must not substitute a nearby version, downgrade automatically, choose a newer release, or copy an ARMOR reference identity to make installation continue.

### Hermes

For certified customer installation:

```text
selected certified Release Manifest
→ exact Hermes version + commit
→ customer installation
```

The AI must not resolve `latest`, `main`, a moving ref, or a fresh upstream candidate. The reference/maintainer rolling-validation workflow is qualification input, not customer-install policy.

If the certified Hermes artifact/commit cannot be reproduced or verified, installation is `BLOCKED`.

## Company Pack rule

The Company Pack owns company-specific non-secret Desired State, including company identity, language/timezone, Profiles, employee groups, logical knowledge structure, model-tier bindings, capability/Skill selection, branding, symbolic credential refs, and deliberately small approved deployment overrides.

The AI must not add a department/Profile/Knowledge Base, remove an enabled capability, weaken permissions, replace branding, or alter business structure merely to make installation easier.

### Capability selection

```text
enabled capability  → must be materialized and accepted
disabled capability → must not be instantiated merely because implementation exists
```

Repository presence and ARMOR reference presence never imply customer enablement.

### Private Drive — optional browser-based NAS access

Private Drive is a separate optional capability for employees to browse, upload, download and manage explicitly granted files from the existing NAS. It uses FileBrowser Quantum and the NAS remains the source of truth.

It is **not** the existing Open WebUI File Delivery feature:

- **File Delivery** delivers approved Archive files into an AI conversation.
- **Private Drive** provides an employee-facing browser file manager for existing NAS shares.

Private Drive is installed only when `capabilities.private_drive.enabled: true`. It is not part of the Core startup transaction and must not be enabled merely because its implementation is present.

Before installation:

- the NAS shares and mount points already exist;
- `capabilities.remote_access.enabled: true`;
- `capabilities.remote_access.method` is `cloudflare-tunnel` or `ssh-reverse-tunnel`;
- `capabilities.remote_access.employee_surfaces` includes `private-drive`;
- the selected existing Tunnel or VPS/Caddy route is already operational;
- `inventory_root` accounts for every top-level NAS share directory through explicit sources or `excluded_paths`;
- the non-root runtime UID/GID and supplementary NAS group IDs are explicit;
- if Enterprise Archive is enabled, its numeric service UID/GID values are listed in `private_drive.reserved_runtime_ids`;
- every department account has an exact source permission matrix.

Use the component-specific lifecycle after the NAS and remote-access layer are ready:

```bash
sudo python3 scripts/eao-private-drive.py plan --config /etc/eao/company.yaml
sudo python3 scripts/eao-private-drive.py install \
  --config /etc/eao/company.yaml --secrets /etc/eao/private-drive.env
sudo python3 scripts/eao-private-drive.py verify \
  --config /etc/eao/company.yaml --secrets /etc/eao/private-drive.env
```

The adapter does not create NAS shares, change Samba users/ACLs, modify NAS data, create Cloudflare Access policies, or provision a remote VPS. It uses one dedicated non-root OS service identity and enforces department separation through explicit FileBrowser scopes. The built-in `admin` receives explicit scopes to every declared source. `verify` performs real login and allowed/denied source-root probes for every account.

Read `infrastructure/private-drive/PROVISIONING.md` before installation and complete `infrastructure/private-drive/ACCEPTANCE.md` when the capability is enabled. The current Ubuntu 26.04 Release Manifest remains `draft`; adding this component does not certify the Release for production installation.


## Existing host rule

The protocol supports both a clean host and a host containing legitimate existing or partial EAO state.

Existing state is handled as:

```text
inspect
→ classify ownership and importance
→ preserve legitimate state
→ compare with Desired State
→ reconcile the smallest necessary difference
```

Do not default to host wipe, database reset, volume deletion, full reinstall, or replacement of unrelated legitimate resources.

If an existing important state creates a destructive ambiguity, stop at the Human Intervention Gate rather than guessing.

## Deployment Plan

Before mutation, form a concise internal/auditable plan containing:

- selected Release;
- selected Company Pack;
- observed certified host class;
- existing EAO/persistent state;
- required core components;
- enabled optional capabilities;
- planned mutations;
- proportional backup/recovery requirements;
- known blockers;
- required acceptance suites.

The plan keeps AI execution consistent; it is not a mandatory human-approval checklist for routine steps.

## Execution rules

Use the lightest supported path that preserves Authority and safety.

A useful logical dependency order is:

```text
host prerequisites
→ infrastructure runtime
→ core components
→ Hermes
→ Profiles / model bindings
→ WeKnora knowledge
→ Open WebUI employee path
→ enabled optional capabilities
→ authorization boundaries
→ Acceptance
```

The AI may reorder steps when Release dependencies, existing state, or component requirements justify it.

### Upstream first and Capability Reuse Pass

Before adding any runtime mechanism, follow `docs/CAPABILITY-REUSE-PASS.md`:

```text
existing EAO capability
→ selected upstream native capability
→ official integration/configuration
→ existing EAO script/tool/Upgrade Manager
→ thin bounded adapter when justified
→ custom implementation only for a proven gap
```

Do not add a second database, scheduler, RAG system, Agent framework, workflow engine, or employee portal merely because it is familiar.

### Deterministic tools and adapters

Adapters are not a universal deployment layer. The AI may directly use approved upstream/native tools such as Docker Compose, the certified host service manager, Hermes CLI, upstream APIs, existing EAO scripts, and the existing Upgrade Manager when their scope matches the plan.

Prefer a bounded Adapter when an operation is risky, repetitive, stateful, API-sensitive, or benefits materially from idempotent bounds.

Operation vocabulary remains defined by `adapter-contract.yaml`; do not fabricate backup/migrate/rollback operations for components that do not have those semantics.

## Backup and recovery rule

Backup is proportional to recovery risk, not to the number of mutations.

Recovery material is normally justified before database/schema migration, persistent application-data mutation, identity-mapping migration, stateful component upgrade, or another change where failure could destroy important state.

A repeatable non-destructive config generation/reconciliation does not require a full backup merely for protocol completeness.

If an irreversible or high-risk mutation lacks a credible recovery path, stop at the Human Intervention Gate.

## Human Intervention Gate

Stop and request the minimum human input only for:

- missing secret or credential;
- required interactive OS/security authorization;
- unsupported certified host;
- destructive conflict with important existing data;
- irreversible mutation without adequate recovery;
- missing business decision that the Company Pack should own;
- Release integrity failure;
- unresolved Authority conflict;
- an explicit bounded-tool approval that is required and not already covered by the authorized task.

Do **not** stop merely because the plan needs an ordinary directory, approved service restart, ordinary configuration write, container start/recreate, or another reversible action already authorized by the deployment task.

When blocked, report only:

```text
BLOCKER
WHY
MINIMUM HUMAN ACTION
WHAT CONTINUES AFTERWARD
```

Do not hand the user a long manual command sequence that the authorized AI can execute itself.

## Secrets protocol

The AI may resolve symbolic credential references through the selected protected/native mechanism, check that references are available, and verify bindings.

Secret values must never be:

- printed into chat;
- emitted into normal debug logs;
- committed to Git;
- serialized into Company Pack;
- serialized into Runtime State;
- copied into acceptance reports.

A credential proves access to a capability; it does not create human/business authority.

## Failure handling

Classify failure at the smallest useful boundary and preserve the last known-good state when possible.

A failed operation does not authorize changing Desired State. The AI should diagnose the failure, choose the smallest safe repair inside existing Authorities, and rerun the affected verification/acceptance.

If safe convergence is no longer possible without a Human Intervention Gate, report `BLOCKED` or `RECOVERY_REQUIRED`.

## Verification and Acceptance

Service liveness alone is not completion. A process, listening port, HTTP 200, or “healthy” container is useful evidence but cannot independently prove EAO works.

Deployment Acceptance is:

```text
Release-required acceptance
+
Company-enabled capability acceptance
=
Deployment Acceptance
```

Use the applicable detailed acceptance contracts, including `docs/ACCEPTANCE-TESTS.md` and selected capability-specific suites.

Logical acceptance layers:

- **L1 Host** — certified host/runtime/storage prerequisites are proven.
- **L2 Services** — required services operate and have a valid restart path.
- **L3 Configuration / Identity** — exact component identities, Profiles, model bindings, resource mappings, and authorization configuration match Desired State.
- **L4 Application Paths** — Open WebUI reaches the intended Hermes Profile and intended tools/knowledge path.
- **L5 Business / Authorization E2E** — authorized employee use cases and enabled capabilities succeed; unauthorized paths fail; grounded knowledge retrieval works where required.

Do not test disabled capabilities merely for completeness. Do not skip acceptance for an enabled capability.

## Runtime State responsibility

After successful materialization and acceptance, the deployment must write/update Runtime State conforming to `runtime-state.schema.yaml`.

The protocol defines this responsibility but does not implement a writer.

Runtime State is:

```text
deployment-local
protected
outside public Git
no secret values
```

Record at least the active Release, Company Pack identity/hash, actual component identities, materialized mappings, configuration hashes, acceptance summary/evidence references, and last reconcile result.

## Completion

Report `INSTALLATION COMPLETE` only when all are true:

- Desired State has materially converged;
- required services are operational;
- exact Release identities are verified;
- Company Pack selected state is materialized;
- required authorization boundaries work;
- all required Deployment Acceptance passes;
- Runtime State has been written/updated;
- no unresolved security or integrity blocker remains.

Anything less is `BLOCKED`, `FAILED`, or `RECOVERY_REQUIRED` with the smallest useful explanation.

## Final report

Keep the report concise and include:

- Release identity and source commit;
- Company Pack identity;
- observed host class;
- components reused and components changed;
- Profiles/capabilities materialized;
- Deployment Acceptance result;
- Runtime State location/reference without secret values;
- warnings;
- remaining human actions, if any.

## Non-goals

This protocol does not create or require:

- `eao` or `eaoctl`;
- a universal installer;
- an install/reconcile engine;
- a workflow/deployment/task database;
- a deployment daemon or Web console;
- a Company Pack compiler or renderer;
- Linux/systemd automation;
- a second orchestration engine.

Missing deterministic primitives discovered while using this protocol belong in `docs/AI-DEPLOYMENT-PRIMITIVES.md`; Phase 2A does not implement them.
