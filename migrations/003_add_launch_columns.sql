-- Migration 003: Add launch columns to agents table
-- These columns drive cc-launch_v1.sh agent launches.
-- Safe to run multiple times (IF NOT EXISTS).

ALTER TABLE agents
  ADD COLUMN IF NOT EXISTS api_base_url     TEXT,        -- e.g. https://api.z.ai/api/anthropic
  ADD COLUMN IF NOT EXISTS api_key_env_var  TEXT,        -- e.g. ZAI_API_KEY, MINIMAX_API_KEY
  ADD COLUMN IF NOT EXISTS cc_project_dir   TEXT DEFAULT '/home/claude-agent/NurseBridge-prep',
  ADD COLUMN IF NOT EXISTS cc_session_id    TEXT;        -- UUID from ~/.claude/projects/<proj>/*.jsonl for --resume
