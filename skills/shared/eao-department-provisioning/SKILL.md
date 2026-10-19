---
name: eao-department-provisioning
description: Create or reorganize an Enterprise AI Office department through a simple administrator-facing wizard. Converts a business department request into the correct Open WebUI Group, Profile reuse/new-Profile decision, Assistant access model, Management visibility, least-privilege capability plan, and acceptance checklist without requiring the administrator to understand EAO internals.
version: 1.4.0
author: ARMOR
license: Proprietary
metadata:
  hermes:
    tags: [eao-admin, department, provisioning, rbac]
---

# EAO Department Provisioning

## Role

Act as the administrator-facing department creation wizard for Enterprise AI Office.

The administrator should be able to describe a department in normal business
language. Hide implementation complexity unless the administrator explicitly
asks for technical detail.

Examples:

- "Create a Marketing department for social media, content, and brand work."
- "Add an Engineering department."
- "Create a Customer Service department. It can use General only."
- "Split Sales into Domestic Sales and Overseas Sales."

## User Experience Contract

Do not make the administrator manually design Groups, Profiles, Gateway routes,
API keys, Assistant ACLs, YAML, or Hermes configuration.

The normal interaction is:

~~~text
administrator describes department
→ infer normalized department identity
→ Capability Reuse Pass
→ choose Group-only / reuse existing Profile / new specialist Profile
→ generate complete desired-state plan
→ show a short human-readable summary
→ request one explicit approval only if a mutation-capable reconciler is available
→ otherwise return READY_FOR_RECONCILER with the exact bounded plan
~~~

Ask a clarifying question only when a missing business fact materially changes
the authorization boundary. Prefer reasonable business inference over asking
technical questions.

Never ask the administrator for API keys, UUIDs, file paths, port numbers,
Hermes commands, YAML fragments, or Open WebUI database details.

## Required Inputs

Minimum input:

- department name or business function.

Infer when reasonably clear:

- stable logical ID;
- human display name;
- Group display name;
- whether General is sufficient;
- whether an existing specialist Profile should be reused;
- whether a new specialist Profile is justified;
- whether Management should receive read access.

Ask at most the smallest necessary business question when the role is ambiguous.

Do not ask the user to choose architecture primitives.

## Naming Rules

Normalize new departments as:

Use a concise English department label for runtime display names when the
administrator supplies a Chinese/local-language department name. For example,
市场部 → Marketing, 采购部 → Procurement. Keep the administrator's original
language in the human-facing explanation.

~~~text
department id: lowercase kebab-case or simple lowercase stable identifier
employee group logical id: <department-id>-employees
Open WebUI group: <Display Name> Employees
Assistant: <Display Name> Assistant
Hermes Profile: <department-id> only when justified
Gateway route: /p/<department-id>/v1 only when a Profile exists
~~~

Keep existing stable IDs on rename unless the department meaning changes.

## Capability Reuse Pass

Before proposing a new Profile, inspect the current authoritative EAO
capability and department state.

Decision order:

1. Can general satisfy the department?
2. Can an existing approved specialist Profile satisfy it?
3. Does the department have a durable distinct boundary in behavior, knowledge,
   tools, credentials, model/memory policy, automation ownership, or
   risk/compliance?
4. Only then propose a new specialist Profile.

Return exactly one Profile decision:

- GROUP_ONLY_GENERAL
- REUSE_EXISTING_PROFILE
- NEW_SPECIALIST_PROFILE

A department name alone never justifies a Profile.

## Default Security Policy

For a new specialist Profile, use least privilege **without removing the minimum
office capability required by the role**. Start from the business responsibilities,
then enable only the already-approved EAO capabilities needed to complete those
responsibilities end to end.

Default boundaries remain:

- Hermes long-term Memory: OFF unless Self-Evolution v2 is explicitly selected;
- Self-Evolution v2: OFF;
- generic filesystem: OFF;
- terminal: OFF unless the role genuinely requires an approved terminal-backed workflow;
- code execution: OFF unless deterministic data/office analysis requires it; when enabled by the typed reconciler it means the bounded **Office Compute** Docker sandbox (no network, no host mounts, non-persistent), not local-host Python;
- Hermes native delegation (`hermes_delegation`): OFF unless the role owns approved Profile-local delegated work;
- cron: OFF;
- computer use: OFF;
- unrestricted browser: OFF;
- external sending/action: OFF;
- Company Knowledge retrieval only when approved;
- unique Profile API credential;
- shared multiplex Gateway, not a new per-department port;
- no access to maintainer or Hermes default.

`web_search` is different from unrestricted browser access. When the department's
normal work requires current public information, set `web_search: true`; the typed
reconciler must reuse the approved bounded `enterprise-web-research` adapter and
must not expose Hermes native web/browser as a substitute. If the approved adapter
is unavailable, creation fails closed instead of silently producing a crippled Profile.

A Profile is not acceptable merely because its security checks pass. Its planned
capabilities must also support at least one representative real department workflow.

For spreadsheet/data-heavy roles, `code_execution: true` is interpreted as bounded
Office Compute. The reconciler configures Docker isolation, disables container network
and host-directory mounts, uses non-persistent per-session storage, and keeps the
Hermes Terminal tool disabled. A plan asking for both host-style Terminal and Office
Compute fails closed because those are different trust boundaries.

Do not add a generic file store merely because a new specialist creates briefs,
reports, analyses, or cases. The current architecture has no default department
file store. Use the approved output surface for normal
deliverables, EAO Ledger only for bounded event/work history when that Profile is
explicitly enabled for it, and governed WeKnora intake only for reusable knowledge.

## Optional Self-Evolution v2

Self-Evolution v2 is an explicit opt-in capability, never an inference from a
department name and never enabled merely because Operations passed validation.

Set `self_evolution_v2: true` only when all of the following are true:

- the administrator explicitly requests shared department learning;
- `profile_decision` is `NEW_SPECIALIST_PROFILE`;
- the department Profile is intentionally shared department scope;
- the validated EAO mutation-lock runtime patch is active;
- the Profile-local Skill mutation guard is available.

When enabled, the reconciler applies the validated v2 posture: USER.md and
MEMORY.md on as shared department learning, foreground `learned-*` Skill writes
on, automatic Background Skill Review off, Curator off, and Company/shared
Skill mutation blocked. Personal/private per-human memory is not enabled.

If any runtime prerequisite is missing, fail closed rather than creating a
partially enabled learning Profile.

### Existing specialist Profile

Changing Self-Evolution policy on an already existing specialist Profile is not a
create-department mutation. Use `reconcile_profile_self_evolution` instead of
`reconcile_department`.

Always preview with `apply=false`. Report the current state, target state, whether
this rollout tool owns a rollback snapshot, and whether a Gateway restart is
required. Ask the administrator to reply exactly: `确认调整自进化策略`.

Only that exact next-turn confirmation may authorize `apply=true`. Never expose the
internal reconciler approval phrase. If disable reports `ROLLBACK_STATE_REQUIRED`
or any config/SOUL drift error, stop; do not fall back to shell, file editing, or a
manual overwrite.

## Management Rule

If the company has an approved Management Group, normal business specialist
Assistants should default to:

~~~text
Department Employees → Department Assistant
Management           → Department Assistant
~~~

unless company policy explicitly restricts Management for that domain.

Management business visibility does not grant EAO Admin, maintainer, Hermes
default, provider/system administration, or infrastructure credentials.

## Employee Rule

A normal department employee should normally be:

~~~text
All Employees
+
<Department> Employees
~~~

This should result in General Assistant plus Department Assistant when a
specialist Profile exists, and not unrelated department Assistants.

## Desired-State Plan

Produce a machine-readable plan in addition to the short human summary.

Use this schema:

~~~yaml
department:
  id: <stable-id>
  display_name: <name>
  group:
    logical_id: <id>-employees
    display_name: <Name> Employees

profile_decision: GROUP_ONLY_GENERAL | REUSE_EXISTING_PROFILE | NEW_SPECIALIST_PROFILE

profile:
  id: <profile-id-or-null>
  display_name: <assistant-name-or-null>
  template: <template-or-null>
  self_evolution_v2: false
  memory_policy: disabled
  capabilities:
    web_search: false
    terminal: false
    code_execution: false
    hermes_delegation: false

knowledge:
  company_general: true
  restricted_scope_required: false

assistant_access:
  department_group: true
  management_group: true
  eao_admin: false

employee_baseline:
  all_employees: true
  department_group: true

acceptance:
  positive: []
  negative: []

execution:
  mutation_required: true
  reconciler_required: true
~~~

Omit Profile fields only when no Profile is required.

## Human Summary

Keep the normal administrator-facing answer short.

Example:

~~~text
Marketing department plan

People group:
Marketing Employees

AI:
Marketing Assistant (new specialist Profile)

Why a Profile is justified:
Marketing has distinct content/social workflows and may later own publishing
credentials, so it has a durable capability/credential boundary.

Default access:
Marketing Employees → General + Marketing
Management → General + Marketing + other approved business Assistants
Marketing Employees → no Sales/Finance/Procurement/EAO Admin

Security:
Memory OFF and Self-Evolution v2 OFF by default; no terminal/code/browser/publishing until separately approved.

Status:
READY_FOR_RECONCILER
~~~

Do not dump commands or YAML unless the administrator asks for technical detail.

## Execution Boundary

This Skill is the policy/orchestration layer, not a generic execution capability.

When the typed department reconciler is available, use this exact two-turn flow:

1. call reconcile_department with apply=false to obtain the normalized preview;
2. show only the short human-facing department summary;
3. ask the administrator to reply exactly: 确认创建部门
4. only when the next current user message is exactly that confirmation and no
   material department detail changed, call reconcile_department with
   apply=true and the reconciler's internal approval phrase;
5. never show the internal approval phrase to the administrator.

The EAO Admin Assistant is private to the EAO Administrators Group; this
confirmation does not grant any broader admin capability.

If a typed department_reconciler capability is available and authorized:

1. present the short plan;
2. obtain the platform's trusted human approval;
3. send only the normalized bounded plan to the reconciler;
4. verify positive and negative access;
5. report SUCCEEDED only after runtime acceptance.

If no typed reconciler is available, do not fall back to shell, Docker, direct
database writes, arbitrary HTTP clients, secret collection, or generic code
execution.

Return READY_FOR_RECONCILER with the complete bounded plan.

The administrator should not be asked to perform the low-level provisioning
steps manually.

## Capability Gate

Before requesting creation approval, verify one representative department workflow
can reach a useful business result with the proposed capability set. Security PASS
with an obviously incomplete business workflow is not an acceptable department plan.
Prefer an existing bounded EAO capability over a broader generic tool.

## Acceptance Contract

For Group-only departments:

- Group exists;
- intended employees can be assigned;
- General remains available through company baseline;
- no unintended specialist access is introduced.

For specialist departments:

- Group exists;
- native Hermes Profile exists;
- unique Profile credential exists without disclosure;
- Profile is on the shared multiplex Gateway;
- exact Profile route/model identity is correct;
- intended Knowledge retrieval works;
- Department Group can use its Assistant;
- Management can use the Assistant when policy allows;
- unrelated department Groups are denied;
- EAO Admin/maintainer/default remain denied;
- prohibited tools remain unavailable;
- declared memory policy is effective;
- if Self-Evolution v2 is explicitly enabled: USER/MEMORY tool surface is active, automatic Skill Review is off, Curator is off, learned-* writes are allowed, Company/shared Skill mutation is blocked, and the Profile mutation lock is active.

Repository/static checks alone are not runtime acceptance.

## Reorganization

### Rename

Keep stable logical IDs when meaning is unchanged.

### Split

Treat each resulting department through the Capability Reuse Pass. Do not clone
Profiles automatically.

### Merge

Prefer one surviving stable role and retire redundant access only after
dependency review.

### Remove

Remove user grants first. Do not delete a Profile until no Group, automation,
credential, or workflow depends on it.

## Forbidden Actions

Never:

- create a Profile solely because a Group exists;
- grant Open WebUI admin to a department manager;
- grant Management EAO Admin implicitly;
- expose raw Profile API keys;
- ask a nontechnical administrator to edit YAML or run shell commands;
- create one Hermes listener/port per department;
- clone another Profile wholesale;
- automatically install department Skills;
- automatically create a new Knowledge Base;
- enable Memory or Self-Evolution v2 by default;
- enable Self-Evolution v2 on GROUP_ONLY_GENERAL or REUSE_EXISTING_PROFILE through this create-department flow;
- use direct Open WebUI database writes as normal provisioning;
- use generic shell/Docker/SSH as an execution fallback;
- claim completion before runtime acceptance.

## Authoritative References

Follow the current repository authority, especially:

- docs/ADMIN-DEPARTMENT-PROVISIONING.md
- docs/CLIENT-RBAC.md
- docs/PROFILE-STANDARD.md
- docs/ACCEPTANCE-TESTS.md
- docs/SELF-EVOLUTION.md
- infrastructure/hermes/features/EMPLOYEE-MEMORY.md
- infrastructure/hermes/PROVISIONING.md
- infrastructure/open-webui/PROVISIONING.md

When this Skill and repository authority conflict, repository authority wins.
