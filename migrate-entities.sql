-- ═══════════════════════════════════════════════════════════════════════════════
-- StandupOS — Issue Entity Backbone
-- ═══════════════════════════════════════════════════════════════════════════════
--
-- Persistent issue entities that cross-reference concerns across agents and
-- across meetings.  An "entity" is a durable concept (bug, feature, risk)
-- that multiple agents may reference from different perspectives in different
-- sprints.
--
-- Three tables:
--   1. standup_issue_entities       — the entity itself (title, status, owner)
--   2. standup_entity_references    — per-sprint agent perspectives on an entity
--   3. standup_entity_comments      — human (Dr. Rozen) comments / decisions
-- ═══════════════════════════════════════════════════════════════════════════════

-- 1. Issue entities ──────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS standup_issue_entities (
  id           SERIAL       PRIMARY KEY,
  entity_id    UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
  title        TEXT         NOT NULL,
  plain_english TEXT        NOT NULL,
  status       TEXT         NOT NULL DEFAULT 'open'
                            CHECK (status IN ('open','investigating','resolved','deferred','escalated')),
  github_issues TEXT[]      DEFAULT '{}',
  owner_agent  TEXT,
  priority     TEXT         DEFAULT 'medium'
                            CHECK (priority IN ('critical','high','medium','low')),
  created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  resolved_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_entities_status ON standup_issue_entities(status);
CREATE INDEX IF NOT EXISTS idx_entities_github ON standup_issue_entities USING GIN(github_issues);


-- 2. Entity references (agent perspectives per sprint) ──────────────────────

CREATE TABLE IF NOT EXISTS standup_entity_references (
  id           SERIAL       PRIMARY KEY,
  entity_id    UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
  sprint_id    TEXT         NOT NULL,
  agent        TEXT         NOT NULL,
  section      TEXT         NOT NULL,
  perspective  TEXT         NOT NULL,
  sentiment    TEXT         DEFAULT 'neutral'
                            CHECK (sentiment IN ('fixed','broken','blocked','monitoring','neutral','progressing')),
  created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_entity_refs_entity ON standup_entity_references(entity_id);
CREATE INDEX IF NOT EXISTS idx_entity_refs_sprint ON standup_entity_references(sprint_id);


-- 3. Human comments / decisions ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS standup_entity_comments (
  id           SERIAL       PRIMARY KEY,
  entity_id    UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
  sprint_id    TEXT,
  author       TEXT         NOT NULL DEFAULT 'dr_rozen',
  comment      TEXT         NOT NULL,
  action_taken TEXT,
  created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_entity_comments_entity ON standup_entity_comments(entity_id);
