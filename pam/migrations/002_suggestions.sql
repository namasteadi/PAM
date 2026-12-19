-- Phase 2: every decision the agent makes about a new event, and your feedback.
-- Run with: psql -d pam -f db/002_suggestions.sql

CREATE TABLE IF NOT EXISTS suggestions (
    id              bigserial PRIMARY KEY,
    event_id        bigint      NOT NULL REFERENCES events(id) ON DELETE CASCADE,  -- what you were doing
    past_event_id   bigint      REFERENCES events(id) ON DELETE CASCADE,           -- what PAM matched it to
    similarity      real,                                  -- 1 - cosine distance from the search step
    useful          boolean,                               -- judge's verdict
    score           real,                                  -- judge's 0-1 score
    reason          text,                                  -- judge's one-liner, shown to you
    decision        text        NOT NULL CHECK (decision IN ('notify', 'digest', 'drop')),
    why             text,                                  -- why the agent chose that decision
    judge_seconds   real,
    created_at      timestamptz NOT NULL DEFAULT now(),
    digest_sent_at  timestamptz,
    feedback        smallint    CHECK (feedback IN (-1, 1)),  -- 👎 / 👍
    feedback_at     timestamptz
);

CREATE INDEX IF NOT EXISTS suggestions_created_at ON suggestions (created_at);
CREATE INDEX IF NOT EXISTS suggestions_past_event ON suggestions (past_event_id);
