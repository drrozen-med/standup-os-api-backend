-- Migration 006: Add primitive whitelist columns to agents table
-- Encodes the per-agent primitive ownership matrix from
-- docs/SSOTs/standupOS/revised_thinker_team/03_PRIMITIVES.md.
-- Enforced at runtime by Guard 3 (00_HARD_GUARDS.md).
-- Idempotent: safe to run multiple times.

ALTER TABLE agents
  ADD COLUMN IF NOT EXISTS read_primitives  JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS write_primitives JSONB NOT NULL DEFAULT '[]'::jsonb;

COMMENT ON COLUMN agents.read_primitives  IS 'Whitelist of read primitive names this agent may invoke. Enforced by Guard 3.';
COMMENT ON COLUMN agents.write_primitives IS 'Whitelist of write/analysis primitive names this agent may invoke. Enforced by Guard 3.';
