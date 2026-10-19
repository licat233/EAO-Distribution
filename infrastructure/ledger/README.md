# EAO Ledger v1 Runtime

This directory implements the bounded runtime for `docs/LEDGER.md`.

## Runtime shape

```text
Hermes Profile
  -> eao-ledger MCP (stdio)
  -> PostgreSQL database: eao_ledger
     -> ledger.ledger_events   append-only truth
     -> ledger.content_index   query projection
```

The PostgreSQL server may be shared with the current WeKnora deployment, but
Ledger uses a separate database and a dedicated least-privilege runtime role.
Ledger never reads or writes WeKnora application tables.

The MCP process runs in a small container on the existing internal Docker
network. PostgreSQL remains unexposed to the Mac host and to employee clients.

## Tool surface

- `ledger_search_content` — bounded topic/work-history lookup.
- `ledger_get_content` — read one current content projection.
- `ledger_record_content` — idempotently append the first content event and projection.
- `ledger_update_content_status` — append a lifecycle event and move the projection.

No arbitrary SQL, delete-event, schema administration, or cross-database tool is
exposed.

## Failure semantics

Ledger is an enhancement layer, not a Hermes availability dependency.

Defaults:

```text
connect timeout:   1500 ms
statement timeout: 1500 ms
automatic retries: none
```

Database/secret/connectivity failures return:

```text
status=UNAVAILABLE
reason=LEDGER_UNAVAILABLE
```

Content-production Skills must surface that durable history checking was
unavailable and continue the parent task. They must not silently substitute
WeKnora Wiki or Profile Memory for Ledger history.

## Storage semantics

`ledger_events` is append-only. Corrections and lifecycle changes append a new
event. `content_index` is a mutable query projection and is not the historical
authority.

Every event carries:

- `occurred_at` — business-event time;
- `recorded_at` — persistence time;
- `idempotency_key` — duplicate-write protection;
- `actor_profile` — the Hermes role responsible for the event, injected from the MCP runtime binding rather than supplied by the model;
- `payload` — bounded event metadata.

## Container build

```bash
cd /Users/armor/Enterprise-AI-Office
docker build -t eao-ledger-mcp:1.1.0 infrastructure/ledger
```

The image contains no credentials.

## Runtime secret

The launcher expects a protected host file named by
`EAIO_LEDGER_DSN_FILE_HOST`. Its contents are a PostgreSQL DSN for the
dedicated Ledger runtime role, for example:

```text
postgresql://<ledger-role>:<secret>@WeKnora-postgres:5432/eao_ledger
```

Do not commit the DSN file. Keep it mode 0600 and mount it read-only. The
launcher runs the container with the invoking host UID/GID so that the protected
file remains readable without broadening its permissions, and maps it to
`/run/secrets/eao-ledger-dsn` inside the container.

## Network boundary

Default Docker network:

```text
weknora_WeKnora-network
```

The launcher does not publish a host port. The database therefore remains
reachable only through the internal Docker network.

## Acceptance

Before production exposure, prove:

1. schema applies cleanly to an isolated PostgreSQL instance;
2. append-only event protection rejects UPDATE and DELETE;
3. duplicate idempotency keys do not create duplicate events;
4. concurrent writes with distinct keys both complete;
5. search is bounded and returns prior content history;
6. database unavailability returns within the configured timeout;
7. a Ledger outage does not prevent the parent Hermes Profile from answering;
8. no Profile receives direct SQL or PostgreSQL credentials.

The ARMOR rollout across all seven production Profiles passed these runtime tests on 2026-09-22. Fresh deployments must repeat them against their own target and bind `EAIO_LEDGER_ACTOR_PROFILE` separately for every enabled Profile.
