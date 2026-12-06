-- Phase 4: layered memory.
--   L0 events       raw captures (kept ~90 days)
--   L1 sessions     2-4 sentence summary of each 10-minute block of activity
--   L2 daily_notes  what you worked on each day, by project
--   L3 facts        lasting facts about you and your projects, editable
-- Run with: psql -d pam -f db/003_layers.sql

CREATE TABLE IF NOT EXISTS sessions (
    id          bigserial PRIMARY KEY,
    started_at  timestamptz NOT NULL,   -- start of the 10-minute block
    ended_at    timestamptz NOT NULL,
    event_ids   bigint[]    NOT NULL,   -- which raw events it summarises (may outlive them)
    project     text,                   -- the model's best guess, or NULL
    topics      text[]      NOT NULL DEFAULT '{}',
    summary     text        NOT NULL,
    embedding   vector(768),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS sessions_block ON sessions (started_at);
CREATE INDEX IF NOT EXISTS sessions_embedding_hnsw ON sessions USING hnsw (embedding vector_cosine_ops);

-- Which session summarised each event (NULL = not yet summarised).
ALTER TABLE events ADD COLUMN IF NOT EXISTS session_id bigint REFERENCES sessions(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS events_unsummarised ON events (created_at) WHERE session_id IS NULL;

CREATE TABLE IF NOT EXISTS daily_notes (
    day         date        PRIMARY KEY,   -- in your local time zone
    note        text        NOT NULL,      -- markdown, grouped by project
    session_count int       NOT NULL,
    embedding   vector(768),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS facts (
    id          bigserial PRIMARY KEY,
    kind        text        NOT NULL CHECK (kind IN ('project', 'tool', 'topic', 'person', 'preference', 'other')),
    subject     text        NOT NULL,      -- e.g. "PAM", "pgvector"
    statement   text        NOT NULL,      -- one sentence
    first_seen  date        NOT NULL,
    last_seen   date        NOT NULL,
    pinned      boolean     NOT NULL DEFAULT false,  -- you wrote or edited it: the weekly job won't change it
    embedding   vector(768),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS facts_kind_subject ON facts (kind, lower(subject));

-- Feedback is kept forever, so a suggestion must survive its raw events being deleted.
ALTER TABLE suggestions ALTER COLUMN event_id DROP NOT NULL;
ALTER TABLE suggestions DROP CONSTRAINT IF EXISTS suggestions_event_id_fkey;
ALTER TABLE suggestions ADD CONSTRAINT suggestions_event_id_fkey
    FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE SET NULL;
ALTER TABLE suggestions DROP CONSTRAINT IF EXISTS suggestions_past_event_id_fkey;
ALTER TABLE suggestions ADD CONSTRAINT suggestions_past_event_id_fkey
    FOREIGN KEY (past_event_id) REFERENCES events(id) ON DELETE SET NULL;
