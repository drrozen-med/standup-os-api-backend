"""
Meeting recap generation.

This module provides the RecapGenerator class for generating meeting summaries,
extracting decisions, and identifying action items from meeting transcripts.

This is a template-based MVP implementation. LLM-based intelligent summarization
will be added in Phase 5 (Meeting Intelligence Layer).
"""

from typing import Optional, List, Dict, Any
from datetime import datetime
from uuid import UUID, uuid4
import structlog
from pydantic import BaseModel, Field

from memory.transcript_writer import TranscriptEntry

logger = structlog.get_logger()


class Decision(BaseModel):
    """
    A decision made during a meeting.

    Represents a key decision that was made, including what was decided,
    who was involved, and when it happened.

    Attributes:
        id: Unique identifier for this decision
        topic: What the decision was about
        decision: The actual decision that was made
        participants_involved: List of agents involved in the decision
        timestamp: When the decision was made
    """
    id: UUID = Field(default_factory=uuid4)
    topic: str = Field(description="What the decision was about")
    decision: str = Field(description="The actual decision that was made")
    participants_involved: List[str] = Field(
        default_factory=list,
        description="List of agents involved in the decision"
    )
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="When the decision was made")

    class Config:
        json_encoders = {
            UUID: str,
            datetime: lambda v: v.isoformat()
        }


class ActionItem(BaseModel):
    """
    An action item identified during a meeting.

    Represents a task or follow-up that needs to be done.

    Attributes:
        id: Unique identifier for this action item
        description: What needs to be done
        assigned_to: Agent responsible for the action
        priority: Priority level (high, medium, low)
        status: Current status (pending, in_progress, completed)
        due_date: Optional due date
    """
    id: UUID = Field(default_factory=uuid4)
    description: str = Field(description="What needs to be done")
    assigned_to: Optional[str] = Field(default=None, description="Agent responsible")
    priority: str = Field(default="medium", description="Priority level (high, medium, low)")
    status: str = Field(default="pending", description="Status (pending, in_progress, completed)")
    due_date: Optional[datetime] = Field(default=None, description="Due date")

    class Config:
        json_encoders = {
            UUID: str,
            datetime: lambda v: v.isoformat() if v else None
        }


class ParticipantSummary(BaseModel):
    """
    Summary of a participant's contributions.

    Captures how many messages a participant sent and what topics they covered.

    Attributes:
        agent_id: Agent identifier
        message_count: Number of messages sent
        topics_covered: List of topics mentioned
        key_contributions: Key points or contributions made
    """
    agent_id: str = Field(description="Agent identifier")
    message_count: int = Field(default=0, description="Number of messages sent")
    topics_covered: List[str] = Field(default_factory=list, description="Topics mentioned")
    key_contributions: List[str] = Field(
        default_factory=list,
        description="Key points or contributions"
    )


class MeetingRecap(BaseModel):
    """
    Complete meeting recap summary.

    Contains the overall summary, decisions, action items, round summaries,
    and participant contributions.

    Attributes:
        meeting_id: Meeting this recap is for
        summary: Overall meeting summary
        duration_seconds: How long the meeting lasted
        participants: List of participant agent IDs
        decisions: List of decisions made
        action_items: List of action items identified
        round_summaries: Summary for each round (status_updates, goal_alignment)
        participant_summaries: Summary of each participant's contributions
        timestamp: When the recap was generated
    """
    meeting_id: UUID = Field(description="Meeting this recap is for")
    summary: str = Field(description="Overall meeting summary")
    duration_seconds: int = Field(default=0, description="Meeting duration in seconds")
    participants: List[str] = Field(default_factory=list, description="Participant agent IDs")
    decisions: List[Decision] = Field(default_factory=list, description="Decisions made")
    action_items: List[ActionItem] = Field(default_factory=list, description="Action items")
    round_summaries: Dict[str, str] = Field(
        default_factory=dict,
        description="Summary for each round"
    )
    participant_summaries: Dict[str, ParticipantSummary] = Field(
        default_factory=dict,
        description="Participant contributions"
    )
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="When generated")

    class Config:
        json_encoders = {
            UUID: str,
            datetime: lambda v: v.isoformat()
        }


class RecapGenerator:
    """
    Generate meeting recaps from transcripts.

    The RecapGenerator analyzes meeting transcripts to extract key information,
    summarize discussions, identify decisions, and flag action items.

    This is a template-based MVP. Future versions will use LLMs for intelligent
    summarization (planned for Phase 5).

    Attributes:
        llm_client: Optional LLM client for intelligent summarization (future)
        logger: Structlog logger instance

    Example:
        generator = RecapGenerator()
        recap = await generator.generate_recap(
            meeting_id=uuid.uuid4(),
            transcript=transcript_entries,
            participants=["itamar", "shani", "sergey"]
        )
    """

    # Decision detection patterns (template-based)
    DECISION_PATTERNS = [
        "decided to",
        "agreed on",
        "concluded that",
        "it's decided",
        "we will",
        "going to",
        "final decision",
        "settle on"
    ]

    # Action item detection patterns (template-based)
    ACTION_PATTERNS = [
        "need to",
        "should",
        "follow up",
        "action item",
        "todo",
        "task for",
        "assigned to",
        "responsible for"
    ]

    def __init__(self, llm_client: Optional[Any] = None):
        """
        Initialize RecapGenerator.

        Args:
            llm_client: Optional LLM client for intelligent summarization
        """
        self.llm_client = llm_client
        self.logger = logger.bind(component="RecapGenerator")

        if llm_client:
            self.logger.info("RecapGenerator initialized with LLM client")
        else:
            self.logger.info("RecapGenerator initialized (template-based mode)")

    async def generate_recap(
        self,
        meeting_id: UUID,
        transcript: List[TranscriptEntry],
        participants: List[str]
    ) -> MeetingRecap:
        """
        Generate a complete meeting recap.

        Analyzes the transcript for:
        - Overall summary
        - Key decisions made
        - Action items discussed
        - Round summaries
        - Participant contributions

        Args:
            meeting_id: Meeting to generate recap for
            transcript: List of transcript entries
            participants: List of participant agent IDs

        Returns:
            MeetingRecap with full summary

        Example:
            recap = await generator.generate_recap(
                meeting_id=uuid.uuid4(),
                transcript=entries,
                participants=["itamar", "shani"]
            )
        """
        self.logger.info(
            "Generating meeting recap",
            meeting_id=str(meeting_id),
            transcript_length=len(transcript),
            participants=participants
        )

        # Calculate duration
        duration = 0
        if transcript:
            first_time = transcript[0].timestamp
            last_time = transcript[-1].timestamp
            duration = int((last_time - first_time).total_seconds())

        # Generate summary
        summary = await self.summarize_transcript(transcript)

        # Extract decisions
        decisions = await self.extract_decisions(transcript)

        # Extract action items
        action_items = await self.extract_action_items(transcript)

        # Generate round summaries
        round_summaries = await self.generate_round_summaries(transcript)

        # Generate participant summaries
        participant_summaries = {}
        for participant in participants:
            participant_summary = await self.extract_participant_contributions(transcript, participant)
            participant_summaries[participant] = participant_summary

        recap = MeetingRecap(
            meeting_id=meeting_id,
            summary=summary,
            duration_seconds=duration,
            participants=participants,
            decisions=decisions,
            action_items=action_items,
            round_summaries=round_summaries,
            participant_summaries=participant_summaries,
            timestamp=datetime.utcnow()
        )

        self.logger.info(
            "Meeting recap generated",
            meeting_id=str(meeting_id),
            decisions_count=len(decisions),
            action_items_count=len(action_items),
            duration_seconds=duration
        )

        return recap

    async def summarize_transcript(self, transcript: List[TranscriptEntry]) -> str:
        """
        Generate concise summary of meeting.

        Uses template-based approach for MVP. Future versions will use LLM.

        Args:
            transcript: List of transcript entries

        Returns:
            Concise meeting summary
        """
        if not transcript:
            return "No meeting transcript available."

        # Count messages by type
        public_messages = [e for e in transcript if e.message_type == "PUBLIC"]
        system_messages = [e for e in transcript if e.message_type == "SYSTEM"]

        # Count unique participants
        participants = set(e.agent_id for e in transcript if e.agent_id != "SYSTEM")

        # Generate template summary
        parts = [
            f"Meeting covered {len(public_messages)} public messages across {len(participants)} participants. ",
        ]

        # Add topic detection (simple keyword matching)
        topics = set()
        topic_keywords = {
            "status": ["status", "update", "progress", "blocked", "complete"],
            "goals": ["goal", "objective", "target", "milestone", "deadline"],
            "action": ["action", "task", "todo", "follow up", "next step"],
            "technical": ["bug", "feature", "code", "deploy", "release"],
            "planning": ["plan", "schedule", "timeline", "roadmap"]
        }

        for entry in public_messages:
            message_lower = entry.message.lower()
            for topic, keywords in topic_keywords.items():
                if any(kw in message_lower for kw in keywords):
                    topics.add(topic)

        if topics:
            parts.append(f"Topics discussed: {', '.join(sorted(topics))}. ")

        # Add meeting phases based on system messages
        phases = []
        for msg in system_messages:
            if "STATUS_UPDATES" in msg.message:
                phases.append("status updates")
            elif "GOAL_ALIGNMENT" in msg.message:
                phases.append("goal alignment")
            elif "COMPLETED" in msg.message:
                phases.append("completion")

        if phases:
            parts.append(f"Meeting phases: {', '.join(phases)}. ")

        return "".join(parts)

    async def extract_decisions(self, transcript: List[TranscriptEntry]) -> List[Decision]:
        """
        Parse transcript for decision statements.

        Looks for decision-related patterns in messages.

        Args:
            transcript: List of transcript entries

        Returns:
            List of Decision objects
        """
        decisions = []

        for entry in transcript:
            if entry.message_type != "PUBLIC":
                continue

            message_lower = entry.message.lower()

            # Check for decision patterns
            for pattern in self.DECISION_PATTERNS:
                if pattern in message_lower:
                    # Extract the sentence containing the decision
                    sentences = entry.message.split(". ")
                    for sentence in sentences:
                        if pattern in sentence.lower():
                            decision = Decision(
                                topic=sentence.strip()[:100],  # First 100 chars as topic
                                decision=sentence.strip(),
                                participants_involved=[entry.agent_id],
                                timestamp=entry.timestamp
                            )
                            decisions.append(decision)
                            break

        self.logger.debug(
            "Decisions extracted",
            count=len(decisions)
        )

        return decisions

    async def extract_action_items(self, transcript: List[TranscriptEntry]) -> List[ActionItem]:
        """
        Parse transcript for action items.

        Looks for action-related patterns in messages.

        Args:
            transcript: List of transcript entries

        Returns:
            List of ActionItem objects
        """
        action_items = []

        for entry in transcript:
            if entry.message_type != "PUBLIC":
                continue

            message_lower = entry.message.lower()

            # Check for action patterns
            for pattern in self.ACTION_PATTERNS:
                if pattern in message_lower:
                    # Extract the sentence
                    sentences = entry.message.split(". ")
                    for sentence in sentences:
                        if pattern in sentence.lower():
                            action_item = ActionItem(
                                description=sentence.strip(),
                                assigned_to=entry.agent_id,  # Assign to speaker
                                priority="medium"  # Default priority
                            )
                            action_items.append(action_item)
                            break

        self.logger.debug(
            "Action items extracted",
            count=len(action_items)
        )

        return action_items

    async def extract_participant_contributions(
        self,
        transcript: List[TranscriptEntry],
        participant_id: str
    ) -> ParticipantSummary:
        """
        Extract all messages from a participant and summarize.

        Args:
            transcript: List of transcript entries
            participant_id: Agent to analyze

        Returns:
            ParticipantSummary with contributions
        """
        # Get all messages from this participant
        participant_messages = [
            e for e in transcript
            if e.agent_id == participant_id and e.message_type == "PUBLIC"
        ]

        # Count messages
        message_count = len(participant_messages)

        # Extract topics (simple keyword matching)
        topics = set()
        for entry in participant_messages:
            message_lower = entry.message.lower()
            if any(kw in message_lower for kw in ["status", "update", "progress"]):
                topics.add("status")
            if any(kw in message_lower for kw in ["goal", "objective", "target"]):
                topics.add("goals")
            if any(kw in message_lower for kw in ["action", "task", "todo"]):
                topics.add("actions")
            if any(kw in message_lower for kw in ["block", "issue", "problem"]):
                topics.add("issues")

        # Key contributions (first few messages as summary)
        key_contributions = [
            msg.message[:100] + "..." if len(msg.message) > 100 else msg.message
            for msg in participant_messages[:3]
        ]

        return ParticipantSummary(
            agent_id=participant_id,
            message_count=message_count,
            topics_covered=list(topics),
            key_contributions=key_contributions
        )

    async def generate_round_summaries(self, transcript: List[TranscriptEntry]) -> Dict[str, str]:
        """
        Generate summaries for each meeting round.

        Args:
            transcript: List of transcript entries

        Returns:
            Dict mapping round names to summaries
        """
        round_summaries = {}

        # Separate entries by round (based on metadata)
        status_entries = [e for e in transcript if e.metadata.get("round") == "status_updates"]
        goal_entries = [e for e in transcript if e.metadata.get("round") == "goal_alignment"]

        # Generate status updates summary
        if status_entries:
            participants = set(e.agent_id for e in status_entries if e.agent_id != "SYSTEM")
            round_summaries["status_updates"] = (
                f"Status Updates: {len(status_entries)} messages from "
                f"{len(participants)} participants. "
            )

        # Generate goal alignment summary
        if goal_entries:
            participants = set(e.agent_id for e in goal_entries if e.agent_id != "SYSTEM")
            round_summaries["goal_alignment"] = (
                f"Goal Alignment: {len(goal_entries)} messages from "
                f"{len(participants)} participants. "
            )

        return round_summaries

    async def generate_recap_with_llm(
        self,
        meeting_id: UUID,
        transcript: List[TranscriptEntry],
        participants: List[str]
    ) -> MeetingRecap:
        """
        Generate recap using LLM (future implementation).

        This method will be implemented in Phase 5 with Claude/GPT-4 integration.

        Args:
            meeting_id: Meeting to generate recap for
            transcript: List of transcript entries
            participants: List of participant agent IDs

        Raises:
            NotImplementedError: LLM integration not yet available
        """
        raise NotImplementedError(
            "LLM-based recap generation will be implemented in Phase 5. "
            "Use generate_recap() for template-based summaries."
        )


def create_recap_generator(llm_client: Optional[Any] = None) -> RecapGenerator:
    """
    Create a RecapGenerator instance.

    Args:
        llm_client: Optional LLM client for intelligent summarization

    Returns:
        Configured RecapGenerator
    """
    return RecapGenerator(llm_client=llm_client)
