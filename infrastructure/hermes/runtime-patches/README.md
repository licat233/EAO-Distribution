# Hermes runtime patch: Profile-scoped Skill mutation lock

Status: originally validated for EAO Self-Evolution v2 on Hermes Agent v0.21.2 (2026.9.11), runtime baseline `939e45c91d751fadd94dcd1b873ac3cb44846213`. A historical ARMOR runtime observation on 2026-09-18 recorded Hermes v0.21.3 / upstream `f5d19261` with the patch-backed Profile mutation boundary active and the runtime-inclusive repository/profile readiness suite passing. The rolling reference baseline in `config/validated-stack.yaml` remains separately governed; current runtime identity belongs in `state/REAL-DEPLOYMENT-STATUS.md`.

## Why this exists

Hermes skill_manage uses atomic file replacement, but an atomic write does not make the full read-modify-write transaction atomic. Two processes can read the same Skill version, calculate independent patches, both report success, and silently lose one refinement through last-writer-wins behavior.

EAO reproduced that failure with two concurrent stale patches against one Profile-local learned Skill.

## Scope

The patch adds one cross-process mutation lock per Hermes Profile under the Profile skills directory.

It serializes Skill mutations only. Skill reads remain concurrent. Different Profiles use different lock files and do not block each other. The lock is re-entrant inside one logical skill_manage call so operations-array batches remain atomic without self-deadlock.

No queue, database, review service, or new daemon is introduced.

## Apply

Run:

    infrastructure/hermes/runtime-patches/apply-profile-skill-mutation-lock.sh /path/to/hermes-agent

The script is idempotent. It refuses to apply when the patch does not match the installed Hermes source, which is intentional: after a Hermes upgrade, revalidate the patch instead of forcing it.

## Acceptance evidence

Validated on the EAO MacStudio runtime:

- strict stale concurrent patch without the lock: FAIL; one refinement silently lost while both workers reported success;
- same strict race with the lock: PASS; both refinements preserved;
- operations-array batch: PASS; no self-deadlock;
- different Profiles: PASS; Profile B mutates while Profile A holds its own lock;
- targeted Hermes tests: 94 passed;
- one-off formatting, credential-like input, and authority-expansion learning remained rejected in the isolated Self-Evolution Profile.

This patch is a runtime concurrency safeguard. It does not replace the separate Company Skill mutation boundary.

## Hermes profile-bound source Skill lookup compatibility

Current Hermes `skill_manage` advertises the `operations` array. EAO's mutation guard
allows a **single** exact `SKILL.md` patch for a Profile-bound, explicitly approved
repository Skill, and maps that request to the legacy flat `skill_manage` call via
the supported `pre_tool_call` `modify` directive. The flat path uses Hermes' atomic
file write instead of its multi-op batch rollback; batch rollback of a directory
symlink could otherwise replace the Profile binding with a physical folder.

The runtime lookup must also recognize symlinks directly under the active Profile's
`skills/` directory: Python's `Path.rglob()` does not traverse those links. The
companion patch `profile-bound-skill-lookup.patch` adds bounded first-level symlink
resolution and keys linked-source mutation locks on the resolved source path,
preventing concurrent edits to the same bound Skill across Profiles.

Apply or verify against a specific supported Hermes checkout:

    infrastructure/hermes/runtime-patches/apply-profile-bound-skill-lookup.sh /path/to/hermes-agent

The script refuses an incompatible upstream version instead of forcing the patch.
On 2026-10-13, the companion patch was checked against exact official v0.21.7
commit `71d34bad1045610252eda02ee79549436896e784`, re-applied only after
Upgrade Manager accepted the clean upstream runtime, and passed 16 EAO Skill
mutation guard tests. Its expected source identity remains explicitly allowlisted
in the apply script; the resulting checkout modification is an intentional,
repository-managed runtime overlay, not a clean-up target.

After Hermes upgrades, revalidate the advertised payload, pre-tool `modify` behavior,
link lookup, cross-Profile lock, both positive learning/source-repair cases and
negative permission tests **before** serving employee mutation requests. No
background or unbound/shared Skill mutation is authorized. Do not silently turn
on automatic Skill Review or Curator to work around failed tests.

Isolated, opt-in integration gate (creates only temporary Profile/source fixtures):

    EAO_HERMES_REPO=/path/to/hermes-agent python3 -m unittest discover -s infrastructure/hermes/plugins/skill-mutation-guard/tests -p 'test_*.py'
