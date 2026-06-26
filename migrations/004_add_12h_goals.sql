-- ============================================================================
-- 004_add_12h_goals.sql
-- ============================================================================
-- Adds the 12-hour goal loop: metric registry, per-agent goals, and cached
-- metric snapshots. Every agent has AT MOST one active goal at a time,
-- anchored to a measurable metric. Injection script reads active goal every
-- 90 min and prepends it to the agent's context.
--
-- SSOT: .claude/skills/twelve-hour-goals/SKILL.md
-- Spec: the "Executive Loop" — report + 4 options + pick + inject + repeat
-- ============================================================================

BEGIN;

-- ── metric_queries: the registry of measurable numbers ─────────────────────
CREATE TABLE IF NOT EXISTS metric_queries (
    metric_key       VARCHAR(100) PRIMARY KEY,
    description      TEXT NOT NULL,
    query_type       VARCHAR(20) NOT NULL CHECK (query_type IN ('sql', 'posthog', 'http')),
    query_body       TEXT NOT NULL,
    target_service   VARCHAR(50),
    unit             VARCHAR(20),
    direction        VARCHAR(10) NOT NULL CHECK (direction IN ('up', 'down')),
    created_at       TIMESTAMPTZ DEFAULT NOW(),
    updated_at       TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT metric_key_format CHECK (metric_key ~ '^[a-z][a-z0-9_]{2,99}$')
);

COMMENT ON TABLE metric_queries IS 'Registry of named measurable numbers. Every 12h goal links to one.';
COMMENT ON COLUMN metric_queries.direction IS '"up" = higher-is-better, "down" = lower-is-better. Determines whether threshold > or < baseline.';

-- ── metric_snapshots: cached values (refreshed by cron every ~5 min) ───────
CREATE TABLE IF NOT EXISTS metric_snapshots (
    id           SERIAL PRIMARY KEY,
    metric_key   VARCHAR(100) NOT NULL REFERENCES metric_queries(metric_key) ON DELETE CASCADE,
    value        NUMERIC NOT NULL,
    computed_at  TIMESTAMPTZ DEFAULT NOW(),
    error        TEXT  -- NULL on success; populated on query failure
);

CREATE INDEX IF NOT EXISTS idx_metric_snapshots_latest
    ON metric_snapshots(metric_key, computed_at DESC);

COMMENT ON TABLE metric_snapshots IS 'Cached metric values. Goal-value lookups read the latest row per metric_key.';

-- ── agent_goals_12h: the actual 12-hour goal per agent ─────────────────────
CREATE TABLE IF NOT EXISTS agent_goals_12h (
    id                 SERIAL PRIMARY KEY,
    agent              VARCHAR(50) NOT NULL,
    goal               TEXT NOT NULL,
    metric_key         VARCHAR(100) NOT NULL REFERENCES metric_queries(metric_key),
    baseline_value     NUMERIC,
    success_threshold  NUMERIC NOT NULL,
    deadline           TIMESTAMPTZ NOT NULL,
    rationale          TEXT NOT NULL,
    sync_id            VARCHAR(100),
    status             VARCHAR(20) NOT NULL DEFAULT 'active'
                         CHECK (status IN ('active', 'completed', 'missed', 'cancelled')),
    final_value        NUMERIC,
    closed_at          TIMESTAMPTZ,
    created_at         TIMESTAMPTZ DEFAULT NOW(),

    -- Enforce the brake in the schema as well as in Pydantic
    CONSTRAINT goal_length       CHECK (char_length(goal) >= 30),
    CONSTRAINT rationale_length  CHECK (char_length(rationale) >= 80),
    CONSTRAINT deadline_future   CHECK (deadline > created_at)
);

-- At most one active goal per agent — hard constraint
CREATE UNIQUE INDEX IF NOT EXISTS idx_goals_12h_one_active_per_agent
    ON agent_goals_12h(agent) WHERE status = 'active';

-- Fast lookup for injector (common query: active goal for one agent)
CREATE INDEX IF NOT EXISTS idx_goals_12h_agent_status
    ON agent_goals_12h(agent, status);

COMMENT ON TABLE agent_goals_12h IS '12-hour goal per agent. Enforced: one active at a time, rationale ≥ 80 chars, goal ≥ 30 chars, deadline in future.';

COMMIT;
