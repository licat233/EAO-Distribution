# EAO Ledger v1 Provisioning Contract

Status: ARMOR Operations production accepted 2026-09-22 / reusable provisioning contract

## 1. Preconditions

Production rollout is allowed only when:

- the EAO repository revision being deployed is recorded and the tracked worktree is clean;
- `WeKnora-postgres` is healthy;
- the internal Docker network `weknora_WeKnora-network` exists;
- a protected password/DSN destination exists outside Git;
- the operator has authority to create one PostgreSQL database and one runtime role.

Ledger does not require a new PostgreSQL server.

## 2. Logical database boundary

Create:

```text
database: eao_ledger
runtime role: eao_ledger_runtime
```

Do not create Ledger tables in the WeKnora application database. Do not grant
the runtime role access to WeKnora application schemas.

Apply `schema.sql` to `eao_ledger` as a migration/owner identity.

Runtime grants are intentionally narrow:

```text
ledger.ledger_events
  SELECT, INSERT

ledger.content_index
  SELECT, INSERT, UPDATE
```

The runtime role receives no CREATE, DROP, ALTER, database administration, or
WeKnora-table permissions.

## 3. Secret contract

Store the runtime DSN outside Git with mode 0600. The DSN should target the
internal Docker service name:

```text
postgresql://eao_ledger_runtime:<secret>@WeKnora-postgres:5432/eao_ledger
```

The password should use URL-safe random characters. Do not put the DSN or
password in `config/mcp-registry.yaml`, Profile YAML, Git history, or chat
artifacts.

The host path to the secret is supplied only through:

```text
EAIO_LEDGER_DSN_FILE_HOST
```

Each enabled Hermes Profile must also bind its exact runtime identity through:

```text
EAIO_LEDGER_ACTOR_PROFILE
```

This value is injected by Profile configuration. The Ledger write tools do not expose `actor_profile` to the model.

## 4. Build the bounded MCP image

```bash
cd /Users/armor/Enterprise-AI-Office
docker build -t eao-ledger-mcp:1.1.0 infrastructure/ledger
```

The image contains no secret and publishes no port.

## 5. Runtime launch

`run-mcp.sh` starts one stdio MCP process in an ephemeral container attached
to the existing WeKnora internal network.

The container is:

- read-only with a bounded writable `/tmp` tmpfs required by the MCP runtime;
- non-root, using the invoking host UID/GID so a mode-0600 DSN can remain protected;
- cap-drop ALL;
- no-new-privileges;
- memory/pid bounded;
- given only the read-only Ledger DSN secret mount.

No PostgreSQL port is exposed to the Mac host.

## 6. Hermes exposure

The ARMOR reference rollout enables Ledger on General, Operations, Sales, Procurement, Finance, Management, and Maintainer. History is company-wide and bounded: use Ledger for prior-work/event metadata suitable for company reuse, while sensitive department source records remain in their authoritative systems. Future Profiles receive Ledger only when explicitly listed in desired state.

Expose only:

```text
ledger_search_content
ledger_get_content
ledger_record_content
ledger_update_content_status
```

Do not expose SQL, delete, schema mutation, or database credentials.

## 7. Failure policy

Use the default 1500 ms connect and statement timeouts. No unbounded retry is
allowed.

If the Ledger MCP cannot connect, content Skills must continue with:

```text
LEDGER_UNAVAILABLE
```

and explicitly state that durable history/deduplication could not be checked.

## 8. Production acceptance

For every production deployment, prove:

1. build the pinned image;
2. create the dedicated database/role;
3. apply schema and grants;
4. prove `ledger_events` UPDATE and DELETE fail;
5. prove idempotent duplicate writes create one event;
6. prove two concurrent distinct writes both succeed;
7. prove search returns prior content;
8. stop PostgreSQL or deny the DSN temporarily and prove the tool fails within the bounded timeout;
9. prove each enabled production Profile still answers when Ledger is unavailable;
10. prove each enabled Profile binds a distinct `EAIO_LEDGER_ACTOR_PROFILE`, and non-authorized future/default Profiles do not receive Ledger tools.

Record only sanitized results, never credentials.
