# EAO Hermes Skill Mutation Guard

This repository artifact implements the approved Operations Skill mutation
boundary without modifying Hermes Agent.

It registers one Hermes pre_tool_call hook. The hook is policy code, not prompt
wording, and returns Hermes' blocking directive before skill_manage executes.

## Authorization contract

A `skill_manage` mutation has two allowed shapes:

1. **Profile learning** — the Skill name starts with the configured namespace (`learned-` by default), the target resolves inside the Profile `learning_root`, and the normal create/edit/patch/delete/support-file actions stay inside that root.
2. **Source-first repair** — an existing non-`learned-*` Skill is already bound into the Profile as a symlink, its resolved target is inside a configured `source_repair_roots` directory, and the action is a targeted `patch` of `SKILL.md` only. Full rewrite, delete, create, and support-file mutation remain blocked.

All malformed, unknown, third-party, unbound, traversal, absolute-path, unapproved-symlink, missing-configuration, and resolution-error cases block.

On current Hermes releases the advertised write call has an `operations` array.
One authorized single-op source repair is converted to the legacy flat form by the
plugin's `pre_tool_call` `modify` directive to preserve the symlink and use native
atomic single-file writing. The runtime must include the separate
`profile-bound-skill-lookup` compatibility patch. Multi-op shared repairs, full
rewrites disguised as `patch(content=...)`, `replace_all`, background-review
shared-source patches and missing source roots remain blocked. A trusted Hermes
provenance check supplies the foreground/background distinction; model tool
arguments cannot override it.
 Batch mutation remains `learned-*` only, so a shared-source repair cannot be hidden inside a mixed batch.

The current Operations configuration should use:

    profile: operations
    learning_root: ~/.hermes/profiles/operations/skills
    allowed_namespace: learned-
    source_repair_roots:
      - /Users/armor/Enterprise-AI-Office/skills/shared/department

The plugin does not classify a target by string prefix alone. Existing Skill names are located from the active Profile. A `learned-*` target must resolve inside the Profile learning root. A non-learned source repair must be an already-bound symlink and must resolve inside an explicitly configured source-repair root. A Skill that exists only in an external directory, or a symlink into an unapproved root, remains blocked.

The source-repair exception is deliberately narrow: only `patch` against `SKILL.md` is allowed. Batch calls continue to accept only `learned-*` targets. Hermes' native Background Review ownership guard still refuses autonomous writes to user-owned/shared Skills, and EAO keeps automatic Skill Review disabled, so this exception is for foreground root-cause correction rather than autonomous curation.

## Hermes extension contract

Hermes 0.21.2 requires a directory plugin containing:

- plugin.yaml with provides_hooks: pre_tool_call;
- __init__.py exposing register(ctx);
- register(ctx) calling ctx.register_hook("pre_tool_call", callback).

The callback receives tool_name and args. Returning:

    {"action": "block", "message": "..."}

makes Hermes return a blocked tool result and prevents execution. Returning
None proceeds.

Hermes invokes this policy hook before tool execution through both
agent/tool_executor.py and agent/agent_runtime_helpers.py, which covers normal
foreground and Background Review tool calls.

The plugin is Operations-scoped. It is intentionally not registered for other
Profiles. Future department reuse supplies a different profile, root, and
namespace through the same settings.

## Production registration

Operations uses this plugin as a Profile-scoped hard boundary. The production
Profile enables it with the following shape:

    plugins:
      enabled:
        - eao-skill-mutation-guard
      entries:
        eao-skill-mutation-guard:
          settings:
            profile: operations
            learning_root: ~/.hermes/profiles/operations/skills
            allowed_namespace: learned-
            source_repair_roots:
              - /Users/armor/Enterprise-AI-Office/skills/shared/department

The plugin directory must also be placed in a supported Hermes plugin source,
for example:

    <HERMES_HOME>/plugins/eao-skill-mutation-guard/

The production Operations Profile symlinks that plugin directory to this
repository artifact. Other Profiles do not implicitly inherit it.

Operations Self-Evolution v2 keeps `skills.write_approval: false` with this guard as the hard mutation boundary. Profile-local `learned-*` learning remains writable. Bound repository-managed department Skills may receive foreground, patch-only `SKILL.md` repairs so a discovered source error can be corrected in place instead of contradicted in Memory. Unbound Company/shared Skills, third-party Skills, support files, full rewrites, deletes, and background autonomous edits remain blocked.

## Rolling compatibility contract

Every future Hermes candidate must verify all of the following before this
plugin is enabled:

- pre_tool_call still exists and accepts a callback;
- the callback still receives tool_name and args;
- the block directive still prevents execution;
- foreground skill_manage passes through the hook;
- Background Review skill_manage passes through the hook;
- Hermes' `PluginContext` exposes `ctx.profile_name` to `register(ctx)` and resolves the serving Profile;
- the plugin is discovered and live-registered for Operations;
- negative unbound/shared, third-party, traversal, absolute-path, and symlink tests pass;
- positive learned-* fixture tests pass;
- bound approved shared-source `SKILL.md` patch passes while edit/delete/support-file writes remain blocked.

The plugin declares requires_hermes >=0.21.2. If an upstream release changes
the hook or skill_manage payload, adapt this small plugin during rolling
validation rather than forking Hermes.

## Testing

From the repository root:

    python3 -m unittest discover -s infrastructure/hermes/plugins/skill-mutation-guard/tests -p 'test_*.py'

The tests use only temporary directories and never touch a real Hermes Profile,
Company Skill, or production configuration.
