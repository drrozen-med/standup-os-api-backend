"""
GitHub outbound actions for post-decision pipeline.

Responsibilities:
- Post decision comment on GitHub issue
- Remove `needs:founder` label
- Optionally close issue (if action == close)

Uses gh CLI via subprocess (already available on host).

SSOT: StandupOS SSOT §3 — Founder Decision Queue → GitHub sync
"""

import logging
import subprocess
import json
import os
from typing import Optional

from .config import LOG_PREFIX, DRY_RUN, ACTION_COMMENT, ACTION_CLOSE
from .models import ActionResult

logger = logging.getLogger("standup.post_decision.github")

REPO = os.getenv("GITHUB_REPO", "NurseBridge/${STANDUP_OS_ROOT}")


def _gh_run(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    """Run gh CLI command, return CompletedProcess."""
    cmd = ["gh"] + args
    logger.debug("%s Running: %s", LOG_PREFIX, " ".join(cmd))
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def format_comment(title: str, decision: str) -> str:
    """Build standardized decision comment."""
    return (
        f"## ✅ Founder Decision — StandupOS\n\n"
        f"**Item:** {title}\n\n"
        f"**Decision:** {decision}\n\n"
        f"---\n"
        f"*Recorded via StandupOS Founder Decision Queue.*"
    )


def post_comment(issue_ref: str, title: str, decision: str) -> ActionResult:
    """
    Post a decision comment on the GitHub issue.

    Args:
        issue_ref: GitHub issue reference (e.g. '#1017')
        title: Issue title (for context)
        decision: Founder's decision text

    Returns:
        ActionResult with success flag and detail/error.
    """
    issue_number = issue_ref.lstrip("#")
    body = format_comment(title, decision)

    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would post comment on #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="post_comment", success=True, detail="[DRY_RUN] No-op")

    try:
        result = _gh_run([
            "issue", "comment", issue_number,
            "--repo", REPO,
            "--body", body,
        ])
    except FileNotFoundError:
        logger.warning("%s gh CLI not found; cannot comment on #%s (skipped)", LOG_PREFIX, issue_number)
        return ActionResult(action="post_comment", success=True, detail="Skipped (gh not installed)")
    except Exception as e:
        logger.error("%s Unexpected error commenting on #%s: %s", LOG_PREFIX, issue_number, e)
        return ActionResult(action="post_comment", success=False, error=str(e))

    if result.returncode == 0:
        logger.info("%s Commented on #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="post_comment", success=True, detail="Comment posted")
    else:
        logger.error("%s Comment failed on #%s: %s", LOG_PREFIX, issue_number, result.stderr.strip())
        return ActionResult(action="post_comment", success=False, error=result.stderr.strip())


def remove_needs_founder_label(issue_ref: str) -> ActionResult:
    """
    Remove the `needs:founder` label from the GitHub issue.

    Args:
        issue_ref: GitHub issue reference (e.g. '#1017')

    Returns:
        ActionResult with success flag.
    """
    issue_number = issue_ref.lstrip("#")

    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would remove needs:founder from #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="remove_label", success=True, detail="[DRY_RUN] No-op")

    try:
        result = _gh_run([
            "issue", "edit", issue_number,
            "--remove-label", "needs:founder",
            "--repo", REPO,
        ])
    except FileNotFoundError:
        # gh CLI not installed in container — best-effort no-op
        logger.warning("%s gh CLI not found; cannot remove label from #%s (skipped)", LOG_PREFIX, issue_number)
        return ActionResult(action="remove_label", success=True, detail="Skipped (gh not installed)")
    except Exception as e:
        logger.error("%s Unexpected error removing label from #%s: %s", LOG_PREFIX, issue_number, e)
        return ActionResult(action="remove_label", success=False, error=str(e))

    if result.returncode == 0:
        logger.info("%s Removed needs:founder from #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="remove_label", success=True, detail="Label removed")
    else:
        # Label may not exist — that's fine
        if "label not found" in result.stderr.lower() or "no label" in result.stderr.lower():
            logger.info("%s Label already absent on #%s", LOG_PREFIX, issue_number)
            return ActionResult(action="remove_label", success=True, detail="Label already absent")
        logger.error("%s Remove label failed on #%s: %s", LOG_PREFIX, issue_number, result.stderr.strip())
        return ActionResult(action="remove_label", success=False, error=result.stderr.strip())


def close_issue(issue_ref: str, comment: str) -> ActionResult:
    """
    Close the GitHub issue with optional comment.

    Args:
        issue_ref: GitHub issue reference
        comment: Closing comment (already formatted)

    Returns:
        ActionResult with success flag.
    """
    issue_number = issue_ref.lstrip("#")

    if DRY_RUN:
        logger.info("%s [DRY-RUN] Would close #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="close_issue", success=True, detail="[DRY_RUN] No-op")

    # First post the comment
    post_result = post_comment(issue_ref, title="(closing)", decision=comment)
    if not post_result.success and "already exists" not in post_result.detail.lower():
        logger.warning("%s Closing but comment failed: %s", LOG_PREFIX, post_result.error)

    # Then close
    try:
        result = _gh_run([
            "issue", "close", issue_number,
            "--repo", REPO,
            "--comment", comment[:150] if len(comment) > 150 else comment,
        ])
    except FileNotFoundError:
        logger.warning("%s gh CLI not found; cannot close #%s (skipped)", LOG_PREFIX, issue_number)
        return ActionResult(action="close_issue", success=True, detail="Skipped (gh not installed)")
    except Exception as e:
        logger.error("%s Unexpected error closing #%s: %s", LOG_PREFIX, issue_number, e)
        return ActionResult(action="close_issue", success=False, error=str(e))

    if result.returncode == 0:
        logger.info("%s Closed #%s", LOG_PREFIX, issue_number)
        return ActionResult(action="close_issue", success=True, detail="Issue closed")
    else:
        logger.error("%s Close failed on #%s: %s", LOG_PREFIX, issue_number, result.stderr.strip())
        return ActionResult(action="close_issue", success=False, error=result.stderr.strip())


# Legacy single-call function for backward compatibility
async def publish_decision_to_github(
    issue_ref: str,
    title: str,
    decision: str,
    action: str = ACTION_COMMENT
) -> dict:
    """
    Legacy async wrapper to publish a decision to GitHub.
    Returns a serializable result dict matching old interface.
    """
    result = {"action": action, "success": False, "error": None}

    if action not in (ACTION_COMMENT, ACTION_CLOSE, ACTION_NONE):
        result["error"] = f"Unknown action: {action}"
        return result

    # Always remove label regardless of action
    remove_label_res = remove_needs_founder_label(issue_ref)

    if action == ACTION_COMMENT or action == ACTION_CLOSE:
        comment_res = post_comment(issue_ref, title, decision)
        result["comment_success"] = comment_res.success
        if not comment_res.success:
            result["error"] = comment_res.error

    if action == ACTION_CLOSE:
        close_res = close_issue(issue_ref, format_comment(title, decision))
        result["close_success"] = close_res.success
        if not close_res.success and not result.get("error"):
            result["error"] = close_res.error

    result["success"] = True  # label removal is best-effort
    result["label_removed"] = remove_label_res.success
    return result
