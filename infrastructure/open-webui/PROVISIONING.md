# Open WebUI Provisioning Playbook

This playbook turns the Enterprise AI Office company configuration into Open WebUI users/groups, Hermes-backed model resources, and access grants without requiring a deployment operator to click through the UI manually.

For the blueprint/reference path, Open WebUI qualification provenance and reference identity live in `config/validated-stack.yaml`, with acquisition/identity verification through `DEPLOY.md §4.1–4.2`. For a certified Distribution customer lifecycle task, the selected certified Release Manifest is the exact component-identity authority. Use this provisioning playbook only after the applicable lane has acquired and verified that selected runtime; do not substitute the reference baseline for a certified customer Release. If a different certified release changes version-specific routes/forms, verify them against that exact release before mutation.

Use this after the Open WebUI container is healthy and the Hermes employee
Profile APIs are reachable from the Open WebUI container.

### Current version precedence and File Delivery acceptance (2026-10-18)

- The **current reference identity** in `config/validated-stack.yaml` is Open WebUI **v0.12.3**. Historical v0.11.4 routes, Docker tags and snippets retained later in this document record the original qualification and **must not be interpreted as the current supported-version ceiling**. Verify the exact installed version and its API before using any historical mutation recipe.
- An independent **Sunylive Ubuntu** deployment was observed running v0.12.3 (`eaio/open-webui:v0.12.3-branding`). It passed real employee/Hermes/Archive → **saved current-chat File attachment** acceptance. This customer-site observation does not certify the macOS ARMOR production identity or overwrite a frozen Distribution Release Manifest.
- The File Delivery Filter in `eao_file_delivery_filter.py` now includes the **minimal v0.12.3-tested inlet prompt** for explicit send/download intents, because the previously accepted outlet-only filter could stage a file while the assistant merely claimed it was delivered (the saved message had `files=[]`). The original outlet remains responsible for Profile reauthorization, cache validity, current-user ownership, persistent chat attachment and marker stripping. Do not accept “file ready” text without a real file entry.

**Reproduce only the selected File Delivery capability:** snapshot current Compose, WebUI Functions, seven Model records, container identity and persistent volume; add read-only mounts for just the Archive `catalog.py` / `file_ref.py` / `file_resolver.py` code and the existing Catalog/config/delivery-cache runtime (never the original NAS shares); use the already-selected WebUI image and recreate **only WebUI** if new mounts are needed. Register `eao_file_delivery` through the native Admin Functions API with `is_global=false`, and add it to the `meta.filterIds` of General plus the five employee department Model records, **excluding Maintainer**. Preserve General's `eao_assistant_progress` and existing semantic access grants; v0.12.3 can regenerate grant row IDs/timestamps when a Model is updated, so compare principal/resource/permission rather than surrogate IDs. Do not alter unrelated services, volumes, or company source files.

**Evidence gate:** use explicitly marked, isolated synthetic Public/Sales PDF fixtures; sign in as employees, request *send the actual PDF to this chat* via natural language, and verify Archive staging and actual `chat.history.messages[assistant_id].files[0]` after reloading the saved chat. Confirm the authenticated `/api/v1/files/{id}/content` returns the original PDF bytes with `application/pdf` and inline display, another employee receives 401/403/404, and missing/expired/unauthorized files produce no attachment. Clean the fixtures, related Catalog rows, staged cache, test chats and File records. HTTP/API tests do **not** prove visual rendering on a physical browser or iPhone. See `docs/ENTERPRISE-FILE-DELIVERY.md` for the evidence boundary.


## 1. Security model

The employee authorization path is:

```text
Open WebUI user
→ group membership
→ Model/Assistant read grant
→ matching Hermes Profile connection
→ Profile-scoped API credential
```

For the validated Open WebUI version, ordinary users do not automatically receive raw upstream models when model access control is enabled. Employee-visible models require a corresponding Open WebUI Model record and read access grant.

This means the deployment should not rely on UI hiding or connection naming as authorization.

### Company knowledge authority

Open WebUI owns employee identity, chat UX, conversation history, and
Assistant/resource ACLs. It does **not** own authoritative EAO company
knowledge.

For the Core architecture:

```text
Open WebUI
→ Hermes employee Profile
→ approved WeKnora MCP/API
→ authoritative company Knowledge Base
```

This provisioning contract must not create a second EAO-managed copy of
company documents in Open WebUI native Knowledge or attach such a copy to the
General Assistant merely because Open WebUI supports that feature.

Conversation file upload may still be enabled as temporary chat context when
company policy allows it. Temporary employee attachments are not durable
company Knowledge and must not silently become the authoritative source for
policies, product specifications, SOPs, or other governed company facts.

On an existing Open WebUI deployment:

- preserve unrelated legitimate native Knowledge resources;
- do not delete them merely to make the record count zero;
- if an EAO employee Assistant is already coupled to a duplicate native company
  Knowledge resource, classify it as authority drift and review the dependency
  before changing it;
- remove/reconcile only the EAO-owned duplicate path after impact and acceptance
  are understood.

The sanitized ARMOR reference runtime currently has zero Open WebUI native
Knowledge records. That is valid evidence for the reference deployment, not a
requirement to destroy unrelated resources on another existing deployment.

## 2. Required inputs

From the active company configuration:

```text
employee_access.web.groups:
  company logical group ID
  intended display_name

core_provisioning.open_webui.admin_identity:
  email
  display_name
  password_ref

core_network.open_webui.employee_url
core_network.open_webui.access_layer
core_network.hermes.open_webui_backend_base_url

for each enabled employee Profile:
  Profile ID
  employee-facing display name
  allowed company logical group IDs
```

The administrator email/display name are private non-secret desired state.
Resolve `admin_identity.password_ref` through `secret_refs` and protected
storage; the provisioning binding is `OPEN_WEBUI_ADMIN_PASSWORD`.

From protected deployment input:

```text
secret value referenced by core_provisioning.open_webui.admin_identity.password_ref

for each enabled employee Profile:
  Profile API key resolved from the Profile's symbolic credential ref
```

Bind the provisioning client's `OPEN_WEBUI_URL` to the non-secret
`core_network.open_webui.employee_url`. Build each Hermes Profile route from
`core_network.hermes.open_webui_backend_base_url` plus the Profile path; do not
guess a host bridge or port from the reference deployment.

Baseline mapping:

```text
Profile ID: general
Display name: General Assistant
Allowed company group: all-employees
Open WebUI group display name: All Employees
Hermes URL: <core_network.hermes.open_webui_backend_base_url>/p/general/v1
```

The ARMOR/reference path may use `host.docker.internal`, but that is runtime
evidence, not a universal network default.

Do not print or commit protected values. If a required protected credential,
target Profile route, or company group mapping is unresolved, stop with:

```text
BLOCKED — REQUIRED INPUT: <specific item>
```

## 3. Use the native admin API

The validated Open WebUI release exposes application APIs used by its own administrative UI. Prefer these over direct database writes.

Relevant v0.11.4 routes:

```text
POST /api/v1/auths/signin
POST /api/v1/auths/add

GET  /api/v1/groups/
POST /api/v1/groups/create
POST /api/v1/groups/id/<group_id>/users/add

GET  /openai/config
POST /openai/config/update

POST /api/v1/models/create
GET  /api/v1/models/model?id=<model_id>
POST /api/v1/models/model/update

GET  /api/models
GET  /api/v1/models
```

`/api/v1/models/model/update` identifies the Model from the `id` inside the submitted `ModelForm` body; it does not require an `id` query parameter in v0.11.4.

All modifying operations below require an authenticated administrator token.

Do not write directly to Open WebUI's SQLite/PostgreSQL tables for normal provisioning.

### 3.1 Pinned API-route provenance

The provisioning routes in this playbook were verified against the validated
Open WebUI source commit recorded in `config/validated-stack.yaml`:

```text
open-webui/open-webui
commit: 2a960a59fe1dbbd35282f0556b3666d81102e781
tag: v0.11.4
```

Source files used for route verification:

```text
backend/open_webui/main.py
backend/open_webui/routers/auths.py
backend/open_webui/routers/groups.py
backend/open_webui/routers/openai.py
backend/open_webui/routers/models.py
```

At that pinned commit, `backend/open_webui/routers/openai.py`
`get_all_models_responses()` uses non-empty per-connection `model_ids`
directly and otherwise queries the upstream model catalog; `get_all_models()`
then merges those effective connection catalogs by model ID. It retains the
first occurrence and stores that connection's `urlIdx`; request routing later
uses that `urlIdx`. This makes duplicate effective upstream model IDs an
identity ambiguity, not a harmless display duplicate.

At that commit, `main.py` mounts the relevant routers at:

```text
auths   → /api/v1/auths
groups  → /api/v1/groups
models  → /api/v1/models
openai  → /openai
```

The endpoint list above is a version-specific provisioning contract, not a
timeless Open WebUI API promise.

When Open WebUI is upgraded, re-read those router files at the selected commit,
verify the exact request bodies/response semantics used by this playbook, and
update this contract only after focused provisioning/RBAC acceptance passes.
The upgrade must also have an accepted entry in `compatibility.yaml`; an
unqualified upstream release must not inherit the previous version's EAO
patches or enter production merely because its container starts successfully.

## 4. Bootstrap or resolve the administrator

The validated Open WebUI v0.11.4 runtime supports native non-interactive
first-administrator creation when the user database is empty.

The checked-in Compose adapter maps:

```text
OPEN_WEBUI_ADMIN_EMAIL    → WEBUI_ADMIN_EMAIL
OPEN_WEBUI_ADMIN_PASSWORD → WEBUI_ADMIN_PASSWORD
OPEN_WEBUI_ADMIN_NAME     → WEBUI_ADMIN_NAME
```

Pinned upstream behavior:

```text
startup
→ WEBUI_ADMIN_EMAIL + WEBUI_ADMIN_PASSWORD present?
→ yes
→ are there already any users?
   → yes: skip env-driven admin creation
   → no: create exactly one role=admin user from the env values
         → disable signup
```

The implementation is version-specific to the validated Open WebUI source
family. Re-qualify it on upgrade rather than assuming this bootstrap contract is
timeless.

### 4.1 Fresh deployment

For an empty Open WebUI user database:

1. resolve the authorized administrator email/display name from private company configuration;
2. resolve the administrator password through the configured symbolic secret reference;
3. supply the existing `OPEN_WEBUI_ADMIN_*` Compose inputs;
4. start Open WebUI;
5. require startup to create exactly one administrator;
6. require public signup to remain disabled;
7. authenticate as that administrator and continue reconciliation.

Do not temporarily enable public signup just to create the first administrator.
Do not use development fallback credentials as the production/bootstrap
administrator.

### 4.2 Existing deployment

If users already exist, env-driven first-admin creation must be skipped. Use an
existing authorized administrator credential for provisioning.

Do not delete users, reset the user database, or change signup policy merely to
make first-admin bootstrap run again. If no usable administrator authority can
be resolved, stop with:

```text
BLOCKED — REQUIRED INPUT: authorized Open WebUI administrator credential
```

### 4.3 Authenticate the administrator

Sign in with the protected bootstrap or existing authorized administrator:

```http
POST /api/v1/auths/signin
Content-Type: application/json

{
  "email": "<ADMIN_EMAIL>",
  "password": "<ADMIN_PASSWORD>"
}
```

The response contains a bearer token. Keep it in process memory/protected temporary state only. Do not echo it into logs or write it to Git.

Use:

```text
Authorization: Bearer <ADMIN_TOKEN>
```

for subsequent admin API calls.

## 5. Reconcile groups idempotently

Open WebUI owns a runtime UUID and a display name; the EAO company configuration
owns the stable logical group ID. Keep these identities distinct:

```text
company logical ID
→ intended Open WebUI display name
→ deployment-generated Open WebUI group UUID
```

Generic baseline:

| Company logical ID | Open WebUI display name |
| --- | --- |
| `all-employees` | `All Employees` |
| `ai-admins` | `AI Administrators` |

Do not blindly create duplicate groups.

For every group declared by company configuration:

1. read the company logical ID + intended `display_name` from active configuration;
2. `GET /api/v1/groups/`;
3. prefer the previously recorded logical-ID → runtime-UUID mapping when it still resolves to the intended resource;
4. otherwise match the intended Open WebUI display name;
5. if exactly one match exists, adopt it and record the mapping;
6. if none exists, create it;
7. if multiple plausible matches exist, stop with `BLOCKED — AMBIGUOUS STATE` rather than guessing;
8. record logical ID → display name → runtime UUID in deployment/protected provisioning state.

Create body:

```json
{
  "name": "All Employees",
  "description": "Baseline Enterprise AI Office employee group.",
  "permissions": {},
  "data": {}
}
```

Group permissions are additive. Keep group permissions minimal and rely on explicit Model resource grants for Assistant visibility.

The two baseline display names above are derived from the generic company
configuration. Do not create a second group whose name is a transformed logical
ID such as `All-Employees` or `AI-Admins`.

Specialist groups are created only from active company configuration.

## 6. Provision local employee users only when local auth is selected

If SSO/enterprise identity is enabled, follow `infrastructure/access/README.md` instead of pre-creating every employee as a local-password account.

For local-auth deployments, an administrator may create a known user through:

```http
POST /api/v1/auths/add
Authorization: Bearer <ADMIN_TOKEN>
Content-Type: application/json

{
  "name": "<EMPLOYEE_NAME>",
  "email": "<EMPLOYEE_EMAIL>",
  "password": "<PROTECTED_INITIAL_PASSWORD>",
  "role": "user"
}
```

Then add the returned user ID to each required group:

```http
POST /api/v1/groups/id/<GROUP_ID>/users/add
Authorization: Bearer <ADMIN_TOKEN>
Content-Type: application/json

{
  "user_ids": ["<USER_ID>"]
}
```

Do not place real employee lists/passwords in this public repository.

## 7. Reconcile Hermes OpenAI-compatible connections

Open WebUI stores OpenAI-compatible server connections in its native OpenAI configuration.

First read current state:

```http
GET /openai/config
Authorization: Bearer <ADMIN_TOKEN>
```

The validated update form contains:

```json
{
  "ENABLE_OPENAI_API": true,
  "OPENAI_API_BASE_URLS": [],
  "OPENAI_API_KEYS": [],
  "OPENAI_API_CONFIGS": {}
}
```

Never replace the whole configuration from a static example without reading it first. Reconcile by the exact Hermes Profile base URL and treat the Open WebUI array index as a runtime handle, not as durable identity:

- preserve unrelated approved existing connections;
- if protected operational state records a prior connection URL/index for the Profile, trust the index only when it still points to that exact intended URL;
- otherwise scan `OPENAI_API_BASE_URLS` for the exact intended Profile base URL;
- if exactly one match exists, adopt/update that entry;
- if no match exists, append one connection;
- if more than one exact match exists, stop with `BLOCKED — AMBIGUOUS STATE` instead of choosing an array index;
- keep key and URL array indices aligned;
- add/update the corresponding index entry in `OPENAI_API_CONFIGS`;
- record the intended Profile connection URL and the observed current index in protected operational state after reconciliation.

An index may move when unrelated connections are inserted, removed, or reordered. Rediscover it from the exact intended URL before mutation; never treat a historical index by itself as object identity.

For a Hermes employee Profile, use a narrow connection config such as:

```json
{
  "enable": true,
  "model_ids": ["general"]
}
```

where `general` is the exact model name advertised by that Hermes Profile API. A specialist connection uses its own unique Profile/model ID.

Then submit the reconciled complete object:

```http
POST /openai/config/update
Authorization: Bearer <ADMIN_TOKEN>
Content-Type: application/json
```

Each Hermes Profile connection uses its own Profile API key. Do not connect the privileged Hermes default/admin Profile to the employee client.

After updating, verify the administrator can see the expected upstream model IDs through `/openai/models` or `/api/models`.

### 7.1 Prove advertised model ID → connection identity before ACL creation

Pinned Open WebUI v0.11.4 merges enabled OpenAI-compatible connection catalogs
in array order. For duplicate effective model IDs, the first connection wins
and later duplicates are silently omitted from the merged runtime map. Request
routing then uses the winning model record's `urlIdx`.

Therefore connection-URL uniqueness alone is not enough. Before creating or
updating the EAO Model ACL record, prove that each intended Hermes advertised
model ID resolves to exactly the intended Hermes connection.

Use the pinned admin surfaces to inspect the current connection config and, when
needed, each enabled connection's upstream model catalog, for example:

```http
GET /openai/config
Authorization: Bearer <ADMIN_TOKEN>

GET /openai/models/<URL_IDX>
Authorization: Bearer <ADMIN_TOKEN>
```

Derive each connection's **effective model set using the same v0.11.4 rule**:

```text
OPENAI_API_CONFIGS[<idx>].model_ids is non-empty
→ use that configured model_ids list as the connection's effective source list

model_ids is empty/absent
→ use the model IDs returned by that connection's upstream /models catalog

then
→ apply the connection's existing prefix_id to each source ID
→ compare the resulting effective IDs across all enabled connections
```

Do not substitute the live upstream catalog for a non-empty configured
`model_ids` list: pinned Open WebUI deliberately skips upstream enumeration for
that connection in the merged-model path and synthesizes models from the manual
list.

For the EAO Hermes Profile connection itself, the expected effective ID remains
the exact advertised Hermes model ID (`general` for the baseline); do not
silently add a prefix and rename the employee Assistant as a collision
workaround.

Require:

```text
exactly one enabled OpenAI-compatible connection
→ produces effective model ID <HERMES_ADVERTISED_MODEL_ID>
→ that connection is the intended Hermes Profile connection
```

If another enabled connection produces the same effective model ID, stop with:

```text
BLOCKED — AMBIGUOUS STATE: duplicate Open WebUI upstream model ID
```

Do not rely on connection ordering, and do not delete/rename/re-prefix an
unrelated approved connection automatically. An unrelated connection that
already has a distinct `prefix_id` is naturally non-conflicting and should be
preserved.

Finally refresh/read the merged Open WebUI model catalog and verify the expected
model resolves to the same intended connection index/runtime handle. Record the
Profile → model ID → exact connection URL/index resolution in protected
operational state.

This is also the required **container → host Hermes bridge acceptance** for the
selected container runtime. The request is resolved by the Open WebUI backend
using the configured Hermes connection URL (for the reference path,
`host.docker.internal`), so a successful host-side `curl` to Hermes is not a
substitute.

Require at least:

```text
Open WebUI backend
→ configured Hermes Profile URL
→ /p/general/v1
→ advertised model ID general
```

If Open WebUI is healthy but this enumeration fails, treat the container-runtime
bridge as incompatible/unresolved. Do not create the employee Model ACL record
until the backend connection succeeds.

## 8. Create the employee-visible Model/Assistant ACL record

For Open WebUI v0.11.4, a raw upstream model without a corresponding Models DB entry is admin-only when model access control is enforced.

For each enabled employee Profile, create a Model record **with the same model ID advertised by Hermes**. A record whose `id` matches a base model and has `base_model_id: null` acts as metadata/access-control override for that base model.

Baseline General payload:

```json
{
  "id": "general",
  "base_model_id": null,
  "name": "General Assistant",
  "meta": {
    "description": "Company-wide Enterprise AI Office assistant."
  },
  "params": {},
  "access_grants": [
    {
      "principal_type": "group",
      "principal_id": "<ALL_EMPLOYEES_GROUP_ID>",
      "permission": "read"
    }
  ],
  "is_active": true
}
```

Create through:

```http
POST /api/v1/models/create
Authorization: Bearer <ADMIN_TOKEN>
Content-Type: application/json
```

For an enabled specialist Profile, use that Profile's exact upstream model ID and grant `read` only to its configured employee group(s).

Do not give `anyone`/wildcard read access unless company policy explicitly requires a public resource.

## 9. Idempotent Model update behavior

Before creating a Model record, query the existing resource:

```http
GET /api/v1/models/model?id=<MODEL_ID>
Authorization: Bearer <ADMIN_TOKEN>
```

If it exists, first verify that it is compatible with the intended EAO metadata/access-control override for that same advertised upstream model. In the baseline pattern this means the record is not an unrelated custom/preset model with a non-null `base_model_id`.

If an existing same-ID record has incompatible model semantics or cannot be safely identified as the intended upstream-model override, stop with:

```text
BLOCKED — AMBIGUOUS STATE
```

Do not repurpose an unrelated Model merely because its ID collides with the Hermes advertised model ID.

For a compatible existing record, submit the reconciled full `ModelForm` through:

```http
POST /api/v1/models/model/update
Authorization: Bearer <ADMIN_TOKEN>
Content-Type: application/json
```

The body includes the same `id`, intended display name, metadata, params, access grants, active flag, and desired `base_model_id` state.

Preserve unrelated administrator-curated metadata unless company configuration intentionally owns it. Do not create a duplicate Model ID.

## 10. Why the ACL record matters

With `BYPASS_MODEL_ACCESS_CONTROL=false`, Open WebUI filters ordinary-user model visibility against Models records and read grants. Direct model use checks the same access model and chained base-model access.

Conceptually:

```text
Hermes connection advertises `general`
        ↓
Open WebUI Model record `general`
        ↓
read grant → All Employees group
        ↓
ordinary employee sees General Assistant
```

A specialist model without a read grant to an employee's groups remains unavailable to that employee.

This authorization must also be tested through direct API requests; UI visibility alone is not sufficient.

## 11. Verify employee visibility

Sign in as an ordinary test employee and call:

```text
GET /api/v1/models
```

Expected baseline:

```text
General employee
→ sees `general`
→ does not see privileged/default admin
→ does not see ungranted specialist models
```

For each specialist group, verify the positive and negative model matrix derived from company configuration.

Attempt a direct chat/resource request to an unauthorized model and require fail-closed behavior.

## 12. Verify employee UI

API provisioning is not final acceptance.

Use the actual browser employee UI and verify Part A / applicable Part B of `docs/ACCEPTANCE-TESTS.md`:

- login;
- Assistant visibility;
- grounded answer/source through Hermes → WeKnora;
- follow-up/history;
- file upload when enabled;
- no System Prompt/Advanced Params editing under baseline permissions;
- no admin/provider/API-key controls;
- unauthorized Assistant inaccessible.

## 13. Existing deployments

For an existing Open WebUI database:

- inspect before mutation;
- preserve unrelated legitimate users/groups/connections/models;
- reconcile only resources owned by the Enterprise AI Office company configuration;
- do not reset the data volume merely to obtain a clean provisioning state.

## 14. SSO deployments

When SSO is enabled:

1. configure the selected native Open WebUI OIDC/OAuth mechanism from `infrastructure/access/README.md`;
2. allow the enterprise identity flow to create/resolve the human user according to company policy;
3. map/assign the user to the intended Open WebUI groups;
4. keep Model/Assistant ACL provisioning exactly as described above;
5. test both an authorized and unauthorized enterprise identity.

SSO changes how a human identity enters Open WebUI; it does not remove Assistant/Profile authorization.

## 15. Completion evidence

Consume Hermes Profile → API route/model identity and company group logical IDs
from the protected operational state created from
`state/DEPLOYMENT-STATE.template.md`. Resolve Profile API-key **values** only
from protected secret storage.

After reconciliation, write the logical-group/runtime-UUID and
Profile/model/ACL mappings back to that same protected operational record.

Record, without secrets:

```text
Open WebUI version
admin bootstrap method
group IDs/names
employee identity method
Hermes Profile → exact connection URL
Hermes Profile → observed Open WebUI connection index/runtime handle
employee-visible Model IDs/display names
group → Model grants
EAO-managed Open WebUI native company Knowledge attachments: none
ordinary employee permission baseline
acceptance result
```

Do not record API keys, admin passwords, employee passwords, or bearer tokens.
