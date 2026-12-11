-- Token log: one row per model call, so you can see what PAM sends to the model (`pam usage`).
-- Run with: psql -d pam -f db/005_llm_usage.sql

CREATE TABLE IF NOT EXISTS llm_usage (
    id            bigserial PRIMARY KEY,
    at            timestamptz NOT NULL DEFAULT now(),
    kind          text        NOT NULL,   -- judge | session | daily | facts | chat
    model         text,
    compressed    boolean     NOT NULL,   -- was the prompt trimmed (always false on this branch)
    prompt_tokens int,                    -- tokens the model read (Ollama prompt_eval_count)
    output_tokens int,                    -- tokens it wrote (eval_count)
    prompt_ms     int,                    -- time spent reading the prompt
    total_ms      int
);
CREATE INDEX IF NOT EXISTS llm_usage_at ON llm_usage (at);
