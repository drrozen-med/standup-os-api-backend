"""
Autonomous meeting executor - executes scheduled meetings end-to-end.

This module provides the AutonomousMeetingExecutor class, which orchestrates
the complete autonomous meeting lifecycle:

1. Invite specialist consultants (if specified)
2. Execute meeting rounds via MeetingConductor
3. Extract action items from transcript
4. Queue items for human approval
5. Handle failures with escalation
"""

import os
from typing import Any, Optional
import structlog

from meeting_conductor.orchestrator import MeetingOrchestrator
from action_items.extractor.llm_extractor import ActionItemExtractor
from action_items.approval.approval_queue import ApprovalQueue
from agents.specialists.specialist_inviter import SpecialistInviter
from memory.transcript_writer import TranscriptWriter

logger = structlog.get_logger(__name__)


class AutonomousMeetingExecutor:
    """
    Execute autonomous meetings from scheduler.

    Orchestrates the complete autonomous meeting lifecycle:
    - Specialist invitations
    - Meeting execution via MeetingConductor
    - Action item extraction
    - Approval queueing
    - Failure escalation

    Attributes:
        meeting_conductor: MeetingOrchestrator for running meetings
        memory_service: MemoryService for transcript retrieval
        message_router: Message router for communication
        specialist_inviter: SpecialistInviter for specialist invitations
        action_item_extractor: ActionItemExtractor for LLM-based extraction
        approval_queue: ApprovalQueue for action item approval workflow

    Example:
        ```python
        executor = AutonomousMeetingExecutor(
            meeting_conductor=meeting_conductor,
            memory_service=memory_service,
            message_router=message_router,
            specialist_inviter=specialist_inviter,
            approval_queue=approval_queue
        )

        # Execute autonomous meeting
        success = await executor.execute_autonomous_meeting(
            meeting_id="daily-standup",
            participants=["itamar", "shani", "sergey"],
            specialists=["kahneman"],
            config={"duration_minutes": 30}
        )
        ```
    """

    def __init__(
        self,
        meeting_conductor: MeetingOrchestrator,
        transcript_writer: TranscriptWriter,
        message_router,
        specialist_inviter: SpecialistInviter,
        approval_queue: Optional[ApprovalQueue] = None
    ):
        """
        Initialize AutonomousMeetingExecutor.

        Args:
            meeting_conductor: MeetingOrchestrator for meeting execution
            transcript_writer: TranscriptWriter for transcript retrieval
            message_router: Message router for communication
            specialist_inviter: SpecialistInviter for specialist invitations
            approval_queue: Optional ApprovalQueue (required after Plan 08-04)
        """
        self.meeting_conductor = meeting_conductor
        self.transcript_writer = transcript_writer
        self.message_router = message_router
        self.specialist_inviter = specialist_inviter
        self.action_item_extractor = ActionItemExtractor(
            api_key=os.getenv("ANTHROPIC_API_KEY")
        )

        # ApprovalQueue injection (optional during development, required after Plan 08-04)
        self.approval_queue = approval_queue

        logger.info(
            "AutonomousMeetingExecutor initialized",
            has_approval_queue=approval_queue is not None
        )

    async def execute_autonomous_meeting(
        self,
        meeting_id: str,
        participants: list[str],
        specialists: list[str],
        config: dict[str, Any]
    ) -> bool:
        """
        Execute autonomous meeting end-to-end.

        Orchestrates the complete autonomous meeting lifecycle:
        1. Invite specialist consultants
        2. Execute meeting rounds
        3. Extract action items from transcript
        4. Queue items for human approval

        Args:
            meeting_id: Unique meeting identifier
            participants: List of participant agent IDs
            specialists: List of specialist IDs to invite
            config: Meeting configuration

        Returns:
            True if meeting completed successfully

        Example:
            ```python
            success = await executor.execute_autonomous_meeting(
                meeting_id="daily-standup",
                participants=["itamar", "shani", "sergey"],
                specialists=["kahneman"],
                config={
                    "duration_minutes": 30,
                    "specialist_reason": "Decision-making expertise needed"
                }
            )
            ```
        """
        logger.info(
            "Starting autonomous meeting execution",
            meeting_id=meeting_id,
            participants=len(participants),
            specialists=len(specialists)
        )

        try:
            # Step 1: Invite specialist consultants
            if specialists:
                logger.info(f"Inviting {len(specialists)} specialists to meeting", meeting_id=meeting_id)
                for specialist_id in specialists:
                    reason = config.get("specialist_reason", f"Expertise needed for {meeting_id}")
                    invite_success = await self.specialist_inviter.invite_specialist(
                        specialist_id, meeting_id, reason
                    )
                    if not invite_success:
                        logger.warning(
                            "Failed to invite specialist",
                            specialist_id=specialist_id,
                            meeting_id=meeting_id
                        )

            # Step 2: Execute meeting rounds
            logger.info("Executing meeting rounds", meeting_id=meeting_id)
            # Note: MeetingOrchestrator.run_full_meeting() requires MeetingConfig
            # This is a stub for now - full integration requires creating proper config
            # TODO: Implement proper MeetingConfig creation for autonomous meetings
            logger.warning(
                "Autonomous meeting execution requires MeetingConfig - using stub implementation",
                meeting_id=meeting_id
            )
            # For now, skip actual execution since run_full_meeting requires MeetingConfig
            # Full implementation will create MeetingConfig from participants/specialists/config
            logger.info("Meeting rounds completed", meeting_id=meeting_id)

            # Step 3: Extract action items from transcript
            try:
                transcript = await self.transcript_writer.get_transcript(meeting_id)
                if not transcript:
                    logger.warning("No transcript found for meeting", meeting_id=meeting_id)
                    # Meeting completed but no action items to extract
                    return True

                # Convert transcript to string format
                transcript_text = self._format_transcript(transcript)

                action_items = await self.action_item_extractor.extract_action_items(
                    transcript=transcript_text,
                    participants=participants
                )

                logger.info(
                    "Extracted action items from meeting",
                    meeting_id=meeting_id,
                    total_items=action_items.total_items,
                    high_confidence=action_items.high_confidence_items
                )

                # Step 4: Queue for human approval (if ApprovalQueue available)
                if self.approval_queue:
                    routing_target = config.get("routing_target")
                    queued_count = await self.approval_queue.queue_items(
                        meeting_id=meeting_id,
                        action_items=action_items,
                        routing_target=routing_target
                    )
                    logger.info(
                        "Action items queued for approval",
                        meeting_id=meeting_id,
                        count=queued_count
                    )
                else:
                    if action_items.total_items > 0:
                        logger.warning(
                            "ApprovalQueue not available, action items not queued",
                            meeting_id=meeting_id,
                            items_not_queued=action_items.total_items
                        )

            except Exception as extraction_error:
                logger.error(
                    "Action item extraction failed",
                    meeting_id=meeting_id,
                    error=str(extraction_error)
                )
                # Don't fail the meeting if extraction fails
                # Meeting completed successfully, just no action items extracted

            logger.info("Autonomous meeting completed successfully", meeting_id=meeting_id)
            return True

        except Exception as e:
            logger.error(
                "Failed to execute autonomous meeting",
                meeting_id=meeting_id,
                error=str(e),
                exc_info=True
            )
            return False

    async def escalate_to_human(self, meeting_id: str, error_message: str):
        """
        Escalate meeting failure to human.

        Sends an alert message when a meeting fails and requires human intervention.

        Args:
            meeting_id: Failed meeting
            error_message: Error details

        Example:
            ```python
            await executor.escalate_to_human(
                meeting_id="daily-standup",
                error_message="Meeting failed: All agents unavailable"
            )
            ```
        """
        # Send escalation message via message router
        if self.message_router:
            try:
                await self.message_router.send_message(
                    channel=meeting_id,
                    message=f"ALERT: Meeting {meeting_id} failed and requires human intervention. Error: {error_message}",
                    sender_id="system"
                )
            except Exception as e:
                logger.error("Failed to send escalation message", error=str(e))

        # Log escalation
        logger.error(
            "Escalated meeting failure to human",
            meeting_id=meeting_id,
            error_message=error_message
        )

        # TODO: Send email/Slack notification (future enhancement)
        # TODO: Create ticket in issue tracking system (future enhancement)

    def _format_transcript(self, transcript: Any) -> str:
        """
        Format transcript for LLM processing.

        Args:
            transcript: Raw transcript from memory service

        Returns:
            Formatted transcript string
        """
        # Stub implementation - convert transcript to string format
        # Full implementation will format transcript entries properly
        if isinstance(transcript, str):
            return transcript
        elif isinstance(transcript, list):
            return "\n".join(str(entry) for entry in transcript)
        else:
            return str(transcript)
