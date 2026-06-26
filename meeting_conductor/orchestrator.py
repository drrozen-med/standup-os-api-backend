"""
Meeting orchestrator - coordinates all components for full meeting lifecycle.

This module provides the MeetingOrchestrator class, which is the main coordinator
for the meeting system. It brings together the state machine, round manager,
transcript writer, recap generator, and agent registry into a cohesive flow.

The orchestrator implements the complete meeting lifecycle:
1. Start meeting (check agent availability, initialize state)
2. Conduct Status Updates round
3. Conduct Goal Alignment round
4. End meeting (generate recap, persist transcript)
"""

import asyncio
from typing import Optional, Dict, Any, List
from datetime import datetime
from uuid import UUID, uuid4
import structlog
from pydantic import BaseModel, Field

from meeting_conductor.models import (
    MeetingState,
    Participant,
    StateTransition,
    InvalidTransitionError,
    StateStoreError,
)
from meeting_conductor.state_machine import MeetingStateMachine
from meeting_conductor.round_manager import RoundManager, RoundResult
from meeting_conductor.rounds import RoundConfig, STATUS_UPDATES_CONFIG, GOAL_ALIGNMENT_CONFIG
from meeting_conductor.recap_generator import (
    RecapGenerator,
    MeetingRecap,
    Decision,
    ActionItem,
)
from memory.transcript_writer import (
    TranscriptWriter,
    TranscriptEntry,
    TranscriptWriterError,
)
from chat_backend.message_router import MessageRouter

logger = structlog.get_logger()


class MeetingConfig(BaseModel):
    """
    Configuration for a meeting.

    Defines how the meeting should be conducted, including participants,
    time budgets, and enabled rounds.

    Attributes:
        channel_id: Mattermost channel ID for the meeting
        participants: List of agent IDs participating in the meeting
        conductor_agent_id: Agent ID for the meeting conductor (default: "itamar")
        time_budget_seconds: Time budgets per round (status_updates, goal_alignment, etc.)
        enable_rounds: List of rounds to enable (default: all)
        auto_progress: Automatically progress between rounds (default: True)
        agent_timeout_seconds: Timeout for agent availability check (default: 30)
    """
    channel_id: str = Field(description="Mattermost channel ID for the meeting")
    participants: List[str] = Field(description="List of agent IDs participating")
    conductor_agent_id: str = Field(
        default="itamar",
        description="Agent ID for the meeting conductor"
    )
    time_budget_seconds: Dict[str, int] = Field(
        default_factory=lambda: {
            "status_updates": 300,  # 5 minutes
            "goal_alignment": 600,  # 10 minutes
            "action_items": 300,    # 5 minutes
        },
        description="Time budgets per round in seconds"
    )
    enable_rounds: List[str] = Field(
        default_factory=lambda: ["status_updates", "goal_alignment"],
        description="Rounds to enable"
    )
    auto_progress: bool = Field(default=True, description="Auto-progress between rounds")
    agent_timeout_seconds: int = Field(default=30, description="Agent availability timeout")

    class Config:
        json_encoders = {
            UUID: str,
            datetime: lambda v: v.isoformat()
        }


class OrchestratorError(Exception):
    """
    Exception raised when orchestrator operations fail.

    This error is raised for critical failures that prevent meeting
    execution.
    """

    def __init__(self, message: str, original_error: Optional[Exception] = None):
        """Initialize orchestrator error."""
        self.original_error = original_error
        if original_error:
            full_message = f"{message}: {str(original_error)}"
        else:
            full_message = message
        super().__init__(full_message)


class MeetingOrchestrator:
    """
    Coordinate full meeting lifecycle.

    The MeetingOrchestrator is the main coordinator that brings together
    all meeting components into a cohesive flow.

    It manages:
    - Meeting lifecycle (start -> rounds -> end)
    - State machine transitions
    - Round execution via RoundManager
    - Transcript persistence via TranscriptWriter
    - Recap generation via RecapGenerator
    - Agent availability and failure handling
    - Message routing via MessageRouter

    Attributes:
        state_machine: MeetingStateMachine for state transitions
        round_manager: RoundManager for conducting rounds
        transcript_writer: TranscriptWriter for persistence
        recap_generator: RecapGenerator for summaries
        message_router: MessageRouter for agent communication
        agent_registry: Dict of agent_id -> BaseAgent instances
        conductor_agent: The conductor agent (Itamar)
        logger: Structlog logger instance

    Example:
        orchestrator = MeetingOrchestrator(
            state_machine=state_machine,
            round_manager=round_manager,
            transcript_writer=transcript_writer,
            recap_generator=recap_generator,
            message_router=message_router,
            agent_registry=agents
        )

        recap = await orchestrator.run_full_meeting(meeting_config)
    """

    def __init__(
        self,
        state_machine: MeetingStateMachine,
        round_manager: RoundManager,
        transcript_writer: TranscriptWriter,
        recap_generator: RecapGenerator,
        message_router: MessageRouter,
        agent_registry: Dict[str, Any],
    ):
        """
        Initialize MeetingOrchestrator.

        Args:
            state_machine: MeetingStateMachine for state transitions
            round_manager: RoundManager for conducting rounds
            transcript_writer: TranscriptWriter for persistence
            recap_generator: RecapGenerator for summaries
            message_router: MessageRouter for agent communication
            agent_registry: Dict of agent_id -> BaseAgent instances
        """
        self.state_machine = state_machine
        self.round_manager = round_manager
        self.transcript_writer = transcript_writer
        self.recap_generator = recap_generator
        self.message_router = message_router
        self.agent_registry = agent_registry

        # Get conductor agent (default: "itamar")
        self.conductor_agent = agent_registry.get("itamar")

        self.logger = logger.bind(
            component="MeetingOrchestrator",
            has_conductor=bool(self.conductor_agent)
        )

        if self.conductor_agent:
            self.logger.info("MeetingOrchestrator initialized", conductor_agent="itamar")
        else:
            self.logger.warning("MeetingOrchestrator initialized without conductor agent")

    async def start_meeting(self, meeting_config: MeetingConfig) -> UUID:
        """
        Start a new meeting.

        Creates meeting ID, initializes state, checks agent availability,
        and sends start message.

        Args:
            meeting_config: Meeting configuration

        Returns:
            Meeting UUID

        Raises:
            OrchestratorError: If meeting start fails

        Example:
            meeting_id = await orchestrator.start_meeting(meeting_config)
        """
        meeting_id = uuid4()

        self.logger.info(
            "Starting meeting",
            meeting_id=str(meeting_id),
            channel_id=meeting_config.channel_id,
            participants=meeting_config.participants
        )

        try:
            # Create meeting state in IDLE
            await self.state_machine.create_meeting(meeting_id)

            # Transition to STARTING
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_STARTING,
                "start_meeting"
            )

            # Check agent availability
            availability = await self.check_agent_availability(
                meeting_config.participants + [meeting_config.conductor_agent_id]
            )

            # Log unavailable agents
            unavailable = [
                agent_id for agent_id, available in availability.items()
                if not available
            ]

            if unavailable:
                self.logger.warning(
                    "Some agents unavailable",
                    unavailable=unavailable,
                    timeout=meeting_config.agent_timeout_seconds
                )

                # Wait for agents if auto-progress is enabled
                if meeting_config.auto_progress:
                    self.logger.info(
                        f"Waiting {meeting_config.agent_timeout_seconds}s for unavailable agents"
                    )
                    await asyncio.sleep(meeting_config.agent_timeout_seconds)

            # Add all available participants to meeting state
            for agent_id, is_available in availability.items():
                if is_available:
                    role = "conductor" if agent_id == meeting_config.conductor_agent_id else "participant"
                    participant = Participant(
                        agent_id=agent_id,
                        role=role,
                        state="active"
                    )
                    await self.state_machine.add_participant(meeting_id, participant)

            # Send meeting start message
            start_message = (
                f"📢 Meeting started! Participants: {', '.join(availability.keys())}. "
                f"Conductor: @{meeting_config.conductor_agent_id}"
            )

            await self.transcript_writer.write_system_event(
                meeting_id=meeting_id,
                event=start_message,
                metadata={"phase": "STARTING", "channel_id": meeting_config.channel_id}
            )

            # Send via message router
            if self.message_router:
                props = self.message_router.create_public_message(
                    message=start_message,
                    agent_id="conductor",
                    meeting_id=str(meeting_id)
                )
                # TODO: Actually send via REST client
                self.logger.debug("Start message prepared", props=props)

            # Transition to STATUS_UPDATES
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_STATUS_UPDATES,
                "start_complete"
            )

            self.logger.info(
                "Meeting started successfully",
                meeting_id=str(meeting_id),
                participants_count=len(availability)
            )

            return meeting_id

        except (InvalidTransitionError, StateStoreError) as e:
            self.logger.error(
                "Failed to start meeting",
                meeting_id=str(meeting_id),
                error=str(e)
            )
            raise OrchestratorError("Failed to start meeting", e)

    async def conduct_status_updates_round(
        self,
        meeting_id: UUID,
        meeting_config: MeetingConfig
    ) -> RoundResult:
        """
        Conduct the Status Updates round.

        Args:
            meeting_id: Meeting UUID
            meeting_config: Meeting configuration

        Returns:
            RoundResult with execution details

        Example:
            result = await orchestrator.conduct_status_updates_round(
                meeting_id, meeting_config
            )
        """
        self.logger.info(
            "Conducting Status Updates round",
            meeting_id=str(meeting_id)
        )

        try:
            # Create round config
            round_config = RoundConfig(
                round_type="status_updates",
                time_budget_seconds=meeting_config.time_budget_seconds.get("status_updates", 300)
            )

            # Conduct the round
            result = await self.round_manager.conduct_round(
                meeting_id=meeting_id,
                round_config=round_config,
                participants=meeting_config.participants,
                channel_id=meeting_config.channel_id
            )

            # Transition to next state after round completes
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_GOAL_ALIGNMENT,
                "status_updates_complete"
            )

            # Log to transcript
            await self.transcript_writer.write_system_event(
                meeting_id=meeting_id,
                event=f"Status Updates round completed. Participants: {result.participants_spoken}",
                metadata={"round": "status_updates", "duration": result.time_taken_seconds}
            )

            return result

        except Exception as e:
            self.logger.error(
                "Status Updates round failed",
                meeting_id=str(meeting_id),
                error=str(e)
            )
            await self.handle_agent_failure(meeting_id, "round_manager", e)
            raise OrchestratorError("Status Updates round failed", e)

    async def conduct_goal_alignment_round(
        self,
        meeting_id: UUID,
        meeting_config: MeetingConfig
    ) -> RoundResult:
        """
        Conduct the Goal Alignment round.

        Args:
            meeting_id: Meeting UUID
            meeting_config: Meeting configuration

        Returns:
            RoundResult with execution details

        Example:
            result = await orchestrator.conduct_goal_alignment_round(
                meeting_id, meeting_config
            )
        """
        self.logger.info(
            "Conducting Goal Alignment round",
            meeting_id=str(meeting_id)
        )

        try:
            # Create round config
            round_config = RoundConfig(
                round_type="goal_alignment",
                time_budget_seconds=meeting_config.time_budget_seconds.get("goal_alignment", 600)
            )

            # Conduct the round
            result = await self.round_manager.conduct_round(
                meeting_id=meeting_id,
                round_config=round_config,
                participants=meeting_config.participants,
                channel_id=meeting_config.channel_id
            )

            # Transition to next state after round completes (ACTION_ITEMS)
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_ACTION_ITEMS,
                "goal_alignment_complete"
            )

            # Log to transcript
            await self.transcript_writer.write_system_event(
                meeting_id=meeting_id,
                event=f"Goal Alignment round completed. Participants: {result.participants_spoken}",
                metadata={"round": "goal_alignment", "duration": result.time_taken_seconds}
            )

            return result

        except Exception as e:
            self.logger.error(
                "Goal Alignment round failed",
                meeting_id=str(meeting_id),
                error=str(e)
            )
            await self.handle_agent_failure(meeting_id, "round_manager", e)
            raise OrchestratorError("Goal Alignment round failed", e)

    async def end_meeting(
        self,
        meeting_id: UUID,
        meeting_config: MeetingConfig
    ) -> MeetingRecap:
        """
        End the meeting and generate recap.

        Args:
            meeting_id: Meeting UUID
            meeting_config: Meeting configuration

        Returns:
            MeetingRecap with summary, decisions, action items

        Example:
            recap = await orchestrator.end_meeting(meeting_id, meeting_config)
        """
        self.logger.info(
            "Ending meeting",
            meeting_id=str(meeting_id)
        )

        try:
            # Get transcript
            transcript = await self.transcript_writer.get_transcript(meeting_id)

            # Generate recap
            recap = await self.recap_generator.generate_recap(
                meeting_id=meeting_id,
                transcript=transcript,
                participants=meeting_config.participants + [meeting_config.conductor_agent_id]
            )

            # Log recap to transcript
            await self.transcript_writer.write_system_event(
                meeting_id=meeting_id,
                event=f"Meeting recap: {recap.summary}",
                metadata={"phase": "COMPLETED", "decisions": len(recap.decisions)}
            )

            # Send recap to channel
            if self.message_router:
                recap_message = (
                    f"📋 Meeting Recap\n\n"
                    f"Summary: {recap.summary}\n"
                    f"Duration: {recap.duration_seconds}s\n"
                    f"Decisions: {len(recap.decisions)}\n"
                    f"Action Items: {len(recap.action_items)}\n"
                )
                props = self.message_router.create_public_message(
                    message=recap_message,
                    agent_id="conductor",
                    meeting_id=str(meeting_id)
                )
                # TODO: Actually send via REST client
                self.logger.debug("Recap message prepared", props=props)

            # Transition to COMPLETED
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_COMPLETED,
                "meeting_complete"
            )

            self.logger.info(
                "Meeting ended successfully",
                meeting_id=str(meeting_id),
                duration_seconds=recap.duration_seconds,
                decisions_count=len(recap.decisions),
                action_items_count=len(recap.action_items)
            )

            return recap

        except Exception as e:
            self.logger.error(
                "Failed to end meeting",
                meeting_id=str(meeting_id),
                error=str(e)
            )
            raise OrchestratorError("Failed to end meeting", e)

    async def handle_agent_failure(
        self,
        meeting_id: UUID,
        agent_id: str,
        error: Exception
    ) -> None:
        """
        Handle agent failure during meeting.

        Logs failure, determines impact (conductor vs participant),
        and attempts recovery.

        Args:
            meeting_id: Meeting UUID
            agent_id: Agent that failed
            error: Exception that occurred

        Example:
            await orchestrator.handle_agent_failure(meeting_id, "shani", error)
        """
        self.logger.error(
            "Agent failure detected",
            meeting_id=str(meeting_id),
            agent_id=agent_id,
            error=str(error),
            error_type=type(error).__name__
        )

        # Log to transcript
        await self.transcript_writer.write_system_event(
            meeting_id=meeting_id,
            event=f"Agent failure: @{agent_id} - {str(error)}",
            metadata={"phase": "ERROR", "agent_id": agent_id, "error_type": type(error).__name__}
        )

        # Check if conductor failed
        if agent_id == "itamar" or agent_id == "conductor":
            self.logger.critical(
                "Conductor agent failed",
                agent_id=agent_id
            )
            # Attempt restart (retry mechanism)
            for attempt in range(3):
                self.logger.info(f"Attempting conductor restart (attempt {attempt + 1}/3)")
                await asyncio.sleep(10)
                # TODO: Implement agent restart logic
            # If still failed, abort meeting
            await self.state_machine.transition_to(
                meeting_id,
                MeetingStateMachine.STATE_ERROR,
                "conductor_failure"
            )
        else:
            # Participant failed - continue without them
            self.logger.info(
                "Participant agent failed, continuing without them",
                agent_id=agent_id
            )
            # Remove from meeting state
            state = await self.state_machine.get_current_state(meeting_id)
            if state and agent_id in state.participants:
                del state.participants[agent_id]
                await self.state_machine.state_store.save_state(meeting_id, state)

    async def check_agent_availability(
        self,
        agent_ids: List[str],
        timeout: float = 5.0
    ) -> Dict[str, bool]:
        """
        Check agent availability by pinging each agent.

        Args:
            agent_ids: List of agent IDs to check
            timeout: Timeout per agent in seconds

        Returns:
            Dict mapping agent_id -> is_available

        Example:
            availability = await orchestrator.check_agent_availability(
                ["itamar", "shani", "sergey"]
            )
        """
        availability = {}

        for agent_id in agent_ids:
            try:
                # Check if agent exists in registry
                agent = self.agent_registry.get(agent_id)
                if agent:
                    # TODO: Implement actual ping via message_router
                    # For now, assume available if in registry
                    availability[agent_id] = True
                else:
                    availability[agent_id] = False
                    self.logger.warning("Agent not in registry", agent_id=agent_id)

            except Exception as e:
                availability[agent_id] = False
                self.logger.error(
                    "Failed to check agent availability",
                    agent_id=agent_id,
                    error=str(e)
                )

        self.logger.debug(
            "Agent availability check complete",
            availability=availability
        )

        return availability

    async def run_full_meeting(self, meeting_config: MeetingConfig) -> MeetingRecap:
        """
        Orchestrate complete meeting lifecycle.

        Runs the full meeting: start -> status_updates -> goal_alignment -> end.

        Args:
            meeting_config: Meeting configuration

        Returns:
            MeetingRecap with full summary

        Raises:
            OrchestratorError: If meeting fails critically

        Example:
            recap = await orchestrator.run_full_meeting(meeting_config)
        """
        self.logger.info(
            "Starting full meeting lifecycle",
            channel_id=meeting_config.channel_id,
            participants=meeting_config.participants
        )

        meeting_id = None
        start_time = datetime.now()

        try:
            # Start meeting
            meeting_id = await self.start_meeting(meeting_config)

            # Conduct Status Updates round
            if "status_updates" in meeting_config.enable_rounds:
                await self.conduct_status_updates_round(meeting_id, meeting_config)

            # Conduct Goal Alignment round
            if "goal_alignment" in meeting_config.enable_rounds:
                await self.conduct_goal_alignment_round(meeting_id, meeting_config)

            # End meeting and generate recap
            recap = await self.end_meeting(meeting_id, meeting_config)

            duration = int((datetime.now() - start_time).total_seconds())

            self.logger.info(
                "Full meeting completed successfully",
                meeting_id=str(meeting_id),
                duration_seconds=duration,
                decisions_count=len(recap.decisions),
                action_items_count=len(recap.action_items)
            )

            return recap

        except OrchestratorError as e:
            self.logger.error(
                "Meeting failed",
                meeting_id=str(meeting_id),
                error=str(e)
            )

            # Transition to ERROR state if meeting was started
            if meeting_id:
                try:
                    await self.state_machine.transition_to(
                        meeting_id,
                        MeetingStateMachine.STATE_ERROR,
                        "meeting_failed"
                    )
                except Exception:
                    pass

            raise


def create_orchestrator(
    state_machine: MeetingStateMachine,
    round_manager: RoundManager,
    transcript_writer: TranscriptWriter,
    recap_generator: RecapGenerator,
    message_router: MessageRouter,
    agent_registry: Dict[str, Any],
) -> MeetingOrchestrator:
    """
    Create a MeetingOrchestrator instance.

    Args:
        state_machine: MeetingStateMachine for state transitions
        round_manager: RoundManager for conducting rounds
        transcript_writer: TranscriptWriter for persistence
        recap_generator: RecapGenerator for summaries
        message_router: MessageRouter for agent communication
        agent_registry: Dict of agent_id -> BaseAgent instances

    Returns:
        Configured MeetingOrchestrator
    """
    return MeetingOrchestrator(
        state_machine=state_machine,
        round_manager=round_manager,
        transcript_writer=transcript_writer,
        recap_generator=recap_generator,
        message_router=message_router,
        agent_registry=agent_registry,
    )
