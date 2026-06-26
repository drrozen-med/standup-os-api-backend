"""
Dispatcher — orchestrates the post-decision outbound pipeline.

Workflow:
1. GitHub: post decision comment + remove needs:founder label
2. Agents: auto-assign issue + DM blocked agents via Mattermost
3. Handover: mark handover_status='notified'

All actions are best-effort — failure in one doesn't block others.
Final result logged; failures surfaced in API response.

SSOT: StandupOS SSOT §3 (Founder Decision Queue)
"""

import logging
from typing import Optional

from .config import POST_DECISION_ENABLED, LOG_PREFIX
from .models import ActionResult, DecisionContext, DispatchResult
from .github import post_comment, remove_needs_founder_label
from .agents import auto_assign_issue, notify_agents
from .handover_updater import mark_notified

logger = logging.getLogger("standup.post_decision.dispatcher")


async def build_context(decision_id: int) -> Optional[DecisionContext]:
    """
    Fetch decision row from DB and build DecisionContext.
    """
    # Lazy import to avoid DB connection at module load
    from standup_db import fetchrow

    row = await fetchrow(
        """
        SELECT id, github_issue, title, plain_english, decision,
               decided_at, blocked_agents, category, priority, handover_status
          FROM founder_decision_queue
         WHERE id = $1
        """,
        decision_id,
    )
    if not row:
        logger.error("%s Decision id=%d not found in DB", LOG_PREFIX, decision_id)
        return None

    return DecisionContext(
        id=row["id"],
        github_issue=row["github_issue"],
        title=row["title"],
        plain_english=row["plain_english"],
        decision=row["decision"],
        decided_at=row["decided_at"],
        blocked_agents=row.get("blocked_agents") or [],
        category=row.get("category", "decision"),
        priority=row.get("priority", "normal"),
        handover_status=row.get("handover_status", "pending"),
    )


async def dispatch_decision(decision_id: int, action: Optional[str] = None) -> DispatchResult:
    """
    Execute the full post-decision pipeline for a given decision ID.

    Args:
        decision_id: Primary key in founder_decision_queue
        action: GitHub action override ("comment_issue", "close_issue", "none"). If None, uses default config.

    Returns:
        DispatchResult with success status for each step.
    """
    if not POST_DECISION_ENABLED:
        logger.warning("%s Post-decision pipeline DISABLED — skipping id=%d", LOG_PREFIX, decision_id)
        return DispatchResult(
            decision_id=decision_id,
            github=ActionResult("github", success=True, detail="Disabled"),
            agents=ActionResult("agents", success=True, detail="Disabled"),
            handover=ActionResult("handover", success=True, detail="Disabled"),
            all_success=True,
        )

    context = await build_context(decision_id)
    if context is None:
        return DispatchResult(
            decision_id=decision_id,
            github=ActionResult("github", success=False, error="Decision not found"),
            agents=ActionResult("agents", success=False, error="Decision not found"),
            handover=ActionResult("handover", success=False, error="Decision not found"),
            all_success=False,
        )

    logger.info("%s Dispatching decision id=%d for %s", LOG_PREFIX, decision_id, context.github_issue)

    # 1. GitHub: always remove label; optionally comment and/or close
    github_label_removed = remove_needs_founder_label(context.github_issue)
    github_comment_res = None
    github_close_res = None

    # Determine action: default to commenting
    effective_action = action or "comment_issue"

    if effective_action == "close_issue":
        # close_issue handles both comment and close
        from .github import close_issue, format_comment

        comment_text = format_comment(context.title, context.decision)
        github_close_res = close_issue(context.github_issue, comment_text)
    elif effective_action == "comment_issue":
        github_comment_res = post_comment(context.github_issue, context.title, context.decision)
    else:
        logger.info("%s No GitHub comment/close requested (action=%s)", LOG_PREFIX, effective_action)

    # Consolidated GitHub result
    github_success = github_label_removed.success
    if github_comment_res:
        github_success = github_success and github_comment_res.success
    if github_close_res:
        github_success = github_success and github_close_res.success

    github_result = ActionResult(
        action="github_pipeline",
        success=github_success,
        detail=f"label={github_label_removed.success}, comment={github_comment_res.success if github_comment_res else 'skipped'}, close={github_close_res.success if github_close_res else 'skipped'}",
        error=github_label_removed.error
            or (github_comment_res.error if github_comment_res else None)
            or (github_close_res.error if github_close_res else None),
    )

    # 2. Agents: auto-assign + DM
    assign_res = auto_assign_issue(context)
    notify_res = notify_agents(context)
    agents_success = assign_res.success and notify_res.success
    agents_result = ActionResult(
        action="agents_pipeline",
        success=agents_success,
        detail=f"assign={assign_res.success}, notify={notify_res.success}",
        error=assign_res.error or notify_res.error,
    )

    # 3. Handover: mark notified (idempotent)
    handover_res = await mark_notified(context)

    aggregate = DispatchResult(
        decision_id=decision_id,
        github=github_result,
        agents=agents_result,
        handover=handover_res,
        all_success=github_success and agents_success and handover_res.success,
    )

    logger.info(
        "%s Dispatch complete id=%d: github=%s agents=%s handover=%s all=%s",
        LOG_PREFIX,
        decision_id,
        github_result.success,
        agents_result.success,
        handover_res.success,
        aggregate.all_success,
    )

    return aggregate
