-- StandupOS PostgreSQL Migration
-- Run: psql -h 34.126.168.55 -U taxonomy_admin -d pnle_philippines -f migrate.sql

-- Sprint prep reports (per-agent, per-sprint structured JSON)
CREATE TABLE IF NOT EXISTS standup_sprint_prep_reports (
  id              SERIAL PRIMARY KEY,
  sprint_id       TEXT NOT NULL,
  agent           TEXT NOT NULL,
  prepared_at     TIMESTAMPTZ NOT NULL,
  goal_theme      TEXT NOT NULL,
  goal_alignment  TEXT,
  work_completed  JSONB NOT NULL DEFAULT '[]',
  priority_issues JSONB NOT NULL DEFAULT '[]',
  blockers        JSONB NOT NULL DEFAULT '[]',
  sprint_plan     JSONB NOT NULL DEFAULT '[]',
  requests        JSONB NOT NULL DEFAULT '[]',
  confidence      INTEGER CHECK (confidence BETWEEN 0 AND 100),
  risk_flag       TEXT,
  created_at      TIMESTAMPTZ DEFAULT NOW(),

  UNIQUE(sprint_id, agent)
);

CREATE INDEX IF NOT EXISTS idx_sprint_prep_agent ON standup_sprint_prep_reports(agent);
CREATE INDEX IF NOT EXISTS idx_sprint_prep_date ON standup_sprint_prep_reports(created_at);
CREATE INDEX IF NOT EXISTS idx_sprint_prep_sprint ON standup_sprint_prep_reports(sprint_id);

-- Sprint records (one per meeting)
CREATE TABLE IF NOT EXISTS standup_sprints (
  id                  SERIAL PRIMARY KEY,
  sprint_id           TEXT UNIQUE NOT NULL,
  mode                TEXT NOT NULL DEFAULT 'sprint',
  goal_theme          TEXT NOT NULL,
  facilitator         TEXT NOT NULL,
  started_at          TIMESTAMPTZ NOT NULL,
  completed_at        TIMESTAMPTZ,
  agents              TEXT[] NOT NULL,
  resolved_blockers   TEXT[],
  unresolved_blockers TEXT[],
  voice_summary_url   TEXT,
  created_at          TIMESTAMPTZ DEFAULT NOW()
);

-- Board discussion memos
CREATE TABLE IF NOT EXISTS standup_board_memos (
  id                SERIAL PRIMARY KEY,
  session_id        TEXT UNIQUE NOT NULL,
  brief_title       TEXT NOT NULL,
  decision          TEXT NOT NULL,
  vote_for          TEXT[],
  vote_against      TEXT[],
  memo_json         JSONB NOT NULL,
  cost_usd          NUMERIC(6,2),
  duration_seconds  INTEGER,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);
