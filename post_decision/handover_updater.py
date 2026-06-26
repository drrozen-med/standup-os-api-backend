"""
Handover tracking updater for post-decision pipeline.

Updates:
- handover_status → 'notified' (already set by /decide, reinforce)
- handover_nudge_count (increment optionally)
- last_nudge_at (timestamp of this dispatch)

Also responsible for detecting if decision already acknowledged
and updating handover_status to 'completed' via watchdog separately.

This module just ensures the handover record exists and is current.
"""

import logging

from .config import LOG_PREFIX, DRY_RUN
from .models import ActionResult, DecisionContext

logger = logging.getLogger("standup.post_decision.handover")


async def mark_notified(context: DecisionContext) -> ActionResult:
    """
    Mark the decision as handover_status='notified' (agent notification sent).
    This is idempotent — safe to call multiple times.
    """
    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would mark #%s handover_status=notified", LOG_PREFIX, context.github_issue)
        return ActionResult(action="handover_notified", success=True, detail="[DRY_RUN] No-op")

    # Lazy import to avoid DB connection at module import time
    from standup_db import execute

    try:
        await execute(
            """
            UPDATE founder_decision_queue
               SET handover_status = 'notified',
                   last_nudge_at = NOW()
             WHERE id = $1
            """,
            context.id,
        )
        logger.info("%s Handover marked notified for #%s (id=%d)", LOG_PREFIX, context.github_issue, context.id)
        return ActionResult(action="handover_notified", success=True, detail="handover_status updated")
    except Exception as e:
        logger.error("%s Handover update failed for #%s: %s", LOG_PREFIX, context.github_issue, e)
        return ActionResult(action="handover_notified", success=False, error=str(e))


async def refresh_handover(context: DecisionContext) -> ActionResult:
    """
    Refresh handover tracking (increment nudge, etc). Not used in initial dispatch.
    """
    return await mark_notified(context)
