"""
Post-Decision Outbound Pipeline

Triggered after founder records a decision in the queue.
Handles: GitHub comment + label removal, agent assignment, Mattermost DM, handover tracking.

Design:
- Single responsibility modules under post_decision/
- Orchestrated by dispatcher.decide() (idempotent)
- All failures are logged but don't block DB commit
- Dry-run mode for testing

Related: StandupOS SSOT §3 (Founder Decision Queue)
"""

from .config import (
    POST_DECISION_ENABLED,
    DRY_RUN,
    DEFAULT_GITHUB_ACTION,
    MATTERMOST_CHANNEL,
    AUTO_ASSIGN_AGENT,
)
from .dispatcher import dispatch_decision

__all__ = [
    "dispatch_decision",
    "POST_DECISION_ENABLED",
    "DRY_RUN",
]
