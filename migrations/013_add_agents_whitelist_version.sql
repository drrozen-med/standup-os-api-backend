-- Migration 013: Add agents.whitelist_version for cache invalidation
--
-- Codex Finding 4 (#2647): primitive whitelist cache had no runtime invalidation.
-- Strategy B + C combined:
--   B) Read-primitives use a 60s TTL cache, revalidated by polling whitelist_version.
--   C) Write-primitives + CRITICAL_DENYLIST always do a fresh DB read (no caching).
--
-- This migration adds the version column + an UPDATE trigger that bumps
-- whitelist_version whenever read_primitives or write_primitives change.
-- The cache lookup becomes a single-row SELECT of whitelist_version, which is
-- cheap (~1ms) and lets stale caches detect change immediately.
--
-- Idempotent: safe to re-run. Trigger uses CREATE OR REPLACE FUNCTION + DROP
-- TRIGGER IF EXISTS so re-applying does not fail.

ALTER TABLE agents
  ADD COLUMN IF NOT EXISTS whitelist_version BIGINT NOT NULL DEFAULT 1;

COMMENT ON COLUMN agents.whitelist_version IS
  'Monotonic counter bumped on every UPDATE of read_primitives or write_primitives. '
  'Used by BasePrimitive cache invalidation (Codex Finding 4 / issue #2647).';

CREATE OR REPLACE FUNCTION bump_agents_whitelist_version()
RETURNS TRIGGER AS $$
BEGIN
  -- Only bump when the whitelist columns actually changed. IS DISTINCT FROM
  -- handles NULLs symmetrically.
  IF (NEW.read_primitives  IS DISTINCT FROM OLD.read_primitives) OR
     (NEW.write_primitives IS DISTINCT FROM OLD.write_primitives) THEN
    NEW.whitelist_version := COALESCE(OLD.whitelist_version, 0) + 1;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS agents_whitelist_version_bump ON agents;

CREATE TRIGGER agents_whitelist_version_bump
  BEFORE UPDATE OF read_primitives, write_primitives ON agents
  FOR EACH ROW
  EXECUTE FUNCTION bump_agents_whitelist_version();
