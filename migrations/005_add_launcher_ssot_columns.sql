-- Migration 005: Add launcher SSOT columns to agents table
-- Drives the generic launcher (apps/standup-os/ai-team-members/launch-agent.sh)
-- and the cron runner (agent-cron-runner.sh).
-- Idempotent: safe to run multiple times.
--
-- NOTE: Spec called this "004_add_launcher_ssot_columns.sql" but
-- 004_add_12h_goals.sql already exists in this directory, so this
-- migration is renumbered to 005.

ALTER TABLE agents
  ADD COLUMN IF NOT EXISTS cadence_seconds          INTEGER,      -- cron interval; NULL = no cron
  ADD COLUMN IF NOT EXISTS orchestrator_module      TEXT,         -- e.g. rafael-orchestrator.py; NULL = no brain
  ADD COLUMN IF NOT EXISTS personality_prompt_path  TEXT,         -- repo-relative path to .md profile
  ADD COLUMN IF NOT EXISTS mm_channel_id            TEXT,         -- mattermost channel for cycle summaries
  ADD COLUMN IF NOT EXISTS last_cycle_at            TIMESTAMPTZ;  -- last orchestrator tick (Pulse observability)

COMMENT ON COLUMN agents.cadence_seconds          IS 'Cron interval in seconds; NULL means companion/worker (no cron). E.g. 3600 funnel, 5400 architect.';
COMMENT ON COLUMN agents.orchestrator_module      IS 'Filename of orchestrator .py inside apps/standup-os/ai-team-members/. NULL for companions/workers.';
COMMENT ON COLUMN agents.personality_prompt_path  IS 'Repo-relative path to the agent personality prompt markdown file.';
COMMENT ON COLUMN agents.mm_channel_id            IS 'Mattermost channel id where the agent posts cycle summaries / DMs.';
COMMENT ON COLUMN agents.last_cycle_at            IS 'Timestamp of the last successful orchestrator cycle. Read by Pulse for staleness detection.';
