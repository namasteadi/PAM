-- Phase 5: alerts that tune themselves, and feedback by Slack reaction.
-- Run with: psql -d pam -f db/004_tuning.sql

-- Where each alert was posted in Slack, so a 👍/👎 reaction on it finds its suggestion(s).
ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS slack_channel text;
ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS slack_ts text;
CREATE INDEX IF NOT EXISTS suggestions_slack ON suggestions (slack_channel, slack_ts);

-- Every threshold change the tuner makes, and why. The newest row is in force.
CREATE TABLE IF NOT EXISTS tuning (
    id              bigserial PRIMARY KEY,
    notify_score    real        NOT NULL,   -- judge score for a pop-up now
    digest_score    real        NOT NULL,   -- judge score for the hourly digest
    min_similarity  real        NOT NULL,   -- below this, the judge isn't even asked
    rated           int         NOT NULL,   -- how many rated suggestions existed at the time
    why             text        NOT NULL,   -- plain-English reason, also posted to Slack
    created_at      timestamptz NOT NULL DEFAULT now()
);
