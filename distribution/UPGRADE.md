# EAO Certified Distribution AI Upgrade Protocol

Status: Phase 2A protocol contract
Scope: certified EAO Distribution customer upgrade from one EAO Release to another
Primary reader: an authorized AI Deployment Agent
Implementation authority: none; this protocol does not implement an upgrader

## Purpose

This protocol governs:

```text
EAO Release A
→
EAO Release B
```

It is not the reference/maintainer upstream-qualification workflow in `docs/UPGRADE.md`.

The target certified Release Manifest is the software/platform Authority for the upgraded deployment. Component-by-component “latest” selection is not an EAO Distribution upgrade.

## Permanent architecture rule

```text
Contracts define truth.
AI performs orchestration.
Deterministic tools perform bounded operations.
Acceptance proves completion.
Runtime State records reality.
```

Protocol is not upgrader. It defines Authority, comparison, risk, stop conditions, verification, and completion rather than a fixed command sequence.

## Authority and inputs

Resolve before mutation:

1. current protected Runtime State and observed runtime;
2. current active certified Release identity;
3. target **certified Release Manifest**;
4. active Company Pack;
5. Distribution Contracts;
6. protected symbolic secret bindings;
7. applicable component/provisioning/migration contracts;
8. target Release and company-enabled acceptance requirements.

Runtime State describes what is materialized now. It does not select the target Release or redefine Company Desired State.

The Company Pack remains the company-specific Desired State authority unless the authorized upgrade task explicitly includes a reviewed Company Pack change.

## Target State

For an ordinary Release-only upgrade:

```text
Target Release Manifest
+
Current approved Company Pack
+
Resolved Secrets
=
Target Desired State
```

If the task also changes the Company Pack, treat that as an explicit second Desired State change and report it separately.

The AI must not silently modify company structure, capabilities, authorization, branding, or knowledge boundaries in order to make a Release upgrade pass.

## Authorization boundary

An authorized request to upgrade a specific deployment to a specific certified target Release permits ordinary reversible in-scope mutations needed to converge to that Release.

Do not repeatedly ask for confirmation for routine bounded steps.

Honor existing deterministic tool approval gates. If the task clearly authorizes the exact prepared target/action and the tool contract accepts that authority, proceed. If the tool requires a separate action-specific approval that is not present, request only that minimum approval.

## Preflight — facts that must be proven

Before mutation, establish:

- current deployment identity and active Release from Runtime State plus observed runtime;
- target Release Manifest exists and is certified;
- target Release version/source identity is coherent with `VERSION` and the deployment source checkout requirements;
- current component identities are observed, not assumed from old state;
- current persistent data and materialized mappings are identified;
- Release A → B component differences are known;
- migration requirements are known or explicitly absent;
- required target artifacts are obtainable and verifiable;
- target host remains inside the target Release host contract;
- required secret refs remain resolvable;
- backup/recovery needs are classified by actual risk;
- existing drift or partial failed upgrade state is understood.

If the current runtime cannot be identified reliably, do not begin mutation.

## Release integrity

Fail closed if:

- target Release is missing or uncertified;
- target component identities are incomplete;
- a target artifact/commit cannot be obtained or verified;
- target host support is not certified;
- Release A/B identity cannot be established;
- observed runtime drift makes the transition ambiguous;
- an Authority conflict remains unresolved.

Do not choose alternate component versions to “get close” to the target Release.

### Hermes rule

Certified Distribution upgrade uses:

```text
Release A
→
Release B certified Release Manifest
→
Release B exact Hermes version + commit
```

It does **not** ask “what is the newest Hermes upstream now?”

Reference/maintainer rolling validation remains separate qualification work under `docs/UPGRADE.md`. A future certified Release may consume accepted reference evidence, but customer upgrade does not rediscover that candidate.

## Upgrade Plan

Before mutation, form a concise plan containing:

- from Release;
- to Release;
- observed component/runtime identities;
- exact component changes;
- migrations that are actually required;
- persistent data affected;
- proportional backup/recovery material;
- tools/adapters to reuse;
- human gates, if any;
- required post-upgrade verification and acceptance.

Do not require human approval of every normal plan step.

## Execution model

Use this logical flow:

```text
read current Runtime State
→ observe actual runtime
→ read target Release Manifest
→ compare Release A / Release B
→ identify real migration requirements
→ plan
→ backup proportional to risk
→ apply bounded component changes
→ migrate only where necessary
→ verify exact target state
→ run full required acceptance
→ update Runtime State
```

The AI may adjust order where dependencies require it, while preserving target Release identity and recovery safety.

## Existing Upgrade Manager

Reuse the existing EAO Upgrade Manager when its bounded operation covers the target component and transition.

It may provide deterministic:

```text
check
prepare
backup/recovery material
apply
verify
rollback
```

Do not rewrite or duplicate the Upgrade Manager in Phase 2A.

Important scope rule: current Upgrade Manager Hermes upstream-discovery behavior belongs to reference/maintainer qualification. For a certified customer Release upgrade, the target identity comes from Release B. The AI must use only a bounded path that preserves that exact target identity; if the existing Upgrade Manager cannot do so safely, record the missing deterministic capability as a Phase 2B candidate and do not improvise a moving-upstream target.

For components outside Upgrade Manager scope, prefer supported upstream mechanisms and existing EAO adapters before proposing any new primitive.

## Capability Reuse Pass

Before adding an upgrade mechanism, follow `docs/CAPABILITY-REUSE-PASS.md`.

Do not introduce a second upgrader, orchestration service, workflow engine, package platform, or deployment database merely because one target component lacks a current bounded adapter.

## Existing-state preservation

Upgrade is reconciliation, not reinstall.

Preserve legitimate company data, resource mappings, Profiles, Knowledge, authorization, and unrelated approved resources.

Do not default to deleting databases/volumes, recreating Profiles, resetting Company Pack state, or rebuilding the entire host.

If current drift conflicts destructively with important state, stop at the Human Intervention Gate.

## Migration rule

`migrate` means a real data/schema/layout migration.

Do not create fake migration steps to satisfy an interface.

Before a real migration, prove:

- why it is required by Release A → B;
- what persistent state it touches;
- what recovery material is needed;
- how success is verified;
- whether rollback is reliable or requires restore/forward repair.

If migration semantics are unknown, stop rather than infer them from a different release.

## Backup and rollback rule

Backup is proportional to recovery risk.

Stateful component upgrades, schema/data migrations, and changes that could invalidate important persistent state normally require recovery material before mutation.

A stateless/repeatable configuration change does not require a full deployment backup merely because it is an upgrade step.

Rollback may be claimed only when reliable for the affected layer. Database migration rollback may require restoring data rather than simply downgrading an application artifact.

## Human Intervention Gate

Stop and request minimum human action only for:

- missing secret/credential;
- required interactive OS/security authorization;
- unsupported target Release host;
- destructive conflict with important data;
- irreversible migration without adequate recovery;
- missing business decision;
- Release integrity failure;
- unresolved Authority conflict;
- bounded-tool action-specific approval not already covered by the authorized task.

Do not stop for routine service restarts, config updates, or ordinary bounded mutation already authorized by the Release upgrade task.

Blocked report:

```text
BLOCKER
WHY
MINIMUM HUMAN ACTION
WHAT CONTINUES AFTERWARD
```

## Secrets boundary

Secrets remain in protected/native secret mechanisms.

The AI may verify symbolic refs/bindings but must not expose values in chat, Git, Company Pack, Runtime State, acceptance output, or normal debug logs.

A secret or provider credential does not authorize changing Release, Company Desired State, or business policy.

## Verification and Acceptance

A target component is not accepted merely because a new process runs or an HTTP endpoint returns 200.

Upgrade Acceptance is:

```text
Target Release required acceptance
+
Company-enabled capability acceptance
=
Post-upgrade Deployment Acceptance
```

Verify at least:

- exact target component identities;
- persistent data integrity for affected components;
- expected resource/identity mappings;
- intended Profiles/model bindings;
- employee application path;
- authorization boundaries;
- every enabled capability affected by the upgrade;
- restart/recovery behavior required by the target Release/company policy.

Disabled capabilities remain disabled.

## Runtime State responsibility

After successful upgrade and acceptance, update protected deployment-local Runtime State to record:

- from/to Release;
- active target Release identity;
- actual component identities;
- Company Pack identity/hash;
- materialized mappings that changed;
- current configuration hashes;
- migration/backup evidence refs without secrets;
- acceptance result;
- last reconcile summary.

Do not write real Runtime State into public Git.

## Failure handling

If verification fails:

1. identify the smallest failed boundary;
2. stop further unrelated component mutation;
3. preserve evidence and current data;
4. use reliable bounded rollback/recovery when available;
5. otherwise repair the smallest safe layer or enter `RECOVERY_REQUIRED`;
6. rerun affected verification and full required acceptance.

Failure does not authorize switching to another Release.

## Completion

Report `UPGRADE COMPLETE` only when:

- runtime materially matches target Release + approved Company Pack;
- exact target Release component identities are verified;
- required migrations completed successfully;
- required data/mappings remain valid;
- required authorization remains correct;
- full post-upgrade Deployment Acceptance passes;
- Runtime State is updated;
- no unresolved integrity/security blocker remains.

## Final report

Include:

- from Release;
- to Release;
- component changes;
- migrations;
- backup/recovery identity/reference without secrets;
- Acceptance result;
- Runtime State reference;
- warnings;
- remaining human actions.

## Non-goals

This protocol does not:

- discover new customer component targets from upstream;
- replace `docs/UPGRADE.md` maintainer qualification;
- implement a new Upgrade Manager;
- create a universal upgrader/reconcile engine;
- implement Phase 2B primitives;
- create a deployment/workflow database.
