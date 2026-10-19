# WeKnora Machine Provisioning Contract

This playbook turns the Enterprise AI Office company configuration into a reconciled WeKnora runtime without requiring an operator to click through the WeKnora UI.

For the blueprint/reference path, the current WeKnora qualification/reference identity is recorded in `config/validated-stack.yaml` and acquired/verified through `DEPLOY.md §4.1–4.2`. For a certified Distribution customer lifecycle task, the selected certified Release Manifest is the exact WeKnora software authority.

Use this provisioning contract only after the applicable lane has acquired and verified the exact selected runtime. Never use the ARMOR/reference WeKnora version to fill a missing customer Release fact. If the selected certified release differs from the reference baseline, verify affected routes, payloads, API-key capability semantics, and Knowledge Base scoping against that exact release before mutation.

This file is an execution contract, not a second WeKnora implementation. Prefer WeKnora's supported REST API and official MCP server. Do not write directly to its database.

### Current reference vs historical API examples (2026-10-18)

The **current blueprint/reference identity** in `config/validated-stack.yaml` is **WeKnora v0.8.3** (source commit `3e22822c1d2397be730c458c7539d0eb8c113a24`). The v0.8.0 labels, tag, examples and notes below describe the **original version-specific qualification**, not a directive to downgrade the live v0.8.3 reference. For any new installation verify routes, payloads and credential scoping against its actual selected release (or the immutable Distribution Release Manifest), not these historical labels.

On a separately authorized **Sunylive Ubuntu v0.8.3** runtime, the EAO_TEST / SYNTHETIC technical acceptance created isolated temporary RAG and Wiki Knowledge Bases, parsed a generated searchable PDF, completed embedding and hybrid search with source text plus page-1 PDF locators, performed Wiki create/read/versioned-update/search, and answered grounded and unknown questions through Hermes and Open WebUI. The temporary Wiki KB required `indexing_strategy.wiki_enabled=true`; temporary KBs are intentionally absent from the ordinary `list_knowledge_bases` listing, so retrieve them only via their explicitly authorized KB ID during a scoped test. Retrieval-only scoped test credentials, temporary KB records and source files were deleted afterward. **Technical acceptance is not evidence about the quality of real customer documents**, and does not authorize importing another company's data.


## 1. Completion contract

Provisioning is complete only when the deployment agent can prove this chain:

```text
protected WeKnora owner/admin identity
→ reconcile required model(s)
→ reconcile company-declared Knowledge Base(s)
→ ingest a non-sensitive seed document
→ wait for parsing/indexing to complete
→ retrieve the known seed fact with source evidence
→ create Profile-specific read-only retrieval credential(s)
→ connect Hermes through the supported WeKnora MCP server
→ retrieve the same fact from the intended Hermes Profile
→ prove the runtime retrieval credential cannot mutate WeKnora
→ record runtime IDs and acceptance evidence without recording secrets
```

Service health alone is not completion.

## 2. Inputs

Resolve these inputs before mutation.

From the active company configuration:

```text
company-defined Knowledge Bases
Profile → Knowledge Base mappings
selected WeKnora embedding source/provider/model/dimension
models.weknora.embedding_credential_ref
optional rerank source/provider/model/credential_ref, only when enabled
core_provisioning.weknora.owner_identity
core_provisioning.weknora.intended_workspace_name
core_provisioning.weknora.runtime_secret_refs
core_network.weknora.api_base_url_for_hermes
core_network.weknora.employee_exposed_directly
```

The `owner_identity.password_ref`, each `runtime_secret_refs.*` value, and
each configured model-provider `*_credential_ref` are symbolic references
only. Resolve their secret values from protected storage using the corresponding
`secret_refs` metadata; never place the values in company YAML.

For a remote WeKnora model that requires an API key, the selected role's
credential ref must resolve to `class: model-provider-credentials` with the
native binding `WeKnora model credential field api_key`. A local or
explicitly keyless model may use a null credential ref; do not invent a remote
credential for it.

For the validated v0.8.0 standard runtime, the native startup bindings are:

```text
runtime_secret_refs.db_password    → DB_PASSWORD
runtime_secret_refs.redis_password → REDIS_PASSWORD
runtime_secret_refs.jwt_secret     → JWT_SECRET
```

From protected deployment input/secret storage:

```text
secret value referenced by owner_identity.password_ref when password auth is selected
secret values referenced by runtime_secret_refs.* for the started runtime
selected authentication policy when the deployment is not local self-serve
secret value referenced by each required WeKnora model-role credential ref
provider-specific endpoint/config only when the selected provider requires it
protected destination for generated Hermes retrieval keys
```

The owner email/password and temporary JWT are provisioning credentials. They are not Hermes runtime credentials and must not be copied into a Profile `.env`.

`WEKNORA_BASE_URL` and `WEKNORA_API_KEY` are real environment variables consumed by the official WeKnora MCP server. Other shell variable names shown in this document are local orchestration conveniences only; WeKnora does not read them unless upstream documentation explicitly says so.

The WeKnora API base URL used by Hermes/MCP is non-secret desired state from
`core_network.weknora.api_base_url_for_hermes`. Do not infer it from the
reference demo URL. The reusable baseline requires
`employee_exposed_directly: false`; any different exposure requires explicit
deployment authorization and security review.

If a required network route, provider, model, credential, or target Knowledge Base definition is unresolved, report:

```text
BLOCKED — REQUIRED INPUT: <specific item>
```

Do not silently choose another provider or invent a company knowledge boundary.

## 3. Pinned v0.8.0 API surface used by this contract

The validated v0.8.0 source exposes the following supported routes under `/api/v1`:

```text
Authentication
GET  /auth/config
POST /auth/register
POST /auth/login
GET  /auth/me
GET  /tenants

Models
GET  /models/providers
GET  /models
POST /models
GET  /models/:id
PUT  /models/:id
PUT  /models/:id/credentials
DELETE /models/:id/credentials/:field

Knowledge Bases
GET  /knowledge-bases
POST /knowledge-bases
GET  /knowledge-bases/:id
PUT  /knowledge-bases/:id
POST /knowledge-bases/:id/hybrid-search

Knowledge
POST /knowledge-bases/:id/knowledge/file
POST /knowledge-bases/:id/knowledge/url
POST /knowledge-bases/:id/knowledge/manual
GET  /knowledge-bases/:id/knowledge
GET  /knowledge/:id
POST /knowledge/:id/reparse

Tenant API keys
GET    /tenants/:id/api-keys
POST   /tenants/:id/api-keys
PUT    /tenants/:id/api-keys/:key_id
DELETE /tenants/:id/api-keys/:key_id
```

For new retrieval integrations use `POST /knowledge-bases/:id/hybrid-search`; the legacy GET-with-body compatibility path is not the Enterprise AI Office default.

### 3.1 Pinned API-route provenance

The API surface above was verified against the validated WeKnora source commit
recorded in `config/validated-stack.yaml`:

```text
Tencent/WeKnora
commit: 1edcd54b43606d9079bb36650efe3f68707a79ea
tag: v0.8.0
```

Source files used for route verification:

```text
internal/router/router.go
internal/router/routes_auth_tenant.go
internal/router/routes_knowledge.go
internal/router/routes_infra.go
internal/application/service/tenant_api_key.go
internal/application/repository/tenant_api_key.go
internal/types/tenant_api_key.go
```

At that commit:

- `router.go` mounts the protected API group at `/api/v1`;
- `routes_auth_tenant.go` defines authentication, tenant discovery, and
  tenant API-key management;
- `routes_knowledge.go` defines Knowledge Base, ingestion, retrieval,
  and knowledge-item routes;
- `routes_infra.go` defines model/provider routes and their role/capability
  guards;
- `tenant_api_key.go` service/repository/type files define runtime API-key
  identity semantics: `name` is not unique, only the key hash is unique, and
  tenant key listing filters out revoked keys before ordering active rows.

Therefore the deterministic EAO retrieval-key name is a reconciliation key, not
a uniqueness guarantee. Never choose the first/newest active row when multiple
active rows share that name.

These paths are a version-specific provisioning contract, not a timeless
WeKnora API promise. On upgrade, re-read the selected commit's route files,
re-check API-key capability/KB scoping, and re-run the focused provisioning
acceptance before inheriting this contract.

## 4. Authenticate for provisioning

### 4.1 Check the deployed API

Confirm the WeKnora application and required internal services are healthy using the selected upstream deployment and `infrastructure/weknora/README.md`.

Set a local orchestration variable to the API-v1 root, for example:

```bash
BASE='http://127.0.0.1:18080/api/v1'
```

The exact host/port belongs to the deployment.

### 4.2 Resolve the authentication/bootstrap policy

First read the deployed server's public authentication policy:

```http
GET <BASE>/auth/config
```

For the validated v0.8.0 release this returns, among other fields:

```json
{
  "registration_mode": "self_serve | invite_only",
  "complex_password_enabled": false
}
```

Do not change this policy merely to simplify provisioning.

The upstream v0.8.0 defaults are `self_serve` registration and
`create_personal` tenant provisioning unless the deployment deliberately
changes them. However, the effective deployed policy is authoritative.

Use this decision path:

```text
existing authorized owner/admin identity
→ log in; do not create a duplicate account

fresh deployment + registration_mode=self_serve
+ explicitly authorized protected bootstrap identity/secret
→ POST /auth/register
→ inspect returned/active tenant membership
→ require intended workspace + Owner authority before continuing

registration_mode=invite_only
→ use the selected invitation/system-admin/enterprise-identity bootstrap path
→ do not flip the server to self_serve just for automation

registration produces a tenantless identity or no intended Owner workspace
→ resolve the selected tenant policy / invitation / workspace creation authority
→ BLOCKED if that real business/identity choice is unavailable
```

A local self-serve bootstrap request is:

```http
POST <BASE>/auth/register
Content-Type: application/json

{
  "email": "<AUTHORIZED_OWNER_EMAIL_FROM_PROTECTED_INPUT>",
  "password": "<OWNER_PASSWORD_FROM_PROTECTED_SECRET_INPUT>",
  "username": "<AUTHORIZED_OWNER_DISPLAY_NAME>"
}
```

The exact request body must follow the pinned release's auth schema and active
password-complexity policy. The bootstrap email/display identity is private
deployment configuration; the password is a secret. Neither belongs in the
public repository.

The v0.8.0 `/auth/auto-setup` path is Lite-edition-specific. Do not use it as
the generic server bootstrap path.

### 4.3 Obtain an Owner/admin bearer token

Use the authorized WeKnora owner/admin account resolved above:

```http
POST <BASE>/auth/login
Content-Type: application/json

{
  "email": "<OWNER_EMAIL_FROM_PROTECTED_INPUT>",
  "password": "<OWNER_PASSWORD_FROM_PROTECTED_INPUT>"
}
```

Capture the returned bearer `token` in process memory/protected temporary
state and use:

```text
Authorization: Bearer <OWNER_TOKEN>
```

for provisioning calls that require human/Owner authority, especially API-key
management.

Do not print the token, commit it, or persist it in Hermes.

### 4.4 Resolve the target tenant/workspace

Use the tenant returned by login and/or:

```http
GET <BASE>/tenants
Authorization: Bearer <OWNER_TOKEN>
```

A dedicated company WeKnora deployment normally has one intended active workspace.

Do not guess when the owner belongs to multiple plausible workspaces. Resolve the intended tenant from protected deployment state/company-specific configuration or report:

```text
BLOCKED — REQUIRED INPUT: target WeKnora workspace is ambiguous
```

Record the resulting runtime tenant ID in deployment state. Do not put it into generic company templates as a permanent cross-deployment ID.

## 5. Reconcile model configuration

The public company example intentionally declares model intent rather than hard-coding a provider endpoint or runtime model UUID.

### 5.1 Resolve the selected provider against upstream

For each required WeKnora model role, query the installed release rather than maintaining a second provider catalog:

```http
GET <BASE>/models/providers?model_type=embedding
Authorization: Bearer <OWNER_TOKEN>
```

Use the selected model `source` and provider from company configuration. In
the validated v0.8.0 API, model creation requires `source` explicitly; the
deployment agent must not infer `local` versus `remote` from a model name,
provider string, or the ARMOR reference runtime.

If the provider exposes an upstream default URL, use it unless protected company
configuration deliberately overrides it. A custom/generic provider may require
an explicit approved base URL.

### 5.1.1 Host-native provider endpoints from Docker

When WeKnora runs in Docker but the selected provider/gateway runs on the host,
do not use `localhost` or `127.0.0.1` as the WeKnora model base URL. Inside
the container those addresses refer to the WeKnora container itself.

On the validated Apple Silicon macOS Docker path use:

```text
http://host.docker.internal:<port>
```

and prove reachability from inside the actual `WeKnora-app` container before
saving the model configuration.

If WeKnora SSRF validation rejects that trusted host, configure
`SSRF_WHITELIST_EXTRA` in the WeKnora runtime environment consumed by Docker
Compose and recreate the affected service. A host OS/global environment setting
that was not present when Compose rendered/created the container is not evidence
that the container received the value.

Whitelist the narrow trusted hostname/IP/CIDR actually required. Do not disable
SSRF validation broadly.

Never substitute another provider merely because the configured provider is unavailable.

### 5.2 Required baseline model

The baseline employee retrieval path requires the configured embedding model.

Create/update other roles only when the selected WeKnora features actually require them, for example:

```text
Rerank      only when models.weknora.rerank.enabled == true
KnowledgeQA only when a selected WeKnora feature needs a chat/summary model
VLLM/ASR    only for explicitly enabled multimodal/audio behavior
```

Do not install optional local models or extra model infrastructure for completeness.

### 5.3 Idempotent model reconciliation

For each required model:

1. `GET /models`;
2. prefer a previously recorded runtime model ID when it still resolves correctly;
3. otherwise match the intended model by model type + configured upstream model name + selected source + provider when applicable;
4. if exactly one matching model exists, adopt it;
5. if none exists, create it;
6. if multiple plausible matches exist, stop with `BLOCKED — AMBIGUOUS STATE` rather than binding a Knowledge Base arbitrarily;
7. update only company-managed drift and preserve unrelated approved models.

A remote embedding model uses the upstream-native shape, for example:

```json
{
  "name": "<CONFIGURED_MODEL_ID>",
  "type": "Embedding",
  "source": "remote",
  "description": "Enterprise AI Office managed embedding model",
  "parameters": {
    "base_url": "<SELECTED_PROVIDER_ENDPOINT>",
    "api_key": "<PROTECTED_PROVIDER_CREDENTIAL>",
    "provider": "<CONFIGURED_PROVIDER>",
    "embedding_parameters": {
      "dimension": 1024,
      "truncate_prompt_tokens": 0
    }
  }
}
```

`1024` above is only an API-shape example. The deployment must use the verified dimension from the selected model, never copy that example value blindly.

For a remote model whose configured credential ref is non-null, resolve that
ref only from protected storage and bind it to WeKnora's model credential field
`api_key`. The pinned v0.8.0 surface supports the credential subresource:

```http
PUT <BASE>/models/<MODEL_ID>/credentials
Authorization: Bearer <OWNER_TOKEN>
Content-Type: application/json

{
  "api_key": "<PROTECTED_PROVIDER_CREDENTIAL>"
}
```

A fresh create request may also carry `parameters.api_key` because the pinned
create schema accepts it, but normal reconciliation/rotation should prefer the
dedicated credential subresource rather than mixing secret replacement into
ordinary model-field updates.

WeKnora masks/omits stored provider secrets in read responses. Do not overwrite
a valid stored secret with a masked/empty value during reconciliation. Update
the secret only when the active protected deployment input intentionally
provides a replacement.

Record the resulting runtime model ID, provider, model name, source, verified
embedding dimension, symbolic credential ref name (when any), and non-secret
native binding. Do not record the provider API key.

## 6. Reconcile Knowledge Bases

Company configuration uses logical Knowledge Base identifiers such as `company-general`. WeKnora generates its own runtime UUIDs. Maintain a deployment-state mapping instead of hard-coding runtime UUIDs into the generic repository.

For every company-declared Knowledge Base:

1. if deployment state contains a logical-ID → runtime-ID mapping, `GET /knowledge-bases/:id` and validate it;
2. if the mapping is absent/stale, `GET /knowledge-bases` and exact-match the intended company-defined name;
3. exactly one match: adopt it and record the mapping;
4. no match: create it;
5. multiple plausible matches: stop with `BLOCKED — AMBIGUOUS STATE`;
6. reconcile only fields controlled by active company configuration;
7. preserve unrelated Knowledge Bases and optional upstream settings not owned by this deployment contract.

A minimal document Knowledge Base can be created with the selected embedding model and upstream defaults, for example:

```json
{
  "name": "<knowledge.knowledge_bases[].name>",
  "description": "<knowledge.knowledge_bases[].description>",
  "type": "document",
  "is_temporary": false,
  "embedding_model_id": "<RESOLVED_EMBEDDING_MODEL_RUNTIME_ID>"
}
```

The `name` and `description` fields above are rendered from the active
company Knowledge Base entry. `Company Knowledge` is only the reusable
example's current display name; it is not a WeKnora-global fixed object name.

Do not add a dedicated vector database, reranker, graph extractor, VLM, ASR, external object store, or custom parser unless active company configuration/requirements justify it.

### Embedding-model drift

Treat changing the embedding model of a populated Knowledge Base as a migration, not an ordinary idempotent update.

If an existing populated Knowledge Base is bound to a different embedding model/dimension than the requested target:

```text
BLOCKED — MIGRATION REQUIRED
```

until an explicit reindex/migration plan and recovery point are approved. Do not silently invalidate existing retrieval data.

## 7. Ingest and wait for a seed document

Before connecting Hermes, validate WeKnora itself with a small non-sensitive source containing a fact that cannot be guessed accidentally.

Prefer an approved company seed document when one is supplied. Otherwise generate a harmless synthetic validation file in protected temporary workspace, for example:

```text
Enterprise AI Office WeKnora provisioning validation.
Validation marker: EAO-WEKNORA-<UNIQUE_NON_SECRET_MARKER>
```

Upload through the supported file-ingestion API so the test exercises source-file storage and parsing:

```bash
curl -fsS \
  -H "Authorization: Bearer $OWNER_TOKEN" \
  -F 'file=@/protected/tmp/eao-weknora-seed.txt' \
  "$BASE/knowledge-bases/$KB_ID/knowledge/file"
```

Capture the returned knowledge ID.

The v0.8.0 parser status is asynchronous. Poll:

```http
GET <BASE>/knowledge/<KNOWLEDGE_ID>
Authorization: Bearer <OWNER_TOKEN>
```

until `parse_status` reaches a terminal state.

Successful terminal state:

```text
completed
```

Non-terminal states include:

```text
pending
processing
finalizing
```

Failure terminal states include:

```text
failed
cancelled
```

Use a bounded polling deadline. On failure, capture the non-secret error/status evidence and stop; do not loop forever or declare Core Ready.

For repeat runs, inspect existing knowledge first and avoid blindly creating duplicate validation documents. Reuse an existing deployment-owned seed only when its identity/content is known. Otherwise use a new unique harmless marker and clean it up with the provisioning identity after acceptance if company policy does not want validation material retained.

## 8. Validate hybrid retrieval and source evidence

After parsing completes, query the target Knowledge Base:

```http
POST <BASE>/knowledge-bases/<KB_ID>/hybrid-search
Authorization: Bearer <OWNER_TOKEN>
Content-Type: application/json

{
  "query_text": "What is the WeKnora provisioning validation marker?",
  "match_count": 10
}
```

PASS requires:

```text
known marker/fact is present in a relevant result
source fields identify the seed knowledge/file in human-readable form
result belongs to the intended Knowledge Base
```

Typical v0.8.0 result evidence includes `knowledge_title`, `knowledge_filename`, `knowledge_source`, and `knowledge_id`.

Do not proceed to Hermes merely because the document upload endpoint returned success.

## 9. Create least-privilege Hermes retrieval credentials

The v0.8.0 tenant API-key model supports capability and Knowledge Base scoping.

For each employee-facing Hermes Profile that needs company knowledge, create or reconcile a distinct runtime retrieval key whose scope equals that Profile's configured Knowledge Base set.

Baseline `general` payload:

```http
POST <BASE>/tenants/<TENANT_ID>/api-keys
Authorization: Bearer <OWNER_TOKEN>
Content-Type: application/json

{
  "name": "enterprise-ai-office-hermes-<PROFILE_ID>",
  "full_access": false,
  "knowledge_base_ids": ["<PROFILE_ALLOWED_RUNTIME_KB_ID>", "..."],
  "capabilities": ["retrieve"]
}
```

Critical rules:

- `full_access` must be `false` for normal employee retrieval Profiles;
- `capabilities` should contain only `retrieve` for the baseline knowledge bridge;
- `knowledge_base_ids` must be the explicit non-empty runtime allow-list for that Profile;
- an empty Knowledge Base list is not the least-privilege baseline because it does not express the intended KB boundary;
- do not share one broad retrieval key across Profiles with different knowledge scopes;
- for a fresh deployment with no recorded key identity, use the stable default
  name `enterprise-ai-office-hermes-<profile-id>`;
- for an existing deployment, prefer the protected operational state's recorded
  key record ID/name when it still resolves to the intended Profile scope; do
  not rename a valid adopted key merely to match the default naming convention;
- keep the returned plaintext token only in protected secret storage/Profile `.env`;
- record key ID/name/scope metadata, never the token value.

### Idempotent key reconciliation

Before creating a key, first validate any key record ID/name already recorded
for that Profile in protected operational state.

Then list the tenant's **active** API keys through the supported API and evaluate
the deterministic deployment-managed name
`enterprise-ai-office-hermes-<profile-id>`. In pinned v0.8.0, revoked rows are
already excluded by the list implementation; do not re-introduce revoked rows
as identity candidates.

Apply this fail-closed state machine:

1. if protected state records a key ID that still resolves to the intended
   Profile name/scope, treat that ID as the intended object identity;
2. still check for any **additional active** keys with the same deterministic
   EAO-managed name;
3. if more than one active key shares that name, stop with
   `BLOCKED — AMBIGUOUS STATE: duplicate active WeKnora retrieval-key name`;
4. if no active key with that name exists and no valid recorded identity exists,
   create one;
5. if exactly one active key with that name exists, validate
   `full_access=false`, the exact normalized Knowledge Base ID set, and the
   exact normalized capability set expected for the Profile;
6. if that single key has the correct scope and its plaintext token is still
   available in protected secret storage, reuse it;
7. if metadata drift exists and the stored token is available, use the
   supported update route rather than creating another same-name key;
8. if the intended key exists but its plaintext token has been lost, do not try
   to recover a secret from masked/list responses. Rotate it in a controlled
   sequence: create the replacement, update and validate Hermes, revoke the old
   key, then re-list and prove only one active deterministic-name key remains.

Do not pick the first/newest result merely because pinned WeKnora orders active
keys by `created_at DESC`. Do not treat matching display name alone as proof of
scope or ownership.

After reconciliation, record the resolved active key ID/name/scope and the
uniqueness check result in protected operational state. Avoid leaving orphaned
broad credentials.

## 10. Prove the retrieval credential fails closed

Before placing the key into Hermes, test the runtime credential directly.

Allowed operation:

```text
POST /knowledge-bases/<ALLOWED_KB_ID>/hybrid-search → PASS
```

Denied operation:

```text
attempt a harmless write endpoint with the runtime key
→ authorization denied
→ no resource created/modified
```

For example, the retrieval-only key must not be able to create a Knowledge Base or ingest/update/delete company knowledge.

When another Knowledge Base exists outside the Profile's configured allow-list, also verify retrieval against that KB fails. If no second KB exists, record the cross-KB probe as N/A and preserve evidence that the key's `knowledge_base_ids` allow-list is explicit and non-empty.

A Hermes MCP tool whitelist is defense in depth; it does not replace this backend credential test.

## 11. Connect the official WeKnora MCP server to Hermes

The validated WeKnora release includes the official MCP server. It consumes:

```text
WEKNORA_BASE_URL
WEKNORA_API_KEY
```

The existing Enterprise AI Office Hermes Profile templates already wire these values and expose only approved read-only tools.

For reproducibility, the baseline may run the MCP server from the same pinned WeKnora v0.8.0 checkout used by the deployment. Do not silently point the Profile at a floating upstream checkout.

Populate each Profile's protected `.env`:

```text
WEKNORA_BASE_URL=<DEPLOYED_WEKNORA_API_V1_URL>
WEKNORA_API_KEY=<PROFILE_SPECIFIC_RETRIEVE_ONLY_KEY>
```

Use the Profile's existing config template, for example `infrastructure/hermes/general.config.example.yaml`, whose baseline allow-list contains read-only WeKnora tools such as:

```text
list_knowledge_bases
get_knowledge_base
hybrid_search
list_knowledge
get_knowledge
list_chunks
```

Do not expose the MCP server's write/model/admin tools to a normal employee Profile merely because upstream implements them.

Restart/reload Hermes using the supported selected Hermes procedure, then inspect the effective Profile toolset rather than assuming the template was applied.

## 11A. Enable native Wiki without replacing RAG

WeKnora v0.8.0 can keep `vector_enabled=true`, `keyword_enabled=true`, and
`wiki_enabled=true` in the same document Knowledge Base. Do not create a second
Wiki product merely because a deployment needs reusable Wiki knowledge.

For an existing production `Company Knowledge` KB with content, the frontend
may intentionally lock indexing-strategy changes. Do **not** clear or recreate
the KB just to enable Wiki. Use the repository bootstrap helper through the
normal Owner API path:

```bash
cd <EAO_REPO>
python3 scripts/weknora-enable-company-wiki.py
```

The helper prompts for the WeKnora Owner email/password locally with `getpass`,
changes only `indexing_strategy.wiki_enabled`, preserves the existing
vector/keyword RAG strategy, creates/reuses one Company-Knowledge-only
`ingest+retrieve` service key, writes the one-time key value to the protected
local secret file, and verifies both Wiki GET and hybrid-search.

Initial activation intentionally does **not** backfill existing documents into
Wiki pages. Backfill is a separate governed decision.

Hermes Wiki access uses `infrastructure/weknora/wiki_mcp.py`, not raw upstream
Wiki mutation tools. The deployment binds the same protected Wiki service key
behind per-Profile adapter policies:

```text
General / Operations / Sales / Procurement / Finance / Management
→ wiki_search, wiki_read_page, wiki_index_view, knowledge_search
→ `knowledge_search` is read-only and requires an exact document title/ID scope
→ mutation mode: none

Maintainer
→ the same read tools + create + version-update + append
→ mutation mode: full
```

No EAO Profile receives Wiki delete, move, revert, folder mutation, KB
lifecycle, or cross-KB mutation from this adapter. Updates use WeKnora page
versions; `409 / CONFLICT` is returned to the Agent and must not be blindly
auto-retried.

The department reconciler inherits the General Wiki binding as read-only for
new specialist Profiles, so a newly created department does not need a second
manual Wiki configuration step.

## 12. End-to-end Hermes acceptance

From the intended employee-facing Profile, ask for the seed marker/fact.

PASS requires:

```text
Profile reaches the intended WeKnora Knowledge Base
same known fact/marker is returned
human-readable source/document context is available
no unauthorized Knowledge Base is exposed
no WeKnora write/admin tool appears in the effective normal Profile toolset
```

Then run the relevant Part A checks in `docs/ACCEPTANCE-TESTS.md` through the real Open WebUI employee client.

Direct API/MCP success does not replace employee-client acceptance.

## 13. Reconciliation rules

Every rerun follows these rules:

```text
read current state first
→ match/adopt existing intended resources
→ create only missing resources
→ update only owned drift
→ preserve unrelated resources
→ never delete merely because a resource is absent from an example
→ never write the database directly
→ never copy runtime IDs from a reference deployment
→ never replace protected secrets with masked values
```

Destructive cleanup, embedding-model migration, tenant deletion, or broad credential revocation is not part of ordinary idempotent provisioning.

If current runtime state conflicts with company intent in a way that cannot be resolved safely, stop with a specific blocker rather than forcing convergence.

## 14. Deployment-state record

Write these values into the deployment's protected operational copy created
from `state/DEPLOYMENT-STATE.template.md`. This is the handoff consumed by
Hermes provisioning; keep real runtime mappings in protected operational storage.

Record at least:

```text
WeKnora version + commit
effective auth registration mode + bootstrap method (non-secret)
API/admin access boundary
runtime tenant/workspace ID
logical KB ID → runtime KB ID mapping
KB purpose/type/embedding-model binding
embedding provider/model/dimension
optional rerank state
seed-ingestion result
hybrid-retrieval/source-evidence result
for each Hermes Profile:
  retrieval key record ID/name (not token)
  protected retrieval-token reference name (not token value)
  capability set
  allowed runtime KB IDs
  MCP implementation/version/path
  credential-denial result
  Hermes retrieval result
```

Do not record:

```text
owner password
JWT/refresh token
model-provider API key
WeKnora API-key plaintext token
```

## 15. Acceptance gate

WeKnora provisioning passes only when all applicable checks below are true:

```text
[ ] exact selected WeKnora version/commit recorded
[ ] required services healthy and internal dependencies privately exposed
[ ] effective auth registration policy inspected
[ ] fresh-owner bootstrap used only when permitted by the deployed auth policy
[ ] intended workspace + Owner authority confirmed
[ ] owner/admin provisioning authentication succeeds
[ ] target tenant/workspace unambiguous
[ ] required provider/model reconciled without duplicate creation
[ ] verified embedding dimension recorded
[ ] only configured Knowledge Bases reconciled
[ ] logical → runtime KB mapping recorded
[ ] seed document reaches parse_status=completed
[ ] hybrid retrieval returns the known fact
[ ] source evidence identifies the seed source
[ ] each knowledge-enabled Hermes Profile has a distinct retrieve-only key
[ ] each runtime key has an explicit non-empty KB allow-list
[ ] runtime key can retrieve allowed knowledge
[ ] runtime key cannot perform a WeKnora write/admin operation
[ ] cross-KB denial passes when another out-of-scope KB exists
[ ] Hermes MCP uses the supported pinned WeKnora server/path
[ ] Hermes effective normal Profile toolset is read-only as configured
[ ] Hermes retrieves the same seed fact/source
[ ] no provisioning/runtime secret is committed or exposed to employee browser
[ ] actual evidence recorded in deployment state
```

Only then continue to the remaining Core Ready employee-client acceptance.

## EAO Admin Knowledge surface

The accepted EAO Admin surface is review/recommendation plus a narrow
single-source Knowledge Intake Action. The maintainer Hermes Profile remains
read-only; the write credential belongs only to the server-side Open WebUI
Action.

Create a dedicated tenant API key with `full_access=false`, capabilities
`ingest` + `retrieve`, and an explicit allow-list containing only the resolved
Company Knowledge runtime ID. The Action may call only the file/URL/manual
create routes plus knowledge detail readback. It receives no `manage_kbs` or
other tenant/system administration capability. Do not add a ledger/database or
patch WeKnora/Open WebUI for this path; ambiguous write outcomes are not retried
automatically.
