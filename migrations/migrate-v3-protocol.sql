-- StandupOS PostgreSQL Migration v3 — Meeting Protocol (#910)
-- Run: psql -h 34.126.168.55 -U taxonomy_admin -d pnle_philippines -f migrate-v3-protocol.sql
--
-- Every statement in every meeting gets stored with timestamps.
-- Like government cabinet meeting minutes — full audit trail.
-- NOTE: The backend auto-creates this table on first POST /api/v1/protocol call,
-- but this migration is provided for manual/CI use.

CREATE TABLE IF NOT EXISTS standup_meeting_protocol (
  id                  SERIAL       PRIMARY KEY,
  protocol_id         UUID         NOT NULL DEFAULT gen_random_uuid(),
  sprint_id           TEXT         NOT NULL,
  entity_id           UUID,

  -- Timing
  timestamp           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  meeting_minute      INTEGER,     -- minutes since meeting started

  -- Who
  speaker             TEXT         NOT NULL, -- 'orchestrator', 'rafael', 'shani', etc.
  addressed_to        TEXT,                  -- who was this directed at (NULL = group)

  -- What
  entry_type          TEXT         NOT NULL CHECK (entry_type IN (
    'agenda_item',        -- orchestrator introduces entity
    'adversarial_prompt', -- orchestrator asks adversarial question
    'agent_response',     -- agent responds
    'follow_up',          -- orchestrator follow-up question
    'cross_examination',  -- agent challenges another agent
    'human_input',        -- founder speaks
    'decision',           -- orchestrator records decision
    'synthesis',          -- agent summarizes discussion
    'backroom'            -- future: private side conversation
  )),

  -- Content
  content             TEXT         NOT NULL,
  adversarial_variant TEXT,        -- 'find_contradictions', 'devils_advocate', etc.

  -- Metadata
  response_chars      INTEGER,     -- length of response
  response_source     TEXT         CHECK (response_source IN ('api', 'tmux_capture', 'mattermost', 'human_fe')),
  round_number        INTEGER,     -- discussion round number within entity

  created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_protocol_sprint  ON standup_meeting_protocol(sprint_id);
CREATE INDEX IF NOT EXISTS idx_protocol_entity  ON standup_meeting_protocol(entity_id);
CREATE INDEX IF NOT EXISTS idx_protocol_speaker ON standup_meeting_protocol(speaker);
