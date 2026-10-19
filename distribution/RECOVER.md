# EAO Certified Distribution AI Recovery Protocol

Status: Phase 2A protocol contract
Scope: recovery of a certified EAO Distribution customer deployment
Primary reader: an authorized AI Deployment Agent
Implementation authority: none; this protocol does not implement recovery tooling

## Purpose

Recovery restores an authorized deployment to its already-approved Desired State while preserving legitimate data, identity, authorization, and Release integrity.

Recovery is not “reinstall everything.”

```text
inspect failure
→ classify boundary
→ preserve data
→ use available recovery material
→ repair the smallest layer
→ verify
→ rerun required acceptance
→ update Runtime State
```

Reference recovery lessons in `docs/BACKUP-RESTORE.md` may inform execution, but customer software identity remains governed by the active certified Release Manifest.

## Permanent architecture rule

```text
Contracts define truth.
AI performs orchestration.
Deterministic tools perform bounded operations.
Acceptance proves completion.
Runtime State records reality.
```

Protocol is not recovery engine. It defines what must remain true, how to classify failure, when to stop, and what proves recovery.

## Authority and inputs

Resolve:

1. active certified Release Manifest;
2. active approved Company Pack;
3. Distribution Contracts;
4. protected secret bindings;
5. protected Runtime State;
6. observed failed runtime;
7. available backup/recovery material;
8. applicable provisioning/recovery contracts;
9. required acceptance suites.

Runtime State and observed runtime establish current reality. They do not redefine Release or Company Desired State.

Recovery must not silently move the deployment to another Release or change company policy.

## Desired State integrity

The recovery target remains:

```text
active certified Release Manifest
+
active approved Company Pack
+
Resolved Secrets
=
Desired State
```

unless the authorized human explicitly requests a separate Release or Company Pack change.

A recovery that “works” only by changing Desired State without authority is a failure.

## Failure classification

Use the smallest useful class:

- **HOST** — host/runtime prerequisite failure;
- **SERVICE** — service/process/container lifecycle failure;
- **CONFIG** — configuration materialization/drift failure;
- **IDENTITY** — component/resource/runtime identity mismatch;
- **DATA** — persistent data corruption/loss/migration failure;
- **AUTHORIZATION** — human/Profile/resource permission boundary failure;
- **APPLICATION_PATH** — employee request path/integration failure;
- **BUSINESS_CAPABILITY** — one enabled business capability fails;
- **RELEASE_INTEGRITY** — active Release artifact/commit/certification cannot be verified;
- **UNKNOWN** — boundary not yet proven.

Do not build an incident-management framework around these classes. They exist only to prevent over-broad repair.

## Recovery preflight

Before mutation, establish:

- deployment identity;
- active Release identity and exact component facts;
- Company Pack identity/hash;
- current observed host state;
- failed boundary and blast radius as far as evidence permits;
- important persistent data at risk;
- available recovery material and its source identity;
- current secret-reference resolvability;
- whether another concurrent repair/upgrade is in progress;
- whether the proposed repair can preserve Desired State and authorization.

If the failure boundary is still ambiguous and the contemplated action is destructive, stop rather than guess.

## Preserve first

Before destructive recovery work:

- preserve important persistent data when feasible;
- preserve existing Runtime State/evidence;
- identify the exact backup/recovery generation before restoring;
- avoid overwriting the only known-good recovery material;
- avoid credential rotation unless the failure/security condition actually requires it.

Do not delete data merely to make the runtime easy to recreate.

## Smallest-layer repair rule

Prefer:

```text
configuration correction
→ service-layer repair
→ bounded component restore
→ affected data restore/migration repair
→ host-level reconstruction only when lower layers cannot recover safely
```

The AI may choose a different order when evidence requires it, but must justify any wider repair by the proven failure boundary.

Do not default to:

- wiping the host;
- deleting databases;
- deleting Docker volumes;
- resetting the Company Pack;
- recreating all Profiles;
- rotating unrelated credentials;
- selecting a different Release.

## Release integrity

Recovery must preserve the active certified Release identity unless a separately authorized upgrade is invoked through `distribution/UPGRADE.md`.

For Hermes, WeKnora, Open WebUI, and other Release-owned components, the recovered identity must match the active Release Manifest exactly.

Do not resolve current upstream `latest`, `main`, or another candidate to replace a missing/corrupt artifact.

If the active Release artifact/commit cannot be reconstructed or verified, classify `RELEASE_INTEGRITY` and stop `BLOCKED` rather than silently changing versions.

## Existing tools and recovery material

Use existing supported component restore mechanisms, EAO backup/restore procedures, existing Upgrade Manager rollback where its recorded bounded transaction is applicable, and existing provisioning reconciliation before proposing new tooling.

Do not rewrite the Upgrade Manager or create a general recovery platform.

A rollback is valid only when its recovery material is identified, integrity-checked where applicable, and scoped to the affected layer.

## Data recovery rule

For persistent data recovery, prove:

- recovery source belongs to the intended deployment/component;
- recovery source identity/time is known;
- restore will not overwrite unrelated legitimate state;
- required secrets needed to decrypt/use restored data are available;
- post-restore schema/application compatibility matches the active Release;
- acceptance can prove the recovered business path.

If only stale or ambiguous recovery material exists, stop at the Human Intervention Gate.

## Authorization preservation

Recovery must not broaden access to make a test pass.

Preserve:

- human identity boundary;
- employee group/resource grants;
- Hermes Profile credential isolation;
- least-privilege tools;
- Knowledge Base scoping;
- external side-effect governance;
- admin/employee separation.

An authorization regression is a recovery failure even if the service becomes reachable.

## Human Intervention Gate

Stop and request the minimum human action only for:

- missing secret/credential required for recovery;
- required interactive OS/security authorization;
- unsupported/corrupted host requiring a business decision;
- destructive conflict with important existing data;
- irreversible repair without adequate recovery;
- ambiguous or missing recovery material where choosing would risk data;
- Release integrity failure;
- unresolved Authority conflict;
- missing business decision;
- bounded-tool action-specific approval not already covered by the recovery task.

Do not stop for ordinary service restart, bounded restore, config reconciliation, or other reversible action already authorized by the recovery request.

Blocked report:

```text
BLOCKER
WHY
MINIMUM HUMAN ACTION
WHAT CONTINUES AFTERWARD
```

## Secrets boundary

Secret values remain in protected/native secret mechanisms.

The AI may verify symbolic refs, restore protected secret material through approved mechanisms, and verify bindings, but must never print secret values into chat, Git, Runtime State, acceptance output, or normal logs.

Recovery does not justify copying one Profile's OAuth/token material into another Profile.

## Capability Reuse Pass

Before adding a new recovery mechanism, check:

```text
existing EAO recovery capability
→ component-native recovery
→ existing scripts
→ existing Upgrade Manager rollback
→ existing bounded adapter
→ smallest new primitive only for a proven gap
```

Do not add a second database, scheduler, workflow system, or recovery service for convenience.

## Verification

First verify the original failure has disappeared at its own boundary.

Then verify that recovery did not create new drift:

- active Release exact identities still match;
- Company Pack selected state remains materialized;
- persistent data remains available/consistent;
- authorization did not broaden;
- enabled capability boundaries remain intact;
- required employee application paths operate.

A process restart or HTTP 200 alone is insufficient.

## Acceptance

Recovery Acceptance is the subset needed to prove both the repaired boundary and the deployment's required end-to-end integrity, followed by any broader suite required by the changed layer.

At minimum, rerun:

- exact identity checks for affected Release components;
- data integrity checks for affected persistent stores;
- L4 application path checks when integration changed;
- L5 authorized/unauthorized business-path checks when user-facing behavior or authorization changed;
- all acceptance required for an enabled capability that was affected.

If the failure/repair crosses multiple core layers, rerun full Deployment Acceptance.

## Runtime State responsibility

After successful recovery, update protected deployment-local Runtime State with:

- failure class;
- repaired component/boundary;
- active Release identity;
- current actual component identities;
- restored/reconciled mappings;
- recovery material/evidence reference without secret values;
- acceptance/reverification result;
- last reconcile summary.

Historical troubleshooting detail belongs in appropriate evidence/history, not as a second Desired State authority.

## Completion

Report `RECOVERY COMPLETE` only when all are true:

- the original failure is gone;
- Desired State has not been silently changed;
- active Release identity has not drifted;
- important persistent data is preserved/restored as intended;
- authorization has not been broadened;
- affected and required acceptance passes;
- Runtime State is updated;
- no unresolved integrity/security blocker remains.

Otherwise report `BLOCKED`, `FAILED`, or `RECOVERY_REQUIRED`.

## Final report

Include:

- failure class;
- root cause or best-proven cause;
- recovery action;
- data-preservation result;
- Release/Desired State integrity result;
- reverification result;
- Acceptance result;
- Runtime State update/reference;
- warnings;
- remaining human action.

## Non-goals

This protocol does not:

- implement a recovery engine;
- mandate full-host reinstall;
- create a workflow/incident database;
- change Release/Company Pack authority;
- implement Phase 2B primitives;
- replace component-native recovery or existing bounded rollback.
