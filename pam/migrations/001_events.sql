-- Phase 0: the raw events table (memory layer L0).
-- Run with: psql "$PAM_DATABASE_URL" -f db/001_events.sql

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS events (
    id          bigserial PRIMARY KEY,
    source      text        NOT NULL,          -- 'browser', 'git', 'file', ...
    url         text,                          -- web URL or file path
    title       text,
    text        text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    embedding   vector(768)                    -- nomic-embed-text output
);

-- Approximate nearest-neighbour search by cosine distance (<=> operator).
CREATE INDEX IF NOT EXISTS events_embedding_hnsw
    ON events USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS events_created_at ON events (created_at);
