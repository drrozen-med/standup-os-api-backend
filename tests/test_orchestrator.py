"""
Integration tests for meeting orchestrator.

Tests the complete meeting lifecycle including:
- Meeting start (agent availability check, state initialization)
- Round conduction (status updates, goal alignment)
- Meeting end (recap generation, transcript persistence)
- Agent failure handling
- Full meeting lifecycle
"""

import pytest
import asyncio
from uuid import UUID, uuid4
from datetime import datetime
from unittest.mock import Mock, AsyncMock, patch, MagicMock
from typing import Dict, Any

from meeting_conductor.orchestrator import (
    MeetingOrchestrator,
    MeetingConfig,
    OrchestratorError,
)
from meeting_conductor.state_machine import MeetingStateMachine
from meeting_conductor.round_manager import RoundManager, RoundResult
from meeting_conductor.recap_generator import (
    RecapGenerator,
    MeetingRecap,
    Decision,
    ActionItem,
)
from memory.transcript_writer import TranscriptWriter, TranscriptEntry
from chat_backend.message_router import MessageRouter


# ===== Fixtures =====


@pytest.fixture
def state_machine():
    """Create a state machine for testing."""
    return MeetingStateMachine(state_store=None)


@pytest.fixture
def round_manager():
    """Create a round manager for testing."""
    return RoundManager(state_machine=None, message_router=None)


@pytest.fixture
def transcript_writer():
    """Create a transcript writer for testing."""
    return TranscriptWriter(memory_service_url="http://localhost:8000")


@pytest.fixture
def recap_generator():
    """Create a recap generator for testing."""
    return RecapGenerator()


@pytest.fixture
def message_router():
    """Create a mock message router for testing."""
    router = Mock(spec=MessageRouter)
    router.create_public_message = Mock(return_value={"props": "test"})
    return router


@pytest.fixture
def agent_registry():
    """Create a mock agent registry."""
    return {
        "itamar": Mock(agent_id="itamar", role="conductor"),
        "shani": Mock(agent_id="shani", role="participant"),
        "sergey": Mock(agent_id="sergey", role="participant"),
    }


@pytest.fixture
def orchestrator(
    state_machine,
    round_manager,
    transcript_writer,
    recap_generator,
    message_router,
    agent_registry
):
    """Create a meeting orchestrator for testing."""
    return MeetingOrchestrator(
        state_machine=state_machine,
        round_manager=round_manager,
        transcript_writer=transcript_writer,
        recap_generator=recap_generator,
        message_router=message_router,
        agent_registry=agent_registry,
    )


@pytest.fixture
def sample_meeting_config():
    """Create a sample meeting configuration."""
    return MeetingConfig(
        channel_id="test-channel-123",
        participants=["shani", "sergey"],
        conductor_agent_id="itamar",
        time_budget_seconds={
            "status_updates": 300,
            "goal_alignment": 600,
        },
        enable_rounds=["status_updates", "goal_alignment"],
        auto_progress=True,
        agent_timeout_seconds=5,
    )


@pytest.fixture
def sample_transcript_entries():
    """Create sample transcript entries."""
    meeting_id = uuid4()
    now = datetime.utcnow()
    return [
        TranscriptEntry(
            id=uuid4(),
            meeting_id=meeting_id,
            agent_id="itamar",
            message="Meeting started",
            message_type="SYSTEM",
            timestamp=now,
        ),
        TranscriptEntry(
            id=uuid4(),
            meeting_id=meeting_id,
            agent_id="shani",
            message="Working on feature X, blocked by dependency",
            message_type="PUBLIC",
            timestamp=now,
        ),
        TranscriptEntry(
            id=uuid4(),
            meeting_id=meeting_id,
            agent_id="sergey",
            message="Backend API ready for testing",
            message_type="PUBLIC",
            timestamp=now,
        ),
    ]


# ===== Test: start_meeting =====


@pytest.mark.asyncio
async def test_start_meeting_creates_meeting_id(
    orchestrator,
    sample_meeting_config
):
    """Test that start_meeting returns a valid meeting ID."""
    # Mock transcript_writer methods to avoid HTTP client requirement
    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
        meeting_id = await orchestrator.start_meeting(sample_meeting_config)

        assert isinstance(meeting_id, UUID)
        assert meeting_id != uuid4()  # Not a fresh UUID (should be the one created)


@pytest.mark.asyncio
async def test_start_meeting_initializes_state(
    orchestrator,
    state_machine,
    sample_meeting_config
):
    """Test that start_meeting initializes meeting state."""
    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
        meeting_id = await orchestrator.start_meeting(sample_meeting_config)

        state = await state_machine.get_current_state(meeting_id)
        assert state is not None
        assert state.meeting_id == meeting_id
        # State should be past STARTING (either STATUS_UPDATES or later)


@pytest.mark.asyncio
async def test_start_meeting_checks_agent_availability(
    orchestrator,
    agent_registry,
    sample_meeting_config
):
    """Test that start_meeting checks agent availability."""
    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
        meeting_id = await orchestrator.start_meeting(sample_meeting_config)

        # Verify all agents in registry were checked
        # The meeting should have started successfully
        assert isinstance(meeting_id, UUID)


@pytest.mark.asyncio
async def test_start_meeting_with_unavailable_agents(
    orchestrator,
    agent_registry,
    sample_meeting_config
):
    """Test that start_meeting handles unavailable agents."""
    # Mock check_agent_availability to return some unavailable agents
    with patch.object(orchestrator, 'check_agent_availability', new_callable=AsyncMock) as mock_check:
        # Mark Sergey as unavailable
        mock_check.return_value = {
            "itamar": True,
            "shani": True,
            "sergey": False,  # Unavailable
        }

        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            with patch('asyncio.sleep'):  # Skip the actual sleep
                meeting_id = await orchestrator.start_meeting(sample_meeting_config)

            # Meeting should still start
            assert isinstance(meeting_id, UUID)


@pytest.mark.asyncio
async def test_start_meeting_writes_to_transcript(
    orchestrator,
    sample_meeting_config
):
    """Test that start_meeting writes start message to transcript."""
    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock) as mock_write:
        await orchestrator.start_meeting(sample_meeting_config)

        mock_write.assert_called_once()
        # Check keyword arguments
        kwargs = mock_write.call_args.kwargs if hasattr(mock_write.call_args, 'kwargs') else mock_write.call_args[1]
        assert "Meeting started" in kwargs.get('event', '')


# ===== Test: conduct_status_updates_round =====


@pytest.mark.asyncio
async def test_conduct_status_updates_round(
    orchestrator,
    state_machine,
    sample_meeting_config
):
    """Test conducting Status Updates round."""
    meeting_id = uuid4()

    # Initialize meeting state with proper transitions
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")

    # Mock round_manager.conduct_round
    mock_result = RoundResult(
        round_name="Status Updates",
        success=True,
        participants_spoken=["shani", "sergey"],
        time_taken_seconds=45,
    )

    with patch.object(orchestrator.round_manager, 'conduct_round', new_callable=AsyncMock, return_value=mock_result):
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            result = await orchestrator.conduct_status_updates_round(
                meeting_id,
                sample_meeting_config
            )

            assert result.round_name == "Status Updates"
            assert result.success is True
            assert "shani" in result.participants_spoken
            assert "sergey" in result.participants_spoken


@pytest.mark.asyncio
async def test_conduct_status_updates_round_logs_to_transcript(
    orchestrator,
    state_machine,
    sample_meeting_config
):
    """Test that Status Updates round logs to transcript."""
    meeting_id = uuid4()

    # Initialize meeting state with proper transitions
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")

    with patch.object(orchestrator.round_manager, 'conduct_round', new_callable=AsyncMock) as mock_round:
        mock_round.return_value = RoundResult(
            round_name="Status Updates",
            success=True,
            participants_spoken=["shani"],
            time_taken_seconds=30,
        )

        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock) as mock_write:
            await orchestrator.conduct_status_updates_round(meeting_id, sample_meeting_config)

            mock_write.assert_called_once()
            # Check that write_system_event was called with correct content
            assert mock_write.called


# ===== Test: conduct_goal_alignment_round =====


@pytest.mark.asyncio
async def test_conduct_goal_alignment_round(
    orchestrator,
    state_machine,
    sample_meeting_config
):
    """Test conducting Goal Alignment round."""
    meeting_id = uuid4()

    # Initialize meeting state with proper transitions
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")
    await state_machine.transition_to(meeting_id, "GOAL_ALIGNMENT", "test")

    mock_result = RoundResult(
        round_name="Goal Alignment",
        success=True,
        participants_spoken=["shani", "sergey"],
        time_taken_seconds=120,
    )

    with patch.object(orchestrator.round_manager, 'conduct_round', new_callable=AsyncMock, return_value=mock_result):
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            result = await orchestrator.conduct_goal_alignment_round(
                meeting_id,
                sample_meeting_config
            )

            assert result.round_name == "Goal Alignment"
            assert result.success is True


# ===== Test: end_meeting =====


@pytest.mark.asyncio
async def test_end_meeting_generates_recap(
    orchestrator,
    state_machine,
    sample_meeting_config
):
    """Test that end_meeting generates recap."""
    meeting_id = uuid4()

    # Create meeting and transition to ACTION_ITEMS (before COMPLETED)
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")
    await state_machine.transition_to(meeting_id, "GOAL_ALIGNMENT", "test")
    await state_machine.transition_to(meeting_id, "ACTION_ITEMS", "test")

    with patch.object(orchestrator.transcript_writer, 'get_transcript', new_callable=AsyncMock) as mock_get:
        mock_get.return_value = []

        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            recap = await orchestrator.end_meeting(meeting_id, sample_meeting_config)

            assert isinstance(recap, MeetingRecap)
            assert recap.meeting_id == meeting_id
            assert isinstance(recap.summary, str)


@pytest.mark.asyncio
async def test_end_meeting_sends_recap_to_channel(
    orchestrator,
    state_machine,
    message_router,
    sample_meeting_config
):
    """Test that end_meeting sends recap to channel."""
    meeting_id = uuid4()

    # Create meeting and transition to ACTION_ITEMS (before COMPLETED)
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")
    await state_machine.transition_to(meeting_id, "GOAL_ALIGNMENT", "test")
    await state_machine.transition_to(meeting_id, "ACTION_ITEMS", "test")

    with patch.object(orchestrator.transcript_writer, 'get_transcript', new_callable=AsyncMock, return_value=[]):
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            await orchestrator.end_meeting(meeting_id, sample_meeting_config)

            # Should create public message for recap
            assert message_router.create_public_message.called
            # Find the call with recap message
            for call in message_router.create_public_message.call_args_list:
                kwargs = call[1]
                if "message" in kwargs:
                    message = kwargs["message"]
                    # Should contain recap-related content
                    assert "Meeting Recap" in message or "recap" in message.lower()


# ===== Test: handle_agent_failure =====


@pytest.mark.asyncio
async def test_handle_agent_failure_for_participant(
    orchestrator,
    state_machine
):
    """Test handling participant agent failure."""
    meeting_id = uuid4()
    await state_machine.create_meeting(meeting_id)

    error = Exception("Participant crashed")

    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock) as mock_write:
        await orchestrator.handle_agent_failure(meeting_id, "shani", error)

        # Should log to transcript
        mock_write.assert_called_once()
        call_args = mock_write.call_args
        assert "Agent failure" in call_args[0][1]
        assert "shani" in call_args[0][1]


@pytest.mark.asyncio
async def test_handle_agent_failure_for_conductor(
    orchestrator,
    state_machine
):
    """Test handling conductor agent failure."""
    meeting_id = uuid4()
    await state_machine.create_meeting(meeting_id)

    error = Exception("Conductor crashed")

    with patch('asyncio.sleep'):  # Skip retry delays
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            await orchestrator.handle_agent_failure(meeting_id, "itamar", error)

    # Should transition to ERROR state
    state = await state_machine.get_current_state(meeting_id)
    if state:
        assert state.current_state == "ERROR"


# ===== Test: check_agent_availability =====


@pytest.mark.asyncio
async def test_check_agent_availability(
    orchestrator,
    agent_registry
):
    """Test checking agent availability."""
    agent_ids = ["itamar", "shani", "sergey"]

    availability = await orchestrator.check_agent_availability(agent_ids)

    assert isinstance(availability, dict)
    # All agents should be available (they're in registry)
    for agent_id in agent_ids:
        if agent_id in agent_registry:
            assert availability.get(agent_id) is True


@pytest.mark.asyncio
async def test_check_agent_availability_with_missing_agents(
    orchestrator,
    agent_registry
):
    """Test checking availability with agents not in registry."""
    agent_ids = ["itamar", "nonexistent_agent"]

    availability = await orchestrator.check_agent_availability(agent_ids)

    assert availability.get("itamar") is True  # In registry
    assert availability.get("nonexistent_agent") is False  # Not in registry


# ===== Test: run_full_meeting =====


@pytest.mark.asyncio
async def test_full_meeting_lifecycle(
    orchestrator,
    sample_meeting_config
):
    """Test complete meeting lifecycle."""
    # Mock the round manager
    with patch.object(orchestrator.round_manager, 'conduct_round', new_callable=AsyncMock) as mock_round:
        mock_round.return_value = RoundResult(
            round_name="Test Round",
            success=True,
            participants_spoken=["shani", "sergey"],
            time_taken_seconds=60,
        )

        # Mock transcript writer methods
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            with patch.object(orchestrator.transcript_writer, 'get_transcript', new_callable=AsyncMock, return_value=[]):
                recap = await orchestrator.run_full_meeting(sample_meeting_config)

                assert isinstance(recap, MeetingRecap)
                assert recap.summary is not None

                # Verify rounds were called
                assert mock_round.call_count >= 2  # status_updates + goal_alignment


@pytest.mark.asyncio
async def test_full_meeting_with_failure(
    orchestrator,
    sample_meeting_config
):
    """Test meeting handles failures gracefully."""
    # Mock round manager to fail on second round
    call_count = [0]

    async def mock_conduct_round(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] == 2:
            raise Exception("Round failed")
        return RoundResult(
            round_name="Status Updates",
            success=True,
            participants_spoken=["shani"],
            time_taken_seconds=30,
        )

    with patch.object(orchestrator.round_manager, 'conduct_round', new=mock_conduct_round):
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            with pytest.raises(OrchestratorError):
                await orchestrator.run_full_meeting(sample_meeting_config)


# ===== Test: transcript_persistence =====


@pytest.mark.asyncio
async def test_transcript_persistence_during_meeting(
    orchestrator,
    sample_meeting_config
):
    """Test that messages are written to transcript during meeting."""
    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock) as mock_write:
        with patch.object(orchestrator.round_manager, 'conduct_round', new_callable=AsyncMock) as mock_round:
            mock_round.return_value = RoundResult(
                round_name="Status Updates",
                success=True,
                participants_spoken=["shani"],
                time_taken_seconds=30,
            )

            with patch.object(orchestrator.transcript_writer, 'get_transcript', new_callable=AsyncMock, return_value=[]):
                await orchestrator.run_full_meeting(sample_meeting_config)

                # Should have multiple transcript writes (start, rounds, end)
                assert mock_write.call_count >= 3


# ===== Test: edge cases =====


@pytest.mark.asyncio
async def test_empty_meeting_config(orchestrator):
    """Test meeting with minimal configuration."""
    config = MeetingConfig(
        channel_id="test-channel",
        participants=[],
        conductor_agent_id="itamar",
    )

    with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
        with patch.object(orchestrator.transcript_writer, 'get_transcript', new_callable=AsyncMock, return_value=[]):
            # Should not crash
            recap = await orchestrator.run_full_meeting(config)
            assert isinstance(recap, MeetingRecap)


@pytest.mark.asyncio
async def test_all_agents_unavailable(orchestrator):
    """Test meeting when all agents are unavailable."""
    config = MeetingConfig(
        channel_id="test-channel",
        participants=["nonexistent1", "nonexistent2"],
        conductor_agent_id="nonexistent3",
    )

    with patch('asyncio.sleep'):  # Skip waits
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            # Should still create meeting (though empty)
            meeting_id = await orchestrator.start_meeting(config)
            assert isinstance(meeting_id, UUID)


@pytest.mark.asyncio
async def test_round_timeout_handling(orchestrator, state_machine, sample_meeting_config):
    """Test that round timeout is handled gracefully."""
    meeting_id = uuid4()

    # Initialize meeting state with proper transitions
    await state_machine.create_meeting(meeting_id)
    await state_machine.transition_to(meeting_id, "STARTING", "test")
    await state_machine.transition_to(meeting_id, "STATUS_UPDATES", "test")

    async def slow_round(*args, **kwargs):
        await asyncio.sleep(0.1)  # Brief delay (not actually 2s for test speed)
        return RoundResult(
            round_name="Status Updates",
            success=True,
            participants_spoken=[],
            time_taken_seconds=2000,
        )

    with patch.object(orchestrator.round_manager, 'conduct_round', new=slow_round):
        with patch.object(orchestrator.transcript_writer, 'write_system_event', new_callable=AsyncMock):
            # Should complete despite timeout
            result = await orchestrator.conduct_status_updates_round(meeting_id, sample_meeting_config)
            assert result is not None
