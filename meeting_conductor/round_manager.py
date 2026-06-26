"""
Turn Manager with Queue Support and Round Orchestration

This module provides:
- TurnManager: Manages speaking queue for meeting rounds (FIFO and priority modes)
- RoundManager: Orchestrates meeting rounds with state machine integration
- RoundResult: Pydantic model for round execution results
"""

import asyncio
from collections import deque
import heapq
from typing import Optional, List, Dict, Any, TYPE_CHECKING
from uuid import UUID
import structlog
from datetime import datetime
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from meeting_conductor.timekeeper import Timekeeper

# Import MeetingPhase for state transitions
class MeetingPhase:
    """Meeting lifecycle phases (simplified for round_manager)."""
    IDLE = "idle"
    STARTING = "starting"
    STATUS_UPDATES = "status_updates"
    GOAL_ALIGNMENT = "goal_alignment"
    ACTION_ITEMS = "action_items"
    RECAP = "recap"
    COMPLETED = "completed"
    PAUSED = "paused"
    ERROR = "error"

logger = structlog.get_logger()

# Hand-raising visual signal emoji
HAND_RAISED_EMOJI = "✋"


class TurnManager:
    """
    Manage speaking queue for meeting rounds.

    The TurnManager handles turn-taking in meetings by maintaining a queue
    of agents who need to speak. It supports two modes:

    1. FIFO (First-In-First-Out): Agents speak in the order they joined
    2. PRIORITY: Agents speak based on priority value (lower number = higher priority)

    Agents can also "raise their hand" to signal they want to speak, which
    adds them to the queue and sends a visual signal to the Mattermost channel.

    Attributes:
        queue_mode: Either "fifo" or "priority"
        _fifo_queue: Deque for FIFO mode
        _priority_queue: Heap queue for priority mode
        _priority_counter: Counter for FIFO order within same priority
        _lock: Async lock for thread-safe queue operations

    Example:
        # FIFO mode (default)
        tm = TurnManager("fifo")
        await tm.add_to_queue("agent-1")
        await tm.add_to_queue("agent-2")
        next_speaker = await tm.get_next_speaker()  # "agent-1"

        # Priority mode
        tm = TurnManager("priority")
        await tm.raise_hand("urgent-agent", priority=1)
        await tm.raise_hand("normal-agent", priority=5)
        next_speaker = await tm.get_next_speaker()  # "urgent-agent"
    """

    def __init__(self, queue_mode: str = "fifo"):
        """
        Initialize TurnManager.

        Args:
            queue_mode: Queue mode - "fifo" (default) or "priority"

        Raises:
            ValueError: If queue_mode is not "fifo" or "priority"
        """
        if queue_mode not in ("fifo", "priority"):
            raise ValueError(f"queue_mode must be 'fifo' or 'priority', got: {queue_mode}")

        self.queue_mode = queue_mode
        self._fifo_queue: deque[str] = deque()
        self._priority_queue: List[tuple[int, int, str]] = []  # (priority, counter, agent_id)
        self._priority_counter = 0
        self._lock = asyncio.Lock()

        self.logger = logger.bind(component="TurnManager", queue_mode=queue_mode)
        self.logger.info("TurnManager initialized", queue_mode=queue_mode)

    async def add_to_queue(self, agent_id: str, priority: int = 0) -> None:
        """
        Add agent to speaking queue.

        In FIFO mode, the agent is added to the end of the queue.
        In PRIORITY mode, the agent is added to the heap queue with the given priority.

        Args:
            agent_id: The agent's unique identifier
            priority: Priority level (lower number = higher priority). Only used in PRIORITY mode.

        Example:
            tm = TurnManager("fifo")
            await tm.add_to_queue("shani")
            await tm.add_to_queue("sergey")
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                if agent_id not in self._fifo_queue:
                    self._fifo_queue.append(agent_id)
                    self.logger.debug("Agent added to FIFO queue", agent_id=agent_id, queue_length=len(self._fifo_queue))
                else:
                    self.logger.debug("Agent already in queue", agent_id=agent_id)

            else:  # priority mode
                # Check if agent already in queue
                for item in self._priority_queue:
                    if item[2] == agent_id:
                        self.logger.debug("Agent already in priority queue", agent_id=agent_id)
                        return

                heapq.heappush(self._priority_queue, (priority, self._priority_counter, agent_id))
                self._priority_counter += 1
                self.logger.debug(
                    "Agent added to priority queue",
                    agent_id=agent_id,
                    priority=priority,
                    queue_length=len(self._priority_queue)
                )

    async def get_next_speaker(self) -> Optional[str]:
        """
        Get the next agent from the queue.

        Removes and returns the next agent who should speak.
        Returns None if the queue is empty.

        Returns:
            Next agent ID, or None if queue is empty

        Example:
            tm = TurnManager("fifo")
            await tm.add_to_queue("shani")
            next_speaker = await tm.get_next_speaker()  # "shani"
            next_speaker = await tm.get_next_speaker()  # None
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                if not self._fifo_queue:
                    self.logger.debug("FIFO queue is empty")
                    return None
                agent_id = self._fifo_queue.popleft()
                self.logger.debug("Next speaker from FIFO queue", agent_id=agent_id, remaining=len(self._fifo_queue))
                return agent_id

            else:  # priority mode
                if not self._priority_queue:
                    self.logger.debug("Priority queue is empty")
                    return None
                priority, counter, agent_id = heapq.heappop(self._priority_queue)
                self.logger.debug(
                    "Next speaker from priority queue",
                    agent_id=agent_id,
                    priority=priority,
                    remaining=len(self._priority_queue)
                )
                return agent_id

    async def peek_queue(self) -> List[str]:
        """
        Peek at the current queue without removing agents.

        Returns a list of agent IDs in the order they would speak.
        In FIFO mode, this is the queue order.
        In PRIORITY mode, this is sorted by priority (then by arrival time).

        Returns:
            List of agent IDs in speaking order

        Example:
            tm = TurnManager("fifo")
            await tm.add_to_queue("shani")
            await tm.add_to_queue("sergey")
            queue_list = await tm.peek_queue()  # ["shani", "sergey"]
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                return list(self._fifo_queue)

            else:  # priority mode
                # Return sorted list without popping (heapq doesn't support peek well, so we sort)
                sorted_queue = sorted(self._priority_queue)
                return [agent_id for _, _, agent_id in sorted_queue]

    async def clear_queue(self) -> None:
        """
        Clear all agents from the queue.

        This is useful when starting a new round or resetting the meeting state.

        Example:
            tm = TurnManager("fifo")
            await tm.add_to_queue("shani")
            await tm.clear_queue()
            queue_list = await tm.peek_queue()  # []
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                cleared_count = len(self._fifo_queue)
                self._fifo_queue.clear()
                self.logger.info("FIFO queue cleared", cleared_count=cleared_count)

            else:  # priority mode
                cleared_count = len(self._priority_queue)
                self._priority_queue.clear()
                self._priority_counter = 0
                self.logger.info("Priority queue cleared", cleared_count=cleared_count)

    async def raise_hand(
        self,
        agent_id: str,
        priority: int = 0,
        message_router: Optional[Any] = None,
        channel_id: Optional[str] = None
    ) -> None:
        """
        Agent raises hand to speak.

        This adds the agent to the queue AND sends a visual signal to the
        Mattermost channel (if message_router and channel_id are provided).

        The hand-raising signal is visible to all participants as a way to
        indicate "I want to speak next" without interrupting the current speaker.

        Args:
            agent_id: The agent raising their hand
            priority: Optional priority level (only used in PRIORITY mode)
            message_router: Optional MessageRouter for sending visual signal
            channel_id: Optional channel ID for visual signal

        Example:
            # Without visual signal
            tm = TurnManager("fifo")
            await tm.raise_hand("shani")

            # With visual signal
            await tm.raise_hand("shani", message_router=router, channel_id="...")
        """
        # Add to queue first
        await self.add_to_queue(agent_id, priority)

        # Send visual signal if router and channel provided
        if message_router and channel_id:
            signal_message = f"{HAND_RAISED_EMOJI} @{agent_id} has raised their hand"
            self.logger.info(
                "Hand raised with visual signal",
                agent_id=agent_id,
                priority=priority,
                channel_id=channel_id
            )
            # Note: The actual message sending would be handled by the caller
            # This method just logs and queues; the RoundManager handles the signal
        else:
            self.logger.info(
                "Hand raised",
                agent_id=agent_id,
                priority=priority
            )

    async def get_queue_length(self) -> int:
        """
        Get the current number of agents in the queue.

        Returns:
            Number of agents waiting to speak
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                return len(self._fifo_queue)
            else:
                return len(self._priority_queue)

    async def is_agent_in_queue(self, agent_id: str) -> bool:
        """
        Check if an agent is currently in the queue.

        Args:
            agent_id: The agent to check

        Returns:
            True if agent is in queue, False otherwise
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                return agent_id in self._fifo_queue
            else:
                return any(item[2] == agent_id for item in self._priority_queue)

    async def remove_from_queue(self, agent_id: str) -> bool:
        """
        Remove an agent from the queue.

        Useful if an agent becomes unavailable or leaves the meeting.

        Args:
            agent_id: The agent to remove

        Returns:
            True if agent was found and removed, False if not in queue
        """
        async with self._lock:
            if self.queue_mode == "fifo":
                try:
                    self._fifo_queue.remove(agent_id)
                    self.logger.info("Agent removed from FIFO queue", agent_id=agent_id)
                    return True
                except ValueError:
                    self.logger.debug("Agent not in FIFO queue", agent_id=agent_id)
                    return False

            else:  # priority mode
                for i, item in enumerate(self._priority_queue):
                    if item[2] == agent_id:
                        self._priority_queue.pop(i)
                        heapq.heapify(self._priority_queue)  # Restore heap property
                        self.logger.info("Agent removed from priority queue", agent_id=agent_id)
                        return True
                self.logger.debug("Agent not in priority queue", agent_id=agent_id)
                return False


class RoundResult(BaseModel):
    """
    Result of a round execution.

    Captures the outcome of a meeting round including which agents spoke,
    how long it took, and any notes or issues.
    """
    round_name: str = Field(description="Name of the round that was executed")
    success: bool = Field(description="Whether the round completed successfully")
    participants_spoken: List[str] = Field(default_factory=list, description="Agents who spoke during the round")
    time_taken_seconds: int = Field(default=0, description="Total time taken for the round")
    notes: str = Field(default="", description="Additional notes or observations")
    error_message: Optional[str] = Field(default=None, description="Error message if round failed")

    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }


class RoundManager:
    """
    Orchestrate meeting rounds with state machine integration.

    The RoundManager coordinates the execution of meeting rounds by:
    - Transitioning the state machine to appropriate round states
    - Managing turn queue via TurnManager
    - Tracking time via Timekeeper
    - Sending prompts via MessageRouter
    - Validating contributions
    - Handling hand-raises
    - Logging to transcript

    Attributes:
        state_machine: Meeting state machine for phase transitions
        message_router: Message router for sending prompts to agents
        turn_manager: Turn manager for queue management
        timekeeper: Timekeeper for round time tracking
        logger: Structlog logger instance

    Example:
        rm = RoundManager(state_machine, message_router)
        result = await rm.conduct_round(
            meeting_id=uuid.uuid4(),
            round_config=STATUS_UPDATES_CONFIG,
            participants=["shani", "sergey", "dan"]
        )
    """

    def __init__(
        self,
        state_machine: Optional[Any] = None,
        message_router: Optional[Any] = None,
        queue_mode: str = "fifo"
    ):
        """
        Initialize RoundManager.

        Args:
            state_machine: Optional meeting state machine for transitions
            message_router: Optional message router for sending prompts
            queue_mode: Queue mode for turn manager ("fifo" or "priority")
        """
        self.state_machine = state_machine
        self.message_router = message_router
        self.turn_manager = TurnManager(queue_mode=queue_mode)
        self.timekeeper: Optional["Timekeeper"] = None

        self.logger = logger.bind(component="RoundManager", queue_mode=queue_mode)
        self.logger.info("RoundManager initialized", queue_mode=queue_mode)

    async def conduct_round(
        self,
        meeting_id: UUID,
        round_config: Any,
        participants: List[str],
        channel_id: Optional[str] = None
    ) -> RoundResult:
        """
        Conduct a complete meeting round.

        This method:
        1. Transitions state machine to round state
        2. Starts timekeeper with round time budget
        3. Initializes turn queue with all participants
        4. Iterates through queue, prompting each agent
        5. Validates contributions
        6. Logs to transcript
        7. Returns RoundResult

        Args:
            meeting_id: Unique meeting identifier
            round_config: Round configuration (type, time budget, etc.)
            participants: List of agent IDs participating in the round
            channel_id: Optional Mattermost channel ID for prompts

        Returns:
            RoundResult with execution status and details

        Example:
            result = await round_manager.conduct_round(
                meeting_id=uuid.uuid4(),
                round_config=STATUS_UPDATES_CONFIG,
                participants=["shani", "sergey"],
                channel_id="channel-123"
            )
        """
        from meeting_conductor.rounds import get_round

        round_instance = get_round(round_config.round_type)
        round_name = round_instance.get_name()

        self.logger.info(
            "Starting round",
            meeting_id=str(meeting_id),
            round_name=round_name,
            participants=participants,
            time_budget=round_config.time_budget_seconds
        )

        participants_spoken = []
        notes = []
        start_time = datetime.now()

        try:
            # Transition state machine to round state (if available)
            if self.state_machine and hasattr(self.state_machine, 'transition_to'):
                target_phase = MeetingPhase.STATUS_UPDATES if round_config.round_type == "status_updates" else MeetingPhase.GOAL_ALIGNMENT
                await self.state_machine.transition_to(meeting_id, target_phase, f"Starting {round_name}")

            # Initialize turn queue with all participants
            for participant in participants:
                await self.turn_manager.add_to_queue(participant)

            # Create and start timekeeper (will be implemented in Task 4)
            # For now, track time manually
            round_start = datetime.now()

            # Iterate through queue
            while await self.turn_manager.get_queue_length() > 0:
                agent_id = await self.turn_manager.get_next_speaker()

                if agent_id is None:
                    break

                # Prompt the agent to speak
                await self.prompt_next_speaker(
                    meeting_id=meeting_id,
                    round_config=round_config,
                    agent_id=agent_id,
                    channel_id=channel_id
                )

                participants_spoken.append(agent_id)

                # In real implementation, we would wait for agent response here
                # For now, simulate a brief pause
                await asyncio.sleep(0.1)

            round_end = datetime.now()
            time_taken = int((round_end - round_start).total_seconds())

            self.logger.info(
                "Round completed",
                meeting_id=str(meeting_id),
                round_name=round_name,
                participants_spoken=participants_spoken,
                time_taken_seconds=time_taken
            )

            return RoundResult(
                round_name=round_name,
                success=True,
                participants_spoken=participants_spoken,
                time_taken_seconds=time_taken,
                notes="; ".join(notes)
            )

        except Exception as e:
            self.logger.error(
                "Round failed",
                meeting_id=str(meeting_id),
                round_name=round_name,
                error=str(e),
                error_type=type(e).__name__
            )

            time_taken = int((datetime.now() - start_time).total_seconds())

            return RoundResult(
                round_name=round_name,
                success=False,
                participants_spoken=participants_spoken,
                time_taken_seconds=time_taken,
                notes="; ".join(notes),
                error_message=str(e)
            )

    async def prompt_next_speaker(
        self,
        meeting_id: UUID,
        round_config: Any,
        agent_id: str,
        channel_id: Optional[str] = None
    ) -> None:
        """
        Prompt the next speaker to contribute.

        Sends a conductor prompt to the agent via the message router.
        Sets timeout warning flags and waits for agent response.

        Args:
            meeting_id: Unique meeting identifier
            round_config: Round configuration
            agent_id: Agent ID to prompt
            channel_id: Optional channel ID for sending prompt

        Example:
            await round_manager.prompt_next_speaker(
                meeting_id=uuid.uuid4(),
                round_config=STATUS_UPDATES_CONFIG,
                agent_id="shani",
                channel_id="channel-123"
            )
        """
        from meeting_conductor.rounds import get_round

        round_instance = get_round(round_config.round_type)
        agent_context = {
            "agent_name": agent_id,
            "role": "participant"  # Could be looked up from agent registry
        }

        prompt = round_instance.get_prompt_template(agent_context)

        self.logger.debug(
            "Prompting next speaker",
            meeting_id=str(meeting_id),
            agent_id=agent_id,
            round_name=round_instance.get_name()
        )

        # Send prompt via message router if available
        if self.message_router and channel_id:
            # Create public message props
            props = self.message_router.create_public_message(
                message=prompt,
                agent_id="conductor",
                meeting_id=str(meeting_id)
            )
            # In real implementation, would send via REST client
            # await self.message_router.send_to_channel(channel_id, prompt, props)
            self.logger.debug("Prompt sent", channel_id=channel_id, prompt_preview=prompt[:100])

    async def handle_hand_raise(
        self,
        meeting_id: UUID,
        agent_id: str,
        priority: int = 0,
        channel_id: Optional[str] = None
    ) -> None:
        """
        Handle agent raising hand during round.

        Adds agent to turn queue and sends visual signal to Mattermost.
        Conductor acknowledges the hand raise.

        Args:
            meeting_id: Unique meeting identifier
            agent_id: Agent ID raising hand
            priority: Optional priority level
            channel_id: Optional channel ID for visual signal

        Example:
            await round_manager.handle_hand_raise(
                meeting_id=uuid.uuid4(),
                agent_id="shani",
                channel_id="channel-123"
            )
        """
        self.logger.info(
            "Handling hand raise",
            meeting_id=str(meeting_id),
            agent_id=agent_id,
            priority=priority
        )

        # Add to turn queue
        await self.turn_manager.raise_hand(
            agent_id=agent_id,
            priority=priority,
            message_router=self.message_router,
            channel_id=channel_id
        )

        # Send visual signal to channel
        if self.message_router and channel_id:
            # Check who's up next (if anyone)
            queue = await self.turn_manager.peek_queue()
            if len(queue) > 1:
                next_after = queue[1] if queue[0] == agent_id else queue[0]
                acknowledgment = (
                    f"{HAND_RAISED_EMOJI} @{agent_id} has raised their hand. "
                    f"You're up next after @{next_after}."
                )
            else:
                acknowledgment = f"{HAND_RAISED_EMOJI} @{agent_id} has raised their hand."

            self.logger.debug("Hand raise acknowledged", acknowledgment=acknowledgment)
            # In real implementation, would send via REST client

    async def end_round(
        self,
        meeting_id: UUID,
        round_result: RoundResult,
        channel_id: Optional[str] = None
    ) -> None:
        """
        End a round and perform cleanup.

        Logs round completion to transcript, sends summary to channel,
        and transitions state machine to next state.

        Args:
            meeting_id: Unique meeting identifier
            round_result: Result of the round execution
            channel_id: Optional channel ID for summary message

        Example:
            await round_manager.end_round(
                meeting_id=uuid.uuid4(),
                round_result=round_result,
                channel_id="channel-123"
            )
        """
        self.logger.info(
            "Ending round",
            meeting_id=str(meeting_id),
            round_name=round_result.round_name,
            success=round_result.success
        )

        # Log round completion to transcript
        # In real implementation, would persist to MemoryService

        # Send round summary to channel
        if self.message_router and channel_id and round_result.success:
            summary = (
                f"Round '{round_result.round_name}' complete. "
                f"Participants: {', '.join(round_result.participants_spoken)}. "
                f"Time: {round_result.time_taken_seconds}s."
            )
            self.logger.debug("Round summary", summary=summary)
            # In real implementation, would send via REST client

        # Transition state machine to next state (if available)
        if self.state_machine and hasattr(self.state_machine, 'transition_to'):
            next_phase = MeetingPhase.GOAL_ALIGNMENT if round_result.round_name == "Status Updates" else MeetingPhase.ACTION_ITEMS
            await self.state_machine.transition_to(meeting_id, next_phase, f"Completed {round_result.round_name}")
