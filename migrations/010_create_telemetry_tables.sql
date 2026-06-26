-- Migration 010: Telemetry tables (StandupOS Observability Layer 1)
-- Source: docs/SSOTs/standupOS/revised_thinker_team/02_DATA_MODEL.md §Telemetry tables
-- Guard 5 (00_HARD_GUARDS.md): every primitive call writes a primitive_call_log row.
-- Idempotent: safe to re-run.
--
-- Notes for production reality:
--   * pm_thinking and experiments tables don't yet exist in prod (PR #2488 future work).
--     We declare thinking_id and experiment_id as plain UUID/INT columns (no FK) so
--     this migration applies cleanly today; a follow-up migration can add the FKs.
--   * agent_heartbeats already exists with a different (legacy) schema. We additively
--     ALTER it to include the SSOT-required columns (ts, cycle_id, phase, message)
--     without touching legacy columns. The Pulse staleness check uses MAX(ts).

-- One row per agent cycle execution.
CREATE TABLE IF NOT EXISTS agent_cycles (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_slug      TEXT NOT NULL,
  cycle_kind      TEXT NOT NULL,            -- 'pulse' | 'build' | 'validator' | 'retro'
  started_at      TIMESTAMPTZ DEFAULT now(),
  ended_at        TIMESTAMPTZ,
  status          TEXT NOT NULL,            -- 'running' | 'completed' | 'failed' | 'timeout'
  tokens_in       INT,
  tokens_out      INT,
  cost_usd        NUMERIC(8,4),
  output_summary  TEXT,
  error_message   TEXT,
  thinking_id     INT,
  experiment_id   UUID,

  CONSTRAINT cycle_status CHECK (status IN ('running','completed','failed','timeout'))
);

CREATE INDEX IF NOT EXISTS idx_cycles_agent_started ON agent_cycles(agent_slug, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_cycles_status ON agent_cycles(status) WHERE status IN ('running','failed');

-- One row per primitive invocation (Guard 5 contract).
CREATE TABLE IF NOT EXISTS primitive_call_log (
  id              BIGSERIAL PRIMARY KEY,
  cycle_id        UUID REFERENCES agent_cycles(id) ON DELETE CASCADE,
  agent_slug      TEXT NOT NULL,
  primitive_name  TEXT NOT NULL,
  invoked_at      TIMESTAMPTZ DEFAULT now(),
  duration_ms     INT,
  status          TEXT NOT NULL,            -- 'success' | 'error' | 'timeout'
  inputs_hash     TEXT,
  outputs_hash    TEXT,
  error           TEXT,

  CONSTRAINT primitive_status CHECK (status IN ('success','error','timeout'))
);

CREATE INDEX IF NOT EXISTS idx_primitives_cycle ON primitive_call_log(cycle_id, invoked_at);
CREATE INDEX IF NOT EXISTS idx_primitives_errors ON primitive_call_log(agent_slug, invoked_at)
  WHERE status IN ('error','timeout');

-- Proof-of-life. Pulse staleness check uses MAX(ts) per agent.
-- Legacy table already exists with a different schema; we additively add SSOT columns.
CREATE TABLE IF NOT EXISTS agent_heartbeats (
  id              BIGSERIAL PRIMARY KEY,
  agent_slug      TEXT NOT NULL,
  ts              TIMESTAMPTZ DEFAULT now(),
  cycle_id        UUID,
  phase           TEXT,                     -- 'boot' | 'data_fetch' | 'thinking' | 'writing' | 'reporting' | 'idle'
  message         TEXT
);

ALTER TABLE agent_heartbeats ADD COLUMN IF NOT EXISTS ts        TIMESTAMPTZ DEFAULT now();
ALTER TABLE agent_heartbeats ADD COLUMN IF NOT EXISTS cycle_id  UUID;
ALTER TABLE agent_heartbeats ADD COLUMN IF NOT EXISTS phase     TEXT;
ALTER TABLE agent_heartbeats ADD COLUMN IF NOT EXISTS message   TEXT;

CREATE INDEX IF NOT EXISTS idx_heartbeat_agent_recent ON agent_heartbeats(agent_slug, ts DESC);
