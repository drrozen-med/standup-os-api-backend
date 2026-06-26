-- 014_create_strategy_log.sql
-- shani-retro orchestrator (issue #2658).
-- Creates strategy_log: the believed/rejected/inconclusive ledger written by
-- shani-retro after an experiment reaches state='analyzed'.
--
-- Idempotent: safe to re-run.

CREATE TABLE IF NOT EXISTS strategy_log (
    id BIGSERIAL PRIMARY KEY,
    experiment_id UUID NOT NULL REFERENCES experiments(id),
    decision TEXT NOT NULL CHECK (decision IN ('believed','rejected','inconclusive')),
    narrative TEXT NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by TEXT NOT NULL DEFAULT 'shani-retro',
    -- self-FK for thread (later supersession of a prior retro entry)
    prior_log_id BIGINT REFERENCES strategy_log(id),
    domain TEXT NOT NULL,
    outcome_metric DOUBLE PRECISION,
    sample_size INT,
    statistical_floor_passed BOOLEAN NOT NULL,
    -- one retro per experiment unless explicitly superseded
    UNIQUE (experiment_id)
);

CREATE INDEX IF NOT EXISTS idx_strategy_log_domain ON strategy_log(domain, decided_at DESC);
CREATE INDEX IF NOT EXISTS idx_strategy_log_decision ON strategy_log(decision);
