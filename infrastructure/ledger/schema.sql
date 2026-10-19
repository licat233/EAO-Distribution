-- EAO Ledger v1 PostgreSQL schema.
-- Apply inside the dedicated eao_ledger database as the migration owner.

BEGIN;

CREATE SCHEMA IF NOT EXISTS ledger;

CREATE TABLE IF NOT EXISTS ledger.ledger_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type text NOT NULL CHECK (event_type ~ '^[a-z0-9][a-z0-9_.-]{1,79}$'),
    subject_type text NOT NULL CHECK (subject_type ~ '^[a-z0-9][a-z0-9_.-]{1,63}$'),
    subject_id text NOT NULL CHECK (length(subject_id) BETWEEN 1 AND 160),
    actor_profile text NOT NULL CHECK (actor_profile ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    visibility_scope text NOT NULL DEFAULT 'company'
        CHECK (visibility_scope IN ('company', 'profile')),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(payload) = 'object'),
    idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 240)
);

CREATE UNIQUE INDEX IF NOT EXISTS ledger_events_idempotency_key_uq
    ON ledger.ledger_events (idempotency_key);

CREATE INDEX IF NOT EXISTS ledger_events_subject_time_idx
    ON ledger.ledger_events (subject_type, subject_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS ledger_events_type_time_idx
    ON ledger.ledger_events (event_type, occurred_at DESC);

CREATE TABLE IF NOT EXISTS ledger.content_index (
    content_id text PRIMARY KEY CHECK (length(content_id) BETWEEN 1 AND 160),
    content_type text NOT NULL CHECK (content_type ~ '^[a-z0-9][a-z0-9_.-]{1,63}$'),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 600),
    topic text NOT NULL CHECK (length(topic) BETWEEN 1 AND 600),
    angle text NOT NULL DEFAULT '' CHECK (length(angle) <= 1200),
    purpose text NOT NULL DEFAULT '' CHECK (length(purpose) <= 1200),
    brand text NOT NULL DEFAULT '' CHECK (length(brand) <= 200),
    channel text NOT NULL DEFAULT '' CHECK (length(channel) <= 300),
    language text NOT NULL DEFAULT 'en' CHECK (length(language) BETWEEN 1 AND 32),
    products text[] NOT NULL DEFAULT '{}'::text[],
    applications text[] NOT NULL DEFAULT '{}'::text[],
    audience text[] NOT NULL DEFAULT '{}'::text[],
    status text NOT NULL CHECK (
        status IN ('drafted', 'approved', 'published', 'rejected', 'superseded', 'cancelled')
    ),
    created_at timestamptz NOT NULL,
    published_at timestamptz,
    updated_at timestamptz NOT NULL,
    reference_url text NOT NULL DEFAULT '' CHECK (length(reference_url) <= 2000),
    search_text text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(metadata) = 'object'),
    created_event_id uuid NOT NULL REFERENCES ledger.ledger_events(event_id),
    last_event_id uuid NOT NULL REFERENCES ledger.ledger_events(event_id)
);

CREATE INDEX IF NOT EXISTS content_index_status_time_idx
    ON ledger.content_index (status, updated_at DESC);

CREATE INDEX IF NOT EXISTS content_index_type_channel_idx
    ON ledger.content_index (content_type, channel, updated_at DESC);

CREATE INDEX IF NOT EXISTS content_index_products_gin_idx
    ON ledger.content_index USING gin (products);

CREATE INDEX IF NOT EXISTS content_index_applications_gin_idx
    ON ledger.content_index USING gin (applications);

CREATE INDEX IF NOT EXISTS content_index_audience_gin_idx
    ON ledger.content_index USING gin (audience);

CREATE INDEX IF NOT EXISTS content_index_search_fts_idx
    ON ledger.content_index USING gin (to_tsvector('simple', search_text));

CREATE OR REPLACE FUNCTION ledger.reject_event_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'ledger_events is append-only';
END;
$$;

DROP TRIGGER IF EXISTS ledger_events_append_only ON ledger.ledger_events;
CREATE TRIGGER ledger_events_append_only
BEFORE UPDATE OR DELETE ON ledger.ledger_events
FOR EACH ROW EXECUTE FUNCTION ledger.reject_event_mutation();

COMMIT;
