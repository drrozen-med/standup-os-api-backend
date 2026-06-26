-- 007_create_experiment_state_log.sql
-- QW-1: append-only state log + state-machine trigger.
-- Idempotent: CREATE OR REPLACE FUNCTION + DROP TRIGGER IF EXISTS + CREATE TRIGGER.

CREATE TABLE IF NOT EXISTS experiment_state_log (
  id              BIGSERIAL PRIMARY KEY,
  experiment_id   UUID NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  from_state      TEXT,
  to_state        TEXT NOT NULL,
  reason          TEXT,
  agent_slug      TEXT NOT NULL,
  ts              TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_state_log_experiment ON experiment_state_log(experiment_id, ts);

CREATE OR REPLACE FUNCTION enforce_experiment_state_transitions()
RETURNS TRIGGER AS $$
DECLARE
  legal_transitions JSONB := '{
    "pending": ["shipped","killed"],
    "shipped": ["smoke_passed","broken"],
    "smoke_passed": ["signal_watching"],
    "signal_watching": ["ready_for_retro","insufficient_signal"],
    "ready_for_retro": ["analyzed"],
    "broken": ["killed","shipped"],
    "analyzed": ["archived"],
    "killed": ["archived"],
    "insufficient_signal": ["archived"]
  }'::JSONB;
BEGIN
  IF OLD.state = NEW.state THEN
    RETURN NEW;
  END IF;
  IF NOT (legal_transitions->OLD.state ? NEW.state) THEN
    RAISE EXCEPTION 'Illegal state transition % -> % on experiment %',
      OLD.state, NEW.state, NEW.id;
  END IF;
  INSERT INTO experiment_state_log (experiment_id, from_state, to_state, agent_slug, ts)
  VALUES (
    NEW.id,
    OLD.state,
    NEW.state,
    COALESCE(current_setting('app.current_agent', true), 'unknown'),
    now()
  );
  NEW.state_changed_at := now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_experiments_state ON experiments;
CREATE TRIGGER trg_experiments_state
  BEFORE UPDATE OF state ON experiments
  FOR EACH ROW EXECUTE FUNCTION enforce_experiment_state_transitions();
