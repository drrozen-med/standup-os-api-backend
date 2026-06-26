"""
Meeting Conductor Module

This module provides the core meeting orchestration system for the Morning Meeting.
It manages round flow, turn-taking, time allocation, and agent coordination.

Components:
    - models: Pydantic models for meeting state machine
    - rounds: Round definitions (StatusUpdatesRound, GoalAlignmentRound)
    - round_manager: Round orchestration with turn queue and hand-raising
    - timekeeper: Time tracking with warnings and extension handling
    - state_machine: Meeting state transitions
    - orchestrator: Main coordinator for full meeting lifecycle
    - recap_generator: Meeting recap and summary generation
"""

from meeting_conductor.models import (
    MeetingState,
    StateTransition,
    Participant,
    InvalidTransitionError,
    StateStoreError,
)

from meeting_conductor.rounds import (
    BaseRound,
    StatusUpdatesRound,
    GoalAlignmentRound,
    RoundConfig,
    STATUS_UPDATES_CONFIG,
    GOAL_ALIGNMENT_CONFIG,
    get_round,
)

from meeting_conductor.round_manager import (
    TurnManager,
    RoundManager,
    RoundResult,
    HAND_RAISED_EMOJI,
)

from meeting_conductor.timekeeper import Timekeeper

from meeting_conductor.recap_generator import (
    RecapGenerator,
    MeetingRecap,
    Decision,
    ActionItem,
    ParticipantSummary,
    create_recap_generator,
)

from meeting_conductor.orchestrator import (
    MeetingOrchestrator,
    MeetingConfig,
    OrchestratorError,
    create_orchestrator,
)

# State machine imports are optional - require langgraph
try:
    from meeting_conductor.state_machine import (
        MeetingStateMachine,
        create_state_machine,
    )
    _state_machine_available = True
except ImportError:
    _state_machine_available = False

__all__ = [
    # Models
    "MeetingState",
    "StateTransition",
    "Participant",
    "InvalidTransitionError",
    "StateStoreError",
    # Rounds
    "BaseRound",
    "StatusUpdatesRound",
    "GoalAlignmentRound",
    "RoundConfig",
    "STATUS_UPDATES_CONFIG",
    "GOAL_ALIGNMENT_CONFIG",
    "get_round",
    # Round Manager
    "TurnManager",
    "RoundManager",
    "RoundResult",
    "HAND_RAISED_EMOJI",
    # Timekeeper
    "Timekeeper",
    # Recap Generator
    "RecapGenerator",
    "MeetingRecap",
    "Decision",
    "ActionItem",
    "ParticipantSummary",
    "create_recap_generator",
    # Orchestrator
    "MeetingOrchestrator",
    "MeetingConfig",
    "OrchestratorError",
    "create_orchestrator",
]

# Add state machine exports if available
if _state_machine_available:
    __all__.extend(["MeetingStateMachine", "create_state_machine"])
