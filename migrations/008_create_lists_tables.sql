-- 008_create_lists_tables.sql
-- QW-1: bleeding_points (Spotter output) + hypotheses (Analyzer output).
-- Closely related; combined per orchestrator instruction.
-- Idempotent.

CREATE TABLE IF NOT EXISTS bleeding_points (
  id              BIGSERIAL PRIMARY KEY,
  domain          TEXT NOT NULL,
  detected_by     TEXT NOT NULL,
  detected_at     TIMESTAMPTZ DEFAULT now(),
  metric_name     TEXT,
  metric_baseline NUMERIC,
  metric_current  NUMERIC,
  severity        TEXT NOT NULL,
  description     TEXT NOT NULL,
  status          TEXT DEFAULT 'open',
  addressed_by_experiment UUID REFERENCES experiments(id),

  CONSTRAINT bleeding_severity CHECK (severity IN ('low','medium','high','p0')),
  CONSTRAINT bleeding_status CHECK (status IN ('open','addressed','wont-fix','duplicate'))
);

-- Dedup primitive: one open bleeding_point per (domain, metric_name).
CREATE UNIQUE INDEX IF NOT EXISTS idx_bleeding_unique_open
  ON bleeding_points(domain, metric_name)
  WHERE status = 'open';

CREATE INDEX IF NOT EXISTS idx_bleeding_domain_status ON bleeding_points(domain, status);

-- ─────────────────────────────────────────────────────────────────────────────
-- Hypotheses — Analyzer output, one of which Manager picks for Build.
-- Schema added per orchestrator resolution to blocker #1.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS hypotheses (
  id BIGSERIAL PRIMARY KEY,
  domain TEXT NOT NULL,
  generated_by TEXT NOT NULL,
  generated_at TIMESTAMPTZ DEFAULT now(),
  bleeding_point_id BIGINT REFERENCES bleeding_points(id),
  hypothesis TEXT NOT NULL,
  expected_lift TEXT,
  evidence TEXT,
  proposed_experiment_type TEXT,
  status TEXT DEFAULT 'proposed',
  picked_by_manager_at TIMESTAMPTZ,
  became_experiment_id UUID REFERENCES experiments(id),
  CONSTRAINT hypothesis_status CHECK (status IN ('proposed','approved','rejected','duplicate')),
  CONSTRAINT hypothesis_type CHECK (
    proposed_experiment_type IS NULL
    OR proposed_experiment_type IN ('feature','funnel','copy')
  )
);

CREATE INDEX IF NOT EXISTS idx_hypotheses_domain_status ON hypotheses(domain, status);
CREATE INDEX IF NOT EXISTS idx_hypotheses_bleeding_point ON hypotheses(bleeding_point_id);
