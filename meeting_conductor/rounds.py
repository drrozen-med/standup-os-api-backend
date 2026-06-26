"""
Round Definitions for Meeting Orchestration

This module defines the round structures used in Morning Meeting orchestration.
Each round has specific prompts, time budgets, and validation rules.

Rounds:
    StatusUpdatesRound: Collect overnight summaries, team updates, blockers
    GoalAlignmentRound: Facilitate 3-day planning discussion
"""

from abc import ABC, abstractmethod
from typing import Dict, Any
from pydantic import BaseModel, Field
import structlog

logger = structlog.get_logger()


class RoundConfig(BaseModel):
    """
    Configuration for a meeting round.

    Attributes:
        round_type: Type identifier for the round (status_updates, goal_alignment, etc.)
        time_budget_seconds: Default time budget in seconds
        allow_interruptions: Whether agents can interrupt during this round
        require_all_participants: Whether all participants must speak
        hand_raising_enabled: Whether agents can raise hand during this round
    """
    round_type: str
    time_budget_seconds: int
    allow_interruptions: bool = False
    require_all_participants: bool = True
    hand_raising_enabled: bool = True


# Default round configurations
STATUS_UPDATES_CONFIG = RoundConfig(
    round_type="status_updates",
    time_budget_seconds=600,  # 10 minutes
    allow_interruptions=False,
    require_all_participants=True,
    hand_raising_enabled=True
)

GOAL_ALIGNMENT_CONFIG = RoundConfig(
    round_type="goal_alignment",
    time_budget_seconds=900,  # 15 minutes
    allow_interruptions=True,
    require_all_participants=True,
    hand_raising_enabled=True
)


class BaseRound(ABC):
    """
    Abstract base class for meeting rounds.

    All rounds must implement the abstract methods defined here to provide
    consistent round behavior across different meeting phases.

    Usage:
        round = StatusUpdatesRound()
        name = round.get_name()  # "Status Updates"
        prompt = round.get_prompt_template({"agent": "shani"})
        time = round.get_time_budget_seconds()  # 600
        valid = round.validate_participant_contribution("I completed X...")
    """

    @abstractmethod
    def get_name(self) -> str:
        """
        Return the display name of this round.

        Returns:
            Round name as displayed to participants
        """
        pass

    @abstractmethod
    def get_prompt_template(self, agent_context: Dict[str, Any]) -> str:
        """
        Return the conductor prompt for this round.

        The prompt is sent to agents when it's their turn to speak.
        It should include clear instructions about what to cover.

        Args:
            agent_context: Context about the agent (name, role, etc.)

        Returns:
            Prompt text to send to the agent
        """
        pass

    @abstractmethod
    def get_time_budget_seconds(self) -> int:
        """
        Return the default time budget for this round.

        Returns:
            Time budget in seconds
        """
        pass

    @abstractmethod
    def validate_participant_contribution(self, message: str) -> bool:
        """
        Validate that a participant's contribution meets round requirements.

        This is a basic validation to check that the message contains
        relevant content for the round type.

        Args:
            message: The participant's message content

        Returns:
            True if contribution is valid, False otherwise
        """
        pass


class StatusUpdatesRound(BaseRound):
    """
    Status Updates Round - Round 1 of the Morning Meeting.

    This round collects:
        1. Overnight summaries - issues/completed tasks since last meeting
        2. Team updates - what the team is working on
        3. Blockers - anything preventing progress

    Rules:
        - No cross-talk (agents speak one at a time)
        - Keep it concise
        - Focus on actionable information
    """

    # Keywords that indicate a valid status update
    STATUS_KEYWORDS = [
        "completed", "finished", "done", "blocked", "blocker",
        "working on", "issue", "problem", "team", "update",
        "progress", "task", "yesterday", "today", "overnight"
    ]

    def get_name(self) -> str:
        """Return 'Status Updates'."""
        return "Status Updates"

    def get_prompt_template(self, agent_context: Dict[str, Any]) -> str:
        """
        Generate prompt for status updates round.

        Args:
            agent_context: Should include 'agent_name' and optionally 'role'

        Returns:
            Prompt text for the agent
        """
        agent_name = agent_context.get("agent_name", "Agent")
        role = agent_context.get("role", "team member")

        return (
            f"@{agent_name}, you're up. Please provide your status update.\n\n"
            f"Cover the following:\n"
            f"1. Overnight summary - Any issues or completed tasks since the last meeting?\n"
            f"2. Team updates - What is your team working on?\n"
            f"3. Blockers - Is anything preventing progress?\n\n"
            f"Keep it concise. No cross-talk, please. Take your time."
        )

    def get_time_budget_seconds(self) -> int:
        """Return 600 seconds (10 minutes)."""
        return STATUS_UPDATES_CONFIG.time_budget_seconds

    def validate_participant_contribution(self, message: str) -> bool:
        """
        Validate that the message contains status update elements.

        A valid status update should mention at least one of:
        - Completed tasks/work
        - Current blockers or issues
        - Team activity
        - Progress updates

        Args:
            message: The participant's message

        Returns:
            True if message contains relevant status content
        """
        if not message or len(message.strip()) < 10:
            return False

        message_lower = message.lower()
        return any(keyword in message_lower for keyword in self.STATUS_KEYWORDS)


class GoalAlignmentRound(BaseRound):
    """
    Goal Alignment Round - Round 2 of the Morning Meeting.

    This round facilitates 3-day planning discussion covering:
        1. Growth priorities - what moves the needle
        2. Income-generating work - what pays the bills
        3. Technical debt - what needs cleanup

    Rules:
        - Be specific about commitments
        - Discuss priorities for the next 3 days
        - Interruptions allowed for clarification
    """

    # Keywords that indicate a valid goal alignment contribution
    GOAL_KEYWORDS = [
        "goal", "priority", "plan", "commit", "will", "going to",
        "growth", "income", "revenue", "debt", "cleanup", "fix",
        "day", "week", "finish", "complete", "start", "focus",
        "deliverable", "milestone", "target"
    ]

    def get_name(self) -> str:
        """Return 'Goal Alignment'."""
        return "Goal Alignment"

    def get_prompt_template(self, agent_context: Dict[str, Any]) -> str:
        """
        Generate prompt for goal alignment round.

        Args:
            agent_context: Should include 'agent_name' and optionally 'role'

        Returns:
            Prompt text for the agent
        """
        agent_name = agent_context.get("agent_name", "Agent")
        role = agent_context.get("role", "team member")

        return (
            f"@{agent_name}, you're up. Let's align on goals for the next 3 days.\n\n"
            f"Please cover:\n"
            f"1. Growth priorities - What moves the needle?\n"
            f"2. Income-generating work - What pays the bills?\n"
            f"3. Technical debt - What needs cleanup?\n\n"
            f"Be specific about your commitments. What will you accomplish?"
        )

    def get_time_budget_seconds(self) -> int:
        """Return 900 seconds (15 minutes)."""
        return GOAL_ALIGNMENT_CONFIG.time_budget_seconds

    def validate_participant_contribution(self, message: str) -> bool:
        """
        Validate that the message contains goal alignment elements.

        A valid goal contribution should mention:
        - Specific commitments or plans
        - Timeframes (days, weeks)
        - Priorities or focus areas

        Args:
            message: The participant's message

        Returns:
            True if message contains relevant goal content
        """
        if not message or len(message.strip()) < 15:
            return False

        message_lower = message.lower()
        return any(keyword in message_lower for keyword in self.GOAL_KEYWORDS)


# Round registry for easy round lookup
ROUND_REGISTRY: Dict[str, BaseRound] = {
    "status_updates": StatusUpdatesRound(),
    "goal_alignment": GoalAlignmentRound(),
}


def get_round(round_type: str) -> BaseRound:
    """
    Get a round instance by type.

    Args:
        round_type: The round type identifier

    Returns:
        Round instance

    Raises:
        ValueError: If round_type is not recognized
    """
    if round_type not in ROUND_REGISTRY:
        raise ValueError(f"Unknown round type: {round_type}. Available: {list(ROUND_REGISTRY.keys())}")

    return ROUND_REGISTRY[round_type]
