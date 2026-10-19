# Hermes Agent Deployment Adapter

Hermes Agent is the primary Agent runtime for Enterprise AI Office.

For the current blueprint/reference maintenance path, Hermes uses the rolling-validation policy defined in `config/validated-stack.yaml` and `DEPLOY.md §4.1`. EAO does not permanently pin the reference-maintenance path to one Hermes version. Each reference/maintainer maintenance or qualification transaction resolves one exact upstream candidate commit, uses it consistently for installation and validation, records the resulting runtime identity, and preserves rollback evidence.

A certified Distribution customer install does not use this candidate-discovery rule. It consumes the exact Hermes version and commit declared by the selected certified Release Manifest.

For deployment execution, follow `DEPLOY.md`, the active company configuration, and `config/capabilities.yaml` first.

For deterministic Core reconciliation of the default/admin control plane and
baseline `general` employee Profile, use
[`PROVISIONING.md`](PROVISIONING.md). It uses upstream Hermes Profile/Gateway
capabilities and the checked-in EAO templates; it is not a second Hermes
implementation.

## Baseline configuration artifacts

For the validated core path:

```text
infrastructure/hermes/
├── default.config.example.yaml
├── default.env.example
├── general.config.example.yaml
├── general.env.example
├── operations-routing.example.yaml
├── maintainer-routing.example.yaml
├── maintainer.env.example
├── specialist.config.example.yaml
├── specialist.env.example
└── features/
    └── README.md
```

The first four artifacts encode the baseline:

- default/admin as privileged control plane;
- explicit served-Profile allowlisting;
- `general` as baseline employee Profile;
- distinct Profile API credentials;
- baseline `general` long-term memory disabled; department Profiles opt in only after acceptance;
- WeKnora MCP integration;
- API tool exposure restricted to the approved read-only WeKnora surface.

The specialist templates are generic starting points only when company configuration enables a real specialist Profile. They are not a list of Profiles to provision.
The checked-in operations-routing example records the profile-local settings
required for the existing Operations Profile to coexist with the shared Hermes
multiplex gateway; it contains no credentials.

The maintainer routing/env examples are conditional EAO Admin v1A artifacts.
They bind read-only WeKnora retrieval, Enterprise Web Research web_search/web_fetch
and the ToolScout review-only subset. They intentionally do not contain or expose
the WeKnora contributor credential used by the Open WebUI approval Action.

`features/README.md` covers the optional native Hermes Kanban, Cron, and messaging capabilities selected through the capability registry.

## Default posture

Validated macOS reference:

```text
default/admin  → privileged control plane
general        → baseline employee Assistant
```

The default/admin Profile is never an ordinary employee Assistant.

Specialist Profiles are opt-in. For each enabled specialist, define the purpose, SOUL, employee groups, Knowledge Base scope, tools, credentials, model policy, memory policy, and risk boundary before exposing it.

## Multi-Profile API

Use the supported Hermes Profile routing/multiplex mechanism for the selected version.

For every employee-facing Profile:

- use a unique API credential;
- serve only explicitly approved Profiles where allowlisting is supported;
- keep default/admin out of the employee client;
- keep the API on the smallest trusted network boundary that still supports the selected client.

In the validated Hermes reference, the default Profile owns the port-binding API server and named employee routes use `/p/<profile>/...`; each named Profile keeps its own API key secret scope.

When multiple employee Profiles are enabled, run the pairwise credential/access tests in `docs/ACCEPTANCE-TESTS.md`.

## Knowledge bridge

Register WeKnora through supported MCP/API configuration.

The baseline `general` template launches the selected WeKnora MCP server over stdio and uses a `tools.include` whitelist so the employee API surface receives only approved read-only retrieval operations.

Use distinct MCP server names/configuration where the selected Hermes multiplex implementation requires Profile-scoped registration.

Do not couple ordinary knowledge retrieval to WeKnora's internal database schema.

## Skills

Use upstream bundled Skills where appropriate and company-owned Skills through supported external Skill directories.

Before exposing a third-party Skill in production, apply [`../../docs/SKILL-ADMISSION.md`](../../docs/SKILL-ADMISSION.md). Evaluate actual runtime primitives rather than the Skill author's advertised Agent label, and prefer direct use before thin adaptation or authorized backend delegation.

Authoritative company facts belong in WeKnora rather than SOUL or Skill prose.

EAO runtime adaptations that are required by validated Hermes behavior live under
[infrastructure/hermes/runtime-patches](runtime-patches/README.md). The current
Profile-scoped Skill mutation lock prevents concurrent Profile-local Skill
refinements from silently overwriting one another. Reapply and revalidate the
patch after a Hermes upgrade; do not force it across source drift.

The profile-bound Skill lookup adapter is a separate version-checked runtime patch.
It is required for controlled foreground repair of a Profile-linked repository
Skill through the native `skill_manage` tool; details and the isolated acceptance
command are in the same runtime-patches README. Business Profiles still cannot
mutate unbound Skills, external references, or any shared Skill outside the
approved source-repair root.


Do not copy all shared Skills into every Profile merely because they exist.

## Tools and privileged technical roles

Normal employee Profiles default to least privilege.

Do not grant arbitrary terminal, filesystem write, Docker/system administration, GitHub administration, raw credentials, or coding-agent delegation unless the role's actual work requires them.

When privileged Codex/Claude Code coding-agent delegation is enabled, follow `infrastructure/coding-agents/README.md` and define explicit repository/workspace plus credential boundaries. Profile-local Hermes `hermes_delegation` is a separate native child-task capability.

Profile state isolation is not host sandboxing.

## Memory

Hermes built-in memory is Profile-scoped. The baseline `general` Profile remains
memory-off, while an explicitly shared department Profile may opt into USER.md
and MEMORY.md as department-scoped learning after the Self-Evolution safety
gates pass.

Self-Evolution v2 is enabled on the current business Profiles: Operations,
Procurement, Sales, Finance, and Management, and on the single-admin Maintainer
Profile. Business USER.md/MEMORY.md remain department-scoped; Maintainer uses
USER.md as the Administrator Interaction Profile and MEMORY.md as Maintainer
Working Memory. General remains memory-off by design. Per-human memory is not
enabled for shared employee Profiles.

See `features/EMPLOYEE-MEMORY.md` and `docs/SELF-EVOLUTION.md`.

Open WebUI conversation history is independent.

## Token saving

Hermes production Profiles route model inference through the loopback EAO Model Gateway. The gateway is a model-control/routing layer, not a token-compression mechanism. EAO token reduction therefore remains the responsibility of Hermes-native compression plus narrowly scoped helpers such as Headroom and RTK.

The current default/admin path uses RTK (`rtk-ai/rtk`) for terminal-command rewriting and compact command output. The reviewed Hermes adapter delegates to the local `rtk rewrite` binary and fails open to the original command when RTK is unavailable or declines a rewrite. RTK telemetry is disabled.

Ponytail (`DietrichGebert/ponytail`) is enabled in `full` mode only for default/admin and Maintainer. It injects YAGNI / stdlib / native-platform / minimum-code guidance before model turns so technical work defaults away from unnecessary abstractions and dependencies. It is intentionally not enabled for General, Sales, Procurement, Finance, Management, or Operations.

Headroom 0.37.0 runs as an independent EAO sidecar under the macOS LaunchAgent `ai.eao.headroom` on `127.0.0.1:8788`, with its own virtual environment under `/Users/armor/EAO-Data/headroom`. It is separate from the EAO Model Gateway and does not proxy Hermes model traffic. `eao-headroom-tool-compressor` is enabled on all production Profiles and only sends large successful non-sensitive tool results to `/v1/compress`; it skips terminal/execute_code, Memory, Skills, and direct file tools, uses a one-second fail-open timeout, and replaces a result only when Headroom reports real token savings. RTK remains responsible for terminal output. Caveman is not enabled.

Validated upstream snapshots for this rollout: RTK Hermes adapter commit `6d104308c56c0a51250f8a200e5056787128fb65` with RTK binary v0.49.0; Ponytail runtime commit `e3ba2aa6f1e6f0bc4d69eb09c9f0d0a93af56156` (plugin v4.10.0). Only the reviewed runtime subset of Ponytail is installed because the full repository's benchmark fixtures intentionally contain security-test strings that trip Hermes' repository-wide scanner.

WeKnora KnowledgeQA / Chat reuses the existing Hermes API Server at `host.docker.internal:8642/v1` with `model=eao-high`; Hermes resolves that route to the loopback EAO Model Gateway alias `combo/eao-high`. This avoids a second WeKnora-specific OAuth or gateway path.

## Native optional features

When company configuration enables Kanban, Cron, or messaging, use `infrastructure/hermes/features/README.md` and the selected Hermes release's official implementation.

Do not add a separate workflow/scheduler/messaging framework when the built-in Hermes capability meets the configured requirement.

## Validation

Core Hermes acceptance includes:

- runtime/Gateway health;
- `general` served;
- grounded WeKnora access with source evidence;
- employee Profile API credential boundary;
- default/admin non-exposure;
- least-privilege employee tools;
- deliberate employee-memory disablement or proven isolation.

Every enabled specialist/native optional capability adds its corresponding conditional acceptance before `CONFIGURED READY` may be claimed.

## EAO Admin maintainer Profile

When enabled, create maintainer from profiles/maintainer/SOUL.md with a unique
server-side API credential and an explicit served-profile allowlist. Apply
infrastructure/hermes/maintainer-routing.example.yaml so the Profile receives
only read-only WeKnora retrieval, Enterprise Web Research web_search/web_fetch,
and the ToolScout review-only subset.

The WeKnora contributor credential and write routes belong only to the
server-side Open WebUI approval Action and must not be placed in the maintainer
Hermes Profile environment. Do not add terminal, filesystem, Docker, SSH,
sudo/root, generic browser, package manager, raw secrets, or a route to
default/admin. The maintainer Profile is an administrator work role, not a host
sandbox or a root shell.
