"""
LangGraph-based meeting state machine for meeting orchestration.

This module provides the MeetingStateMachine class that manages meeting lifecycle
with checkpoint-based rollback capability using LangGraph for orchestration.
"""
import asyncio
from typing import Optional, Dict, Any, Callable
from datetime import datetime
from uuid import UUID

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from meeting_conductor.models import (
    MeetingState,
    StateTransition,
    Participant,
    InvalidTransitionError,
    StateStoreError,
)
from state.db import StateStore


class MeetingStateMachine:
    """
    LangGraph-based state machine for meeting orchestration.

    Manages meeting lifecycle through defined states (IDLE, STARTING, STATUS_UPDATES,
    GOAL_ALIGNMENT, COMPLETED) with checkpoint-based rollback capability.

    Attributes:
        state_store: StateStore for PostgreSQL persistence
        state_graph: Compiled LangGraph StateGraph for meeting flow
        _transition_lock: asyncio.Lock for concurrent transition safety

    State Constants:
        STATE_IDLE: Initial state, meeting not started
        STATE_STARTING: Meeting initialization in progress
        STATE_STATUS_UPDATES: Status updates round active
        STATE_GOAL_ALIGNMENT: Goal alignment round active
        STATE_COMPLETED: Meeting finished successfully
        STATE_ERROR: Meeting encountered error
        STATE_PAUSED: Meeting paused (can be resumed)

    Valid Transitions:
        IDLE -> STARTING
        STARTING -> STATUS_UPDATES | ERROR
        STATUS_UPDATES -> GOAL_ALIGNMENT | PAUSED | ERROR
        GOAL_ALIGNMENT -> COMPLETED | PAUSED | ERROR
        PAUSED -> STATUS_UPDATES | GOAL_ALIGNMENT | IDLE
        ERROR -> IDLE
    """

    # State constants
    STATE_IDLE = "IDLE"
    STATE_STARTING = "STARTING"
    STATE_STATUS_UPDATES = "STATUS_UPDATES"
    STATE_GOAL_ALIGNMENT = "GOAL_ALIGNMENT"
    STATE_ACTION_ITEMS = "ACTION_ITEMS"
    STATE_RECAP = "RECAP"
    STATE_COMPLETED = "COMPLETED"
    STATE_PAUSED = "PAUSED"
    STATE_ERROR = "ERROR"

    # Valid state transitions
    VALID_TRANSITIONS: Dict[str, list[str]] = {
        STATE_IDLE: [STATE_STARTING],
        STATE_STARTING: [STATE_STATUS_UPDATES, STATE_ERROR],
        STATE_STATUS_UPDATES: [STATE_GOAL_ALIGNMENT, STATE_PAUSED, STATE_ERROR],
        STATE_GOAL_ALIGNMENT: [STATE_ACTION_ITEMS, STATE_PAUSED, STATE_ERROR],
        STATE_ACTION_ITEMS: [STATE_RECAP, STATE_PAUSED, STATE_ERROR],
        STATE_RECAP: [STATE_COMPLETED, STATE_PAUSED, STATE_ERROR],
        STATE_COMPLETED: [],  # Terminal state
        STATE_PAUSED: [STATE_STATUS_UPDATES, STATE_GOAL_ALIGNMENT, STATE_IDLE],
        STATE_ERROR: [STATE_IDLE],  # Recovery path
    }

    # Human-readable state names
    STATE_NAMES: Dict[str, str] = {
        STATE_IDLE: "Idle",
        STATE_STARTING: "Starting",
        STATE_STATUS_UPDATES: "Status Updates",
        STATE_GOAL_ALIGNMENT: "Goal Alignment",
        STATE_ACTION_ITEMS: "Action Items",
        STATE_RECAP: "Recap",
        STATE_COMPLETED: "Completed",
        STATE_PAUSED: "Paused",
        STATE_ERROR: "Error",
    }

    def __init__(self, state_store: Optional[StateStore] = None):
        """
        Initialize MeetingStateMachine.

        Args:
            state_store: StateStore for PostgreSQL persistence (optional, for testing)
        """
        self.state_store = state_store
        self.state_graph = self._build_state_graph()
        self._transition_lock = asyncio.Lock()
        self._checkpoint_id_counter = 0
        # In-memory state cache for when state_store is None (testing)
        self._in_memory_state: Dict[UUID, MeetingState] = {}

    def _build_state_graph(self) -> StateGraph:
        """
        Build LangGraph StateGraph for meeting flow.

        Creates a state graph with nodes for each meeting state and edges
        for valid transitions.

        Returns:
            Compiled LangGraph StateGraph
        """
        # Define state graph structure
        builder = StateGraph(dict)  # State is a dict for LangGraph

        # Add nodes for each state
        for state_name in self.STATE_NAMES.keys():
            builder.add_node(state_name, self._create_state_node(state_name))

        # Define edges for valid transitions
        for from_state, to_states in self.VALID_TRANSITIONS.items():
            for to_state in to_states:
                if to_state == self.STATE_COMPLETED:
                    builder.add_edge(from_state, END)
                else:
                    builder.add_edge(from_state, to_state)

        # Set entry point
        builder.set_entry_point(self.STATE_IDLE)

        # Compile with memory checkpoint saver
        memory_saver = MemorySaver()
        return builder.compile(checkpointer=memory_saver)

    def _create_state_node(self, state_name: str) -> Callable:
        """
        Create a LangGraph node function for a state.

        Args:
            state_name: Name of the state

        Returns:
            Node function for LangGraph
        """
        def node_function(state: Dict[str, Any]) -> Dict[str, Any]:
            """Update state with current state name."""
            return {
                "current_state": state_name,
                "updated_at": datetime.utcnow().isoformat(),
            }
        return node_function

    def _validate_transition(self, from_state: str, to_state: str) -> None:
        """
        Validate that a transition is allowed.

        Args:
            from_state: Source state
            to_state: Destination state

        Raises:
            InvalidTransitionError: If transition is not valid
        """
        valid_transitions = self.VALID_TRANSITIONS.get(from_state, [])
        if to_state not in valid_transitions:
            raise InvalidTransitionError(from_state, to_state, valid_transitions)

    async def transition_to(
        self,
        meeting_id: UUID,
        new_state: str,
        trigger: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StateTransition:
        """
        Transition meeting to a new state with checkpointing.

        Validates transition, creates checkpoint before transition, updates state,
        and persists to PostgreSQL.

        Args:
            meeting_id: Unique meeting identifier
            new_state: Destination state
            trigger: What caused this transition (user_command, timeout, etc.)
            metadata: Optional additional metadata for this transition

        Returns:
            StateTransition object describing the transition

        Raises:
            InvalidTransitionError: If transition is not valid
            StateStoreError: If state persistence fails
        """
        async with self._transition_lock:
            # Get current state
            current_state = await self.get_current_state(meeting_id)
            if current_state is None:
                # Create new meeting state
                current_state = MeetingState(meeting_id=meeting_id)
                from_state = self.STATE_IDLE
            else:
                from_state = current_state.current_state

            # Validate transition
            self._validate_transition(from_state, new_state)

            # Create checkpoint before transition
            checkpoint_data = None
            if current_state:
                checkpoint_data = current_state.model_dump(mode="json")

            # Create transition record
            transition = StateTransition(
                meeting_id=meeting_id,
                from_state=from_state,
                to_state=new_state,
                trigger=trigger,
                checkpoint_data=checkpoint_data,
            )

            # Update state
            if current_state:
                current_state.update_state(new_state)
                if metadata:
                    current_state.metadata.update(metadata)

            # Persist to state store if available, otherwise use in-memory cache
            if self.state_store and current_state:
                await self.state_store.save_state(meeting_id, current_state)
                # Save transition for checkpointing
                await self.state_store.save_transition(meeting_id, transition)
            elif current_state:
                # Use in-memory state cache for testing
                self._in_memory_state[meeting_id] = current_state

            return transition

    async def rollback_to_checkpoint(
        self,
        meeting_id: UUID,
        checkpoint_id: int,
    ) -> bool:
        """
        Rollback meeting state to a previous checkpoint.

        Loads checkpoint from state_transitions table and restores meeting_state
        to the checkpoint's state.

        Args:
            meeting_id: Unique meeting identifier
            checkpoint_id: Transition record ID to rollback to

        Returns:
            True if rollback succeeded, False otherwise

        Raises:
            StateStoreError: If state store operations fail
        """
        if not self.state_store:
            raise StateStoreError("StateStore not configured for rollback")

        async with self._transition_lock:
            # Load checkpoint
            checkpoint = await self.state_store.get_checkpoint(meeting_id, checkpoint_id)
            if not checkpoint:
                return False

            # Restore state from checkpoint
            if checkpoint.checkpoint_data:
                restored_state = MeetingState(**checkpoint.checkpoint_data)

                # Save restored state
                await self.state_store.save_state(meeting_id, restored_state)

                # Create rollback transition record
                rollback_transition = StateTransition(
                    meeting_id=meeting_id,
                    from_state=restored_state.current_state,
                    to_state=restored_state.current_state,
                    trigger="rollback",
                    checkpoint_data=None,
                )
                await self.state_store.save_transition(meeting_id, rollback_transition)

                return True

            return False

    async def get_current_state(self, meeting_id: UUID) -> Optional[MeetingState]:
        """
        Get current meeting state from state store or in-memory cache.

        Args:
            meeting_id: Unique meeting identifier

        Returns:
            MeetingState if found, None otherwise
        """
        if self.state_store:
            return await self.state_store.load_state(meeting_id)
        else:
            # Use in-memory cache for testing
            return self._in_memory_state.get(meeting_id)

    def get_state_graph(self) -> StateGraph:
        """
        Get the compiled LangGraph StateGraph.

        Returns:
            Compiled StateGraph for visualization or execution

        Example:
            To visualize the graph:
                graph = machine.get_state_graph()
                graph.print_ascii()
        """
        return self.state_graph

    async def create_meeting(
        self,
        meeting_id: UUID,
        participants: Optional[Dict[str, Participant]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MeetingState:
        """
        Create a new meeting in IDLE state.

        Args:
            meeting_id: Unique meeting identifier
            participants: Optional initial participants dict
            metadata: Optional meeting metadata

        Returns:
            Created MeetingState

        Raises:
            StateStoreError: If state persistence fails
        """
        state = MeetingState(
            meeting_id=meeting_id,
            current_state=self.STATE_IDLE,
            participants=participants or {},
            metadata=metadata or {},
        )

        if self.state_store:
            await self.state_store.save_state(meeting_id, state)
        else:
            # Use in-memory cache for testing
            self._in_memory_state[meeting_id] = state

        return state

    async def add_participant(
        self,
        meeting_id: UUID,
        participant: Participant,
    ) -> bool:
        """
        Add or update a participant in the meeting.

        Args:
            meeting_id: Unique meeting identifier
            participant: Participant to add/update

        Returns:
            True if participant added, False if meeting not found

        Raises:
            StateStoreError: If state persistence fails
        """
        state = await self.get_current_state(meeting_id)
        if not state:
            return False

        state.add_participant(participant)

        if self.state_store:
            await self.state_store.save_state(meeting_id, state)
        else:
            # Use in-memory cache for testing
            self._in_memory_state[meeting_id] = state

        return True

    def get_valid_transitions(self, current_state: str) -> list[str]:
        """
        Get list of valid destination states from current state.

        Args:
            current_state: Current meeting state

        Returns:
            List of valid destination states
        """
        return self.VALID_TRANSITIONS.get(current_state, []).copy()

    def get_state_name(self, state: str) -> str:
        """
        Get human-readable name for a state.

        Args:
            state: State constant (e.g., STATE_IDLE)

        Returns:
            Human-readable state name
        """
        return self.STATE_NAMES.get(state, state)

    def is_terminal_state(self, state: str) -> bool:
        """
        Check if a state is terminal (no outgoing transitions).

        Args:
            state: State to check

        Returns:
            True if state is terminal, False otherwise
        """
        return len(self.VALID_TRANSITIONS.get(state, [])) == 0

    async def get_meeting_transitions(
        self,
        meeting_id: UUID,
    ) -> list[StateTransition]:
        """
        Get all transitions for a meeting.

        Args:
            meeting_id: Unique meeting identifier

        Returns:
            List of StateTransition objects, ordered newest first

        Raises:
            StateStoreError: If state store query fails
        """
        if not self.state_store:
            return []

        return await self.state_store.get_transitions(meeting_id)


# Convenience function for creating a state machine
def create_state_machine(
    state_store: Optional[StateStore] = None,
) -> MeetingStateMachine:
    """
    Create a MeetingStateMachine instance.

    Args:
        state_store: Optional StateStore for persistence

    Returns:
        Configured MeetingStateMachine
    """
    return MeetingStateMachine(state_store=state_store)
