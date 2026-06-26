"""
Minimal models for meeting state to avoid circular imports.

This module contains only the basic models needed for state persistence
without dependencies on other modules.
"""

from typing import Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime
from uuid import UUID, uuid4


class Participant(BaseModel):
    """Meeting participant state."""

    agent_id: str
    role: str = Field(description="Participant role: conductor, participant, observer")
    state: str = Field(default="active", description="Current participant state")
    last_spoke: Optional[datetime] = Field(default=None, description="Last activity timestamp")
    metadata: Dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(
        json_encoders={datetime: lambda v: v.isoformat() if v else None}, use_enum_values=False
    )


class MeetingState(BaseModel):
    """Complete meeting state for state machine."""

    meeting_id: UUID = Field(default_factory=uuid4)
    current_state: str = Field(default="IDLE", description="Current meeting state")
    previous_state: Optional[str] = Field(
        default=None, description="Previous state before transition"
    )
    started_at: datetime = Field(default_factory=datetime.utcnow, description="Meeting start time")
    updated_at: datetime = Field(default_factory=datetime.utcnow, description="Last state update")
    participants: Dict[str, Participant] = Field(
        default_factory=dict, description="Meeting participants by agent_id"
    )
    current_round: Optional[str] = Field(default=None, description="Current active round")
    round_config: Dict[str, Any] = Field(
        default_factory=dict, description="Round-specific configuration"
    )
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional meeting data")

    model_config = ConfigDict(json_encoders={UUID: str, datetime: lambda v: v.isoformat()})

    def add_participant(self, participant: Participant) -> None:
        """Add or update a participant in the meeting."""
        self.participants[participant.agent_id] = participant
        self.updated_at = datetime.utcnow()

    def get_participant(self, agent_id: str) -> Optional[Participant]:
        """Get participant by agent ID."""
        return self.participants.get(agent_id)

    def update_state(self, new_state: str) -> None:
        """Update meeting state, tracking previous state."""
        self.previous_state = self.current_state
        self.current_state = new_state
        self.updated_at = datetime.utcnow()


class StateTransition(BaseModel):
    """Record of a state transition event."""

    id: Optional[int] = Field(default=None, description="Transition record ID")
    meeting_id: UUID = Field(description="Associated meeting ID")
    from_state: str = Field(description="Source state")
    to_state: str = Field(description="Destination state")
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="Transition timestamp")
    trigger: str = Field(description="What caused this transition")
    success: bool = Field(default=True, description="Transition success status")
    error: Optional[str] = Field(default=None, description="Error message if failed")
    checkpoint_data: Optional[Dict[str, Any]] = Field(
        default=None, description="Full state snapshot for rollback"
    )

    model_config = ConfigDict(json_encoders={UUID: str, datetime: lambda v: v.isoformat()})
