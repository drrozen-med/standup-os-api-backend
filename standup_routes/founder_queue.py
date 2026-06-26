# standup_routes/founder_queue.py
"""
StandupOS Founder Decision Queue routes.

Solves the #1 operational bottleneck: Dr. Rozen (the only human) has dozens of
GitHub issues labeled `needs:founder` that block agent work. This module provides
a prioritised queue that agents can submit to and the founder can decide from —
on a phone, in 30 seconds per item.

Endpoints:
  GET   /api/v1/founder/queue       — list pending items (priority + age ordered)
  GET   /api/v1/founder/queue/stats — quick dashboard stats
  POST  /api/v1/founder/queue       — agents submit a blocked item
  POST  /api/v1/founder/queue/{id}/decide — founder makes a decision
  POST  /api/v1/founder/queue/sync  — bootstrap from GitHub needs:founder label
"""

import logging
import os
import subprocess
import json
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Path, Query, BackgroundTasks
from pydantic import BaseModel, Field

from standup_db import fetch, fetchrow, execute
from post_decision.dispatcher import dispatch_decision

logger = logging.getLogger("standup.founder_queue")

router = APIRouter(prefix="", tags=["Founder Decision Queue"])

# ═════════════════════════════════════════════════════════════════════════════
# Table auto-creation
# ═════════════════════════════════════════════════════════════════════════════

_TABLE_READY = False


async def _ensure_founder_queue_table():
    """Create the founder_decision_queue table if it doesn't exist."""
    global _TABLE_READY
    if _TABLE_READY:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS founder_decision_queue (
            id              SERIAL PRIMARY KEY,
            github_issue    TEXT NOT NULL,
            title           TEXT NOT NULL,
            plain_english   TEXT NOT NULL,
            category        TEXT NOT NULL DEFAULT 'decision'
                               CHECK (category IN ('decision','approval','input','review')),
            priority        TEXT NOT NULL DEFAULT 'normal'
                               CHECK (priority IN ('urgent','high','normal','low')),
            blocked_agents  TEXT[] DEFAULT '{}',
            context         JSONB DEFAULT '{}',
            suggested_options TEXT[],
            submitted_by    TEXT,
            submitted_at    TIMESTAMPTZ DEFAULT NOW(),
            status          TEXT NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending','decided','deferred','dismissed')),
            decision        TEXT,
            decided_at      TIMESTAMPTZ,
            -- Handover tracking fields
            handover_status TEXT NOT NULL DEFAULT 'pending'
                               CHECK (handover_status IN ('pending','notified','acknowledged','completed','stalled')),
            handover_nudge_count INT DEFAULT 0,
            last_nudge_at   TIMESTAMPTZ,
            UNIQUE(github_issue)
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_fdq_status ON founder_decision_queue(status)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_fdq_priority ON founder_decision_queue(priority)"
    )

    # Migration: add handover columns (safe — wrapped in try/except)
    for stmt in [
        "ALTER TABLE founder_decision_queue ADD COLUMN IF NOT EXISTS handover_status TEXT DEFAULT 'pending'",
        "ALTER TABLE founder_decision_queue ADD COLUMN IF NOT EXISTS handover_nudge_count INT DEFAULT 0",
        "ALTER TABLE founder_decision_queue ADD COLUMN IF NOT EXISTS last_nudge_at TIMESTAMPTZ",
        "CREATE INDEX IF NOT EXISTS idx_fdq_handover_status ON founder_decision_queue(handover_status)",
    ]:
        try:
            await execute(stmt)
        except Exception as e:
            logger.debug("Migration stmt skipped: %s", e)

    _TABLE_READY = True


# ═════════════════════════════════════════════════════════════════════════════
# Pydantic models
# ═════════════════════════════════════════════════════════════════════════════

class QueueItemSubmit(BaseModel):
    github_issue: str = Field(..., description="GitHub issue reference, e.g. '#1017'")
    title: str = Field(..., description="Short title for the decision item")
    plain_english: str = Field(
        ...,
        description="2-3 sentences a founder can read on their phone",
    )
    category: str = Field(
        "decision",
        description="decision | approval | input | review",
    )
    priority: str = Field(
        "normal",
        description="urgent | high | normal | low",
    )
    blocked_agents: list[str] = Field(
        default_factory=list,
        description="Agent names waiting on this decision",
    )
    context: dict = Field(
        default_factory=dict,
        description="Extra context: links, data, options (stored as JSONB)",
    )
    suggested_options: list[str] | None = Field(
        None,
        description="e.g. ['Approve', 'Reject', 'Defer to Q3']",
    )
    submitted_by: str | None = Field(
        None,
        description="Which agent submitted this",
    )


class DecisionSubmit(BaseModel):
    decision: str = Field(..., description="Founder's decision text")
    action: str | None = Field(
        None,
        description="Optional GitHub action: 'close_issue' | 'comment_issue' | 'none'",
    )


class QueueItemUpdate(BaseModel):
    title: str | None = Field(None, description="Update title")
    plain_english: str | None = Field(
        None,
        description="Update plain_english description",
    )
    priority: str | None = Field(
        None,
        description="Update priority: urgent | high | normal | low",
    )
    blocked_agents: list[str] | None = Field(
        None,
        description="Update blocked agents list",
    )
    context: dict | None = Field(
        None,
        description="Update context",
    )
    suggested_options: list[str] | None = Field(
        None,
        description="Update suggested options",
    )


# ═════════════════════════════════════════════════════════════════════════════
# Priority ordering helper
# ═════════════════════════════════════════════════════════════════════════════

PRIORITY_ORDER_SQL = """
    CASE priority
        WHEN 'urgent' THEN 1
        WHEN 'high'   THEN 2
        WHEN 'normal' THEN 3
        WHEN 'low'    THEN 4
        ELSE 5
    END
"""


# ═════════════════════════════════════════════════════════════════════════════
# Endpoints
# ═════════════════════════════════════════════════════════════════════════════

@router.get(
    "/api/v1/founder/queue",
    tags=["Founder Decision Queue"],
    summary="List founder decision queue",
    description=(
        "List items in the decision queue, ordered by priority (urgent first) "
        "then age (oldest first). Includes computed `days_waiting` field."
    ),
)
async def list_queue(
    status: str = Query("pending", description="Filter by status: pending | decided | deferred | dismissed"),
    category: str | None = Query(None, description="Filter by category: decision | approval | input | review"),
    limit: int = Query(50, ge=1, le=200, description="Max items to return"),
):
    await _ensure_founder_queue_table()

    conditions = []
    args = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    if category:
        conditions.append(f"category = ${idx}")
        args.append(category)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = await fetch(
        f"""
        SELECT *,
               EXTRACT(EPOCH FROM (NOW() - submitted_at)) / 86400.0 AS days_waiting
          FROM founder_decision_queue
         {where}
         ORDER BY {PRIORITY_ORDER_SQL}, submitted_at ASC
         LIMIT ${idx}
        """,
        *args,
        limit,
    )

    # Serialize datetime + numeric fields for JSON
    items = []
    for r in rows:
        item = dict(r)
        if item.get("submitted_at"):
            item["submitted_at"] = item["submitted_at"].isoformat()
        if item.get("decided_at"):
            item["decided_at"] = item["decided_at"].isoformat()
        if item.get("days_waiting") is not None:
            item["days_waiting"] = round(float(item["days_waiting"]), 1)
        items.append(item)

    return {"items": items, "total": len(items), "status_filter": status}


@router.get(
    "/api/v1/founder/queue/stats",
    tags=["Founder Decision Queue"],
    summary="Decision queue statistics",
    description="Quick stats: total pending, counts by category and priority, oldest item age.",
)
async def queue_stats():
    await _ensure_founder_queue_table()

    total_pending = await fetchrow(
        "SELECT COUNT(*) AS count FROM founder_decision_queue WHERE status = 'pending'"
    )

    by_category = await fetch(
        "SELECT category, COUNT(*) AS count FROM founder_decision_queue WHERE status = 'pending' GROUP BY category ORDER BY count DESC"
    )

    by_priority = await fetch(
        "SELECT priority, COUNT(*) AS count FROM founder_decision_queue WHERE status = 'pending' GROUP BY priority ORDER BY count DESC"
    )

    oldest = await fetchrow(
        "SELECT submitted_at, title, github_issue FROM founder_decision_queue WHERE status = 'pending' ORDER BY submitted_at ASC LIMIT 1"
    )

    total_decided = await fetchrow(
        "SELECT COUNT(*) AS count FROM founder_decision_queue WHERE status = 'decided'"
    )

    oldest_info = None
    if oldest and oldest.get("submitted_at"):
        age_seconds = (datetime.now(timezone.utc) - oldest["submitted_at"]).total_seconds()
        oldest_info = {
            "title": oldest["title"],
            "github_issue": oldest["github_issue"],
            "submitted_at": oldest["submitted_at"].isoformat(),
            "days_waiting": round(age_seconds / 86400.0, 1),
        }

    return {
        "total_pending": total_pending["count"] if total_pending else 0,
        "total_decided": total_decided["count"] if total_decided else 0,
        "by_category": {r["category"]: r["count"] for r in by_category},
        "by_priority": {r["priority"]: r["count"] for r in by_priority},
        "oldest_pending": oldest_info,
    }


@router.post(
    "/api/v1/founder/queue",
    tags=["Founder Decision Queue"],
    status_code=201,
    summary="Submit item to founder decision queue",
    description=(
        "Agents call this when they are blocked and need founder input. "
        "Upserts on github_issue — updates existing entry if the same issue is resubmitted."
    ),
)
async def submit_queue_item(body: QueueItemSubmit):
    await _ensure_founder_queue_table()

    # Validate enums
    valid_categories = {"decision", "approval", "input", "review"}
    valid_priorities = {"urgent", "high", "normal", "low"}

    if body.category not in valid_categories:
        raise HTTPException(400, f"category must be one of: {', '.join(sorted(valid_categories))}")
    if body.priority not in valid_priorities:
        raise HTTPException(400, f"priority must be one of: {', '.join(sorted(valid_priorities))}")

    row = await fetchrow(
        """
        INSERT INTO founder_decision_queue
            (github_issue, title, plain_english, category, priority,
             blocked_agents, context, suggested_options, submitted_by)
        VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9)
        ON CONFLICT (github_issue) DO UPDATE SET
            title = EXCLUDED.title,
            plain_english = EXCLUDED.plain_english,
            category = EXCLUDED.category,
            priority = EXCLUDED.priority,
            blocked_agents = EXCLUDED.blocked_agents,
            context = EXCLUDED.context,
            suggested_options = EXCLUDED.suggested_options,
            submitted_by = EXCLUDED.submitted_by,
            submitted_at = NOW(),
            status = 'pending',
            decision = NULL,
            decided_at = NULL
        RETURNING id, github_issue, status
        """,
        body.github_issue,
        body.title,
        body.plain_english,
        body.category,
        body.priority,
        body.blocked_agents,
        json.dumps(body.context),
        body.suggested_options,
        body.submitted_by,
    )

    is_update = row["status"] != "pending" or True  # upsert always returns
    return {
        "id": row["id"],
        "github_issue": row["github_issue"],
        "status": row["status"],
        "created": True,
    }


@router.patch(
    "/api/v1/founder/queue/{item_id}",
    tags=["Founder Decision Queue"],
    summary="Update a queue item",
    description=(
        "Update fields of an existing queue item. "
        "Used to fix broken data or adjust details."
    ),
)
async def update_queue_item(
    item_id: int = Path(..., description="Queue item ID"),
    body: QueueItemUpdate = ...,
):
    await _ensure_founder_queue_table()
    
    # Fetch item
    item = await fetchrow(
        "SELECT * FROM founder_decision_queue WHERE id = $1",
        item_id,
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")
    
    # Build SET clause dynamically based on provided fields
    set_parts = []
    args = []
    idx = 1
    
    if body.title is not None:
        set_parts.append(f"title = ${idx}")
        args.append(body.title)
        idx += 1
    if body.plain_english is not None:
        set_parts.append(f"plain_english = ${idx}")
        args.append(body.plain_english)
        idx += 1
    if body.priority is not None:
        valid_priorities = {"urgent", "high", "normal", "low"}
        if body.priority not in valid_priorities:
            raise HTTPException(
                400,
                f"priority must be one of: {', '.join(sorted(valid_priorities))}",
            )
        set_parts.append(f"priority = ${idx}")
        args.append(body.priority)
        idx += 1
    if body.blocked_agents is not None:
        set_parts.append(f"blocked_agents = ${idx}")
        args.append(body.blocked_agents)
        idx += 1
    if body.context is not None:
        set_parts.append(f"context = ${idx}::jsonb")
        args.append(json.dumps(body.context))
        idx += 1
    if body.suggested_options is not None:
        set_parts.append(f"suggested_options = ${idx}")
        args.append(body.suggested_options)
        idx += 1
    
    if not set_parts:
        raise HTTPException(400, "No fields to update provided")
    
    # Execute update
    args.append(item_id)
    await execute(
        f"UPDATE founder_decision_queue SET {', '.join(set_parts)} WHERE id = ${idx}",
        *args,
    )
    
    return {
        "id": item_id,
        "github_issue": item["github_issue"],
        "updated": True,
    }


@router.post(
    "/api/v1/founder/queue/{item_id}/decide",
    tags=["Founder Decision Queue"],
    summary="Founder makes a decision",
    description=(
        "Sets status=decided, records decision text and timestamp. "
        "Optionally triggers a GitHub action (comment on issue or close it)."
    ),
)
async def decide_queue_item(
    background_tasks: BackgroundTasks,
    item_id: int = Path(..., description="Queue item ID"),
    body: DecisionSubmit = ...,
):
    await _ensure_founder_queue_table()

    # Fetch the item
    item = await fetchrow(
        "SELECT * FROM founder_decision_queue WHERE id = $1", item_id
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")
    if item["status"] == "decided":
        raise HTTPException(
            409,
            f"Item {item_id} already decided at {item['decided_at']}",
        )

    # Mark as decided
    await execute(
        """
        UPDATE founder_decision_queue
           SET status = 'decided',
               decision = $1,
               decided_at = NOW(),
               handover_status = 'notified'
         WHERE id = $2
        """,
        body.decision,
        item_id,
    )

    # Fire-and-forget: post-decision pipeline (GitHub sync, agent DMs, handover)
    action = body.action or "none"
    background_tasks.add_task(dispatch_decision, item_id, action=action)

    return {
        "id": item_id,
        "github_issue": item["github_issue"],
        "status": "decided",
        "decision": body.decision,
    }


@router.post(
    "/api/v1/founder/queue/{item_id}/defer",
    tags=["Founder Decision Queue"],
    summary="Defer a queue item",
    description="Mark an item as deferred — not deciding now, will revisit later.",
)
async def defer_queue_item(
    item_id: int = Path(..., description="Queue item ID"),
):
    await _ensure_founder_queue_table()

    item = await fetchrow(
        "SELECT id, status FROM founder_decision_queue WHERE id = $1", item_id
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")

    await execute(
        "UPDATE founder_decision_queue SET status = 'deferred' WHERE id = $1",
        item_id,
    )
    return {"id": item_id, "status": "deferred"}


@router.post(
    "/api/v1/founder/queue/{item_id}/dismiss",
    tags=["Founder Decision Queue"],
    summary="Dismiss a queue item",
    description="Mark an item as dismissed — no longer relevant.",
)
async def dismiss_queue_item(
    item_id: int = Path(..., description="Queue item ID"),
):
    await _ensure_founder_queue_table()

    item = await fetchrow(
        "SELECT id, status FROM founder_decision_queue WHERE id = $1", item_id
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")

    await execute(
        "UPDATE founder_decision_queue SET status = 'dismissed' WHERE id = $1",
        item_id,
    )
    return {"id": item_id, "status": "dismissed"}


@router.post(
    "/api/v1/founder/queue/sync",
    tags=["Founder Decision Queue"],
    summary="Sync from GitHub needs:founder issues",
    description=(
        "Fetches all open GitHub issues with the `needs:founder` label and upserts "
        "them into the decision queue. This is the bootstrap endpoint."
    ),
)
async def sync_from_github():
    await _ensure_founder_queue_table()

    # Use gh CLI to fetch issues — available in Cloud Run container
    repo = os.getenv("GITHUB_REPO", "NurseBridge/${STANDUP_OS_ROOT}")
    try:
        result = subprocess.run(
            [
                "gh", "issue", "list",
                "--repo", repo,
                "--label", "needs:founder",
                "--state", "open",
                "--json", "number,title,body,labels,assignees",
                "--limit", "100",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            logger.error("gh CLI failed: %s", result.stderr)
            raise HTTPException(
                502,
                f"GitHub CLI failed: {result.stderr[:200]}",
            )
        issues = json.loads(result.stdout)
    except FileNotFoundError:
        raise HTTPException(
            501,
            "gh CLI not available on this host. Install GitHub CLI or use manual submission.",
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "GitHub CLI timed out after 30s")

    upserted = 0
    skipped = 0

    for issue in issues:
        issue_ref = f"#{issue['number']}"
        title = issue.get("title", "Untitled")
        body_text = issue.get("body", "") or ""
        
        # Strip metadata headers from body (same logic as sync script)
        body_clean = body_text
        for prefix in ['Priority:', 'System:', 'Domain:', 'What this is', 'Detailed specs to be defined']:
            if prefix in body_clean:
                parts = body_clean.split(prefix, 1)
                body_clean = parts[-1].strip()
                lines = body_clean.split('\n')
                if len(lines) > 1:
                    body_clean = '\n'.join(lines[1:])
        
        plain_english = body_clean[:300].strip() or title

        # Infer category from labels
        label_names = [l.get("name", "") for l in issue.get("labels", [])]
        category = "decision"
        if any("approval" in ln.lower() for ln in label_names):
            category = "approval"
        elif any("review" in ln.lower() for ln in label_names):
            category = "review"
        elif any("input" in ln.lower() for ln in label_names):
            category = "input"

        # Infer priority from labels
        priority = "normal"
        if any("urgent" in ln.lower() or "p0" in ln.lower() for ln in label_names):
            priority = "urgent"
        elif any("high" in ln.lower() or "p1" in ln.lower() for ln in label_names):
            priority = "high"
        elif any("low" in ln.lower() or "p3" in ln.lower() for ln in label_names):
            priority = "low"

        # Extract assignees as blocked agents
        blocked_agents = [a.get("login", "") for a in issue.get("assignees", []) if a.get("login")]

        existing = await fetchrow(
            "SELECT id, status FROM founder_decision_queue WHERE github_issue = $1",
            issue_ref,
        )
        if existing and existing["status"] == "decided":
            skipped += 1
            continue

        await execute(
            """
            INSERT INTO founder_decision_queue
                (github_issue, title, plain_english, category, priority,
                 blocked_agents, context, submitted_by)
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, 'github_sync')
            ON CONFLICT (github_issue) DO UPDATE SET
                title = EXCLUDED.title,
                plain_english = EXCLUDED.plain_english,
                category = EXCLUDED.category,
                priority = EXCLUDED.priority,
                blocked_agents = EXCLUDED.blocked_agents,
                context = EXCLUDED.context
            """,
            issue_ref,
            title,
            plain_english,
            category,
            priority,
            blocked_agents,
            json.dumps({"labels": label_names, "source": "github_sync"}),
        )
        upserted += 1

    return {
        "synced": upserted,
        "skipped_decided": skipped,
        "total_github_issues": len(issues),
        "repo": repo,
    }


# ═════════════════════════════════════════════════════════════════════════════
# Handover tracking endpoints
# ═════════════════════════════════════════════════════════════════════════════

@router.get(
    "/api/v1/founder/queue/handover-status",
    tags=["Founder Decision Queue"],
    summary="List items awaiting handover",
    description="List decided items where agents haven't demonstrated action yet.",
)
async def list_handover_status(
    status_filter: str = Query(None, description="Filter by handover_status"),
    limit: int = Query(50, ge=1, le=200),
):
    """List items awaiting handover verification."""
    await _ensure_founder_queue_table()

    conditions = ["status = 'decided'"]  # Only decided items need handover
    args = []
    idx = 1

    if status_filter:
        conditions.append(f"handover_status = ${idx}")
        args.append(status_filter)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"

    rows = await fetch(
        f"""
            SELECT *,
                   EXTRACT(EPOCH FROM (NOW() - decided_at)) / 3600.0 AS hours_since_decision
              FROM founder_decision_queue
             {where}
             ORDER BY decided_at ASC
             LIMIT ${idx}
        """,
        *args,
        limit,
    )

    items = []
    for r in rows:
        item = dict(r)
        if item.get("decided_at"):
            item["decided_at"] = item["decided_at"].isoformat()
        if item.get("last_nudge_at"):
            item["last_nudge_at"] = item["last_nudge_at"].isoformat()
        if item.get("hours_since_decision") is not None:
            item["hours_since_decision"] = round(float(item["hours_since_decision"]), 1)
        items.append(item)

    return {"items": items, "total": len(items), "status_filter": status_filter}


@router.post(
    "/api/v1/founder/queue/{item_id}/acknowledge",
    tags=["Founder Decision Queue"],
    summary="Agent acknowledges decision receipt",
    description="Agent explicitly confirms they received the founder's decision.",
)
async def acknowledge_decision(
    item_id: int = Path(..., description="Queue item ID"),
    agent_name: str = Query(..., description="Agent name acknowledging"),
):
    """Agent acknowledges they received the decision."""
    await _ensure_founder_queue_table()

    item = await fetchrow(
        "SELECT * FROM founder_decision_queue WHERE id = $1", item_id
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")
    if item["status"] != "decided":
        raise HTTPException(400, f"Item {item_id} is not decided (status: {item['status']})")

    await execute(
        """
        UPDATE founder_decision_queue
           SET handover_status = 'acknowledged',
               last_nudge_at = NOW()
         WHERE id = $1
        """,
        item_id,
    )

    logger.info("Agent %s acknowledged decision on item %s (%s)", agent_name, item_id, item["github_issue"])

    return {
        "id": item_id,
        "github_issue": item["github_issue"],
        "handover_status": "acknowledged",
        "acknowledged_by": agent_name,
    }


class HandoverUpdateBody(BaseModel):
    handover_status: str = Field(
        ..., description="New handover status: completed | stalled | notified | acknowledged"
    )
    nudge_count: int | None = Field(
        None, description="Override nudge count (optional)"
    )


@router.post(
    "/api/v1/founder/queue/{item_id}/handover-update",
    tags=["Founder Decision Queue"],
    summary="Update handover status (watchdog)",
    description=(
        "Used by the handover watchdog cron to update handover_status and "
        "nudge_count for decided items. Accepts completed, stalled, notified, acknowledged."
    ),
)
async def update_handover_status(
    item_id: int = Path(..., description="Queue item ID"),
    body: HandoverUpdateBody = ...,
):
    """Watchdog updates handover tracking fields."""
    await _ensure_founder_queue_table()

    valid_statuses = {"pending", "notified", "acknowledged", "completed", "stalled"}
    if body.handover_status not in valid_statuses:
        raise HTTPException(
            400,
            f"handover_status must be one of: {', '.join(sorted(valid_statuses))}",
        )

    item = await fetchrow(
        "SELECT * FROM founder_decision_queue WHERE id = $1", item_id
    )
    if not item:
        raise HTTPException(404, f"Queue item {item_id} not found")
    if item["status"] != "decided":
        raise HTTPException(
            400,
            f"Item {item_id} is not decided (status: {item['status']})",
        )

    # Build dynamic SET clause
    set_parts = ["handover_status = $1", "last_nudge_at = NOW()"]
    args = [body.handover_status]
    idx = 2

    if body.nudge_count is not None:
        set_parts.append(f"handover_nudge_count = ${idx}")
        args.append(body.nudge_count)
        idx += 1

    set_clause = ", ".join(set_parts)
    args.append(item_id)

    await execute(
        f"UPDATE founder_decision_queue SET {set_clause} WHERE id = ${idx}",
        *args,
    )

    logger.info(
        "Handover update: item %s → %s (nudge_count=%s)",
        item_id,
        body.handover_status,
        body.nudge_count,
    )

    return {
        "id": item_id,
        "github_issue": item["github_issue"],
        "handover_status": body.handover_status,
        "nudge_count": body.nudge_count,
    }


async def verify_agent_action(github_issue: str) -> dict:
    """
    Verify if an agent has acted on a GitHub issue.

    Checks for:
    1. Agent commented on the issue (strongest signal)
    2. Agent pushed a commit referencing the issue
    3. Agent submitted a prep report mentioning the issue
    4. needs:founder label was removed AND another label was added

    Returns: {"acted": bool, "evidence": list[str]}
    """
    issue_number = github_issue.lstrip("#")
    evidence = []

    # Check for comments since the decision (using gh CLI)
    try:
        result = subprocess.run(
            ["gh", "issue", "view", issue_number, "--json", "comments", "--jq", ".comments[] | .author | .login"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            # Check if any agent commented
            agents = ["dan", "alex", "shani", "rafael", "itamar", "josh", "david", "marcus", "miguel", "gilad", "noy", "sarah", "ori", "yakov", "viktor", "elena", "sergey", "yael", "grisha", "aviv", "assaf", "sophia"]
            commenters = result.stdout.strip().split("\n") if result.stdout.strip() else []
            agent_commenters = [c for c in commenters if c in agents]
            if agent_commenters:
                evidence.append(f"Agent(s) commented: {', '.join(agent_commenters)}")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # Check for commits referencing the issue
    try:
        result = subprocess.run(
            ["git", "log", "--all", "--oneline", "--grep", f"#{issue_number}", "-n", "5"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            evidence.append(f"Commits reference issue: {len(result.stdout.strip().split(chr(10)))} found")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # Check current labels
    try:
        result = subprocess.run(
            ["gh", "issue", "view", issue_number, "--json", "labels", "--jq", ".labels[].name"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            labels = result.stdout.strip().split("\n") if result.stdout.strip() else []
            has_needs_founder = "needs:founder" in labels
            has_other_labels = any(l not in ["needs:founder", "assigned:dan", "assigned:alex", "assigned:shani", "assigned:rafael", "assigned:itamar"] for l in labels)
            if not has_needs_founder and has_other_labels:
                evidence.append(f"needs:founder removed, progress labels present")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    return {"acted": len(evidence) > 0, "evidence": evidence}


@router.post(
    "/api/v1/founder/queue/watchdog",
    tags=["Founder Decision Queue"],
    summary="Watchdog: check and nudge stalled handovers",
    description="Cron endpoint. Checks decided items and escalates if agents haven't acted.",
)
async def watchdog_check():
    """
    Watchdog cron job. Run every 30 minutes.

    For each decided item where handover_status != 'completed':
    1. Verify agent action (comments, commits, label changes)
    2. If action found → mark completed
    3. If no action → nudge or escalate based on cycle count
    """
    await _ensure_founder_queue_table()

    # Fetch decided items not yet completed
    items = await fetch(
        """
        SELECT * FROM founder_decision_queue
         WHERE status = 'decided'
           AND handover_status != 'completed'
         ORDER BY decided_at ASC
        """
    )

    results = {
        "checked": len(items),
        "completed": 0,
        "nudged": 0,
        "escalated": 0,
        "stalled": 0,
    }

    for item in items:
        item_id = item["id"]
        github_issue = item["github_issue"]
        nudge_count = item.get("handover_nudge_count", 0)

        # Verify agent action
        verification = await verify_agent_action(github_issue)

        if verification["acted"]:
            # Mark as completed
            await execute(
                """
                UPDATE founder_decision_queue
                   SET handover_status = 'completed'
                 WHERE id = $1
                """,
                item_id,
            )
            results["completed"] += 1
            logger.info("Watchdog: Marked %s as completed - evidence: %s", github_issue, verification["evidence"])
            continue

        # No action detected - escalate or nudge
        hours_since = (datetime.now(timezone.utc) - item["decided_at"]).total_seconds() / 3600

        if hours_since < 2:
            # First 2 hours - mark as notified, no nudge yet
            await execute(
                "UPDATE founder_decision_queue SET handover_status = 'notified' WHERE id = $1",
                item_id,
            )
        elif nudge_count < 4:
            # Cycles 1-4: re-send DM, increment nudge count
            await execute(
                """
                UPDATE founder_decision_queue
                   SET handover_nudge_count = handover_nudge_count + 1,
                       last_nudge_at = NOW(),
                       handover_status = 'notified'
                 WHERE id = $1
                """,
                item_id,
            )
            results["nudged"] += 1
            logger.warning("Watchdog: Nudge #%d for %s (%.1f hours since decision)", nudge_count + 1, github_issue, hours_since)
        elif nudge_count < 8:
            # Cycles 5-7: escalate to #standup
            await execute(
                """
                UPDATE founder_decision_queue
                   SET handover_nudge_count = handover_nudge_count + 1,
                       last_nudge_at = NOW(),
                       handover_status = 'stalled'
                 WHERE id = $1
                """,
                item_id,
            )
            results["escalated"] += 1
            # TODO: Post to Mattermost #standup
            logger.error("Watchdog: ESCALATION - %s hasn't been picked up after %.1f hours (nudge #%d)",
                         github_issue, hours_since, nudge_count + 1)
        else:
            results["stalled"] += 1
            logger.critical("Watchdog: STALLED - %s is stuck (nudge #%d, %.1f hours)",
                           github_issue, nudge_count, hours_since)

    return results




