"""
Pydantic models for meeting state (MEM-04).

Meeting state models provide the data structures for persisting and recovering
meeting context across agent restarts and interruptions.
"""
from typing import Optional, Dict, List, Any
from pydantic import BaseModel, Field
from datetime import datetime
from enum import Enum


class MeetingPhase(str, Enum):
    """Meeting lifecycle phases."""
    IDLE = "idle"
    STARTING = "starting"
    STATUS_UPDATES = "status_updates"
    GOAL_ALIGNMENT = "goal_alignment"
    ACTION_ITEMS = "action_items"
    RECAP = "recap"
    COMPLETED = "completed"
    PAUSED = "paused"
    ERROR = "error"


class MeetingMessage(BaseModel):
    """Individual message in meeting transcript."""
    id: Optional[str] = None
    meeting_id: str
    sequence_number: int
    speaker: str  # Agent ID or user name
    message: str
    message_type: str  # PUBLIC, PRIVATE, BACKGROUND, SYSTEM
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    metadata: Optional[Dict[str, Any]] = None

    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }


class Participant(BaseModel):
    """Meeting participant state."""
    agent_id: str
    role: str  # conductor, participant, observer
    status: str  # active, inactive, error
    last_active: Optional[datetime] = None
    metadata: Optional[Dict[str, Any]] = None


class MeetingState(BaseModel):
    """Complete meeting state for persistence."""
    meeting_id: str
    current_phase: MeetingPhase = MeetingPhase.IDLE
    participants: Dict[str, Participant] = Field(default_factory=dict)
    agenda: List[str] = Field(default_factory=list)
    action_items: List[Dict[str, Any]] = Field(default_factory=list)
    transcript: List[MeetingMessage] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    def add_message(self, message: MeetingMessage):
        """Add message to transcript."""
        self.transcript.append(message)
        self.updated_at = datetime.utcnow()

    def update_phase(self, phase: MeetingPhase):
        """Update meeting phase."""
        self.current_phase = phase
        self.updated_at = datetime.utcnow()

    def get_participant(self, agent_id: str) -> Optional[Participant]:
        """Get participant by agent ID."""
        return self.participants.get(agent_id)

    def add_participant(self, participant: Participant):
        """Add or update participant."""
        self.participants[participant.agent_id] = participant
        self.updated_at = datetime.utcnow()
