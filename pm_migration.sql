-- Shani 24/7 PM — DB Migration
-- Run once against pnle_philippines (StandupOS Postgres)
-- Tables: pm_goals, pm_sprint_objectives, pm_updates

-- ── pm_goals ──────────────────────────────────────────────────────────────────
-- High-level north stars. Stable, long-lived.

CREATE TABLE IF NOT EXISTS pm_goals (
    id           SERIAL       PRIMARY KEY,
    type         TEXT         NOT NULL DEFAULT 'retention',
    title        TEXT         NOT NULL,
    metric       TEXT,
    target_value REAL,
    current_value REAL,
    owner        TEXT         NOT NULL DEFAULT 'shani',
    status       TEXT         NOT NULL DEFAULT 'active'
                              CHECK (status IN ('active', 'achieved', 'abandoned')),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pm_goals_status ON pm_goals(status);


-- ── pm_sprint_objectives ──────────────────────────────────────────────────────
-- Sprint-scoped targets. Deadline-bound, specific, measurable.

CREATE TABLE IF NOT EXISTS pm_sprint_objectives (
    id           SERIAL       PRIMARY KEY,
    sprint_name  TEXT         NOT NULL,
    phase        TEXT,
    title        TEXT         NOT NULL,
    metric       TEXT,
    target       REAL,
    current_value REAL,
    deadline     TIMESTAMPTZ,
    status       TEXT         NOT NULL DEFAULT 'active'
                              CHECK (status IN ('active', 'achieved', 'missed', 'dropped')),
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pm_sprint_obj_status ON pm_sprint_objectives(status);
CREATE INDEX IF NOT EXISTS idx_pm_sprint_obj_sprint ON pm_sprint_objectives(sprint_name);


-- ── pm_updates ────────────────────────────────────────────────────────────────
-- Shani's structured session logs. Gate: no successful POST = no GitHub issue.

CREATE TABLE IF NOT EXISTS pm_updates (
    id              SERIAL       PRIMARY KEY,
    agent           TEXT         NOT NULL DEFAULT 'shani',
    update_type     TEXT         NOT NULL
                                 CHECK (update_type IN ('thinking_complete', 'decision', 'sweep_complete')),
    current_focus   TEXT,
    goals_snapshot  JSONB,
    stats_snapshot  JSONB,
    planned_actions JSONB,
    decisions       JSONB,
    github_issues   JSONB,
    assigned_to     TEXT,
    blockers        TEXT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pm_updates_agent ON pm_updates(agent);
CREATE INDEX IF NOT EXISTS idx_pm_updates_type ON pm_updates(update_type);
CREATE INDEX IF NOT EXISTS idx_pm_updates_created ON pm_updates(created_at DESC);
