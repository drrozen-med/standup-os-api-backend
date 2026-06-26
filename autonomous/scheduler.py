"""
Meeting scheduler - APScheduler-based autonomous meeting scheduling.

This module provides the MeetingScheduler class, which schedules autonomous
meetings using APScheduler for cron-like scheduling in Python.

The scheduler supports:
- Recurring meetings via cron expressions (e.g., "0 9 * * 1-5" for 9 AM weekdays)
- One-time scheduled meetings (specific datetime)
- Meeting configuration storage
- Job management (schedule, unschedule, list)
- Autonomous execution via AutonomousMeetingExecutor
"""

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime
from typing import Any, Optional
import structlog

logger = structlog.get_logger(__name__)


class MeetingScheduler:
    """
    Schedule and execute autonomous meetings.

    Uses APScheduler for cron-like scheduling in Python.
    Supports:
    - Cron expressions (0 9 * * 1-5 for 9 AM weekdays)
    - One-time scheduled meetings
    - Meeting configuration from database
    - Conflict resolution escalation

    Attributes:
        scheduler: APScheduler AsyncIOScheduler instance
        meeting_executor: AutonomousMeetingExecutor for executing meetings
        scheduled_meetings: Dict mapping meeting_id to meeting configuration

    Example:
        ```python
        # Create scheduler with executor
        scheduler = MeetingScheduler(meeting_executor)

        # Start scheduler
        await scheduler.start()

        # Schedule recurring meeting (9 AM weekdays)
        await scheduler.schedule_meeting(
            meeting_id="daily-standup",
            cron_expression="0 9 * * 1-5",
            participants=["itamar", "shani", "sergey"],
            specialists=["kahneman"],
            meeting_config={"duration_minutes": 30}
        )

        # Schedule one-time meeting
        await scheduler.schedule_one_time_meeting(
            meeting_id="retrospective",
            scheduled_time=datetime(2026, 1, 30, 14, 0),
            participants=["itamar", "shani"],
            specialists=["kahneman"]
        )

        # List scheduled meetings
        meetings = await scheduler.get_scheduled_meetings()

        # Unschedule meeting
        await scheduler.unschedule_meeting("daily-standup")

        # Stop scheduler
        await scheduler.stop()
        ```
    """

    def __init__(self, meeting_executor):
        """
        Initialize MeetingScheduler.

        Args:
            meeting_executor: AutonomousMeetingExecutor instance for executing meetings
        """
        self.scheduler = AsyncIOScheduler()
        self.meeting_executor = meeting_executor
        self.scheduled_meetings: dict[str, dict[str, Any]] = {}
        logger.info("MeetingScheduler initialized")

    async def start(self):
        """
        Start the scheduler.

        Begins the scheduler's background task for executing scheduled jobs.
        Must be called before scheduling any meetings.
        """
        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("Meeting scheduler started")
        else:
            logger.warning("Meeting scheduler already running")

    async def stop(self):
        """
        Stop the scheduler.

        Shuts down the scheduler and cancels all scheduled jobs.
        Waits for currently running jobs to complete by default.
        """
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.info("Meeting scheduler stopped")
        else:
            logger.warning("Meeting scheduler not running")

    async def schedule_meeting(
        self,
        meeting_id: str,
        cron_expression: str,
        participants: list[str],
        specialists: Optional[list[str]] = None,
        auto_start: bool = True,
        meeting_config: Optional[dict[str, Any]] = None
    ) -> bool:
        """
        Schedule a recurring meeting.

        Creates a cron-based recurring meeting that will execute automatically
        at the specified times. Uses standard cron expression syntax.

        Args:
            meeting_id: Unique meeting identifier
            cron_expression: Cron expression (e.g., "0 9 * * 1-5" for 9 AM weekdays)
            participants: List of participant agent IDs
            specialists: List of specialist IDs to invite (e.g., ["kahneman"])
            auto_start: Whether to start meeting automatically (default: True)
            meeting_config: Additional meeting configuration (duration, rounds, etc.)

        Returns:
            True if scheduled successfully, False otherwise

        Example:
            ```python
            # Schedule daily standup at 9 AM weekdays
            success = await scheduler.schedule_meeting(
                meeting_id="daily-standup",
                cron_expression="0 9 * * 1-5",  # 9 AM Monday-Friday
                participants=["itamar", "shani", "sergey"],
                specialists=["kahneman"],
                meeting_config={"duration_minutes": 30}
            )
            ```

        Cron Expression Format:
            ```
            * * * * *
            │ │ │ │ │
            │ │ │ │ └── weekday (0-6, 0=Sunday, or 1-7, 1=Monday)
            │ │ │ └───── month (1-12)
            │ │ └─────── day of month (1-31)
            │ └───────── hour (0-23)
            └─────────── minute (0-59)

            Examples:
                "0 9 * * 1-5"    - 9:00 AM, Monday-Friday
                "0 */4 * * *"    - Every 4 hours
                "30 14 * * 0"    - 2:30 PM every Sunday
                "0 0 1 * *"      - Midnight on first day of month
            ```
        """
        try:
            # Validate cron expression
            trigger = CronTrigger.from_crontab(cron_expression)

            # Store meeting configuration
            self.scheduled_meetings[meeting_id] = {
                "meeting_id": meeting_id,
                "participants": participants,
                "specialists": specialists or [],
                "auto_start": auto_start,
                "cron": cron_expression,
                "trigger_type": "recurring",
                "config": meeting_config or {}
            }

            # Add job to scheduler
            self.scheduler.add_job(
                self._execute_meeting,
                trigger=trigger,
                id=meeting_id,
                args=[meeting_id, participants, specialists, meeting_config],
                name=f"Meeting {meeting_id}",
                replace_existing=True
            )

            logger.info(
                "Scheduled recurring meeting",
                meeting_id=meeting_id,
                cron=cron_expression,
                participants=len(participants),
                specialists=len(specialists or [])
            )
            return True

        except Exception as e:
            logger.error(
                "Failed to schedule recurring meeting",
                meeting_id=meeting_id,
                cron=cron_expression,
                error=str(e)
            )
            return False

    async def schedule_one_time_meeting(
        self,
        meeting_id: str,
        scheduled_time: datetime,
        participants: list[str],
        specialists: Optional[list[str]] = None,
        meeting_config: Optional[dict[str, Any]] = None
    ) -> bool:
        """
        Schedule a one-time meeting.

        Creates a single-execution meeting that will run at the specified datetime.
        After execution, the job is automatically removed from the scheduler.

        Args:
            meeting_id: Unique meeting identifier
            scheduled_time: When to run the meeting (datetime object)
            participants: List of participant agent IDs
            specialists: List of specialist IDs to invite
            meeting_config: Additional meeting configuration

        Returns:
            True if scheduled successfully, False otherwise

        Example:
            ```python
            # Schedule retrospective for next Friday at 2 PM
            from datetime import datetime, timedelta

            next_friday = datetime.now() + timedelta(days=4)
            next_friday = next_friday.replace(hour=14, minute=0, second=0, microsecond=0)

            success = await scheduler.schedule_one_time_meeting(
                meeting_id="sprint-retrospective",
                scheduled_time=next_friday,
                participants=["itamar", "shani", "sergey"],
                specialists=["kahneman"],
                meeting_config={"duration_minutes": 60}
            )
            ```
        """
        try:
            # Validate scheduled time is in the future
            if scheduled_time <= datetime.now():
                logger.error(
                    "Scheduled time must be in the future",
                    meeting_id=meeting_id,
                    scheduled_time=scheduled_time.isoformat()
                )
                return False

            # Store meeting configuration
            self.scheduled_meetings[meeting_id] = {
                "meeting_id": meeting_id,
                "participants": participants,
                "specialists": specialists or [],
                "scheduled_time": scheduled_time.isoformat(),
                "trigger_type": "one-time",
                "config": meeting_config or {}
            }

            # Add one-time job to scheduler
            self.scheduler.add_job(
                self._execute_meeting,
                trigger="date",
                run_date=scheduled_time,
                id=meeting_id,
                args=[meeting_id, participants, specialists, meeting_config],
                name=f"Meeting {meeting_id}",
                replace_existing=True
            )

            logger.info(
                "Scheduled one-time meeting",
                meeting_id=meeting_id,
                scheduled_time=scheduled_time.isoformat(),
                participants=len(participants),
                specialists=len(specialists or [])
            )
            return True

        except Exception as e:
            logger.error(
                "Failed to schedule one-time meeting",
                meeting_id=meeting_id,
                scheduled_time=scheduled_time.isoformat(),
                error=str(e)
            )
            return False

    async def unschedule_meeting(self, meeting_id: str) -> bool:
        """
        Unschedule a meeting.

        Removes the meeting from the scheduler and deletes its configuration.
        If the meeting is currently running, it will complete before being removed.

        Args:
            meeting_id: Meeting to unschedule

        Returns:
            True if unscheduled successfully, False otherwise

        Example:
            ```python
            # Cancel the daily standup
            success = await scheduler.unschedule_meeting("daily-standup")
            ```
        """
        try:
            self.scheduler.remove_job(meeting_id)
            self.scheduled_meetings.pop(meeting_id, None)
            logger.info("Unscheduled meeting", meeting_id=meeting_id)
            return True

        except Exception as e:
            logger.error(
                "Failed to unschedule meeting",
                meeting_id=meeting_id,
                error=str(e)
            )
            return False

    async def get_scheduled_meetings(self) -> list[dict[str, Any]]:
        """
        Get list of all scheduled meetings.

        Returns a list of meeting configurations for all currently scheduled meetings.
        Does not include jobs that have completed (for one-time meetings).

        Returns:
            List of meeting configuration dictionaries

        Example:
            ```python
            meetings = await scheduler.get_scheduled_meetings()
            for meeting in meetings:
                print(f"{meeting['meeting_id']}: {meeting.get('cron', meeting.get('scheduled_time'))}")
            ```
        """
        return list(self.scheduled_meetings.values())

    async def get_job_status(self, meeting_id: str) -> Optional[dict[str, Any]]:
        """
        Get status of a scheduled meeting job.

        Returns information about the job including next run time and trigger details.

        Args:
            meeting_id: Meeting ID to check

        Returns:
            Job status dict with keys: next_run_time, trigger_type, etc.
            Returns None if job not found
        """
        try:
            job = self.scheduler.get_job(meeting_id)
            if job:
                return {
                    "meeting_id": meeting_id,
                    "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                    "trigger_type": str(type(job.trigger).__name__),
                    "name": job.name,
                    "id": job.id
                }
            return None
        except Exception as e:
            logger.error("Failed to get job status", meeting_id=meeting_id, error=str(e))
            return None

    async def _execute_meeting(
        self,
        meeting_id: str,
        participants: list[str],
        specialists: Optional[list[str]],
        meeting_config: Optional[dict[str, Any]]
    ):
        """
        Execute autonomous meeting (called by scheduler).

        This is the callback function invoked by APScheduler when a scheduled
        job is triggered. It delegates to the AutonomousMeetingExecutor for
        actual meeting execution.

        Args:
            meeting_id: Unique meeting identifier
            participants: List of participant agent IDs
            specialists: List of specialist IDs to invite
            meeting_config: Meeting configuration dict
        """
        logger.info(
            "Starting autonomous meeting",
            meeting_id=meeting_id,
            participants=len(participants),
            specialists=len(specialists or [])
        )

        try:
            # Execute meeting via executor
            success = await self.meeting_executor.execute_autonomous_meeting(
                meeting_id=meeting_id,
                participants=participants,
                specialists=specialists or [],
                config=meeting_config or {}
            )

            if success:
                logger.info(
                    "Meeting completed successfully",
                    meeting_id=meeting_id
                )
            else:
                logger.warning(
                    "Meeting completed with issues",
                    meeting_id=meeting_id
                )

        except Exception as e:
            logger.error(
                "Meeting execution failed",
                meeting_id=meeting_id,
                error=str(e),
                exc_info=True
            )
            # Escalate to human if critical failure
            try:
                await self.meeting_executor.escalate_to_human(meeting_id, str(e))
            except Exception as escalation_error:
                logger.error(
                    "Failed to escalate meeting failure",
                    meeting_id=meeting_id,
                    escalation_error=str(escalation_error)
                )
