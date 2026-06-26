-- Migration v4: GitHub Issues as SSOT (#1448 Phase 1)
-- Creates sync log table for tracking webhook events

CREATE TABLE IF NOT EXISTS standup_github_sync_log (
    id                    BIGSERIAL    PRIMARY KEY,
    github_issue_number   INT,
    github_event          TEXT,
    entity_id             UUID,
    synced_at             TIMESTAMPTZ  DEFAULT NOW(),
    raw_payload           JSONB
);

CREATE INDEX IF NOT EXISTS idx_sync_log_issue
    ON standup_github_sync_log(github_issue_number);

CREATE INDEX IF NOT EXISTS idx_sync_log_synced
    ON standup_github_sync_log(synced_at);
