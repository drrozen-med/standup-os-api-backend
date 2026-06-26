"""
Autonomous meeting execution components.

This package provides autonomous meeting scheduling and execution capabilities:

- MeetingScheduler: APScheduler-based cron-like meeting scheduling
- AutonomousMeetingExecutor: End-to-end autonomous meeting orchestration
- Integration wiring: Factory functions for dependency injection
"""

from .scheduler import MeetingScheduler
from .meeting_executor import AutonomousMeetingExecutor
from .integration import (
    create_autonomous_meeting_executor,
    create_meeting_scheduler,
    test_integration
)

__all__ = [
    "MeetingScheduler",
    "AutonomousMeetingExecutor",
    "create_autonomous_meeting_executor",
    "create_meeting_scheduler",
    "test_integration",
]
