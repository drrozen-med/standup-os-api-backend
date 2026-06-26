-- 006_create_experiments_table.sql
-- QW-1: 3 Lists infrastructure (issue #2582)
-- Creates the central experiments ledger.
-- Idempotent: safe to re-run.

CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid()

CREATE TABLE IF NOT EXISTS experiments (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  domain          TEXT NOT NULL,
  authored_by     TEXT NOT NULL,
  thinking_id     INT,
  github_issue    INT,
  github_pr       INT,
  problem_statement TEXT NOT NULL,
  hypothesis      TEXT,
  variant_logic   TEXT,
  events_to_fire  JSONB NOT NULL DEFAULT '[]'::jsonb,
  retro_metric_query JSONB NOT NULL,
  min_sample_size INT NOT NULL DEFAULT 200,
  expected_signal_hours INT NOT NULL DEFAULT 72,
  state           TEXT NOT NULL DEFAULT 'pending',
  state_changed_at TIMESTAMPTZ DEFAULT now(),
  shipped_at      TIMESTAMPTZ,
  baseline_metric NUMERIC,
  outcome_metric  NUMERIC,
  outcome_summary TEXT,
  created_at      TIMESTAMPTZ DEFAULT now(),

  CONSTRAINT valid_state CHECK (state IN (
    'pending','shipped','smoke_passed','signal_watching','ready_for_retro',
    'analyzed','archived','broken','killed','insufficient_signal'
  )),
  CONSTRAINT valid_domain CHECK (domain IN (
    'pm','funnel','architect','rnd','acquisition'
  ))
);

CREATE INDEX IF NOT EXISTS idx_experiments_state_domain ON experiments(state, domain);
CREATE INDEX IF NOT EXISTS idx_experiments_authored_by ON experiments(authored_by);
CREATE INDEX IF NOT EXISTS idx_experiments_state_changed ON experiments(state_changed_at);
