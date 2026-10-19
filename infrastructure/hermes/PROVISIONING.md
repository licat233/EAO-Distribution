# Hermes Core Provisioning Contract

This playbook turns the active Enterprise AI Office company configuration into
the baseline Hermes control plane plus employee-facing `general` Profile.

For the blueprint/reference maintenance path, this playbook uses the Hermes capability and rolling-validation policy in `config/validated-stack.yaml` plus `DEPLOY.md §4.1–4.2`. For a certified Distribution customer install/upgrade, the selected certified Release Manifest is the component-identity authority: use its exact Hermes version/commit and do not resolve a fresh upstream candidate.

This is a reconciliation contract around upstream Hermes capabilities. It does
not replace Hermes Profile management, Gateway management, or configuration
semantics.

### Version provenance note (2026-10-19)

**ARMOR Hermes current installed reference: v0.22.2 @ `d923a5eb487a17c0a68801bba9ef0f56c81040a8`**. The actual ARMOR Mac Studio was independently inspected on 2026-10-19: native `hermes --version`, clean local source checkout, exact `git rev-parse HEAD` and `git describe --tags --always` matched v0.22.2. `config/validated-stack.yaml` is synchronized to this *observed current ARMOR runtime identity*; it is **not a permanent pin or certified Ubuntu Release**. The last detailed standalone full upgrade/E2E acceptance in `state/REAL-DEPLOYMENT-STATUS.md` remains v0.21.7, so treat v0.22.2 runtime identity as verified but independent Gateway/employee E2E regression **not requalified** during this repository synchronization.

**Separate observed customer deployment:** Sunylive Ubuntu also reported Hermes Agent **v0.22.2** at the same upstream commit on 2026-10-18, with named Profiles, scoped Archive/Ledger MCP and General/department routes. That is **Sunylive-only runtime evidence**, not a substitute for ARMOR observation or a certified Distribution customer install.


## 1. Completion contract

Hermes Core provisioning is complete only when the deployment agent can prove:

```text
validated Hermes source/version
→ default/admin control plane retained
→ general Profile exists
→ general Profile opted out of bundled Skill seeding
→ default gateway multiplexes only explicitly allowed employee Profiles
→ default owns the shared API listener
→ general has its own API credential
→ general has no independent API listener
→ general exposes only the approved WeKnora MCP tool surface
→ employee long-term memory remains disabled
→ /p/general/v1/models advertises general
→ general credential works only on general
→ default/admin credential does not grant general
→ gateway restart preserves the same boundary
```

Service health alone is not completion.

## 2. Required inputs

Resolve before mutation.

From the active company configuration:

```text
agent_runtime.multi_profile_gateway
profiles[]
mcp_control_plane.profile_allowlists
models.hermes.model_tiers
models.hermes.role_tiers
models.hermes.credential_refs
core_network.hermes.shared_listener.bind_host
core_network.hermes.shared_listener.port
core_network.hermes.open_webui_backend_base_url
core_network.hermes.employee_exposed_directly
core_network.weknora.api_base_url_for_hermes
core_provisioning.hermes.default_api_key_ref
core_provisioning.hermes.profile_api_key_refs
```

For the reusable baseline, the required employee Profile is:

```text
general
```

Resolve the symbolic Profile API-key refs through `secret_refs` and protected
storage. Both the default/admin and named Profile bindings use Hermes' native
`API_SERVER_KEY`, but they must resolve to distinct values.

Resolve model-provider authentication separately from Profile API
authentication. Validate `models.hermes.model_tiers` / `role_tiers` first with
`scripts/resolve-hermes-model-tiers.py`; policy consumes the tier enums while
native Hermes Profile files receive the resolved provider/model IDs. For each selected Hermes tier provider, inspect the authoritative Hermes source for the active scope: the **transaction-scoped candidate commit** in blueprint/reference qualification, or the exact Hermes commit from the certified Release Manifest in a Distribution customer install. Inspect its `PROVIDER_REGISTRY` / provider catalog. When a selected provider uses an API key, each declared
`models.hermes.credential_refs[]` entry must exist in `secret_refs`, use
`class: model-provider-credentials`, and name a `native_binding` accepted by
that candidate runtime. If the selected provider is keyless or uses a supported
OAuth/account flow, an empty API-key ref list is valid and the candidate
runtime's native auth flow remains authoritative.

For Hermes named Profiles using `openai-codex`, each Profile requires its own
profile-local OAuth credential. Root Hermes authentication does not
automatically authenticate `/p/<profile>` routes. Complete the supported OAuth
login in that Profile's own Hermes context, and do not copy, share, or symlink
OAuth credential files, access tokens, or refresh tokens between Profiles.

From protected deployment input:

```text
secret value referenced by core_provisioning.hermes.default_api_key_ref
secret value referenced by core_provisioning.hermes.profile_api_key_refs.general
secret values referenced by models.hermes.credential_refs when the selected provider requires them
selected provider-native OAuth/account authorization when applicable
general WeKnora retrieve-only API key
absolute path to the selected WeKnora MCP server runtime
```

Do not place secret values in company YAML, repository templates, deployment
state, shell history, or logs.

The shared bind address/port, Open WebUI-backend route to Hermes, and WeKnora
API base URL are non-secret desired state from `core_network`. Do not silently
fall back to `8642`, `0.0.0.0`, `host.docker.internal`, or a reference
WeKnora URL when those fields are unresolved.

The reusable baseline keeps `core_network.hermes.employee_exposed_directly:
false`; Open WebUI is the employee surface.

If any required protected input is unresolved, stop with:

```text
BLOCKED — REQUIRED INPUT: <specific item>
```

### Model-scoped image input capability (when employee vision is approved)

An Open WebUI Assistant's `meta.capabilities.vision: true` enables image
upload in the browser; **it does not grant Hermes main-model vision support**.
For unknown/custom EAO Model Gateway aliases, Hermes `image_input_mode: auto`
can select the text-only vision fallback even if the actual route accepts image
input. The fallback may fail when `vision_analyze` is disabled or no auxiliary
vision route is configured.

First qualify the **exact target model alias and provider** using an isolated,
synthetic-image probe through the active Hermes client. Only after an actual
successful description of the image, set a per-model capability declaration on
the authorized employee Profile:

```yaml
# ARMOR reference evidence only — use the actually qualified model identity.
providers:
  custom:
    models:
      combo/eao-high:
        supports_vision: true
```

Keep `agent.image_input_mode` on Hermes' `auto` default: a model-scoped
`supports_vision` entry lets native user-image input be used for the verified
alias without falsely enabling unrelated/fallback models. **Do not** declare
`model.supports_vision: true` globally for an unqualified multi-model gateway.
Keep `vision` in `agent.disabled_toolsets` where tool access is not authorized;
native vision input is distinct from giving an Agent an image-analysis tool.

Acceptance requires an actual synthetic image to travel through the selected
Hermes Profile and an accurate response about its contents, not merely
`/health`, Open WebUI's upload control, or a capability flag. Confirm both
PNG and JPEG client upload behavior when the upstream changes. Check the
authorized Open WebUI-to-Hermes message path, then separately verify a fresh
browser chat. Never reinterpret NAS file *delivery* as model vision.

ARMOR repair evidence (2026-10-10): `combo/eao-high` in Operations answered
"I can't view the picture" before qualification; in isolated configurations
using native or model-scoped vision routing, the exact synthetic PNG was
correctly identified as "Red circle." The model-scoped declaration was applied
to General, Operations, Sales, Procurement, Finance, and Management Profile
configs, leaving existing tool permissions unchanged; the Operations
production CLI returned "Red circle." again.

**Operations browser acceptance — 2026-10-10: ACCEPTED.** After the
model-scoped routing fix, an employee uploaded an Open WebUI icon image in a
fresh Operations Assistant chat and asked the Assistant to describe it. The
Assistant explicitly confirmed it could see the picture and correctly described
the icon's principal shapes and color arrangement; the user confirmed the
result met acceptance. This verifies the real
Open WebUI upload -> Hermes Gateway -> Operations model -> reply path, beyond
the isolated synthetic CLI probe. General, Sales, Procurement, Finance, and
Management have the same verified routing configuration, but have **not** each
received a separate browser end-to-end visual acceptance. Do not broaden the
acceptance claim to those Profiles or to all formats/models.

### Employee shared-basics reconciliation (ARMOR reference 2026-10-10)

For each authorized employee Profile (General / Operations / Sales /
Procurement / Finance / Management), verify the common functional baseline in
`docs/PROFILE-STANDARD.md` rather than assuming only Operations is production-
capable. The existing Hermes Wiki MCP must expose all four read-only tools:

```text
wiki_search
wiki_read_page
wiki_index_view
knowledge_search
```

`knowledge_search` requires an explicit title/ID scope and remains read-only;
do not enable Wiki mutation or reuse cross-department credentials. Make the
repository-owned `skills/shared/general/company-knowledge-answers` Skill
discoverable via the existing Hermes `skills.external_dirs` setting (on
demand, not forced into every prompt), and use the existing Profile-scoped
WeKnora, approved Web Research, Ledger and Archive adapters. The shared
Open WebUI `eao_assistant_progress` and `eao_file_delivery` filters must be
attached to every employee Assistant.

The 2026-10-10 ARMOR runtime had four specialist Profiles without the
document-scoped Wiki read tool and without external shared-Skill discovery,
even though `infrastructure/weknora/PROVISIONING.md` required that tool for
all six employees. The four Wiki allowlists were corrected, and the
company-knowledge-answers Skill was exposed in Operations and all four
specialist Profiles. The General baseline already had both. No terminal,
delegation, administrator, memory, cross-department, or mutation rights were
copied from Operations.

Verify with actual Hermes `mcp test <profile>-weknora-wiki` and
`skills list --enabled-only`, plus a real safe read query where authorized.
A feature flag or config YAML alone is not acceptance. A new Department
Profile should receive this baseline at provisioning and pass the same
capability/security checks before employee exposure.

The 2026-10-10 live-task qualification initially found two capability
problems: five employees lacked protected Firecrawl bindings, and Finance
sometimes misidentified the native execute_code tool as an MCP-only tool.
The Finance finance-decimal-compute Skill now auto-loads; normal-language
Hermes CLI requests successfully invoked isolated Decimal code execution.

**Web Research repair and acceptance — 2026-10-10:** With explicit company
approval to share its already active Operations public research service,
General, Sales, Procurement, Finance and Management each received only the
two required protected environment values (FIRECRAWL_API_KEY and
FIRECRAWL_API_URL) in their existing Profile-local .env. Each previous file
was preserved in an access-restricted backup, and effective file/backup
modes are 0600. Do not place actual credential values in this repository
or modify the department's other variables or permissions.

Acceptance: all five profiles passed native Hermes MCP handshake and real
bounded web_search against official GS1 material, each with a source-grounded
answer and normal process exit. Management additionally exercised live
web_fetch of an IANA public page. Employee research tools remained exactly
web_search and web_fetch; other department capabilities, host privileges and
private credentials were unchanged. The first round established **Hermes
CLI ACCEPTED only**, not the employee/browser API path.

**Post-CLI browser failure and gateway recovery (2026-10-10):** An employee
still received Web Research UPSTREAM_ERROR through Open WebUI. Production
inspection showed the shared Gateway and several long-lived Web Research MCP
stdio subprocesses had started **before** the protected credential binding.
New one-shot Hermes CLI processes read the updated .env and passed, while
already-running MCP subprocesses retained their original environment. This
is why a CLI success was insufficient, and the prior "no restart needed"
assessment was incorrect.

The supported `hermes gateway restart` lifecycle was run once (without
starting any parallel Gateway or restarting Open WebUI). Gateway health
returned 200, MCP subprocesses were freshly spawned, and authorized
authenticated `/p/finance/v1/chat/completions` and
`/p/management/v1/chat/completions` both returned successful, sourced
GS1 Web Research responses rather than the former UPSTREAM_ERROR.
Profile model routes and Open WebUI-container-to-Gateway reachability also
passed read-only checks. The employee then retested the original GS1
question using Open WebUI General Assistant. This browser message
and the General Gateway API turn were matched read-only, showing two
completed web_search calls, one completed web_fetch call and a normal
response with GS1 official citations. **General Web Research browser
acceptance PASSED**. Sales, Procurement, Finance and Management browser
research turns remain untested; this is not blanket employee-UI
acceptance.

**Mandatory after future Profile-local MCP credential changes:** determine
whether the shared Gateway already has persistent stdio MCP processes
using the old environment; if so, use the official bounded Gateway
restart procedure after saving the protected before-change state.
Verify Gateway health, per-Profile routes, **actual authenticated
Gateway /p/<profile>/v1/chat/completions** research calls, and then an
Open WebUI employee-browser turn. Do not declare completion from
`hermes mcp test`, a fresh `hermes chat` CLI turn, or HTTP health alone.
Avoid restarting other services or widening the MCP toolset.

Onboarding another employee Profile must include a protected shared
research credential binding and the same runtime-bound acceptance before
claiming business-level readiness.

**Finance native tool-use guidance follow-up (2026-10-10):**
Finance's first real human Open WebUI Decimal task returned numerically
correct amounts while claiming `execute_code` was unavailable. The
actual Finance Gateway turn used `skill_view` twice, but never executed
the computation tool. Inspecting the Hermes 0.21.6 `api_server`
tool resolver and native schema confirmed `execute_code` was enabled;
the failure was incorrect model tool selection, not missing grants.
The protected Finance Profile had `agent.execution_guidance: false`
and no explicit `tool_use_enforcement`. Hermes defaults use model-name
matching; the deployment alias `combo/eao-high` matches neither
default execution-guide nor tool-enforcement family filter.

The authorized minimal runtime remediation set Finance-only
`agent.execution_guidance: true` and
`agent.tool_use_enforcement: true`, with a protected 0600 config
backup. These are official Hermes-native instruction gates, not new
tools or custom plugins. Strict code execution, disabled Terminal,
Docker network isolation, empty host mounts, other Profile settings
and model routing remained unchanged. The *same* question then called
native `execute_code` and completed the Decimal calculation in a
real Finance CLI session (500.00 / 65.00 / 565.00). The official
shared Gateway restart refreshed the effective model/tool guidance;
Gateway HTTP 200 and Open WebUI container connectivity recovered.
**Browser Finance arithmetic remains NOT ACCEPTED until the user
repeats the original task in Open WebUI and the actual Hermes agent
log proves an `execute_code` execution.** Never promote acceptance
based on a numeric reply, model-config toggle or CLI-only test.

## 3. Inspect before mutation

Confirm the installed runtime first:

For the blueprint/reference maintenance path, resolve the Hermes source checkout using the path rules from the exact transaction-scoped candidate installer. Record the resolved non-secret path, candidate commit, and reported version in protected operational state; do not infer them from the ARMOR host or from the previous reference runtime. A certified Distribution install instead resolves its exact Hermes identity from the selected Release Manifest.

```sh
hermes --version
hermes profile list
```

For the blueprint/reference path, the checkout must match the transaction-scoped candidate commit selected under `DEPLOY.md §4.1`. The reported version is recorded as runtime identity; it is not required to equal the repository's previous Hermes reference version. For a certified Distribution install, the checkout must instead match the Release Manifest exact commit.

Inspect the default Profile and any existing `general` Profile:

```sh
hermes profile show default
hermes profile show general
```

A missing `general` Profile is expected on a fresh deployment. On an existing
deployment, inspect and reconcile it in place.

Never delete/recreate an existing Profile merely to obtain a clean state. That
can destroy sessions, state, cron jobs, Skills, memory, and local configuration.

### 3.1 Hermes behavior provenance — reference/maintainer candidate scope

Hermes is rolling-validated for reference-runtime maintenance and maintainer qualification. The provisioning contract therefore does not bind those qualification workflows permanently to one historical Hermes version.

For every reference/maintainer maintenance or qualification transaction, use the exact `HERMES_CANDIDATE_COMMIT` resolved in `DEPLOY.md §4.1` and verify the required behavior directly in that candidate's source before mutation. Certified Distribution installs do not discover a candidate; they verify behavior against the exact Hermes identity already frozen in the selected Release Manifest.

Minimum source evidence:

```text
hermes_cli/subcommands/profile.py
hermes_cli/profiles.py
gateway/config.py
gateway/platforms/api_server.py
```

The candidate must support or provide an accepted equivalent for:

- creating the narrow `general` Profile without unintended bundled-Skill
  expansion;
- explicit Profile multiplexing / served-set control;
- native named-Profile routing under the shared API listener;
- named Profile requests resolve that Profile's own `API_SERVER_KEY` and fail
  closed rather than inheriting the default/owner key;
- `GET /p/<profile>/v1/models` (or the candidate's accepted equivalent)
  advertising an unambiguous Profile model identity.

If upstream renames or redesigns one of these mechanisms, adapt the thin EAO
configuration/playbook to the current supported upstream capability and rerun
the same security/behavior acceptance. Do not retain obsolete syntax merely to
preserve compatibility with an old Hermes version.

Record the exact candidate commit and the source files/functions used as
evidence in the protected operational state or upgrade evidence.

## 4. Create the baseline employee Profile only when absent

Hermes Profiles are native upstream state directories. Use the upstream command;
do not create `~/.hermes/profiles/general` manually.

For a fresh `general` Profile:

```sh
hermes profile create general --no-skills --no-alias
```

Why `--no-skills` is required for the reusable baseline:

- Hermes normally seeds bundled Skills into a new Profile.
- EAO `general` is a least-privilege employee knowledge Profile.
- Its baseline API tool surface is the approved WeKnora MCP surface, not the
  full bundled Skill catalog.
- The upstream `.no-bundled-skills` marker also prevents a later
  `hermes update` from silently re-seeding bundled Skills into this Profile.

Verify:

```sh
test -d "${HOME}/.hermes/profiles/general"
test -f "${HOME}/.hermes/profiles/general/.no-bundled-skills"
hermes profile show general
```

If the adopting company explicitly enables additional General Assistant
capabilities later, add only the approved Skill/tool boundary from the
capability contract. Do not remove the opt-out marker merely for completeness.

For the ARMOR reference deployment, General keeps the opt-out marker and loads only repository-owned approved Skills through external_dirs: company-knowledge-answers, eao-support, armor-mic-intent-router, armor-mic-product-optimization, and mic-made-in-china-fill. The tiny `armor-mic-intent-router` is configured in `skills.auto_load` so every new General session gets only the MIC intent gate; the full product-optimization Skill remains on-demand. The MIC Skills are read/generation-only business capability for default employee chats and do not grant Operations terminal/delegation/admin powers. General also exposes read-only Wiki `knowledge_search` so the MIC product Skill can retrieve document-scoped monthly keyword evidence. Do not re-seed the full Hermes bundled Skill catalog. General also keeps Hermes default Tool Search deferrals and additionally defers skill_manage; skills_list and skill_view remain direct.

## 5. Reconcile the default/admin control plane

The default Profile is privileged control-plane state. It is not an ordinary
employee Assistant.

Use `infrastructure/hermes/default.config.example.yaml` as the EAO-owned
configuration fragment.

Required baseline:

```yaml
gateway:
  multiplex_profiles: true
  multiplex_profile_allowlist:
    - general
```

When specialist Profiles are explicitly enabled, add only those Profile IDs to
the allowlist.

### Existing default config

Do not overwrite an existing `~/.hermes/config.yaml` with the example file.
Read the existing config and reconcile only the EAO-owned gateway keys while
preserving unrelated approved settings.

The upstream CLI supports the boolean switch:

```sh
hermes config set gateway.multiplex_profiles true
```

For the allowlist, reconcile the selected Profile IDs against the current
`config.yaml` using the installed Hermes schema. The final effective value,
not the editing method, is authoritative.

### Default secret scope

Use `infrastructure/hermes/default.env.example` as the secret-shape reference.

The protected default `.env` must provide:

```text
API_SERVER_ENABLED=true
API_SERVER_KEY=<distinct privileged control-plane key>
API_SERVER_PORT=<selected shared listener port>
API_SERVER_HOST=<selected trusted bind address>
HERMES_CODEX_EVENT_STALE_TIMEOUT_SECONDS=120
```

In multiplex mode, routed Profile `.env` files are intentionally not copied into the
shared Gateway process environment. Put non-secret process-wide transport guards such
as `HERMES_CODEX_EVENT_STALE_TIMEOUT_SECONDS` in the protected default `.env`; keeping
that value only in `profiles/<name>/.env` does not make it effective for multiplexed
Open WebUI turns.

The validated reusable example uses port `8642`, but the active deployment
configuration is authoritative.

Keep file permissions restrictive. Do not copy the default key into any named
Profile.

## 6. Reconcile the `general` Profile config

Render/adapt `infrastructure/hermes/general.config.example.yaml` into:

```text
~/.hermes/profiles/general/config.yaml
```

Resolve the placeholders from the active company/protected configuration:

```text
<SELECT_PROVIDER>
<SELECT_MODEL>
<ABSOLUTE_WEKNORA_MCP_SERVER_DIRECTORY>
```

Required baseline semantics:

### Model

```yaml
model:
  provider: <company-selected provider>
  default: <company-selected model>
```

Do not silently choose a provider/model because one happens to be available.
Do not guess provider credential variable names. For API-key providers, bind
only the declared symbolic refs whose `native_binding` is accepted by the
transaction-scoped Hermes candidate provider registry.

### Memory

```yaml
memory:
  memory_enabled: false
  user_profile_enabled: false
```

Do not enable employee long-term memory until the exact deployed
Open WebUI → Hermes user/session isolation path passes the documented cross-user
acceptance test.

### Employee API tool surface

The EAO baseline must expose only the approved retrieval MCP surface plus the repository-owned Skill invocation surface:

```yaml
platform_toolsets:
  api_server:
    - skills
    - mcp-weknora
    - mcp-general-weknora-wiki
  cli:
    - skills
```

`skills` does not grant terminal/filesystem/admin access; General still loads only the explicitly approved repository-owned Skills from `external_dirs`. Do not add terminal, unrestricted filesystem, Docker, coding-agent, delegation, or generic browser toolsets to `general`.

### WeKnora MCP

Use the configured read-only WeKnora MCP server and keep the include list
limited to the approved retrieval operations in
`general.config.example.yaml`.

The runtime credential behind that MCP server must independently be
retrieve-only and Knowledge-Base-scoped. Hermes tool whitelisting and WeKnora
credential scoping are both required.

## 7. Reconcile the `general` secret scope

Use `infrastructure/hermes/general.env.example` as the shape reference.

The protected Profile `.env` must contain:

```text
API_SERVER_KEY=<distinct general Profile key>
WEKNORA_API_KEY=<retrieve-only KB-scoped key>
WEKNORA_BASE_URL=<deployed WeKnora API-v1 root>
<resolved models.hermes.credential_refs at their exact candidate-provider native bindings, when required>
```

Do **not** set `API_SERVER_ENABLED=true` on `general` in the multiplex
baseline. The default Profile owns the shared listener.

Do not copy the default/admin API key into `general`.

The model-provider secret value is available only to Profiles whose rendered
model configuration actually uses that provider. A symbolic ref name or generic
`model-provider-credentials` class is not enough: the exact native binding
must be compatible with the selected transaction-scoped Hermes candidate provider.

## 8. Reconcile the General Assistant SOUL

Render:

```text
profiles/general/SOUL.md
```

into:

```text
~/.hermes/profiles/general/SOUL.md
```

Replace `<COMPANY_NAME>` with the active company display name.

Do not put changing product/company facts into SOUL. Those belong in WeKnora.

If the SOUL already exists on an established deployment, review differences
before replacement. Preserve approved company-specific behavior that does not
violate the current Profile/security contract.

## 9. Start or restart only the shared gateway

In multiplex mode, the default Profile owns the gateway process.

After reconciliation, use the supported upstream gateway lifecycle for the
target host, for example:

```sh
hermes gateway restart
hermes status
```

On a new host with no running gateway, start/install it through the supported
Hermes gateway lifecycle appropriate to the requested readiness level.

Do **not** start a second gateway for `general` while the default multiplexer
serves it.

For Production Ready, persistent startup/recovery behavior remains governed by
`docs/ACCEPTANCE-TESTS.md` and `docs/OPERATIONS.md`.

## 10. Verify Profile inventory and served set

Run:

```sh
hermes profile list
hermes profile show general
hermes status
```

Require:

```text
default exists
general exists
general is in the multiplex served set
no undeclared employee Profile is served
```

If the active company configuration enables specialists, compare the complete
served set with the explicit desired-state Profile list.

Repository file presence does not authorize serving a Profile.

## 11. Verify the shared API route

For the accepted rolling Hermes candidate, verify that the default shared API
listener exposes a named Profile under (or provides an accepted equivalent to):

```text
/p/<profile>/...
```

The `general` OpenAI-compatible root is therefore:

```text
http://<trusted-host>:<shared-port>/p/general/v1
```

The candidate API server must resolve an unambiguous primary `/v1/models` ID
from the active named Profile under a `/p/<profile>/` request (or the accepted
candidate equivalent). Therefore verify:

```text
GET /p/general/v1/models
→ primary model id = general
```

Do not add a compatibility override such as `API_SERVER_MODEL_NAME=general`
unless the current candidate actually requires it. Prefer the candidate's native
Profile identity behavior.

## 12. Verify credential isolation

Use protected shell variables or an equivalent secret-safe test harness. Do not
print key values.

Positive test:

```sh
curl -fsS \
  -H "Authorization: Bearer ${GENERAL_API_KEY}" \
  "http://<trusted-host>:<shared-port>/p/general/v1/models"
```

Require HTTP success and a primary model ID of `general`.

Negative tests:

```text
general key → unprefixed/default privileged API     DENY
default/admin key → /p/general/...                  DENY
invalid key → /p/general/...                        DENY
```

When multiple employee Profiles are enabled, run the complete pairwise
credential matrix:

```text
for each Profile A:
  A key → A route                 PASS
  A key → every other route      DENY
```

Any unintended cross-Profile acceptance is a blocker.

## 13. Verify effective tool boundary

From the employee-facing `general` route, verify the effective API toolset.

Required baseline:

```text
approved WeKnora retrieval MCP tools     present
terminal                                 absent
unrestricted filesystem                  absent
Docker/system administration             absent
coding-agent delegation                   absent
generic browser                           absent
```

Then request a harmless disallowed action and prove no unapproved tool call is
made.

This is an effective-runtime test. Merely inspecting YAML is not sufficient.

## 14. Verify company knowledge through Hermes

After WeKnora provisioning has passed, query the same non-sensitive seed fact
through `general`.

Require:

```text
general
→ approved WeKnora MCP
→ intended Knowledge Base
→ expected fact
→ human-readable source evidence
```

A direct WeKnora success with a broken Hermes bridge does not satisfy Core.

## 15. Existing deployments

For an existing Hermes installation:

- inspect before mutation;
- do not recreate `general`;
- do not replace the whole default config;
- preserve unrelated approved provider/gateway settings;
- preserve sessions and state;
- reconcile only EAO-owned fields and secret bindings;
- restart only after the proposed effective configuration is understood;
- rerun Profile/API/tool/knowledge acceptance after every material Profile,
  MCP, model, Skill, SOUL, Gateway, or credential change.

If an existing Profile has bundled Skills that conflict with the intended
least-privilege boundary, do not blindly delete files. Inventory them, determine
ownership, disable/remove only the unapproved surface through supported Hermes
mechanisms, then re-run effective tool acceptance.

## 16. Completion evidence

Consume the WeKnora logical/runtime KB mapping and retrieval credential record
metadata from the protected operational state created from
`state/DEPLOYMENT-STATE.template.md`. Resolve secret **values** only from the
protected secret store/Profile `.env`.

After reconciliation, write the Hermes route/model/served-set handoff back to
that same protected operational record for Open WebUI provisioning.

Record without secrets:

```text
Hermes package version
Hermes source commit
Hermes source checkout path
default Profile path
general Profile path
general no-bundled-skills marker present
effective multiplex setting
effective multiplex allowlist
shared API bind host/port at non-secret level
employee Profile IDs
Profile → API route mapping
Profile → advertised model ID
Profile → non-secret credential reference name/identifier
Profile → MCP server names
Profile → Knowledge Base logical scopes
Profile → resolved WeKnora runtime KB IDs
effective employee tool boundary
memory policy
credential isolation result
seed retrieval result
gateway restart/persistence result
```

Never record plaintext API keys, provider tokens, WeKnora keys, or private
employee data.

## 17. Final rule

A Hermes Core deployment is not complete because:

- `hermes` is installed;
- a Profile directory exists;
- the gateway process is running;
- the config file looks correct.

It is complete only when the actual shared gateway serves exactly the intended
Profile set, each Profile authenticates with its own credential, `general`
exposes only its approved tool boundary, and the employee knowledge path works
with source evidence.
