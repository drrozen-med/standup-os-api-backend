"""
State persistence layer for meeting state recovery (MEM-04).

Provides PostgreSQL-backed persistence for meeting state, enabling agents
to recover full context after restart or interruption.

Usage:
    from state import MeetingStatePersistence, recover_meeting_state

    # Initialize persistence
    persistence = MeetingStatePersistence(db_url="postgresql://...")
    await persistence.initialize()

    # Recover state (creates new if not found)
    state = await recover_meeting_state(persistence, meeting_id="...")

    # Save state on each event
    await persistence.save_state(state)

    # Log messages
    await persistence.log_message(message)
"""

from .models import (
    MeetingState,
    MeetingMessage,
    MeetingPhase,
    Participant
)
from .persistence import MeetingStatePersistence
from .recovery import (
    recover_meeting_state,
    validate_state,
    create_state_snapshot
)
from .db import StateStore, StateStoreContext

__all__ = [
    # Models
    "MeetingState",
    "MeetingMessage",
    "MeetingPhase",
    "Participant",

    # Persistence (Phase 1)
    "MeetingStatePersistence",

    # Recovery (Phase 1)
    "recover_meeting_state",
    "validate_state",
    "create_state_snapshot",

    # State Store (Phase 2 - LangGraph integration)
    "StateStore",
    "StateStoreContext",
]
