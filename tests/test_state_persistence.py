"""
Integration tests for state persistence (MEM-04).

Tests the PostgreSQL-backed state persistence and recovery functionality.
"""
import pytest
import asyncio
from datetime import datetime
import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from state import (
    MeetingStatePersistence,
    MeetingState,
    MeetingMessage,
    MeetingPhase,
    Participant,
    recover_meeting_state
)


@pytest.mark.asyncio
async def test_state_persistence():
    """Test saving and loading meeting state."""
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting_test")

    persistence = MeetingStatePersistence(db_url)
    await persistence.initialize()

    try:
        # Create state
        state = MeetingState(
            meeting_id="test-meeting-1",
            current_phase=MeetingPhase.STATUS_UPDATES,
            participants={
                "agent-1": Participant(agent_id="agent-1", role="conductor", status="active")
            },
            agenda=["Status updates", "Goal alignment"],
            action_items=[],
            transcript=[]
        )

        # Save state
        await persistence.save_state(state)

        # Load state
        loaded_state = await persistence.load_state("test-meeting-1")

        assert loaded_state is not None
        assert loaded_state.meeting_id == "test-meeting-1"
        assert loaded_state.current_phase == MeetingPhase.STATUS_UPDATES
        assert "agent-1" in loaded_state.participants

    finally:
        await persistence.close()


@pytest.mark.asyncio
async def test_message_logging():
    """Test logging messages to transcript."""
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting_test")

    persistence = MeetingStatePersistence(db_url)
    await persistence.initialize()

    try:
        # Log message
        message = MeetingMessage(
            meeting_id="test-meeting-1",
            sequence_number=0,
            speaker="agent-1",
            message="Hello from agent",
            message_type="PUBLIC"
        )

        await persistence.log_message(message)

        # Load messages
        messages = await persistence.load_messages("test-meeting-1")

        assert len(messages) == 1
        assert messages[0].speaker == "agent-1"
        assert messages[0].message == "Hello from agent"

    finally:
        await persistence.close()


@pytest.mark.asyncio
async def test_state_recovery():
    """Test state recovery after restart."""
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting_test")

    persistence = MeetingStatePersistence(db_url)
    await persistence.initialize()

    try:
        # Create initial state
        state = await recover_meeting_state(persistence, meeting_id="test-recovery")
        state.current_phase = MeetingPhase.GOAL_ALIGNMENT
        await persistence.save_state(state)

        # Simulate restart - recover state
        recovered_state = await recover_meeting_state(persistence, meeting_id="test-recovery")

        assert recovered_state is not None
        assert recovered_state.current_phase == MeetingPhase.GOAL_ALIGNMENT
        assert recovered_state.meeting_id == "test-recovery"

    finally:
        await persistence.close()


@pytest.mark.asyncio
async def test_state_validation():
    """Test state validation."""
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting_test")

    persistence = MeetingStatePersistence(db_url)
    await persistence.initialize()

    try:
        # Create state with messages
        state = await recover_meeting_state(persistence, meeting_id="test-validation")

        # Add messages with correct sequence
        for i in range(3):
            message = MeetingMessage(
                meeting_id="test-validation",
                sequence_number=i,
                speaker=f"agent-{i}",
                message=f"Message {i}",
                message_type="PUBLIC"
            )
            state.add_message(message)
            await persistence.log_message(message)

        await persistence.save_state(state)

        # Recover and validate
        recovered = await persistence.load_state("test-validation")
        assert recovered is not None
        assert len(recovered.transcript) == 3

    finally:
        await persistence.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
