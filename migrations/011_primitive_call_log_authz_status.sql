-- Migration 011: extend primitive_call_log.status with QW-4 authorization values.
-- Source: docs/SSOTs/standupOS/revised_thinker_team/00_HARD_GUARDS.md Guard 3.
-- Adds 'unauthorized' (whitelist miss) and 'denied_critical' (critical denylist hit)
-- as valid CHECK values so blocked attempts are observable in primitive_call_log.
-- Idempotent: safe to re-run.

ALTER TABLE primitive_call_log
  DROP CONSTRAINT IF EXISTS primitive_status;

ALTER TABLE primitive_call_log
  ADD CONSTRAINT primitive_status
  CHECK (status IN ('success','error','timeout','unauthorized','denied_critical'));
