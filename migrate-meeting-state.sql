-- ═══════════════════════════════════════════════════════════════════════════════
-- Migration: Add meeting_state to standup_issue_entities
-- ═══════════════════════════════════════════════════════════════════════════════
--
-- Adds meeting_state column to track per-meeting discussion state of agenda items.
-- States:
--   - NOT_STARTED: Item not yet discussed in this meeting
--   - IN_PROGRESS: Currently being discussed
--   - DEFERRED: Deferred to future meeting
--   - RESOLVED: Decision made during meeting
--
-- GitHub Issue: #982
-- Author: shani
-- Date: 2026-04-06

ALTER TABLE standup_issue_entities
ADD COLUMN IF NOT EXISTS meeting_state TEXT
  DEFAULT 'NOT_STARTED'
  CHECK (meeting_state IN ('NOT_STARTED', 'IN_PROGRESS', 'DEFERRED', 'RESOLVED'));
