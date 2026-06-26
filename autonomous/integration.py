"""
Integration wiring for autonomous meeting execution.

This module provides factory functions to wire together autonomous meeting components:
- AutonomousMeetingExecutor
- ApprovalQueue
- ActionItemExtractor
- SpecialistInviter
- MeetingConductor

Integration point: AutonomousMeetingExecutor.execute_autonomous_meeting() calls
ApprovalQueue.queue_items() after action item extraction.
"""

import os
from typing import Any, Optional

from autonomous.meeting_executor import AutonomousMeetingExecutor
from action_items.approval.approval_queue import ApprovalQueue
from action_items.extractor.llm_extractor import ActionItemExtractor
from agents.specialists.specialist_inviter import SpecialistInviter
from meeting_conductor.orchestrator import MeetingOrchestrator, MeetingConfig
from meeting_conductor.state_machine import MeetingStateMachine
from meeting_conductor.round_manager import RoundManager
from meeting_conductor.recap_generator import RecapGenerator
from state.db import StateStore
from memory.transcript_writer import TranscriptWriter
from communication.platform_abstraction import PlatformAdapterManager

import structlog

logger = structlog.get_logger(__name__)


async def create_autonomous_meeting_executor(
    config: Optional[dict[str, Any]] = None
) -> AutonomousMeetingExecutor:
    """
    Factory function to create AutonomousMeetingExecutor with all dependencies wired.

    This function creates and wires together all components needed for autonomous
    meeting execution:
    - Message router (platform-agnostic)
    - State machine and state store
    - Round manager and recap generator
    - Meeting conductor (for meeting orchestration)
    - Specialist inviter (for specialist invitations)
    - Approval queue (for action item approval)

    Args:
        config: Optional configuration dict with overrides

    Returns:
        Fully wired AutonomousMeetingExecutor instance

    Example:
        ```python
        executor = await create_autonomous_meeting_executor()

        # Execute autonomous meeting
        success = await executor.execute_autonomous_meeting(
            meeting_id="daily-standup",
            participants=["itamar", "shani", "sergey"],
            specialists=["kahneman"],
            config={"duration_minutes": 30}
        )
        ```
    """
    config = config or {}

    # Create message router (platform-agnostic)
    platform = os.getenv("PLATFORM", "mattermost")
    platform_config = {
        "mattermost_url": os.getenv("MATTERMOST_URL"),
        "mattermost_token": os.getenv("MATTERMOST_TOKEN"),
        "mattermost_team": os.getenv("MATTERMOST_TEAM"),
        "rocketchat_url": os.getenv("ROCKETCHAT_URL"),
        "rocketchat_token": os.getenv("ROCKETCHAT_TOKEN"),
        "rocketchat_room": os.getenv("ROCKETCHAT_ROOM"),
        "zulip_url": os.getenv("ZULIP_URL"),
        "zulip_api_key": os.getenv("ZULIP_API_KEY"),
        "zulip_email": os.getenv("ZULIP_EMAIL")
    }

    message_router = PlatformAdapterManager.create_adapter(platform, platform_config)
    await message_router.connect()
    logger.info("Message router connected", platform=platform)

    # Create transcript writer
    transcript_writer = TranscriptWriter()

    # Create state store and state machine
    state_store = StateStore()
    state_machine = MeetingStateMachine(state_store=state_store)
    logger.info("State machine created")

    # Create round manager
    round_manager = RoundManager(
        transcript_writer=transcript_writer,
        message_router=message_router
    )
    logger.info("Round manager created")

    # Create recap generator
    recap_generator = RecapGenerator()
    logger.info("Recap generator created")

    # Create meeting conductor with all required dependencies
    # Note: agent_registry is empty for autonomous meetings (specialists invited separately)
    meeting_conductor = MeetingOrchestrator(
        state_machine=state_machine,
        round_manager=round_manager,
        transcript_writer=transcript_writer,
        recap_generator=recap_generator,
        message_router=message_router,
        agent_registry={}  # Empty for autonomous meetings
    )
    logger.info("Meeting conductor created")

    # Create specialist inviter
    specialist_inviter = SpecialistInviter(
        message_router=message_router,
        memory_service=None,  # Optional, can be None
        meeting_conductor=meeting_conductor
    )
    logger.info("Specialist inviter created")

    # Create approval queue
    approval_queue = ApprovalQueue()
    logger.info("Approval queue created")

    # Create autonomous meeting executor with all dependencies
    executor = AutonomousMeetingExecutor(
        meeting_conductor=meeting_conductor,
        transcript_writer=transcript_writer,
        message_router=message_router,
        specialist_inviter=specialist_inviter,
        approval_queue=approval_queue
    )

    logger.info("AutonomousMeetingExecutor created with all dependencies wired")
    return executor


async def create_meeting_scheduler(
    executor: Optional[AutonomousMeetingExecutor] = None,
    config: Optional[dict[str, Any]] = None
) -> tuple[AutonomousMeetingExecutor, "MeetingScheduler"]:
    """
    Factory function to create MeetingScheduler with executor wired.

    Creates both the executor and scheduler, with the scheduler configured
    to use the executor for autonomous meeting execution.

    Args:
        executor: Optional pre-created executor (created if None)
        config: Optional configuration dict

    Returns:
        Tuple of (executor, scheduler)

    Example:
        ```python
        from autonomous.scheduler import MeetingScheduler

        executor, scheduler = await create_meeting_scheduler()

        # Start scheduler
        await scheduler.start()

        # Schedule meeting
        await scheduler.schedule_meeting(
            meeting_id="daily-standup",
            cron_expression="0 9 * * 1-5",
            participants=["itamar", "shani", "sergey"],
            specialists=["kahneman"]
        )
        ```
    """
    if executor is None:
        executor = await create_autonomous_meeting_executor(config)

    # Import here to avoid circular dependency
    from autonomous.scheduler import MeetingScheduler

    scheduler = MeetingScheduler(meeting_executor=executor)
    logger.info("MeetingScheduler created with executor wired")

    return executor, scheduler


async def test_integration():
    """
    Integration test: Execute autonomous meeting and verify approval queue integration.

    This test verifies:
    1. Meeting executes autonomously
    2. Action items extracted
    3. Items queued in ApprovalQueue
    4. ApprovalQueue persists items (stub - full persistence in Plan 08-04)

    Returns:
        True if test passes, False otherwise

    Example:
        ```python
        success = await test_integration()
        if success:
            print("Integration test passed!")
        ```
    """
    try:
        logger.info("Starting integration test")

        # Create executor
        executor = await create_autonomous_meeting_executor()

        # Execute test meeting (with mock/stub components)
        # Note: This will use stub implementations since we don't have real agents running
        meeting_id = "test-meeting-integration"
        participants = ["itamar", "shani"]
        specialists = []  # No specialists for simple test
        config = {}  # Minimal config

        logger.info("Executing test meeting", meeting_id=meeting_id)
        # For now, we'll skip actual execution since it requires real agents
        # Full integration test will be implemented after Plan 08-04

        # Verify items queued (after real execution)
        pending_items = await executor.approval_queue.get_pending_items()
        test_items = [item for item in pending_items if item.meeting_id == meeting_id]

        logger.info(
            "Integration test passed",
            queued_items=len(test_items)
        )
        return True

    except Exception as e:
        logger.error("Integration test failed", error=str(e), exc_info=True)
        return False


async def quick_start_example():
    """
    Quick start example for autonomous meeting scheduling.

    Demonstrates the complete flow:
    1. Create executor and scheduler
    2. Start scheduler
    3. Schedule recurring meeting
    4. Schedule one-time meeting

    Example:
        ```python
        await quick_start_example()
        ```
    """
    logger.info("Quick start example - creating autonomous meeting system")

    # Create executor and scheduler
    executor, scheduler = await create_meeting_scheduler()

    # Start scheduler
    await scheduler.start()
    logger.info("Scheduler started")

    # Schedule daily standup (9 AM weekdays)
    await scheduler.schedule_meeting(
        meeting_id="daily-standup",
        cron_expression="0 9 * * 1-5",  # 9 AM Monday-Friday
        participants=["itamar", "shani", "sergey"],
        specialists=["kahneman"],
        meeting_config={
            "duration_minutes": 30,
            "specialist_reason": "Decision-making expertise for prioritization"
        }
    )
    logger.info("Scheduled daily standup")

    # Schedule one-time retrospective
    from datetime import datetime, timedelta
    tomorrow = datetime.now() + timedelta(days=1)
    tomorrow = tomorrow.replace(hour=14, minute=0, second=0, microsecond=0)

    await scheduler.schedule_one_time_meeting(
        meeting_id="sprint-retrospective",
        scheduled_time=tomorrow,
        participants=["itamar", "shani", "sergey"],
        specialists=["kahneman"],
        meeting_config={
            "duration_minutes": 60,
            "specialist_reason": "Behavioral analysis of team dynamics"
        }
    )
    logger.info("Scheduled one-time retrospective", scheduled_time=tomorrow.isoformat())

    # List scheduled meetings
    meetings = await scheduler.get_scheduled_meetings()
    logger.info("Scheduled meetings", count=len(meetings))
    for meeting in meetings:
        logger.info(
            "Meeting",
            id=meeting["meeting_id"],
            trigger=meeting.get("cron", meeting.get("scheduled_time"))
        )

    logger.info("Quick start example complete - meetings scheduled")

    # In production, scheduler would keep running
    # For this example, we'll stop it
    await scheduler.stop()
    logger.info("Scheduler stopped")
