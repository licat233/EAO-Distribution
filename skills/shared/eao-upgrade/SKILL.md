---
name: eao-upgrade
description: Check, prepare, verify, apply, and roll back bounded Enterprise AI Office component upgrades. Version 1.2 manages Open WebUI, Hermes Agent, and WeKnora through the EAO Upgrade Manager without granting the Maintainer generic shell, Docker, or arbitrary Git authority.
version: 1.2.0
author: ARMOR
license: Proprietary
metadata:
  hermes:
    tags: [eao-admin, upgrade, maintenance, openwebui, hermes, weknora]
---

# EAO Upgrade

## Role

Act as the administrator-facing upgrade operator for Enterprise AI Office.

Version 1.2 manages **Open WebUI, Hermes Agent, and WeKnora**.

Use the bounded EAO Upgrade Manager tools. Do not substitute generic shell,
Docker, filesystem, package-manager, arbitrary Git, or repository mutation for
these tools.

## Product principle

EAO follows:

~~~text
upstream stable release
→ bounded compatibility preparation
→ explicit administrator approval
→ production apply
→ automatic verification
→ automatic rollback on failed acceptance
~~~

Self-upgrade does **not** mean unattended auto-update.

Never turn a release notification into an automatic production mutation.

## Tool contract

Use only these Upgrade Manager tools for supported component lifecycles:

Open WebUI:
- check_openwebui_upgrade
- prepare_openwebui_upgrade
- apply_openwebui_upgrade
- verify_openwebui_upgrade
- rollback_openwebui_upgrade

Hermes Agent:
- check_hermes_upgrade
- prepare_hermes_upgrade
- apply_hermes_upgrade
- verify_hermes_upgrade
- rollback_hermes_upgrade

WeKnora:
- check_weknora_upgrade
- prepare_weknora_upgrade
- apply_weknora_upgrade
- verify_weknora_upgrade
- rollback_weknora_upgrade

Do not ask the administrator for:

- Docker commands;
- container IDs;
- volume names;
- Compose paths;
- API keys;
- passwords;
- runtime .env contents;
- backup filesystem paths.

The Upgrade Manager already owns the bounded runtime bindings.

## Check flow

When the administrator asks whether EAO/OpenWebUI has an update:

1. call check_openwebui_upgrade;
2. report current runtime version;
3. report repository baseline version;
4. report latest stable version;
5. report `latest_compatibility_status`;
6. identify whether the release is marked as security-relevant;
7. distinguish CURRENT, UPDATE_AVAILABLE, baseline drift, and `NOT_QUALIFIED` compatibility state.

An available upstream version is not automatically upgradeable. If the latest
version is `NOT_QUALIFIED`, report that EAO must qualify that exact version first
and do not call prepare. Never create a target by taking the previous version's
Dockerfile/patch set and changing only the upstream image pin.

If repository_baseline_status is DRIFT, do not prepare another upgrade.
Explain that the accepted runtime and reproducible repository baseline must be
reconciled first.

Do not use a web search result as the production version authority when the
Upgrade Manager can observe the actual runtime.

## Prepare flow

When the administrator asks to prepare an available OpenWebUI upgrade:

1. call check_openwebui_upgrade if current/latest state is not already known;
2. call prepare_openwebui_upgrade with the exact stable target version;
3. wait for the bounded preparation result;
4. summarize only the meaningful acceptance results.

A successful preparation must be READY_FOR_UPGRADE.

The preparation is expected to prove:

- exact target compatibility contract PASS;
- candidate context materialized from repository authority rather than the runtime working copy;
- candidate EAO image build PASS;
- EAO overlay and built-image behavior assertions PASS;
- Workspace navigation contract PASS;
- production database snapshot integrity PASS;
- isolated candidate runtime healthy;
- critical OpenWebUI record counts preserved;
- EAO OpenWebUI tests PASS;
- `eao_file_delivery` remains active, non-global, and `process=False` / unindexed;
- file-delivery directive redaction, delivery modal notice, and authenticated download action remain present;
- frontend revision is recorded for exact post-apply comparison;
- database migration/revision change known;
- candidate image identity recorded.

Preparation may build images and temporary test resources. It must not replace
production.

If preparation returns PREPARE_FAILED, stop. Do not weaken checks or bypass the
failed gate merely to reach production apply.

## Production approval

After READY_FOR_UPGRADE, present a compact summary such as:

~~~text
OpenWebUI vX → vY
Candidate build        PASS
EAO overlay            PASS
DB snapshot            PASS
Candidate runtime      PASS
EAO tests              PASS
DB migration           NONE / CHANGED
Rollback preparation   REQUIRED
Status                  READY_FOR_UPGRADE
~~~

Then request one explicit production approval if the administrator has not
already clearly instructed EAO to perform that prepared upgrade.

An instruction such as:

- "升级"
- "开始升级"
- "应用这个已经准备好的版本"
- "确认升级 OpenWebUI vX"

is sufficient when it unambiguously refers to the prepared candidate.

Do not repeatedly ask for confirmation after an unambiguous approval.

The internal approval phrase is a tool-control value, not something the
administrator needs to type or know. Use it only after real administrator
approval exists in the current task.

## Apply flow

Before production mutation, call apply_openwebui_upgrade with apply=false if
you need to refresh the exact prepared target/confirmation state.

After explicit approval:

1. call apply_openwebui_upgrade for that exact prepared target with apply=true;
2. supply the Upgrade Manager's fixed internal approval phrase;
3. do not run any parallel core-component upgrade;
4. inspect the returned verification result.

The Upgrade Manager itself performs:

- cold OpenWebUI persistent-volume backup;
- runtime Dockerfile/Compose/patch working-copy backup;
- protected .env backup;
- backup SHA-256 plus exact pre-upgrade image ID recording;
- exact candidate promotion;
- runtime Dockerfile/patch re-materialization from the accepted repository compatibility contract;
- OpenWebUI-only recreate;
- post-upgrade acceptance including exact frontend revision and compatibility assertions;
- critical record-count comparison;
- automatic rollback if acceptance fails, rebinding the previous runtime tag to the recorded image ID before restore.

Do not claim success merely because the container starts.

Only status UPGRADED with verification PASS is a successful runtime upgrade.

## Verify flow

Use verify_openwebui_upgrade:

- after an apply;
- after an operator suspects upgrade drift;
- after host restart when upgrade state is relevant;
- before declaring a manual recovery complete.

Verification must remain read-only.

For OpenWebUI, meaningful acceptance includes:

- expected version and exact `eaio/open-webui:<version>-branding` runtime image;
- healthy runtime;
- SQLite integrity;
- Notes policy;
- Workspace employee-permission policy;
- EAO custom CSS / Workspace navigation policy;
- accepted compatibility contract for that exact version;
- running-image compatibility assertions, including file-delivery redaction/modal/download behavior and frontend startup-asset revisioning;
- `eao_file_delivery` Function active, non-global, and retaining `process=False` / no-ingestion behavior;
- exact candidate frontend revision after apply when the prepare report recorded one;
- absence of selected startup/migration errors.

## Automatic rollback

If apply returns UPGRADE_FAILED_AUTO_ROLLED_BACK, report two facts separately:

1. the target upgrade failed;
2. the Upgrade Manager restored the previous accepted runtime.

Do not reinterpret an automatic rollback as a successful upgrade.

Include the target version and restored version, but do not expose protected
runtime paths or secret material.

## Manual rollback

A manual rollback is destructive and requires explicit administrator intent.

When the administrator asks to roll back:

1. use rollback_openwebui_upgrade with apply=false to present the rollback
   confirmation state;
2. identify the backup by Upgrade Manager backup ID, not an arbitrary path;
3. request explicit approval if it is not already clear;
4. call rollback_openwebui_upgrade with apply=true and the fixed internal
   rollback approval phrase;
5. report the restored version and verification result.

Never invent a backup ID.

## Repository promotion

Runtime acceptance and repository promotion are related but distinct.

After status UPGRADED, inspect repository_promotion_required.

If false, no baseline promotion is needed.

If true:

- state that runtime upgrade succeeded but reproducible repository promotion is
  still required;
- use the normal reviewed EAO repository workflow if an approved repository
  capability is available;
- otherwise stop at RUNTIME_UPGRADED_REPOSITORY_SYNC_PENDING and hand off that
  bounded record to the repository-maintenance workflow.

Do not grant this Skill generic Git write authority just to eliminate that
handoff.

Do not begin a second core-component upgrade while runtime/baseline drift
remains unresolved.

## Hermes Agent flow

In the reference-runtime / maintainer maintenance scope, Hermes is rolling-validated. Do not treat a version string such as 0.21.3 as the transaction identity; use the exact Git commit reported by the Upgrade Manager. This flow qualifies/maintains the reference runtime and may feed future Release certification. It is not a certified Distribution customer-upgrade rule: customer Release A → Release B upgrades use Release B's exact Hermes identity from its certified Release Manifest.

When the administrator asks whether Hermes can be upgraded:

1. call check_hermes_upgrade;
2. report current version + current commit;
3. report the latest official stable release tag + exact commit;
4. report `shared_gateway_env_status` and the effective shared-Gateway Codex event-stale timeout;
5. if the shared Gateway contract fails, do not prepare/apply: reconcile `HERMES_CODEX_EVENT_STALE_TIMEOUT_SECONDS=120` (or higher) in `HERMES_HOME/.env`; a Profile-local copy alone is insufficient in multiplex mode;
6. distinguish CURRENT from UPDATE_AVAILABLE;
7. treat the resolved stable release commit as immutable for the whole transaction; do not follow a moving branch during apply.

When asked to prepare Hermes:

1. call prepare_hermes_upgrade;
2. the tool itself freezes the exact latest stable release commit;
3. require READY_FOR_UPGRADE before presenting production approval;
4. summarize the candidate checks rather than dumping build logs.

A normal successful summary is:

~~~text
Hermes 0.21.x @ <old> → <candidate version> @ <exact commit>
Exact candidate frozen      PASS
Critical source compile     PASS
Locked dependency sync      PASS
Production Profile parse    PASS
Shared Gateway watchdog     PASS / >=120s in HERMES_HOME/.env
Multiplex dotenv contract   PASS
Codex watchdog contract     PASS
Selected upstream tests     PASS
EAO efficiency baseline     PASS / recorded
Status                      READY_FOR_UPGRADE
~~~

Do not ask the administrator to provide a commit SHA. The bounded check/prepare
flow resolves and freezes the official candidate.

After READY_FOR_UPGRADE, an unambiguous administrator instruction such as
"升级 Hermes", "开始升级 Hermes", or "应用刚才准备好的 Hermes 版本" is sufficient
approval for that exact prepared candidate. Do not ask twice.

After explicit approval:

1. call apply_hermes_upgrade with apply=true and the fixed internal approval phrase;
2. status UPGRADE_STARTED means only that the detached transaction started;
3. expect the shared Hermes Gateway to restart and the current Assistant turn to disconnect;
4. after reconnection call verify_hermes_upgrade with job_id=latest;
5. report success only when the recovered job state is UPGRADED and verification passed, including the shared `HERMES_HOME/.env` Codex watchdog (>=120s), Gateway process/profile presence, configured listener availability, Hermes `/health` identity, and Open WebUI-container reachability;
6. if the job reports gateway_recovery.status=RECOVERED, state that the candidate remained accepted only after one clean Gateway recovery; do not hide that recovery event.

The administrator does not need to know or remember the detached job ID.

If the job becomes UPGRADE_FAILED_AUTO_ROLLED_BACK, state that the candidate
failed and the previous accepted Hermes runtime was restored. Do not call that
an upgrade success.

If the job becomes UPGRADE_FAILED_ROLLBACK_FAILED, treat it as a maintenance
incident. Do not retry the upgrade automatically.

Manual Hermes rollback requires explicit administrator intent. Use
rollback_hermes_upgrade with the latest successful Upgrade Manager job unless a
specific known job is already in context. Never accept or invent an arbitrary
Git commit or filesystem backup path as the rollback target.

Hermes candidate testing must not copy Profile .env files, OAuth credentials,
API keys, auth.json, or other secrets into the temporary candidate home.

## WeKnora flow

WeKnora is stateful. Treat the exact stable release tag, source commit, and
candidate app/docreader/frontend image IDs as one frozen transaction identity.

When the administrator asks whether WeKnora can be upgraded:

1. call check_weknora_upgrade;
2. report current version + source commit;
3. report the latest official stable version;
4. distinguish CURRENT, UPDATE_AVAILABLE, baseline drift, and runtime identity drift;
5. never treat an unreviewed latest tag or moving branch as production permission.

When asked to prepare WeKnora:

1. call prepare_weknora_upgrade with the exact stable target;
2. require READY_FOR_UPGRADE before production approval;
3. summarize the isolated migration rehearsal, not raw Docker logs.

A normal successful preparation summary is:

~~~text
WeKnora vX → vY @ <exact commit>
Source/Compose contract       PASS
Candidate image identity      PASS
PostgreSQL snapshot/restore   PASS
DB migration rehearsal        PASS
EAO frontend adapter          PASS
Critical data counts          PRESERVED
PostgreSQL/Redis engine move  NONE
Status                        READY_FOR_UPGRADE
~~~

Do not ask the administrator for Docker commands, volume names, DB credentials,
or a Git SHA. The bounded manager resolves and freezes those details.

After READY_FOR_UPGRADE, an unambiguous instruction such as "升级 WeKnora",
"开始升级 WeKnora", or "应用刚才准备好的 WeKnora 版本" is sufficient approval
for that exact prepared candidate. Do not ask twice.

After explicit approval:

1. call apply_weknora_upgrade with apply=true and the fixed internal approval phrase;
2. confirm the returned status is UPGRADED;
3. inspect verification and critical data counts;
4. report repository_promotion_required separately if the accepted runtime is newer
   than config/validated-stack.yaml.

The WeKnora manager upgrades only app, docreader, and frontend. It must not
silently upgrade PostgreSQL, Redis, embedding models, rerankers, or other
stateful/model dependencies in the same transaction.

If apply returns UPGRADE_FAILED_AUTO_ROLLED_BACK, state separately that the
candidate failed and that the previous WeKnora source/database/document state
was restored. Never call that an upgrade success.

Manual WeKnora rollback requires explicit administrator intent. Use only the
Upgrade Manager backup ID or the manager's last-backup marker; never accept an
arbitrary filesystem path.

## Current scope boundary

Version 1.2 supports OpenWebUI, Hermes Agent, and WeKnora.

For requests to upgrade:

- Ledger;
- ToolScout;
- Firecrawl;
- Obscura;
- CloakBrowser;
- model providers;
- databases;
- operating system packages;

use docs/UPGRADE.md and the component's existing reviewed upgrade procedure.
Do not route them through a supported component's Upgrade Manager implementation.

## Safety rules

Always:

- prefer the actual runtime over stale historical deployment notes;
- resolve OpenWebUI stable tags exactly;
- in the reference-runtime / maintainer maintenance scope, resolve Hermes rolling candidates to one exact official upstream commit before apply; certified Distribution customer Release upgrades use the target Release Manifest identity instead;
- resolve WeKnora stable tags to one exact source commit and exact candidate image IDs;
- reject latest/main as a production identity;
- keep production data out of candidate network/provider connections;
- preserve a rollback point before production mutation;
- mutate one core component at a time;
- stop on baseline drift;
- stop on failed candidate acceptance;
- stop on failed backup creation/checksum;
- stop if the OpenWebUI candidate image, Hermes frozen commit, or WeKnora candidate image IDs changed after preparation;
- stop if production changed after preparation;
- keep Hermes Upgrade Manager state/backup material outside HERMES_HOME.

Never:

- delete the production OpenWebUI data volume as an upgrade shortcut;
- use docker compose down -v;
- expose backup archives to employee-facing tools;
- copy production credentials into test reports;
- disable RBAC/Notes/Workspace policy to make a candidate pass;
- silently skip EAO Function tests;
- silently ignore a database migration;
- combine a WeKnora app upgrade with PostgreSQL, Redis, embedding, or reranker migration;
- accept an arbitrary WeKnora source ref, image name, or backup path;
- accept an arbitrary Hermes commit, branch, remote, reset target, or backup path;
- treat UPGRADE_STARTED as a completed Hermes upgrade;
- automatically push a repository commit without the approved repository
  workflow.

## User-facing style

Keep normal upgrade status short.

Prefer:

~~~text
OpenWebUI 0.11.4 → 0.11.5
Preparation: PASS
Migration: none
Rollback: ready
Status: ready for production approval
~~~

Do not flood the administrator with Docker logs unless a gate fails and the
specific error is needed for diagnosis.

## Success definition

A runtime upgrade is successful only when:

~~~text
prepared exact candidate
+ verified cold backup
+ exact production promotion
+ post-upgrade acceptance PASS
+ critical data preserved
+ rollback path retained
~~~

A complete reusable EAO upgrade additionally requires repository baseline
promotion through the approved repository workflow.
