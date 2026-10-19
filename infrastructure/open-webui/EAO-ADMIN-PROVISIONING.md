# EAO Admin Open WebUI Provisioning

Status: repository capability artifact; requires an explicitly authorized target
and private configuration before use.

## 1. Preconditions

Read DEPLOY.md, AGENTS.md, state/PROJECT-PHASE.yaml,
config/capabilities.yaml, the active private company configuration, and
docs/ACCEPTANCE-TESTS.md. Provision only when
capabilities.eao_administrator_console.enabled is true.

The administrator surface is a normal Open WebUI resource backed by the
Hermes maintainer Profile. It is not a second portal and it is not a
connection to Hermes default/admin.

Required protected inputs:

    Open WebUI administrator bootstrap/session
    EAO Administrators logical/runtime group identity
    Hermes maintainer Profile API URL and unique API key
    configured WeKnora target Knowledge Base
    bounded maintainer WeKnora retrieval + manual-text create binding
    bounded Enterprise Web Research binding (web_search + web_fetch only)
    bounded ToolScout maintainer review binding
    MCP/control-plane registry authority for review-only inspection
    repository typed path status: BLOCKED — TYPED REPOSITORY CAPABILITY NOT RESOLVED
    scoped WeKnora contributor credential for Company Knowledge only
      full_access=false
      capabilities=ingest,retrieve
      explicit current Company Knowledge runtime ID allow-list

Never print, store, or commit the API key, bootstrap password, bearer token, or
forwarder credential.

## 2. Native Open WebUI resource

Use the selected Open WebUI release's native admin API/UI. Do not edit its
database directly and do not rely on CSS/UI hiding.

Create or reconcile exactly:

    Group: EAO Administrators
    Assistant/model id: maintainer
    Display name: EAO Admin
    Hermes URL: http://<trusted-hermes-host>:<port>/p/maintainer/v1

The exact URL/port must match the selected pinned release and private target.
The Profile API key is server-side only.

The native ACL record must grant read only to the resolved EAO Administrators
group:

    {
      "id": "maintainer",
      "base_model_id": null,
      "name": "EAO Admin",
      "access_grants": [
        {
          "principal_type": "group",
          "principal_id": "<EAO_ADMINISTRATORS_GROUP_ID>",
          "permission": "read"
        }
      ],
      "is_active": true
    }

Preserve unrelated Open WebUI resources. Do not grant anyone, wildcard,
All-Employees, Operations, Sales, Procurement, or other ordinary groups.

## 3. Hermes connection

Register one server-side OpenAI-compatible connection for the named
maintainer Profile. Use its unique Profile key and an explicit served-profile
allowlist. Keep the privileged default/admin Profile absent from all employee
Assistant connections.

The Profile's effective tools must be the currently resolved typed EAO
intake/review capability set only:

    resource classification
    Capability Reuse Pass
    Company Knowledge retrieval and bounded manual-text ingestion
    bounded external source inspection through enterprise-web-research
    Skill actual-source review
    ToolScout-first review through the maintainer review subset
    MCP/backend review without automatic exposure
    autonomous research/learning into Company Knowledge through create_knowledge_from_text

The Hermes maintainer Profile receives a scoped WeKnora contributor credential
limited to `retrieve` + `ingest` for the configured Company Knowledge Base and
exposes only `create_knowledge_from_text` as a mutation tool. It does not expose
knowledge delete/replace, file or URL ingestion, Knowledge Base lifecycle/admin,
or unrestricted cross-KB mutation. The server-side Open WebUI Knowledge Intake
Action remains available as a separate human-confirmed single-source path.

The repository read/search, CI/readiness, branch, and PR path is currently:

    BLOCKED — TYPED REPOSITORY CAPABILITY NOT RESOLVED

Do not expose or claim those repository operations at runtime. If a typed
binding is unavailable, leave that operation disabled/blocked. Do not
compensate with generic terminal, filesystem, Docker, browser, shell,
package-manager, or arbitrary HTTP access.

## 4. Bounded Knowledge Intake Action

Implementation:

    infrastructure/open-webui/eao_admin_knowledge_action.py

The Action reuses Open WebUI v0.11.4's server-side authenticated Action runtime.
It does not add a governance service, approval database, or durable replay log.

Provision the Action as a non-global, server-authorized EAO Administrator Action and
keep it active only when all protected inputs are resolved. Open WebUI v0.11.4 does
not provide an independent access-grant surface for Function/Action records, so do not
claim an Action-level ACL that the upstream runtime does not enforce. The Action may
be attached to both the `maintainer` (EAO Admin) and `operations` Assistant resources
so an administrator can approve intake without leaving an Operations conversation.
Every invocation must still re-check `EAO Administrators` membership server-side;
unauthorized users fail closed. This does not grant the Operations Hermes Profile any
mutation tool. The server-side-only environment is:

    EAIO_EAO_ADMIN_GROUP_ID
    EAIO_EAO_ADMIN_ASSISTANT_IDS=maintainer,operations
    EAIO_EAO_ADMIN_WEKNORA_BASE_URL
    EAIO_EAO_ADMIN_WEKNORA_API_KEY
    EAIO_EAO_ADMIN_KB_ID
    EAIO_EAO_ADMIN_KB_DISPLAY_NAME=Company Knowledge
    EAIO_EAO_ADMIN_HTTP_TIMEOUT_SECONDS=30

The Action must:

1. receive the current authenticated Open WebUI user context;
2. verify current membership in `EAO Administrators` server-side;
3. resolve exactly one source from the current owned chat branch: one owned file,
   one public HTTP(S) URL, or the exact parent user message as manual text;
4. reject local/private URL targets before handing a URL to WeKnora;
5. fingerprint the source and show source + fixed target in native confirmation;
6. after confirmation, re-check group membership and re-resolve the source;
7. abort if the source fingerprint changed;
8. invoke only the configured Company Knowledge create route and knowledge-detail readback;
9. never automatically retry a timeout, 5xx, or other ambiguous upstream result;
10. return only sanitized non-secret evidence.

The Action must never accept actor identity, group membership, target KB ID,
credential, or approval state from model text. It has no delete/replace/move,
KB lifecycle, batch, crawler, tenant/system admin, shell, filesystem, Docker, or
repository operation.

The contributor credential must be a dedicated WeKnora tenant API key with:

    full_access=false
    capabilities=[ingest,retrieve]
    knowledge_base_ids=[<CURRENT_COMPANY_KNOWLEDGE_RUNTIME_ID>]

The credential is server-side only, must not be stored in chat metadata, and
must not be placed in the maintainer Hermes Profile environment.

## 5. v1A typed operations

Resolved typed operations:

    classify_resource
    review_capability_reuse
    inspect_public_source_with_web_search_or_fetch
    review_skill_source
    review_tool_with_toolscout
    review_mcp_backend
    prepare_knowledge_review_recommendation
    knowledge_intake_create_one  # server-side Open WebUI Action only

The source-inspection binding exposes only enterprise-web-research web_search
and web_fetch. Raw Firecrawl, Obscura, CloakBrowser, authenticated browsing,
binary download and generic browser access remain unavailable.

The maintainer ToolScout binding exposes only advise_tool_use, query_registry,
detect_candidates, check_conflicts and doctor. ToolScout record_memory,
recall_memory and install/execute primitives are not exposed to maintainer.

The MCP/backend review operation is review-only. It may inspect the current MCP
control-plane authority but has no registration, exposure, install, or mutation
operation in v1A and therefore does not require a mutation-capable MCP binding.

Repository operations are not in the v1A runtime set:

    BLOCKED — TYPED REPOSITORY CAPABILITY NOT RESOLVED

EAO has bounded WeKnora write paths:

- the Maintainer Profile may create one explicit manual-text knowledge item
  through `create_knowledge_from_text` in the configured Company Knowledge;
- authenticated EAO Administrators may use the server-side Open WebUI Action to
  create one explicitly confirmed file, public URL, or manual-text source;
- approved department Assistant contexts may use the same server-side Action to
  create one low-risk External Reference / pending-verification / non-SOP item
  without default EAO Admin approval.

No path permits delete/replace, Knowledge Base administration, cross-KB write,
batch ingestion, crawler workflows, or automatic retry after an ambiguous
outcome.

Accepted Action write-route shape:

    POST /api/v1/knowledge-bases/{id}/knowledge/file
    POST /api/v1/knowledge-bases/{id}/knowledge/url
    POST /api/v1/knowledge-bases/{id}/knowledge/manual

Status is read through GET /api/v1/knowledge/{id}. The Action credential must
keep full_access=false and must not carry manage_kbs, manage_agents, manage_models, MCP admin,
tenant/system admin, platform, or runtime-management capabilities. It must not
expose tenant deletion, Knowledge Base deletion, embedding/reranker
administration, bulk deletion, or direct database writes.

Not exposed in v1A:

    run_shell
    execute
    write_file
    delete_file
    docker
    install_package
    install_skill
    install_tool
    reconcile_profile
    reconcile_mcp
    switch_profile

The dedicated contributor credential is not placed in maintainer and must be
retired/deactivated through the supported WeKnora credential-management path
when it is Action-only.

## 6. Direct acceptance probes

For the enabled target, test through the actual Open WebUI resource and backend:

    authorized EAO administrator → maintainer visible/use → PASS
    ordinary employee → /api/v1/models excludes maintainer → PASS
    Operations employee → direct maintainer request denied → PASS
    wrong group → model/resource request denied → PASS
    maintainer credential → default/admin route denied → PASS
    maintainer effective tools → no generic shell/filesystem/Docker/browser → PASS
    missing/forged actor context → approval denied → PASS
    changed source after confirmation → Action denied → PASS

A successful provisioning API response or hidden UI item is not acceptance. Record
the actual identifiers and results in deployment state without secrets.

## 7. Target gate

This file does not authorize provisioning on armor@MacStudio.local or any
other real host. Re-read state/PROJECT-PHASE.yaml and obtain the separate
explicit real-deployment request before mutating the target.
