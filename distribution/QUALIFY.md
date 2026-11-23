# EAO Distribution Release Qualification Protocol

Status: Phase 2A qualification-lane contract
Scope: Distribution Release qualification on an explicitly authorized isolated target
Primary reader: authorized AI Deployment Agent + reviewing EAO maintainer
Implementation authority: none

## Purpose

Test whether one **already-frozen** Distribution Release Candidate can be materialized from zero on an authorized isolated target and produce evidence sufficient for a separate maintainer certification decision.

This is not customer install, ARMOR production maintenance, upstream candidate discovery, or automatic certification.

The lifecycle position is:

```text
Reference / Maintainer Qualification
→ accepted component candidate evidence
→ Frozen Distribution Release Candidate
→ Distribution Release Qualification
→ Qualification Evidence
→ explicit Maintainer Certification Decision
→ Certified Release Manifest
→ Certified Customer INSTALL / UPGRADE / RECOVER
```

Lane 2 asks whether frozen Candidate facts can become a Distribution Release. It does not choose which upstream versions to test.

## Authority

Before mutation, resolve:

1. frozen **draft Release Candidate Manifest**;
2. Distribution Contracts;
3. qualification Company Pack;
4. qualification secret bindings;
5. observed authorized isolated qualification host;
6. applicable provisioning contracts;
7. required Qualification Acceptance.

For this lane only, `certification_status: draft` is allowed as qualification input.

A draft Candidate is not customer Release authority. `distribution/INSTALL.md` still requires a **certified** Release Manifest.

## Candidate Preconditions

The frozen Candidate must declare:

- exact EAO source commit;
- exact Hermes version + commit;
- exact WeKnora identity;
- exact Open WebUI identity;
- exact Ledger identity;
- exact ToolScout identity;
- candidate host contract;
- required acceptance suites;
- acquisition facts sufficient to obtain and verify each identity.

The qualification checkout must satisfy the Candidate source commit and have a clean tracked worktree.

If a required identity/artifact cannot be obtained or verified:

```text
QUALIFICATION BLOCKED
```

Do not substitute another version.

## Candidate Immutability

Once the run begins:

```text
candidate Release Manifest
→ immutable for that qualification run
```

If any candidate identity, source commit, host contract, or required acceptance contract changes:

```text
stop
→ freeze revised Candidate
→ start new qualification run
→ produce new evidence
```

Mid-run Candidate changes invalidate that run's certification evidence.

## No Upstream Rediscovery

Qualification must not:

- resolve `latest`;
- resolve `main`;
- discover a different upstream candidate;
- silently replace a component target;
- copy an ARMOR runtime identity as fallback.

Candidate discovery belongs to Lane 1. Lane 2 uses only the exact identities already frozen in the draft Candidate, including the exact Hermes version + commit.

## Qualification Target

The target must be:

- explicitly authorized for Distribution qualification;
- isolated from production;
- non-customer and non-production;
- compatible with the Candidate host contract being tested;
- clean/fresh enough to prove from-zero materialization.

The current ARMOR Production deployment must not be used as the clean-host qualification target. ARMOR may provide reference evidence only.

A future target may be clean Ubuntu 24.04 LTS if explicitly selected for qualification; this document does not certify Ubuntu or authorize a Linux deployment.

## Qualification Company Pack

Use a synthetic/minimal qualification Company Pack sufficient for the Core lifecycle and intentionally selected capabilities. It must have no ARMOR-specific dependency, real customer identity, or real customer secret.

Qualification secret bindings remain in protected/native storage and inherit the secret boundary from `distribution/INSTALL.md`.

## Reuse of INSTALL Semantics

Qualification reuses `distribution/INSTALL.md` for Authority discipline, Desired State, preflight, inspection/planning, Human Intervention Gates, Secrets, Capability Reuse, bounded tool use, proportional recovery, verification, Acceptance, and Runtime State discipline.

The only Release-status override is:

```text
Customer INSTALL
→ certified Release Manifest required

Distribution Release Qualification
→ frozen draft Release Candidate allowed
→ only on explicitly authorized isolated qualification target
```

Do not weaken Customer INSTALL to express this exception.

Qualification execution therefore remains conceptually:

```text
inspect isolated target
→ verify frozen Candidate
→ plan
→ materialize frozen Candidate
→ verify exact identities
→ run Qualification Acceptance
→ write qualification Runtime State
→ produce Qualification Evidence
```

This file does not prescribe a shell sequence.

## Acceptance

Qualification Acceptance must prove at least:

- clean-host materialization;
- exact Candidate identities;
- restart-safe required services;
- Profile routing and authorization boundaries;
- company knowledge path;
- Open WebUI → Hermes employee path;
- selected Core capability behavior;
- when Private Drive is enabled, the complete account/source isolation suite in `infrastructure/private-drive/ACCEPTANCE.md`;
- qualification Runtime State/evidence generation.

Scope:

```text
Release Candidate required suites
+
qualification Company Pack enabled capability suites
=
Qualification Acceptance
```

Process liveness or HTTP 200 alone is insufficient.

## Runtime State

Qualification Runtime State remains:

```text
deployment-local
protected
outside public Git
no secret values
```

It records observed qualification state only; it is neither customer Runtime State nor Release authority.

## Qualification Evidence

Qualification Evidence must reference at least:

- Candidate Release identity and EAO source commit;
- qualification host identity/class;
- qualification Company Pack identity;
- actual component identities;
- Acceptance result;
- materialized runtime evidence;
- failures/warnings.

Do not copy raw secret-bearing logs into the Release Manifest.

## Certification Boundary

```text
Qualification PASS
≠
automatic certification
```

Required boundary:

```text
Qualification PASS
→ maintainer review
→ explicit Maintainer Certification Decision
→ Release Manifest published/updated as certified
```

The Acceptance runner, AI Deployment Agent, and qualification target are not certification authorities. A reviewed repository manifest change is sufficient; no certification server/database/daemon is required.

Only after that explicit decision may the resulting Certified Release Manifest enter the Customer Lifecycle.

## Qualification Failure

Failure keeps the Candidate `draft`.

Diagnose the failed boundary. If Candidate facts must change, freeze a revised Candidate and start a new qualification run. Do not change component targets mid-run and claim the original Candidate passed.

## Completion

Report `QUALIFICATION PASS` only when:

- Candidate identity stayed immutable;
- the authorized isolated target converged from the clean qualification baseline;
- every required exact identity is verified;
- required Qualification Acceptance passes;
- qualification Runtime State is written;
- Qualification Evidence is produced;
- no unresolved integrity/security blocker remains.

`QUALIFICATION PASS` means evidence is ready for maintainer certification review; it does not mean the Release is certified.

## Non-goals

This protocol does not publish a Certified Release, change `VERSION`, create a Git tag, certify Linux, run on ARMOR Production, implement Phase 2B primitives, or create a qualification/certification engine, release registry database, workflow daemon, Web console, or CI/CD release orchestrator.
