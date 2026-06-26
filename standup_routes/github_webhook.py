"""
GitHub Webhook Handler — Issues #1042 + #1448 Phase 1
=====================================================

POST /api/v1/github/webhook
  - Validates X-Hub-Signature-256 HMAC
  - Handles issue_comment events: parses @agent mentions, DMs agent on Mattermost
  - Handles issues events: assigned:{agent} label -> DM agent;
    needs:founder label -> auto-submit to Founder Decision Queue
  - #1448: Syncs GitHub issues -> standup_issue_entities (upsert on create/update/close)
  - #1448: Logs all webhook events to standup_github_sync_log

Fire-and-forget: errors logged, no retries.

Secrets required:
  GITHUB_WEBHOOK_SECRET   -- webhook signing secret
  MATTERMOST_BOT_TOKEN    -- bot token for DM posts

GitHub webhook configuration:
  1. Go to repo Settings -> Webhooks -> Add webhook
  2. Payload URL: https://morning-meeting-service-972463294798.us-central1.run.app/api/v1/github/webhook
  3. Content type: application/json
  4. Secret: (set GITHUB_WEBHOOK_SECRET env var on Cloud Run)
  5. Events: Issue comments, Issues (all actions)
"""

import hashlib
import hmac
import json
import logging
import re
import os
from typing import Optional

import httpx
from fastapi import APIRouter, Request, HTTPException, BackgroundTasks
from pydantic import BaseModel

from standup_db import fetch, fetchrow, execute

logger = logging.getLogger("github_webhook")

router = APIRouter(prefix="/api/v1/github", tags=["github"])

# -- Agent identity mapping -----------------------------------------------

# SSOT: docs/SSOTs/STANDUP_OS_SSOT.md Section 14
# GitHub username -> (agent name, Mattermost DM channel ID)
AGENT_GITHUB_TO_MM: dict[str, tuple[str, str]] = {
    "rafael-ai-dev": ("rafael", "d7y31oki1tbhdxpz7bcwbdnskc"),
    "shani-ai-dev": ("shani", "hdbpk6x9zbgpxm6xqmby68o7pw"),
    "alex-ai-dev": ("alex", "63cj97wibfdtixfpabz69uiayo"),
    "dan-ai-dev": ("dan", "3z7b8ma4jpft5cg4j91c38r3eo"),
    "itamar-ai-dev": ("itamar", "7i1hjbd7jtrnfpnmmaibaotqiy"),
}

# Derived lookups (computed once at import time)
GITHUB_TO_AGENT: dict[str, str] = {
    gh: agent for gh, (agent, _) in AGENT_GITHUB_TO_MM.items()
}

# Agent name -> Mattermost DM channel ID
AGENT_DM_CHANNELS: dict[str, str] = {
    agent: channel for _, (agent, channel) in AGENT_GITHUB_TO_MM.items()
}

# Founder GitHub username -- mentions go to Founder Directive Pipeline (log-only for now)
FOUNDER_GITHUB_USER = "drrozen-med"

MATTERMOST_URL = os.getenv("MATTERMOST_URL", "https://chat.nursebridge.app")
MATTERMOST_BOT_TOKEN = os.getenv("MATTERMOST_BOT_TOKEN", "")

# -- HMAC signature verification ------------------------------------------


def verify_signature(payload_bytes: bytes, signature_header: str, secret: str) -> bool:
    """Verify X-Hub-Signature-256 HMAC from GitHub webhook."""
    if not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        secret.encode(), payload_bytes, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)


# -- Helper: extract @mentions from comment body --------------------------


def extract_agent_mentions(body: str) -> list[str]:
    """Extract @agent-ai-dev mentions from comment body. Returns agent names."""
    mentions = set()
    for gh_user, agent in GITHUB_TO_AGENT.items():
        pattern = rf"@{re.escape(gh_user)}\b"
        if re.search(pattern, body, re.IGNORECASE):
            mentions.add(agent)
    return list(mentions)


def has_founder_mention(body: str) -> bool:
    """Check if comment body mentions @drrozen-med (founder)."""
    return bool(re.search(rf"@{re.escape(FOUNDER_GITHUB_USER)}\b", body, re.IGNORECASE))


# -- Helper: extract assigned agents from labels + assignees ---------------


def extract_assigned_agents(labels: list[dict], assignees: list[dict]) -> list[str]:
    """Extract agent names from assigned:{agent} labels and GitHub assignees."""
    agents = set()

    # From labels: "assigned:rafael" -> "rafael"
    for label in labels:
        name = label.get("name", "")
        if name.startswith("assigned:"):
            agent = name[len("assigned:"):]
            if agent in AGENT_DM_CHANNELS:
                agents.add(agent)

    # From assignees: GitHub username -> agent name
    for assignee in assignees:
        gh_user = assignee.get("login", "")
        if gh_user in GITHUB_TO_AGENT:
            agents.add(GITHUB_TO_AGENT[gh_user])

    return list(agents)


# -- Fire-and-forget DM ---------------------------------------------------


async def _send_agent_dm(agent: str, message: str) -> None:
    """Send DM to agent's Mattermost channel. Fire-and-forget."""
    channel_id = AGENT_DM_CHANNELS.get(agent)
    if not channel_id:
        logger.warning(f"[github_webhook] No DM channel for agent={agent}")
        return
    if not MATTERMOST_BOT_TOKEN:
        logger.warning("[github_webhook] MATTERMOST_BOT_TOKEN not set -- skipping DM")
        return

    payload = {"channel_id": channel_id, "message": message}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{MATTERMOST_URL}/api/v4/posts",
                headers={
                    "Authorization": f"Bearer {MATTERMOST_BOT_TOKEN}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code in (200, 201):
                logger.info(f"[github_webhook] DM sent to {agent} (channel={channel_id})")
            else:
                logger.error(
                    f"[github_webhook] DM failed to {agent}: {resp.status_code} {resp.text}"
                )
    except Exception as exc:
        # Fire-and-forget -- log and move on
        logger.error(f"[github_webhook] DM error to {agent}: {exc}")


# -- Founder Decision Queue integration -----------------------------------


async def _submit_to_founder_queue(issue: dict, repo: str) -> None:
    """
    Auto-submit an issue to the Founder Decision Queue when needs:founder label is added.
    Uses internal HTTP call to POST /api/v1/founder/queue.
    Fire-and-forget: errors logged, never blocks the webhook response.
    """
    issue_num = issue.get("number", "?")
    issue_title = issue.get("title", "Untitled")
    issue_body = issue.get("body", "") or ""
    labels = issue.get("labels", [])
    assignees = issue.get("assignees", [])

    label_names = [l.get("name", "") for l in labels]
    blocked_agents = []
    for assignee in assignees:
        gh_user = assignee.get("login", "")
        if gh_user in GITHUB_TO_AGENT:
            blocked_agents.append(GITHUB_TO_AGENT[gh_user])

    # Infer category from labels
    category = "decision"
    if any("approval" in ln.lower() for ln in label_names):
        category = "approval"
    elif any("review" in ln.lower() for ln in label_names):
        category = "review"
    elif any("input" in ln.lower() for ln in label_names):
        category = "input"

    # Infer priority
    priority = "normal"
    if any("urgent" in ln.lower() or "p0" in ln.lower() for ln in label_names):
        priority = "urgent"
    elif any("high" in ln.lower() or "p1" in ln.lower() for ln in label_names):
        priority = "high"

    plain_english = issue_body[:300].strip() or issue_title

    port = os.getenv("PORT", "8005")
    url = f"http://localhost:{port}/api/v1/founder/queue"
    payload = {
        "github_issue": f"#{issue_num}",
        "title": issue_title,
        "plain_english": plain_english,
        "category": category,
        "priority": priority,
        "blocked_agents": blocked_agents,
        "context": {"labels": label_names, "source": "github_webhook", "repo": repo},
        "submitted_by": "github_webhook",
    }

    try:
        # Build headers -- include API key if set
        headers = {"Content-Type": "application/json"}
        api_key = os.getenv("STANDUP_API_KEY", "")
        if api_key:
            headers["X-API-Key"] = api_key

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code in (200, 201):
                logger.info(
                    "[github_webhook] Auto-submitted #%s to Founder Decision Queue",
                    issue_num,
                )
            else:
                logger.error(
                    "[github_webhook] Founder Queue submit failed for #%s: %s %s",
                    issue_num,
                    resp.status_code,
                    resp.text[:200],
                )
    except Exception as exc:
        logger.error(
            "[github_webhook] Founder Queue submit error for #%s: %s",
            issue_num,
            exc,
        )


# -- #1448: Sync log + entity upsert -------------------------------------

_sync_tables_created = False


async def _ensure_sync_tables():
    """Create standup_github_sync_log if it doesn't exist (auto-migration)."""
    global _sync_tables_created
    if _sync_tables_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_github_sync_log (
            id                    BIGSERIAL    PRIMARY KEY,
            github_issue_number   INT,
            github_event          TEXT,
            entity_id             UUID,
            synced_at             TIMESTAMPTZ  DEFAULT NOW(),
            raw_payload           JSONB
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_log_issue ON standup_github_sync_log(github_issue_number)"
    )
    _sync_tables_created = True


def _github_labels_to_priority(labels: list[dict]) -> str:
    """Map GitHub labels to entity priority."""
    label_names = {l.get("name", "").lower() for l in labels}
    if "p0" in label_names:
        return "critical"
    if "p1" in label_names:
        return "high"
    if "p2" in label_names:
        return "medium"
    return "low"


def _github_labels_to_owner(labels: list[dict]) -> Optional[str]:
    """Extract owner agent from assigned:{agent} label."""
    for label in labels:
        name = label.get("name", "")
        if name.startswith("assigned:") and name != "assigned:unclaimed":
            agent = name[len("assigned:"):]
            if agent in AGENT_DM_CHANNELS:
                return agent
    return None


def _github_state_to_entity_status(state: str, labels: list[dict]) -> str:
    """Map GitHub issue state + labels to entity status."""
    if state == "closed":
        return "resolved"
    label_names = {l.get("name", "").lower() for l in labels}
    if "blocked" in label_names or "needs:founder" in label_names:
        return "escalated"
    return "open"


async def _log_sync_event(
    issue_number: int, event: str, entity_id: Optional[str], payload: dict
) -> None:
    """Write a row to standup_github_sync_log."""
    try:
        await _ensure_sync_tables()
        slim_payload = {
            "action": payload.get("action"),
            "issue_state": payload.get("issue", {}).get("state"),
            "label": payload.get("label", {}).get("name") if payload.get("label") else None,
            "sender": payload.get("sender", {}).get("login"),
        }
        await execute(
            """INSERT INTO standup_github_sync_log
               (github_issue_number, github_event, entity_id, raw_payload)
               VALUES ($1, $2, $3::uuid, $4::jsonb)""",
            issue_number,
            event,
            entity_id,
            json.dumps(slim_payload),
        )
    except Exception as exc:
        logger.error("[github_webhook] sync log write failed: %s", exc)


async def _upsert_entity_from_github(issue: dict, action: str, payload: dict) -> Optional[str]:
    """
    Create or update a standup_issue_entity from a GitHub issue event.
    Returns the entity_id (existing or newly created).
    """
    await _ensure_sync_tables()

    issue_num = issue.get("number")
    if not issue_num:
        return None

    title = issue.get("title", "Untitled")
    body = issue.get("body", "") or ""
    state = issue.get("state", "open")
    labels = issue.get("labels", [])
    assignees = issue.get("assignees", [])

    gh_ref = f"#{issue_num}"
    priority = _github_labels_to_priority(labels)
    owner = _github_labels_to_owner(labels)
    status = _github_state_to_entity_status(state, labels)

    # If no owner from labels, try assignees
    if not owner:
        for assignee in assignees:
            gh_user = assignee.get("login", "")
            if gh_user in GITHUB_TO_AGENT:
                owner = GITHUB_TO_AGENT[gh_user]
                break

    plain_english = body[:300].strip() or title

    try:
        existing = await fetchrow(
            "SELECT entity_id FROM standup_issue_entities WHERE $1 = ANY(github_issues)",
            gh_ref,
        )

        if existing:
            entity_id = str(existing["entity_id"])
            await execute(
                """UPDATE standup_issue_entities
                   SET title = $1, plain_english = $2, priority = $3,
                       owner_agent = COALESCE($4, owner_agent),
                       status = $5, updated_at = NOW(),
                       resolved_at = CASE WHEN $5 = 'resolved' THEN NOW() ELSE resolved_at END
                   WHERE entity_id = $6::uuid""",
                title,
                plain_english,
                priority,
                owner,
                status,
                entity_id,
            )
            logger.info("[github_webhook] Updated entity %s from GH #%s", entity_id, issue_num)
        else:
            row = await fetchrow(
                """INSERT INTO standup_issue_entities
                   (title, plain_english, github_issues, owner_agent, priority, status)
                   VALUES ($1, $2, $3, $4, $5, $6)
                   RETURNING entity_id""",
                title,
                plain_english,
                [gh_ref],
                owner,
                priority,
                status,
            )
            entity_id = str(row["entity_id"])
            logger.info("[github_webhook] Created entity %s from GH #%s", entity_id, issue_num)

        return entity_id

    except Exception as exc:
        logger.error("[github_webhook] Entity upsert failed for #%s: %s", issue_num, exc)
        return None


# -- Event handlers -------------------------------------------------------


async def handle_issue_comment(payload: dict) -> None:
    """Handle issue_comment webhook event -- DM mentioned agents."""
    issue = payload.get("issue", {})
    comment = payload.get("comment", {})
    action = payload.get("action", "")

    if action not in ("created", "edited"):
        return

    body = comment.get("body", "")
    mentioned_agents = extract_agent_mentions(body)
    founder_mentioned = has_founder_mention(body)

    issue_num = issue.get("number", "?")
    issue_title = issue.get("title", "?")
    repo = payload.get("repository", {}).get("full_name", "?")
    commenter = comment.get("user", {}).get("login", "someone")
    comment_id = comment.get("id", "")
    comment_url = comment.get("html_url", "")

    # Truncate comment body to first 500 chars for DM
    body_preview = body[:500]
    if len(body) > 500:
        body_preview += "..."

    # DM each mentioned agent
    for agent in mentioned_agents:
        msg = (
            f"\U0001f4e3 **GitHub Mention \u2014 #{issue_num}**\n\n"
            f"**{issue_title}**\n\n"
            f"{commenter} mentioned you:\n"
            f"> {body_preview}\n\n"
            f"[View on GitHub](https://github.com/{repo}/issues/{issue_num}#issuecomment-{comment_id})"
        )
        await _send_agent_dm(agent, msg)

    # Founder Directive Pipeline -- log only (Phase 2 will implement full routing)
    if founder_mentioned:
        logger.info(
            "[github_webhook] @%s mentioned in %s#%s by %s -- Founder Directive Pipeline (log-only)",
            FOUNDER_GITHUB_USER,
            repo,
            issue_num,
            commenter,
        )


async def handle_issues(payload: dict) -> None:
    """Handle issues webhook event -- notify, sync entity, log."""
    issue = payload.get("issue", {})
    action = payload.get("action", "")
    labels = issue.get("labels", [])
    assignees = issue.get("assignees", [])

    issue_num = issue.get("number", "?")
    issue_title = issue.get("title", "?")
    repo = payload.get("repository", {}).get("full_name", "?")
    issue_url = issue.get("html_url", "")

    # #1448: Upsert entity from GitHub issue on any action
    entity_id = None
    if action in ("opened", "edited", "closed", "reopened", "labeled", "unlabeled", "assigned", "unassigned"):
        entity_id = await _upsert_entity_from_github(issue, action, payload)
        await _log_sync_event(
            issue_num if isinstance(issue_num, int) else 0,
            f"issues_{action}",
            entity_id,
            payload,
        )

    if action == "labeled":
        # GitHub puts the newly-added label in payload["label"], not payload["changes"]["label"]
        added_label = payload.get("label", {})
        label_name = added_label.get("name", "")

        # assigned:{agent} label -> DM the agent
        if label_name.startswith("assigned:"):
            agent = label_name[len("assigned:"):]
            if agent in AGENT_DM_CHANNELS:
                msg = (
                    f"\U0001f514 **Assigned to you** \u2014 #{issue_num}\n\n"
                    f"**{issue_title}**\n\n"
                    f"You've been assigned to #{issue_num}: {issue_title}\n\n"
                    f"[View issue]({issue_url})"
                )
                await _send_agent_dm(agent, msg)

        # needs:founder label -> auto-submit to Founder Decision Queue
        if label_name == "needs:founder":
            await _submit_to_founder_queue(issue, repo)

    if action == "assigned":
        assigned_agents = extract_assigned_agents(labels, assignees)
        for agent in assigned_agents:
            msg = (
                f"\U0001f514 **Assigned to you** \u2014 #{issue_num}\n\n"
                f"**{issue_title}**\n\n"
                f"You've been assigned to #{issue_num}: {issue_title}\n\n"
                f"[View issue]({issue_url})"
            )
            await _send_agent_dm(agent, msg)

    if action == "unassigned":
        removed_assignee = payload.get("assignee", {})
        gh_user = removed_assignee.get("login", "")
        if gh_user in GITHUB_TO_AGENT:
            agent = GITHUB_TO_AGENT[gh_user]
            msg = (
                f"\u2139\ufe0f **Unassigned** \u2014 #{issue_num}\n\n"
                f"**{issue_title}**\n\n"
                f"You have been removed from this issue."
            )
            await _send_agent_dm(agent, msg)


# -- Request body (raw bytes for signature verification) ------------------

class WebhookPayload(BaseModel):
    """Placeholder -- we read body as raw bytes in the route."""
    pass


# -- Routes ---------------------------------------------------------------

@router.get("/sync-log")
async def get_sync_log(
    issue_number: Optional[int] = None,
    limit: int = 50,
):
    """Query recent GitHub -> StandupOS sync events."""
    await _ensure_sync_tables()
    if issue_number:
        rows = await fetch(
            "SELECT * FROM standup_github_sync_log WHERE github_issue_number = $1 ORDER BY synced_at DESC LIMIT $2",
            issue_number,
            limit,
        )
    else:
        rows = await fetch(
            "SELECT * FROM standup_github_sync_log ORDER BY synced_at DESC LIMIT $1",
            limit,
        )
    return {"items": rows, "total": len(rows)}


@router.post("/webhook")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    Receive GitHub webhook events.

    Validates X-Hub-Signature-256 HMAC, then dispatches to event handlers.
    All DM sending is fire-and-forget (background tasks).

    GitHub webhook setup:
      POST https://morning-meeting-service-972463294798.us-central1.run.app/api/v1/github/webhook
      Events: issue_comment, issues
      Secret: GITHUB_WEBHOOK_SECRET env var
    """
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")

    # Read raw body for HMAC verification
    body = await request.body()

    # Verify signature
    signature = request.headers.get("x-hub-signature-256", "")
    if secret:
        if not signature:
            logger.warning("[github_webhook] Missing X-Hub-Signature-256 header")
            raise HTTPException(status_code=401, detail="Missing signature")
        if not verify_signature(body, signature, secret):
            logger.warning("[github_webhook] Invalid HMAC signature")
            raise HTTPException(status_code=401, detail="Invalid signature")
    else:
        logger.warning("[github_webhook] GITHUB_WEBHOOK_SECRET not set -- skipping signature verification")

    # Parse event type
    event = request.headers.get("x-github-event", "")
    logger.info(f"[github_webhook] Received event={event}")

    # Parse payload
    try:
        payload = json.loads(body)
    except Exception as exc:
        logger.error(f"[github_webhook] Failed to parse payload: {exc}")
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    # Dispatch to handler (fire-and-forget)
    if event == "issue_comment":
        background_tasks.add_task(handle_issue_comment, payload)
    elif event == "issues":
        background_tasks.add_task(handle_issues, payload)
    else:
        logger.info(f"[github_webhook] Ignored event type: {event}")

    return {"status": "ok"}
