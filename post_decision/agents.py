"""
Agent notification and assignment for post-decision pipeline.

Responsibilities:
- Auto-assign issue to primary agent (if unassigned)
- Send Mattermost DM to blocked agents with decision summary
- Update issue with agent tags if needed

SSOT: StandupOS SSOT §2.3 (Agent Assignment), §3.2 (Handover Protocol)
"""

import logging
import subprocess
import json
import os
from typing import Optional, List

from .config import LOG_PREFIX, DRY_RUN, MATTERMOST_CHANNEL
from .models import ActionResult, DecisionContext

logger = logging.getLogger("standup.post_decision.agents")

# Agent → Mattermost username mapping (if different from GitHub)
AGENT_MM_MAP = {
    "dan": "dan.agentic",
    "alex": "alexDevNB",
    "shani": "shani-ai-dev",
    "rafael": "rafael-ml",
    "itamar": "itamar-companion",
    # add more as needed
}


def _mm_user_for_agent(agent_login: str) -> str:
    """Map GitHub agent login to Mattermost username."""
    return AGENT_MM_MAP.get(agent_login, agent_login)


def send_mattermost_dm(agent_login: str, context: DecisionContext) -> ActionResult:
    """
    Send a Mattermost direct message to an agent with decision details.

    Args:
        agent_login: GitHub username of agent
        context: Decision context

    Returns:
        ActionResult indicating success/failure.
    """
    mm_user = _mm_user_for_agent(agent_login)

    message = (
        f"**🔔 Founder Decision — Action Required**\n\n"
        f"Issue: {context.github_issue} — {context.title}\n\n"
        f"> {context.decision[:300]}\n\n"
        f"---\n"
        f"⏱️ Decided: {context.decided_at.isoformat()}\n"
        f"📎 https://github.com/{os.getenv('GITHUB_REPO','NurseBridge/${STANDUP_OS_ROOT}')}/issues/{context.github_issue.lstrip('#')}\n\n"
        f"**Next step:** Acknowledge via handover API or take action on GitHub."
    )

    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would DM %s (agent %s)", LOG_PREFIX, mm_user, agent_login)
        return ActionResult(action="mm_dm", success=True, detail="[DRY_RUN] No-op")

    # Use httpx (already in requirements) to POST to webhook
    webhook_url = os.getenv("MATTERMOST_WEBHOOK_URL")
    if webhook_url:
        try:
            import httpx
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(webhook_url, json={"text": message}, timeout=10.0)
            if resp.status_code == 200:
                logger.info("%s DM sent to %s via webhook", LOG_PREFIX, mm_user)
                return ActionResult(action="mm_dm", success=True, detail="DM sent")
            else:
                logger.error("%s Webhook failed for %s: %s", LOG_PREFIX, mm_user, resp.text)
                return ActionResult(action="mm_dm", success=False, error=resp.text)
        except Exception as e:
            logger.error("%s Webhook error for %s: %s", LOG_PREFIX, mm_user, str(e))
            return ActionResult(action="mm_dm", success=False, error=str(e))
    else:
        # Fallback: gh issue comment tagging agent (less noisy)
        logger.warning("%s No MM webhook configured; skipping DM for %s", LOG_PREFIX, agent_login)
        return ActionResult(action="mm_dm", success=False, error="No webhook configured")


def auto_assign_issue(context: DecisionContext) -> ActionResult:
    """
    Auto-assign the GitHub issue to an agent if currently unassigned.

    Priority:
    1. If context.blocked_agents non-empty → assign to first
    2. Else infer from issue labels/domain → default mapping
    3. Else skip (leave unassigned)

    Args:
        context: Decision context with blocked_agents list

    Returns:
        ActionResult with assignment result.
    """
    issue_number = context.github_issue.lstrip("#")

    # Check current assignees
    try:
        result = subprocess.run(
            ["gh", "issue", "view", issue_number, "--json", "assignees", "--jq", ".assignees[].login"],
            capture_output=True, text=True, timeout=10
        )
        current_assignees = [a for a in result.stdout.strip().split("\n") if a]
    except Exception as e:
        logger.error("%s Failed to fetch assignees for #%s: %s", LOG_PREFIX, issue_number, e)
        return ActionResult(action="assign", success=False, error=str(e))

    if current_assignees:
        logger.info("%s #%s already assigned to: %s", LOG_PREFIX, issue_number, current_assignees)
        return ActionResult(action="assign", success=True, detail=f"Already assigned: {current_assignees}")

    # Determine assignee
    assignee = None
    if context.blocked_agents:
        assignee = context.blocked_agents[0]
    else:
        # Domain-based inference (could be expanded)
        domain_map = {
            "infrastructure": "alexDevNB",
            "platform": "alexDevNB",
            "engagement": "shani-ai-dev",
            "retention": "shani-ai-dev",
            "analytics": "rafael-ml",
            "pm-101": "shani-ai-dev",
            "ssot": "alexDevNB",
        }
        for key, agent in domain_map.items():
            if key in context.title.lower() or key in context.plain_english.lower():
                assignee = agent
                break
        # Default fallback — leave unassigned (we won't guess)
    
    if not assignee:
        logger.info("%s No assignee inferred for #%s; leaving unassigned", LOG_PREFIX, issue_number)
        return ActionResult(action="assign", success=True, detail="No auto-assignment (no blocked agents or domain match)")

    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would assign #%s to %s", LOG_PREFIX, issue_number, assignee)
        return ActionResult(action="assign", success=True, detail=f"[DRY_RUN] Would assign to {assignee}")

    # Perform assignment
    result = subprocess.run(
        ["gh", "issue", "edit", issue_number, "--add-assignee", assignee, "--repo", REPO],
        capture_output=True, text=True, timeout=15
    )
    if result.returncode == 0:
        logger.info("%s Assigned #%s to %s", LOG_PREFIX, issue_number, assignee)
        return ActionResult(action="assign", success=True, detail=f"Assigned to {assignee}")
    else:
        logger.error("%s Assignment failed for #%s: %s", LOG_PREFIX, issue_number, result.stderr.strip())
        return ActionResult(action="assign", success=False, error=result.stderr.strip())


def notify_agents(context: DecisionContext) -> ActionResult:
    """
    Send notification to all blocked agents via Mattermost DM.

    Args:
        context: Decision context with blocked_agents list

    Returns:
        ActionResult (aggregate of all DM attempts)
    """
    if not context.blocked_agents:
        logger.info("%s No blocked agents for #%s; skipping DM", LOG_PREFIX, context.github_issue)
        return ActionResult(action="notify_agents", success=True, detail="No agents to notify")

    successes = 0
    errors = []
    for agent in context.blocked_agents:
        res = send_mattermost_dm(agent, context)
        if res.success:
            successes += 1
        else:
            errors.append(f"{agent}: {res.error}")

    all_success = (successes == len(context.blocked_agents))
    detail = f"DMed {successes}/{len(context.blocked_agents)} agents"
    if errors:
        detail += f"; errors: {', '.join(errors)}"

    logger.info("%s Agent notification: %s", LOG_PREFIX, detail)
    return ActionResult(action="notify_agents", success=all_success, detail=detail, error="; ".join(errors) if errors else None)
