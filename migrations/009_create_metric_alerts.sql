-- 009_create_metric_alerts.sql
-- QW-1: Pulse-style point-in-time anomaly stream.
-- Distinct from bleeding_points: alerts are spikes; bleeding_points are persistent issues.
-- Idempotent.

CREATE TABLE IF NOT EXISTS metric_alerts (
  id              BIGSERIAL PRIMARY KEY,
  agent_slug      TEXT NOT NULL,
  ts              TIMESTAMPTZ DEFAULT now(),
  metric_name     TEXT NOT NULL,
  baseline        NUMERIC,
  current         NUMERIC,
  severity        TEXT NOT NULL,
  message         TEXT,

  CONSTRAINT metric_severity CHECK (severity IN ('low','medium','high','p0'))
);

CREATE INDEX IF NOT EXISTS idx_alerts_recent ON metric_alerts(ts DESC);
