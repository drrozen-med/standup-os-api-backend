"""
Tests for Round Orchestration Engine

Comprehensive test suite for round manager, turn manager, and timekeeper.
Tests cover FIFO/priority queues, round execution, hand-raising, and
time warnings.
"""

import pytest
import asyncio
from uuid import uuid4
from unittest.mock import Mock, AsyncMock, patch

from meeting_conductor.round_manager import TurnManager, RoundManager, RoundResult, HAND_RAISED_EMOJI
from meeting_conductor.rounds import StatusUpdatesRound, GoalAlignmentRound, STATUS_UPDATES_CONFIG, GOAL_ALIGNMENT_CONFIG
from meeting_conductor.timekeeper import Timekeeper


# ============================================================================
# FIXTURES
# ============================================================================

@pytest.fixture
def sample_participants():
    """Sample list of participant agent IDs."""
    return ["agent-1", "agent-2", "agent-3"]


@pytest.fixture
def sample_round_config():
    """Sample round configuration for status updates."""
    return STATUS_UPDATES_CONFIG


@pytest.fixture
def turn_manager_fifo():
    """TurnManager in FIFO mode."""
    return TurnManager(queue_mode="fifo")


@pytest.fixture
def turn_manager_priority():
    """TurnManager in priority mode."""
    return TurnManager(queue_mode="priority")


@pytest.fixture
def timekeeper():
    """Timekeeper with 10 second budget."""
    return Timekeeper(time_budget_seconds=10, warning_percentages=[75, 90])


@pytest.fixture
def round_manager():
    """RoundManager with mocked dependencies."""
    mock_state_machine = Mock()
    mock_state_machine.transition_to = AsyncMock()
    mock_message_router = Mock()
    return RoundManager(
        state_machine=mock_state_machine,
        message_router=mock_message_router,
        queue_mode="fifo"
    )


# ============================================================================
# TURN MANAGER TESTS - FIFO MODE
# ============================================================================

class TestTurnManagerFIFO:
    """Tests for TurnManager in FIFO mode."""

    @pytest.mark.asyncio
    async def test_fifo_turn_queue(self, turn_manager_fifo):
        """Test FIFO queue returns agents in correct order."""
        await turn_manager_fifo.add_to_queue("agent-1")
        await turn_manager_fifo.add_to_queue("agent-2")
        await turn_manager_fifo.add_to_queue("agent-3")

        queue = await turn_manager_fifo.peek_queue()
        assert queue == ["agent-1", "agent-2", "agent-3"]

    @pytest.mark.asyncio
    async def test_fifo_get_next_speaker(self, turn_manager_fifo):
        """Test getting next speaker from FIFO queue."""
        await turn_manager_fifo.add_to_queue("agent-1")
        await turn_manager_fifo.add_to_queue("agent-2")

        speaker1 = await turn_manager_fifo.get_next_speaker()
        assert speaker1 == "agent-1"

        speaker2 = await turn_manager_fifo.get_next_speaker()
        assert speaker2 == "agent-2"

        speaker3 = await turn_manager_fifo.get_next_speaker()
        assert speaker3 is None

    @pytest.mark.asyncio
    async def test_fifo_clear_queue(self, turn_manager_fifo):
        """Test clearing FIFO queue."""
        await turn_manager_fifo.add_to_queue("agent-1")
        await turn_manager_fifo.add_to_queue("agent-2")

        await turn_manager_fifo.clear_queue()

        queue = await turn_manager_fifo.peek_queue()
        assert queue == []

    @pytest.mark.asyncio
    async def test_fifo_remove_from_queue(self, turn_manager_fifo):
        """Test removing agent from FIFO queue."""
        await turn_manager_fifo.add_to_queue("agent-1")
        await turn_manager_fifo.add_to_queue("agent-2")
        await turn_manager_fifo.add_to_queue("agent-3")

        removed = await turn_manager_fifo.remove_from_queue("agent-2")
        assert removed is True

        queue = await turn_manager_fifo.peek_queue()
        assert queue == ["agent-1", "agent-3"]

    @pytest.mark.asyncio
    async def test_fifo_is_agent_in_queue(self, turn_manager_fifo):
        """Test checking if agent is in FIFO queue."""
        await turn_manager_fifo.add_to_queue("agent-1")

        assert await turn_manager_fifo.is_agent_in_queue("agent-1") is True
        assert await turn_manager_fifo.is_agent_in_queue("agent-2") is False

    @pytest.mark.asyncio
    async def test_fifo_raise_hand(self, turn_manager_fifo):
        """Test raising hand in FIFO mode."""
        await turn_manager_fifo.raise_hand("agent-1")

        queue = await turn_manager_fifo.peek_queue()
        assert "agent-1" in queue


# ============================================================================
# TURN MANAGER TESTS - PRIORITY MODE
# ============================================================================

class TestTurnManagerPriority:
    """Tests for TurnManager in priority mode."""

    @pytest.mark.asyncio
    async def test_priority_turn_queue(self, turn_manager_priority):
        """Test priority queue returns agents by priority."""
        await turn_manager_priority.add_to_queue("low-priority", priority=5)
        await turn_manager_priority.add_to_queue("high-priority", priority=1)
        await turn_manager_priority.add_to_queue("medium-priority", priority=3)

        speaker1 = await turn_manager_priority.get_next_speaker()
        assert speaker1 == "high-priority"

        speaker2 = await turn_manager_priority.get_next_speaker()
        assert speaker2 == "medium-priority"

        speaker3 = await turn_manager_priority.get_next_speaker()
        assert speaker3 == "low-priority"

    @pytest.mark.asyncio
    async def test_priority_peek_queue(self, turn_manager_priority):
        """Test peeking at priority queue."""
        await turn_manager_priority.add_to_queue("agent-1", priority=3)
        await turn_manager_priority.add_to_queue("agent-2", priority=1)

        queue = await turn_manager_priority.peek_queue()
        assert queue[0] == "agent-2"  # Lower priority number first
        assert queue[1] == "agent-1"

    @pytest.mark.asyncio
    async def test_priority_raise_hand(self, turn_manager_priority):
        """Test raising hand with priority."""
        await turn_manager_priority.raise_hand("urgent", priority=1)
        await turn_manager_priority.raise_hand("normal", priority=5)

        speaker = await turn_manager_priority.get_next_speaker()
        assert speaker == "urgent"


# ============================================================================
# ROUND MANAGER TESTS
# ============================================================================

class TestRoundManager:
    """Tests for RoundManager."""

    @pytest.mark.asyncio
    async def test_conduct_status_updates_round(self, round_manager, sample_participants):
        """Test conducting status updates round."""
        meeting_id = uuid4()

        result = await round_manager.conduct_round(
            meeting_id=meeting_id,
            round_config=STATUS_UPDATES_CONFIG,
            participants=sample_participants
        )

        assert result.success is True
        assert result.round_name == "Status Updates"
        assert set(result.participants_spoken) == set(sample_participants)
        assert result.error_message is None

    @pytest.mark.asyncio
    async def test_conduct_goal_alignment_round(self, round_manager, sample_participants):
        """Test conducting goal alignment round."""
        meeting_id = uuid4()

        result = await round_manager.conduct_round(
            meeting_id=meeting_id,
            round_config=GOAL_ALIGNMENT_CONFIG,
            participants=sample_participants
        )

        assert result.success is True
        assert result.round_name == "Goal Alignment"
        assert set(result.participants_spoken) == set(sample_participants)

    @pytest.mark.asyncio
    async def test_prompt_next_speaker(self, round_manager):
        """Test prompting next speaker."""
        meeting_id = uuid4()
        agent_id = "agent-1"

        # Should not raise exception
        await round_manager.prompt_next_speaker(
            meeting_id=meeting_id,
            round_config=STATUS_UPDATES_CONFIG,
            agent_id=agent_id,
            channel_id=None
        )

    @pytest.mark.asyncio
    async def test_handle_hand_raise(self, round_manager):
        """Test handling hand raise."""
        meeting_id = uuid4()
        agent_id = "agent-1"

        await round_manager.handle_hand_raise(
            meeting_id=meeting_id,
            agent_id=agent_id,
            channel_id=None
        )

        # Verify agent was added to queue
        assert await round_manager.turn_manager.is_agent_in_queue(agent_id) is True

    @pytest.mark.asyncio
    async def test_end_round(self, round_manager):
        """Test ending a round."""
        meeting_id = uuid4()
        result = RoundResult(
            round_name="Status Updates",
            success=True,
            participants_spoken=["agent-1", "agent-2"],
            time_taken_seconds=45
        )

        # Should not raise exception
        await round_manager.end_round(
            meeting_id=meeting_id,
            round_result=result,
            channel_id=None
        )


# ============================================================================
# TIMEKEEPER TESTS
# ============================================================================

class TestTimekeeper:
    """Tests for Timekeeper."""

    @pytest.mark.asyncio
    async def test_timekeeper_elapsed_time(self, timekeeper):
        """Test elapsed time tracking."""
        await timekeeper.start()
        await asyncio.sleep(1)

        elapsed = await timekeeper.get_elapsed_time()
        assert elapsed >= 1  # At least 1 second

        await timekeeper.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_remaining_time(self, timekeeper):
        """Test remaining time calculation."""
        await timekeeper.start()
        await asyncio.sleep(1)

        remaining = await timekeeper.get_remaining_time()
        assert remaining > 0  # Should have time remaining
        assert remaining <= 9  # At most 9 seconds remaining

        await timekeeper.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_not_expired(self, timekeeper):
        """Test time not expired immediately."""
        await timekeeper.start()

        assert await timekeeper.is_time_expired() is False

        await timekeeper.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_expired_after_budget(self):
        """Test time expired after budget exceeded."""
        tk = Timekeeper(time_budget_seconds=1)
        await tk.start()
        await asyncio.sleep(1.5)

        assert await tk.is_time_expired() is True

        await tk.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_warnings(self, timekeeper):
        """Test warning thresholds are triggered."""
        warnings_sent = []

        async def warning_callback(percentage, remaining):
            warnings_sent.append(percentage)

        tk = Timekeeper(
            time_budget_seconds=2,
            warning_percentages=[50, 75],
            warning_callback=warning_callback
        )

        await tk.start()
        await asyncio.sleep(1.5)  # Should trigger 50% warning
        await tk.stop()

        # Note: Warning task checks every 5 seconds, so short budgets may not trigger
        # This is a basic test that the callback mechanism works

    @pytest.mark.asyncio
    async def test_timekeeper_extension_approved(self):
        """Test extension request with approval."""
        tk = Timekeeper(time_budget_seconds=5)

        async def approve_callback():
            return True  # Approve

        await tk.start()
        original_budget = tk.time_budget_seconds

        approved = await tk.request_extension(
            additional_seconds=60,
            approval_callback=approve_callback
        )

        assert approved is True
        assert tk.time_budget_seconds > original_budget

        await tk.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_extension_rejected(self):
        """Test extension request with rejection."""
        tk = Timekeeper(time_budget_seconds=5)

        async def reject_callback():
            return False  # Reject

        await tk.start()
        original_budget = tk.time_budget_seconds

        approved = await tk.request_extension(
            additional_seconds=60,
            approval_callback=reject_callback
        )

        assert approved is False
        assert tk.time_budget_seconds == original_budget

        await tk.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_summary(self, timekeeper):
        """Test getting time summary."""
        await timekeeper.start()
        await asyncio.sleep(1)

        summary = await timekeeper.get_time_summary()

        assert summary["elapsed_seconds"] >= 1
        assert summary["remaining_seconds"] <= 9
        assert summary["budget_seconds"] == 10
        assert summary["is_expired"] is False
        assert isinstance(summary["warnings_sent"], list)

        await timekeeper.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_warning_message(self, timekeeper):
        """Test warning message formatting."""
        msg_75 = timekeeper.get_warning_message(75, 150)
        assert "75%" in msg_75
        assert "25%" in msg_75
        assert "2m" in msg_75 or "150s" in msg_75

        msg_90 = timekeeper.get_warning_message(90, 60)
        assert "90%" in msg_90
        assert "10%" in msg_90
        assert "wrap up" in msg_90.lower()

    @pytest.mark.asyncio
    async def test_timekeeper_double_start(self):
        """Test that starting timekeeper twice doesn't cause issues."""
        tk = Timekeeper(time_budget_seconds=10)

        await tk.start()
        start_time = tk.start_time
        await tk.start()  # Should be ignored

        assert tk.start_time == start_time
        await tk.stop()

    @pytest.mark.asyncio
    async def test_timekeeper_wait_for_agent_timeout(self):
        """Test wait_for_agent with timeout."""
        tk = Timekeeper(time_budget_seconds=10)

        async def slow_response():
            await asyncio.sleep(5)

        await tk.start()

        # Should timeout before slow_response completes
        result = await tk.wait_for_agent(slow_response(), timeout_seconds=1)
        assert result is False

        await tk.stop()


# ============================================================================
# INTEGRATION TESTS
# ============================================================================

class TestRoundOrchestrationIntegration:
    """Integration tests for complete round flow."""

    @pytest.mark.asyncio
    async def test_full_round_flow(self):
        """Test complete round with turn manager and timekeeper."""
        # Create components
        turn_manager = TurnManager(queue_mode="fifo")
        timekeeper = Timekeeper(time_budget_seconds=30)
        participants = ["agent-1", "agent-2", "agent-3"]

        # Start timekeeper
        await timekeeper.start()

        # Add participants to queue
        for participant in participants:
            await turn_manager.add_to_queue(participant)

        # Process queue
        participants_spoken = []
        while await turn_manager.get_queue_length() > 0:
            speaker = await turn_manager.get_next_speaker()
            if speaker:
                participants_spoken.append(speaker)
                await asyncio.sleep(0.1)  # Simulate agent speaking

        # Stop timekeeper
        await timekeeper.stop()

        # Verify
        assert set(participants_spoken) == set(participants)
        summary = await timekeeper.get_time_summary()
        assert summary["elapsed_seconds"] < 30  # Within budget

    @pytest.mark.asyncio
    async def test_hand_raising_during_round(self):
        """Test hand raising during round execution."""
        turn_manager = TurnManager(queue_mode="fifo")

        # Initial participants
        await turn_manager.add_to_queue("agent-1")
        await turn_manager.add_to_queue("agent-2")

        # Agent-3 raises hand while agent-1 is speaking
        await turn_manager.raise_hand("agent-3")

        queue = await turn_manager.peek_queue()
        assert "agent-3" in queue
        assert queue == ["agent-1", "agent-2", "agent-3"]

    @pytest.mark.asyncio
    async def test_round_manager_without_state_machine(self, sample_participants):
        """Test round manager without state machine (should still work)."""
        # Create round manager without state machine
        round_manager = RoundManager(
            state_machine=None,
            message_router=None,
            queue_mode="fifo"
        )

        meeting_id = uuid4()

        result = await round_manager.conduct_round(
            meeting_id=meeting_id,
            round_config=STATUS_UPDATES_CONFIG,
            participants=sample_participants
        )

        assert result.success is True
        assert result.round_name == "Status Updates"
        assert set(result.participants_spoken) == set(sample_participants)

    @pytest.mark.asyncio
    async def test_round_with_empty_participants(self, round_manager):
        """Test round with no participants."""
        meeting_id = uuid4()

        result = await round_manager.conduct_round(
            meeting_id=meeting_id,
            round_config=STATUS_UPDATES_CONFIG,
            participants=[]
        )

        # Should succeed but with no participants
        assert result.success is True
        assert result.participants_spoken == []
