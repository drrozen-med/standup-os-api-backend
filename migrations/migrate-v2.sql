-- StandupOS V2 PostgreSQL Migration
-- Run: PGPASSWORD=NurseBridge2025Admin psql -h 34.126.168.55 -U taxonomy_admin -d pnle_philippines -f migrate-v2.sql
--
-- Changes:
--   1. ALTER standup_sprint_prep_reports: rename v1 columns with _v1 suffix, add v2 columns
--   2. CREATE standup_dispatch_contracts
--   3. CREATE standup_prep_gate_log

BEGIN;

-- ═══════════════════════════════════════════════════════════════════════════════
-- 1. ALTER standup_sprint_prep_reports — v1 → v2 column migration
--    Keep old columns as _v1 for backward compat, add new v2 columns
-- ═══════════════════════════════════════════════════════════════════════════════

-- Rename v1 columns (backward compat — old data stays readable)
ALTER TABLE standup_sprint_prep_reports
  RENAME COLUMN work_completed TO work_completed_v1;

ALTER TABLE standup_sprint_prep_reports
  RENAME COLUMN priority_issues TO priority_issues_v1;

ALTER TABLE standup_sprint_prep_reports
  RENAME COLUMN sprint_plan TO sprint_plan_v1;

ALTER TABLE standup_sprint_prep_reports
  RENAME COLUMN requests TO requests_v1;

ALTER TABLE standup_sprint_prep_reports
  RENAME COLUMN goal_alignment TO goal_alignment_v1;

-- Add v2 columns (3-section model: done / working_on / messages)
ALTER TABLE standup_sprint_prep_reports
  ADD COLUMN IF NOT EXISTS done        JSONB NOT NULL DEFAULT '[]',
  ADD COLUMN IF NOT EXISTS working_on  JSONB NOT NULL DEFAULT '[]',
  ADD COLUMN IF NOT EXISTS messages    JSONB NOT NULL DEFAULT '[]',
  ADD COLUMN IF NOT EXISTS report_version INTEGER NOT NULL DEFAULT 2;

-- Index on report_version for version-specific queries
CREATE INDEX IF NOT EXISTS idx_sprint_prep_version
  ON standup_sprint_prep_reports(report_version);

-- ═══════════════════════════════════════════════════════════════════════════════
-- 2. CREATE standup_dispatch_contracts
--    Immutable after signing — one contract per (sprint_id, agent)
-- ═══════════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS standup_dispatch_contracts (
  id                          SERIAL PRIMARY KEY,
  agent                       TEXT NOT NULL,
  sprint_id                   TEXT NOT NULL,
  committed_tasks             JSONB NOT NULL DEFAULT '[]',
  next_meeting_accountability TEXT NOT NULL,
  signed_at                   TIMESTAMPTZ NOT NULL,
  created_at                  TIMESTAMPTZ DEFAULT NOW(),

  UNIQUE(sprint_id, agent)
);

CREATE INDEX IF NOT EXISTS idx_dispatch_agent
  ON standup_dispatch_contracts(agent);

CREATE INDEX IF NOT EXISTS idx_dispatch_sprint
  ON standup_dispatch_contracts(sprint_id);

CREATE INDEX IF NOT EXISTS idx_dispatch_signed
  ON standup_dispatch_contracts(signed_at);

-- ═══════════════════════════════════════════════════════════════════════════════
-- 3. CREATE standup_prep_gate_log
--    Tracks prep report submission attempts (accept/reject with reason)
-- ═══════════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS standup_prep_gate_log (
  id               SERIAL PRIMARY KEY,
  sprint_id        TEXT NOT NULL,
  agent            TEXT NOT NULL,
  attempt          INTEGER NOT NULL DEFAULT 1,
  submitted_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  status           TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
  rejection_reason TEXT,
  reviewed_by      TEXT,
  created_at       TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gate_log_sprint_agent
  ON standup_prep_gate_log(sprint_id, agent);

CREATE INDEX IF NOT EXISTS idx_gate_log_status
  ON standup_prep_gate_log(status);

COMMIT;
