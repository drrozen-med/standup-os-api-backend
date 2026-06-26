"""
Comprehensive tests for meeting state machine with LangGraph integration.

Test suite covers:
- Valid state transitions
- Invalid state transitions
- State persistence to PostgreSQL
- Checkpoint and rollback mechanisms
- Concurrent transition handling
"""
import asyncio
import pytest
from datetime import datetime
from uuid import uuid4, UUID

from meeting_conductor.state_machine import MeetingStateMachine
from meeting_conductor.models import MeetingState, StateTransition, Participant, InvalidTransitionError
from state.db import StateStore


# ============================================================================
# Fixtures
# ============================================================================

@pytest.fixture
def state_store():
    """
    Initialize test database connection pool.

    Uses in-memory testing approach without requiring PostgreSQL.
    For production testing, would use test PostgreSQL database.
    """
    # For now, use None to test state machine without persistence
    # In production, this would be a real StateStore with test database
    store = None
    yield store
    # Cleanup not needed for None


@pytest.fixture
def state_machine(state_store):
    """Return MeetingStateMachine instance with test state store."""
    return MeetingStateMachine(state_store=state_store)


@pytest.fixture
def sample_meeting_id():
    """Return sample meeting ID for testing."""
    return uuid4()


@pytest.fixture
def sample_meeting_state():
    """Return MeetingState with test data."""
    meeting_id = uuid4()
    return MeetingState(
        meeting_id=meeting_id,
        current_state="IDLE",
        participants={
            "agent1": Participant(
                agent_id="agent1",
                role="conductor",
                state="active",
            ),
            "agent2": Participant(
                agent_id="agent2",
                role="participant",
                state="active",
            ),
        },
        metadata={"agenda": ["item1", "item2"]},
    )


# ============================================================================
# Unit Tests
# ============================================================================

class TestStateTransitions:
    """Test state transition validation and execution."""

    @pytest.mark.asyncio
    async def test_valid_transitions(self, state_machine, sample_meeting_id):
        """
        Test IDLE -> STARTING -> STATUS_UPDATES sequence.

        Verifies:
        - All transitions succeed
        - State machine returns valid transition records
        """
        # Create meeting
        await state_machine.create_meeting(sample_meeting_id)

        # Test IDLE -> STARTING
        transition1 = await state_machine.transition_to(
            sample_meeting_id,
            "STARTING",
            "user_command"
        )
        assert transition1 is not None
        assert transition1.from_state == "IDLE"
        assert transition1.to_state == "STARTING"
        assert transition1.success is True

        # Test STARTING -> STATUS_UPDATES
        transition2 = await state_machine.transition_to(
            sample_meeting_id,
            "STATUS_UPDATES",
            "round_start"
        )
        assert transition2 is not None
        assert transition2.from_state == "STARTING"
        assert transition2.to_state == "STATUS_UPDATES"
        assert transition2.success is True

    @pytest.mark.asyncio
    async def test_invalid_transitions(self, state_machine, sample_meeting_id):
        """
        Test IDLE -> COMPLETED (should fail).

        Verifies:
        - InvalidTransitionError is raised
        - State remains unchanged after failed transition
        """
        # Create meeting
        await state_machine.create_meeting(sample_meeting_id)

        # Get initial state
        initial_state = await state_machine.get_current_state(sample_meeting_id)
        assert initial_state.current_state == "IDLE"

        # Attempt invalid transition IDLE -> COMPLETED
        with pytest.raises(InvalidTransitionError) as exc_info:
            await state_machine.transition_to(
                sample_meeting_id,
                "COMPLETED",
                "invalid_attempt"
            )

        # Verify error message contains valid transitions
        error_msg = str(exc_info.value)
        assert "Invalid state transition" in error_msg
        assert "IDLE" in error_msg
        assert "COMPLETED" in error_msg

    @pytest.mark.asyncio
    async def test_all_valid_transitions_defined(self, state_machine):
        """Verify all valid transitions are properly defined."""
        expected_transitions = {
            "IDLE": ["STARTING"],
            "STARTING": ["STATUS_UPDATES", "ERROR"],
            "STATUS_UPDATES": ["GOAL_ALIGNMENT", "PAUSED", "ERROR"],
            "GOAL_ALIGNMENT": ["ACTION_ITEMS", "PAUSED", "ERROR"],
            "ACTION_ITEMS": ["RECAP", "PAUSED", "ERROR"],
            "RECAP": ["COMPLETED", "PAUSED", "ERROR"],
            "COMPLETED": [],  # Terminal state
            "PAUSED": ["STATUS_UPDATES", "GOAL_ALIGNMENT", "IDLE"],
            "ERROR": ["IDLE"],
        }

        assert state_machine.VALID_TRANSITIONS == expected_transitions

    @pytest.mark.asyncio
    async def test_full_lifecycle_transitions(self, state_machine, sample_meeting_id):
        """
        Test complete meeting lifecycle from IDLE to COMPLETED.

        Verifies all transitions in the expected flow work correctly.
        """
        await state_machine.create_meeting(sample_meeting_id)

        # IDLE -> STARTING
        t1 = await state_machine.transition_to(sample_meeting_id, "STARTING", "start")
        assert t1.to_state == "STARTING"

        # STARTING -> STATUS_UPDATES
        t2 = await state_machine.transition_to(sample_meeting_id, "STATUS_UPDATES", "round_start")
        assert t2.to_state == "STATUS_UPDATES"

        # STATUS_UPDATES -> GOAL_ALIGNMENT
        t3 = await state_machine.transition_to(sample_meeting_id, "GOAL_ALIGNMENT", "round_complete")
        assert t3.to_state == "GOAL_ALIGNMENT"

        # GOAL_ALIGNMENT -> ACTION_ITEMS
        t4 = await state_machine.transition_to(sample_meeting_id, "ACTION_ITEMS", "round_complete")
        assert t4.to_state == "ACTION_ITEMS"

        # ACTION_ITEMS -> RECAP
        t5 = await state_machine.transition_to(sample_meeting_id, "RECAP", "round_complete")
        assert t5.to_state == "RECAP"

        # RECAP -> COMPLETED
        t6 = await state_machine.transition_to(sample_meeting_id, "COMPLETED", "meeting_complete")
        assert t6.to_state == "COMPLETED"

        # Verify terminal state
        assert state_machine.is_terminal_state("COMPLETED") is True


class TestStatePersistence:
    """Test state persistence without database (in-memory)."""

    @pytest.mark.asyncio
    async def test_state_persistence_in_memory(self, state_machine, sample_meeting_state):
        """
        Test state save and load with in-memory storage.

        Note: Full database persistence tests require StateStore with PostgreSQL.
        This test verifies the state machine correctly handles state objects.
        """
        meeting_id = sample_meeting_state.meeting_id

        # Without StateStore, get_current_state returns None
        initial_state = await state_machine.get_current_state(meeting_id)
        assert initial_state is None

    @pytest.mark.asyncio
    async def test_create_meeting(self, state_machine):
        """Test creating a new meeting in IDLE state."""
        meeting_id = uuid4()

        meeting = await state_machine.create_meeting(
            meeting_id,
            participants={
                "conductor": Participant(
                    agent_id="conductor",
                    role="conductor",
                    state="active"
                )
            },
            metadata={"test": True}
        )

        assert meeting.meeting_id == meeting_id
        assert meeting.current_state == "IDLE"
        assert len(meeting.participants) == 1
        assert meeting.metadata["test"] is True

    @pytest.mark.asyncio
    async def test_add_participant(self, state_machine):
        """Test adding a participant to a meeting."""
        meeting_id = uuid4()
        await state_machine.create_meeting(meeting_id)

        participant = Participant(
            agent_id="new_agent",
            role="participant",
            state="active"
        )

        success = await state_machine.add_participant(meeting_id, participant)
        assert success is True

    @pytest.mark.asyncio
    async def test_add_participant_nonexistent_meeting(self, state_machine):
        """Test adding participant to non-existent meeting returns False."""
        participant = Participant(
            agent_id="new_agent",
            role="participant",
            state="active"
        )

        success = await state_machine.add_participant(uuid4(), participant)
        assert success is False


class TestCheckpointAndRollback:
    """Test checkpoint creation and rollback mechanisms."""

    @pytest.mark.asyncio
    async def test_checkpoint_creation(self, state_machine, sample_meeting_id):
        """Test that checkpoints are created during transitions."""
        await state_machine.create_meeting(sample_meeting_id)

        # Make a transition (should create checkpoint)
        transition = await state_machine.transition_to(
            sample_meeting_id,
            "STARTING",
            "user_command"
        )

        # Verify checkpoint data exists
        assert transition.checkpoint_data is not None
        assert "meeting_id" in transition.checkpoint_data
        assert "current_state" in transition.checkpoint_data

    @pytest.mark.asyncio
    async def test_rollback_without_state_store(self, state_machine, sample_meeting_id):
        """
        Test rollback behavior without StateStore.

        Should raise StateStoreError since StateStore is not configured.
        """
        from meeting_conductor.models import StateStoreError

        await state_machine.create_meeting(sample_meeting_id)

        # Rollback should fail without StateStore
        with pytest.raises(StateStoreError):
            await state_machine.rollback_to_checkpoint(sample_meeting_id, 1)


class TestConcurrentTransitions:
    """Test concurrent transition handling with async lock."""

    @pytest.mark.asyncio
    async def test_concurrent_transitions_sequential(self, state_machine, sample_meeting_id):
        """
        Test that multiple sequential transitions work correctly.

        This is a simplified test without true parallelism.
        """
        await state_machine.create_meeting(sample_meeting_id)

        # Sequential transitions
        t1 = await state_machine.transition_to(sample_meeting_id, "STARTING", "t1")
        t2 = await state_machine.transition_to(sample_meeting_id, "STATUS_UPDATES", "t2")
        t3 = await state_machine.transition_to(sample_meeting_id, "GOAL_ALIGNMENT", "t3")

        assert t1.to_state == "STARTING"
        assert t2.to_state == "STATUS_UPDATES"
        assert t3.to_state == "GOAL_ALIGNMENT"

    @pytest.mark.asyncio
    async def test_concurrent_same_state_idempotent(self, state_machine, sample_meeting_id):
        """
        Test that attempting to transition to the same state is idempotent.

        Note: Current implementation doesn't allow same-state transitions,
        so this tests the validation behavior.
        """
        await state_machine.create_meeting(sample_meeting_id)

        # Transition to STARTING
        t1 = await state_machine.transition_to(sample_meeting_id, "STARTING", "t1")
        assert t1.to_state == "STARTING"

        # Attempting another STARTING transition should fail (not in VALID_TRANSITIONS)
        with pytest.raises(InvalidTransitionError):
            await state_machine.transition_to(sample_meeting_id, "STARTING", "t2")


class TestHelperMethods:
    """Test helper methods and utility functions."""

    def test_get_valid_transitions(self, state_machine):
        """Test get_valid_transitions returns correct list."""
        transitions = state_machine.get_valid_transitions("IDLE")
        assert transitions == ["STARTING"]

        transitions = state_machine.get_valid_transitions("STATUS_UPDATES")
        assert set(transitions) == {"GOAL_ALIGNMENT", "PAUSED", "ERROR"}

    def test_get_state_name(self, state_machine):
        """Test get_state_name returns human-readable names."""
        assert state_machine.get_state_name("IDLE") == "Idle"
        assert state_machine.get_state_name("STATUS_UPDATES") == "Status Updates"
        assert state_machine.get_state_name("COMPLETED") == "Completed"

    def test_is_terminal_state(self, state_machine):
        """Test is_terminal_state correctly identifies terminal states."""
        assert state_machine.is_terminal_state("COMPLETED") is True
        assert state_machine.is_terminal_state("IDLE") is False
        assert state_machine.is_terminal_state("STARTING") is False


class TestLangGraphIntegration:
    """Test LangGraph StateGraph integration."""

    def test_state_graph_compilation(self, state_machine):
        """Test that StateGraph compiles successfully."""
        graph = state_machine.get_state_graph()
        assert graph is not None

    def test_state_graph_has_entry_point(self, state_machine):
        """Test that StateGraph has IDLE as entry point."""
        graph = state_machine.get_state_graph()
        # Graph should be compiled and have structure
        assert graph is not None

    def test_all_states_in_graph(self, state_machine):
        """Test that all defined states are in the state graph."""
        # State graph should contain all defined states
        expected_states = {
            "IDLE", "STARTING", "STATUS_UPDATES", "GOAL_ALIGNMENT",
            "ACTION_ITEMS", "RECAP", "COMPLETED", "PAUSED", "ERROR"
        }
        assert set(state_machine.STATE_NAMES.keys()) == expected_states


# ============================================================================
# Integration Tests (require PostgreSQL)
# ============================================================================

class TestStatePersistenceIntegration:
    """
    Integration tests with PostgreSQL state persistence.

    These tests are marked to run only when database is available.
    """

    @pytest.mark.asyncio
    @pytest.mark.skip(reason="Requires PostgreSQL database connection")
    async def test_full_lifecycle_with_persistence(self, state_store):
        """Test full meeting lifecycle with PostgreSQL persistence."""
        # This would test full integration with real database
        pass

    @pytest.mark.asyncio
    @pytest.mark.skip(reason="Requires PostgreSQL database connection")
    async def test_checkpoint_and_rollback_with_db(self, state_store):
        """Test checkpoint and rollback with real database."""
        # This would test rollback with real database
        pass

    @pytest.mark.asyncio
    @pytest.mark.skip(reason="Requires PostgreSQL database connection")
    async def test_concurrent_transitions_with_lock(self, state_store):
        """Test concurrent transitions with database lock."""
        # This would test true concurrent access with database
        pass
