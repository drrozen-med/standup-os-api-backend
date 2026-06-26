"""
State recovery workflow for meeting state recovery (MEM-04).

Provides functions for recovering meeting state after agent restart,
validating state integrity, and creating snapshots for rollback.
"""
import uuid
from typing import Optional
import structlog

from .models import MeetingState, MeetingPhase, Participant
from .persistence import MeetingStatePersistence


async def recover_meeting_state(
    persistence: MeetingStatePersistence,
    meeting_id: Optional[str] = None
) -> MeetingState:
    """Recover meeting state after interruption.

    Args:
        persistence: MeetingStatePersistence instance
        meeting_id: Optional meeting ID (generates new if not provided)

    Returns:
        MeetingState object (loaded or new)
    """
    logger = structlog.get_logger()

    if meeting_id:
        # Try to load existing state
        state = await persistence.load_state(meeting_id)

        if state:
            logger.info(
                "State recovered",
                meeting_id=meeting_id,
                phase=state.current_phase.value,
                participants=len(state.participants),
                messages=len(state.transcript)
            )

            # Validate state integrity
            validate_state(state)

            return state
        else:
            logger.warning("No existing state found", meeting_id=meeting_id)

    # Create new meeting state
    meeting_id = meeting_id or str(uuid.uuid4())
    state = MeetingState(
        meeting_id=meeting_id,
        current_phase=MeetingPhase.IDLE,
        participants={},
        agenda=[],
        action_items=[],
        transcript=[],
        metadata={"created_for": "morning-meeting"}
    )

    # Save initial state
    await persistence.save_state(state)

    logger.info(
        "New meeting state created",
        meeting_id=meeting_id
    )

    return state


def validate_state(state: MeetingState) -> bool:
    """Validate meeting state integrity.

    Raises:
        ValueError: If state is invalid
    """
    logger = structlog.get_logger()

    # Check required fields
    if not state.meeting_id:
        raise ValueError("meeting_id is required")

    if not isinstance(state.current_phase, MeetingPhase):
        raise ValueError(f"Invalid phase: {state.current_phase}")

    # Check phase transition validity
    if state.current_phase == MeetingPhase.COMPLETED:
        if not state.transcript:
            logger.warning("Completed meeting has empty transcript")

    # Check participants
    for agent_id, participant in state.participants.items():
        if participant.agent_id != agent_id:
            raise ValueError(f"Participant ID mismatch: {agent_id} != {participant.agent_id}")

    # Check transcript sequence
    for i, msg in enumerate(state.transcript):
        if msg.sequence_number != i:
            logger.warning(
                "Transcript sequence mismatch",
                expected=i,
                actual=msg.sequence_number
            )

    logger.info("State validated", meeting_id=state.meeting_id)
    return True


async def create_state_snapshot(
    persistence: MeetingStatePersistence,
    state: MeetingState,
    snapshot_reason: str
) -> str:
    """Create a snapshot of current state for rollback.

    Args:
        persistence: MeetingStatePersistence instance
        state: Current meeting state
        snapshot_reason: Reason for snapshot (e.g., "pre_phase_transition")

    Returns:
        Snapshot ID
    """
    logger = structlog.get_logger()

    snapshot_id = f"{state.meeting_id}_{snapshot_reason}_{state.updated_at.isoformat()}"

    # Store snapshot in metadata
    state.metadata[f"snapshot_{snapshot_reason}"] = {
        "snapshot_id": snapshot_id,
        "phase": state.current_phase.value,
        "participants": list(state.participants.keys()),
        "transcript_length": len(state.transcript),
        "created_at": state.updated_at.isoformat()
    }

    await persistence.save_state(state)

    logger.info(
        "State snapshot created",
        snapshot_id=snapshot_id,
        reason=snapshot_reason
    )

    return snapshot_id
