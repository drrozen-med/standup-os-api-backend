-- Meeting state persistence schema (MEM-04)
-- Supports meeting state recovery with PostgreSQL-backed storage

-- Meeting state table
CREATE TABLE IF NOT EXISTS meeting_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id VARCHAR(255) NOT NULL UNIQUE,
    current_phase VARCHAR(50) NOT NULL DEFAULT 'idle',
    participants JSONB NOT NULL DEFAULT '{}',
    agenda JSONB NOT NULL DEFAULT '[]',
    action_items JSONB NOT NULL DEFAULT '[]',
    transcript JSONB NOT NULL DEFAULT '[]',
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),

    CONSTRAINT valid_phase CHECK (current_phase IN (
        'idle', 'starting', 'status_updates', 'goal_alignment',
        'action_items', 'recap', 'completed', 'paused', 'error'
    ))
);

-- Indexes for meeting_states
CREATE INDEX IF NOT EXISTS idx_meeting_states_meeting_id ON meeting_states(meeting_id);
CREATE INDEX IF NOT EXISTS idx_meeting_states_updated_at ON meeting_states(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_meeting_states_current_phase ON meeting_states(current_phase);

-- Meeting messages table (transcript persistence)
CREATE TABLE IF NOT EXISTS meeting_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id VARCHAR(255) NOT NULL,
    sequence_number INTEGER NOT NULL,
    speaker VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    message_type VARCHAR(20) NOT NULL,
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    metadata JSONB,

    CONSTRAINT valid_message_type CHECK (message_type IN (
        'PUBLIC', 'PRIVATE', 'BACKGROUND', 'SYSTEM'
    )),
    CONSTRAINT unique_sequence UNIQUE (meeting_id, sequence_number)
);

-- Indexes for meeting_messages
CREATE INDEX IF NOT EXISTS idx_meeting_messages_meeting_time ON meeting_messages(meeting_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_meeting_messages_speaker ON meeting_messages(speaker);
CREATE INDEX IF NOT EXISTS idx_meeting_messages_sequence ON meeting_messages(meeting_id, sequence_number);

-- Function to update updated_at timestamp
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Trigger to auto-update updated_at
DROP TRIGGER IF EXISTS update_meeting_states_updated_at ON meeting_states;
CREATE TRIGGER update_meeting_states_updated_at
    BEFORE UPDATE ON meeting_states
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- State transitions table (for checkpoint and rollback support)
-- This table tracks all state transitions for meeting flow recovery
CREATE TABLE IF NOT EXISTS state_transitions (
    id SERIAL PRIMARY KEY,
    meeting_id UUID NOT NULL,
    from_state VARCHAR(50) NOT NULL,
    to_state VARCHAR(50) NOT NULL,
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    trigger VARCHAR(100) NOT NULL,
    success BOOLEAN NOT NULL DEFAULT TRUE,
    error_msg TEXT,
    checkpoint_data JSONB,

    CONSTRAINT valid_transition_states CHECK (from_state IN (
        'IDLE', 'STARTING', 'STATUS_UPDATES', 'GOAL_ALIGNMENT',
        'ACTION_ITEMS', 'RECAP', 'COMPLETED', 'PAUSED', 'ERROR'
    ) AND to_state IN (
        'IDLE', 'STARTING', 'STATUS_UPDATES', 'GOAL_ALIGNMENT',
        'ACTION_ITEMS', 'RECAP', 'COMPLETED', 'PAUSED', 'ERROR'
    ))
);

-- Indexes for state_transitions
CREATE INDEX IF NOT EXISTS idx_state_transitions_meeting_id ON state_transitions(meeting_id);
CREATE INDEX IF NOT EXISTS idx_state_transitions_timestamp ON state_transitions(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_state_transitions_states ON state_transitions(from_state, to_state);
