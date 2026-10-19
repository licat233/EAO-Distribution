# EAO Support Playbook

Status: packaged fallback reference for the eao-support Skill.

This file is intentionally concise. It is not a second source of truth for EAO
architecture or runtime state. Use current runtime evidence and current normative
repository contracts first. Use this file when those sources are unavailable to
the installed Agent.

## Stable mental model

Enterprise AI Office separates human access, AI roles, enterprise knowledge, and
administrator authority.

~~~text
Human employee
→ Open WebUI user
→ Group/resource authorization
→ Assistant
→ Hermes Profile
→ authorized Knowledge/Tools
~~~

Important boundaries:

~~~text
Open WebUI Group
= human membership / RBAC principal

Hermes Profile
= AI work role / behavior / tools / credentials / automation boundary

Assistant
= employee-facing model/resource mapped to a Profile path

WeKnora Document/RAG
= approved source/factual/reference knowledge

WeKnora Wiki
= reusable versioned SOPs, decisions, synthesized guidance, and lessons

EAO Ledger
= bounded event / work / content history when explicitly enabled

Chat attachment
= conversation context, not durable enterprise Knowledge

EAO Admin
= private administrator-facing capability

Management
= business visibility, not EAO administrator authority
~~~

## Current ARMOR reference baseline — 2026-10-06

This packaged snapshot prevents Support from falling back to the old knowledge-chat-only mental model when live inspection is unavailable. Newer trusted runtime evidence still wins.

| Profile | Expected current work surface |
| --- | --- |
| General | Company Knowledge + bounded Web Research + EAO Ledger history; Self-Evolution OFF; no Terminal |
| Operations | Knowledge + Web Research + Agent Reach/Terminal + ToolScout + Media Transcription + EAO Ledger history + Self-Evolution v2 |
| Sales | Knowledge + Web Research + isolated Office Compute + EAO Ledger history + Self-Evolution v2 |
| Procurement | Knowledge + Web Research + isolated Office Compute + EAO Ledger history + Self-Evolution v2 |
| Finance | Knowledge + Web Research + isolated Office Compute + EAO Ledger history + Self-Evolution v2 |
| Management | Knowledge + Web Research + isolated Office Compute + EAO Ledger history + approved business-Assistant visibility + Self-Evolution v2; not EAO Admin |
| Maintainer | Bounded EAO Admin work role + EAO Ledger history + Self-Evolution v2; not generic root/filesystem/Docker/SSH authority |

Placement:

~~~text
approved source facts / controlled references → WeKnora Document/RAG
reusable SOPs / decisions / synthesized guidance → WeKnora Wiki
event / work / content history → bounded EAO Ledger (enabled on all seven current production Profiles)
normal deliverables → current approved output surface; no default durable file persistence
interaction preferences → USER.md
working lessons → MEMORY.md
reusable learned procedures → Profile-local learned-* Skills
~~~

Qwen is the local WeKnora infrastructure family for Embedding, Rerank, Vision, and ASR. It is not the Hermes employee reasoning model. Hermes production reasoning routes through the loopback EAO Model Gateway; WeKnora KnowledgeQA reuses the Hermes API Server with `model=eao-high` and resolves to the same gateway alias family. Open WebUI native image generation also uses the Model Gateway directly, while image editing remains disabled on the validated OpenCodex 2.77.0 path.

EAO Ledger v1 is enabled across all seven current production Profiles. Enterprise Archive V1.1 is available to the six employee/business Profiles for bounded NAS metadata discovery and authorized query-time PDF reading. Headroom is an independent fail-open tool-result compression sidecar across production Profiles; it is not the model gateway. RTK/Ponytail are runtime efficiency helpers rather than employee business capabilities.

## Common questions

### How do I create a new department?

Normal employees do not create departments directly.

The supported administrator path is:

~~~text
EAO Admin
→ eao-department-provisioning
→ Capability Reuse Pass
→ Group-only / reuse existing Profile / new specialist Profile
→ preview
→ explicit administrator confirmation
→ bounded department reconciler
~~~

A department name by itself does not require a new Hermes Profile.

### Why can I see General but not my department Assistant?

The most common support boundary is authorization rather than model quality.

The administrator should verify:

1. the user is in the intended department Group;
2. the Group has read access to the department Assistant/model;
3. the Assistant maps to the intended Hermes connection/Profile;
4. the Profile route is healthy.

Do not grant Open WebUI administrator access merely to make an Assistant appear.

### Why can another department see an Assistant that I cannot?

EAO uses least-privilege resource access.

Different employee Groups may intentionally see different specialist
Assistants. Management may receive broader business visibility when approved,
without receiving EAO Admin.

### Why does a file I uploaded in chat disappear from future answers?

A normal chat attachment is transient conversation context.

It is not automatically published into WeKnora.

If the content should become durable company knowledge, use the governed
Knowledge Intake process.

### How do I add a PDF, webpage, or text to company Knowledge?

The supported path is administrator-reviewed Knowledge Intake.

Typical flow:

~~~text
source
→ EAO Admin review
→ classify authority / duplication / conflict / target
→ approved WeKnora ingestion
→ parse/index completed
→ enabled
→ retrieval verification
~~~

Do not place credentials, passwords, tokens, or private keys into enterprise
Knowledge.

### Why does EAO say it cannot find a company fact?

Possible causes include:

- the fact was never ingested;
- the current source is not enabled/indexed;
- the wrong Knowledge Base is being queried;
- the Profile lost its intended WeKnora binding;
- retrieval does not find the relevant chunk;
- authoritative sources conflict;
- the user is not authorized for the required knowledge scope.

The correct order is to inspect source/retrieval evidence before changing the
reasoning model.

### Why is a Knowledge answer wrong?

Check:

~~~text
source quality/currentness
→ conflicting or superseded documents
→ parsing
→ chunk/retrieval
→ rerank
→ reasoning
~~~

A stronger language model cannot repair obsolete source material.

### Why is an Assistant visible but not responding?

First determine whether the failure affects one specialist Assistant only or all
Assistants.

One specialist failure usually points toward its Profile, connection, credential,
or route. A broad failure points first toward the shared employee portal or
shared Hermes path.

### Why does General work but one department Assistant fails?

Treat the shared employee surface as partially healthy.

Focus diagnosis on the affected department path:

~~~text
Open WebUI Assistant mapping
→ server-side connection
→ Hermes Profile route
→ Profile-local credential/binding
→ approved Knowledge/tool bindings
~~~

### Why does Hermes answer but company Knowledge is missing?

The administrator should check:

~~~text
WeKnora health
→ MCP/API bridge
→ Knowledge Base visibility
→ parse/index state
→ Profile retrieval binding
→ retrieval result
~~~

If the Knowledge Base was rebuilt or migrated, verify the current runtime
binding rather than assuming an old Knowledge Base ID is still valid.

### Can I ask EAO Support to restart Docker or modify the server?

No authority is created by installing the Support Skill.

Support can explain, diagnose, perform already-authorized read-only checks, and
route the issue to the approved administrator/operator path.

### Can Management create departments or change EAO settings?

Business Management visibility is separate from EAO administrator authority.

Management may be allowed to use multiple business Assistants while EAO Admin,
maintainer, default/admin Profile, provider administration, and infrastructure
credentials remain private.

### How is a new employee added?

Expected support sequence:

~~~text
create/activate user
→ assign baseline company Group(s)
→ assign department Group
→ verify expected Assistant set
→ verify at least one unauthorized specialist is denied
~~~

Actual user/group mutation is an administrator action.

### What happens when an employee changes department?

Expected logic:

~~~text
remove old department access
→ add new department Group
→ verify allowed Assistants
→ verify obsolete specialist access is denied
~~~

### Where should Operations market-research results be stored?

The current architecture has no default durable department file-store capability. Return normal research deliverables through the approved output surface, use EAO Ledger for bounded work/content history when duplicate-work tracking matters, and use explicit Knowledge Intake → WeKnora only for approved stable reusable enterprise knowledge. Do not rely on chat history as durable storage.

### Why can Finance calculate spreadsheets without Terminal?

Finance, Sales, Procurement, and Management use isolated Office Compute for deterministic spreadsheet/data calculations. The sandbox has no host mounts or network and does not expose Hermes Terminal. Office Compute is a bounded calculation capability, not local-host shell authority.

### Why does Operations have Terminal when other departments do not?

Operations has a distinct justified workflow boundary: Agent Reach and other real operations tasks require explicit Terminal access. This does not imply generic filesystem, browser, Docker, infrastructure-admin, or coding-agent authority.

### Why does General not keep learning department habits?

General keeps Self-Evolution OFF by design. Operations, Sales, Procurement, Finance, Management, and Maintainer use Self-Evolution v2 with Profile-scoped USER.md, MEMORY.md, and `learned-*` Skills protected by the mutation guard.

### Can Management edit every department's saved work?

No. Management's broader business-Assistant visibility does not create a generic cross-department file-write surface or EAO Admin authority. The current architecture has no default shared department file store; any future shared work store requires its own explicit capability and access boundary.

### Does EAO use Qwen as the main reasoning model?

No in the current reference architecture. Qwen serves WeKnora infrastructure roles such as Embedding, Rerank, Vision, and ASR. Hermes production Profiles use the separately governed direct reasoning-provider path.

### What happens if Headroom fails?

Headroom is fail-open. A timeout or failure should leave the original tool result available instead of breaking the normal Hermes reasoning path. It is not the model proxy.

### Should every department get its own Hermes Profile?

No.

Create a distinct Profile only when a durable boundary exists, such as:

- different behavior/SOUL;
- different knowledge scope;
- different tools;
- different credentials;
- different model/memory policy;
- different automation ownership;
- different risk/compliance boundary.

Otherwise the department may use General or an existing specialist Profile.

## Component-level fault guide

### Open WebUI

Typical symptoms:

- employee portal unavailable;
- login problem;
- Assistant/model missing;
- resource ACL mismatch.

Do not directly edit the Open WebUI database for normal provisioning/support.

### Hermes

Typical symptoms:

- Assistant connection fails;
- one Profile route fails;
- tool/Skill expected by a Profile is unavailable;
- provider/model execution fails.

A Hermes Profile is not a user account and not automatically a security sandbox.

### WeKnora

Typical symptoms:

- company Knowledge not found;
- parsing/index not complete;
- wrong/stale source;
- Knowledge Base binding changed;
- retrieval returns no relevant result.

WeKnora is the enterprise knowledge platform: Document/RAG is the factual/source retrieval authority and Native Wiki is the reusable synthesized/operational knowledge surface. EAO Ledger provides bounded event/work/content history across all seven current production Profiles; Operations Wiki access remains read-only. When diagnosing a live incident, current runtime evidence overrides this packaged snapshot.

### Gateway / connection mapping

Typical symptoms:

- Assistant visible but calls fail;
- Profile-specific route is wrong;
- model-to-connection mapping points to the wrong server-side connection.

Do not allocate random new ports or duplicate connections as a first repair.

## User-safe first response

For normal employees, favor:

~~~text
1. Explain what kind of issue this appears to be.
2. Give one or two safe checks the user can perform.
3. State whether administrator help is required.
4. Provide the exact non-secret evidence the administrator needs.
~~~

Do not dump low-level commands onto an ordinary employee.

## Administrator escalation evidence

Useful non-secret evidence:

- affected Assistant;
- one user / one department / everyone;
- exact visible error message;
- approximate time;
- whether it previously worked;
- whether General works;
- whether another specialist works;
- whether company Knowledge retrieval works elsewhere;
- recent approved changes;
- sanitized screenshot when useful.

Never request passwords, API keys, raw tokens, private keys, or secrets.

## Existing EAO routes to reuse

When installed and available:

~~~text
Department creation/reorganization
→ eao-department-provisioning

Knowledge / Skill / Tool / MCP intake
→ eao-resource-intake

Durable company facts
→ company-knowledge / authorized WeKnora retrieval

Privileged repair/configuration
→ EAO Admin / maintainer / designated operator
~~~

Support should route to these capabilities rather than duplicating them.

## Stable troubleshooting principle

Use:

~~~text
symptom
→ current evidence
→ affected boundary
→ recent change
→ smallest justified repair
→ verification
~~~

Avoid reinstalling everything as the first response.

Avoid changing the reasoning model as the first response to missing Knowledge.
