# standup_routes/topics_inbox.py
"""StandupOS topics_inbox routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import PaginatedResponse, TopicCreate, TopicUpdate, InboxMessageCreate, InboxMessageUpdate


router = APIRouter(prefix="", tags=["Topics Inbox"])

# ═════════════════════════════════════════════════════════════════════════════


async def _ensure_topics_table():
    """Create topics queue table if it doesn't exist (auto-migration)."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_topics_queue (
            id               SERIAL       PRIMARY KEY,
            topic_id         UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            source           TEXT         NOT NULL DEFAULT 'founder'
                                         CHECK (source IN ('founder','orchestrator','agent','auto')),
            source_agent     TEXT,
            priority         TEXT         NOT NULL DEFAULT 'medium'
                                         CHECK (priority IN ('critical','high','medium','low')),
            status           TEXT         NOT NULL DEFAULT 'pending'
                                         CHECK (status IN ('pending','scheduled','discussed','dismissed')),
            related_github_issues TEXT[]  DEFAULT '{}',
            related_entity_id UUID,
            target_sprint_id TEXT,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            discussed_at     TIMESTAMPTZ
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_topics_status ON standup_topics_queue(status)")
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_topics_priority ON standup_topics_queue(priority)"
    )


@router.get(
    "/api/v1/topics",
    tags=["Topics Queue"],
    response_model=PaginatedResponse,
    summary="List standup topics",
    description="List topics for upcoming meetings. Filter by status, source, or priority.",
)
async def list_topics(
    status: Optional[str] = Query(
        None, description="Filter by status: pending, scheduled, discussed, dismissed"
    ),
    source: Optional[str] = Query(
        None, description="Filter by source: founder, orchestrator, agent, auto"
    ),
    priority: Optional[str] = Query(
        None, description="Filter by priority: critical, high, medium, low"
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
):
    await _ensure_topics_table()

    conditions = []
    args = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    if source:
        conditions.append(f"source = ${idx}")
        args.append(source)
        idx += 1
    if priority:
        conditions.append(f"priority = ${idx}")
        args.append(priority)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(f"SELECT COUNT(*) as count FROM standup_topics_queue {where}", *args)
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"""SELECT *, topic_id::text as topic_id, related_entity_id::text as related_entity_id
            FROM standup_topics_queue {where}
            ORDER BY
                CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
                created_at DESC
            LIMIT ${idx} OFFSET ${idx + 1}""",
        *args,
        page_size,
        offset,
    )

    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": offset + page_size < total,
    }


@router.get(
    "/api/v1/topics/pending",
    tags=["Topics Queue"],
    summary="Get pending topics for next meeting",
    description="Returns all pending and scheduled topics, ordered by priority then creation date.",
)
async def get_pending_topics():
    await _ensure_topics_table()

    rows = await fetch(
        """SELECT *, topic_id::text as topic_id, related_entity_id::text as related_entity_id
           FROM standup_topics_queue
           WHERE status IN ('pending', 'scheduled')
           ORDER BY
               CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
               created_at ASC"""
    )
    return {"items": rows, "total": len(rows)}


@router.post(
    "/api/v1/topics",
    tags=["Topics Queue"],
    status_code=201,
    summary="Create standup topic",
    description="Dr. Rozen or the orchestrator adds a topic for an upcoming meeting.",
)
async def create_topic(body: TopicCreate):
    await _ensure_topics_table()

    row = await fetchrow(
        """INSERT INTO standup_topics_queue
           (title, plain_english, source, source_agent, priority, related_github_issues, related_entity_id, target_sprint_id)
           VALUES ($1, $2, $3, $4, $5, $6, $7::uuid, $8)
           RETURNING topic_id::text as topic_id, id""",
        body.title,
        body.plain_english,
        body.source.value,
        body.source_agent,
        body.priority.value,
        body.related_github_issues,
        body.related_entity_id,
        body.target_sprint_id,
    )
    return {"topic_id": row["topic_id"], "id": row["id"], "created": True}


@router.patch(
    "/api/v1/topics/{topic_id}",
    tags=["Topics Queue"],
    summary="Update standup topic",
    description="Update a topic's status, priority, or target sprint.",
)
async def update_topic(
    topic_id: str = Path(..., description="Topic UUID"), body: TopicUpdate = ...
):
    await _ensure_topics_table()

    existing = await fetchrow(
        "SELECT id FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id
    )
    if not existing:
        raise HTTPException(404, f"Topic {topic_id} not found")

    sets = []
    args = []
    idx = 1

    if body.title is not None:
        sets.append(f"title = ${idx}")
        args.append(body.title)
        idx += 1
    if body.plain_english is not None:
        sets.append(f"plain_english = ${idx}")
        args.append(body.plain_english)
        idx += 1
    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "discussed":
            sets.append("discussed_at = NOW()")
    if body.priority is not None:
        sets.append(f"priority = ${idx}")
        args.append(body.priority.value)
        idx += 1
    if body.target_sprint_id is not None:
        sets.append(f"target_sprint_id = ${idx}")
        args.append(body.target_sprint_id)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_topics_queue SET {', '.join(sets)} WHERE topic_id = ${idx}::uuid",
        *args,
        topic_id,
    )
    return {"topic_id": topic_id, "updated": True}


@router.delete(
    "/api/v1/topics/{topic_id}",
    tags=["Topics Queue"],
    summary="Delete standup topic",
    description="Remove a topic from the queue entirely.",
)
async def delete_topic(topic_id: str = Path(..., description="Topic UUID")):
    await _ensure_topics_table()

    existing = await fetchrow(
        "SELECT id FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id
    )
    if not existing:
        raise HTTPException(404, f"Topic {topic_id} not found")

    await execute("DELETE FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id)
    return {"topic_id": topic_id, "deleted": True}



# ═════════════════════════════════════════════════════════════════════════════

_inbox_table_created = False


async def _ensure_inbox_table():
    """Create orchestrator inbox table if it doesn't exist (auto-migration)."""
    global _inbox_table_created
    if _inbox_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_orchestrator_inbox (
            id                 SERIAL       PRIMARY KEY,
            message_id         UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            from_user          TEXT         NOT NULL DEFAULT 'dr_rozen',
            message            TEXT         NOT NULL,
            priority           TEXT         DEFAULT 'normal' CHECK (priority IN ('urgent','normal','low')),
            status             TEXT         NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','read','actioned','dismissed')),
            actioned_in_sprint TEXT,
            response           TEXT,
            created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            actioned_at        TIMESTAMPTZ
        );
    """)
    _inbox_table_created = True


def _serialize_inbox(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict."""
    return {
        "id": row["id"],
        "message_id": str(row["message_id"]),
        "from_user": row["from_user"],
        "message": row["message"],
        "priority": row["priority"],
        "status": row["status"],
        "actioned_in_sprint": row.get("actioned_in_sprint"),
        "response": row.get("response"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "actioned_at": row["actioned_at"].isoformat() if row.get("actioned_at") else None,
    }


@router.post(
    "/api/v1/orchestrator/inbox",
    tags=["Orchestrator Inbox"],
    status_code=201,
    summary="Send a message to the orchestrator",
    description="Dr. Rozen sends a directive or question that the orchestrator should read before the next meeting.",
)
async def create_inbox_message(body: InboxMessageCreate):
    await _ensure_inbox_table()

    row = await fetchrow(
        """INSERT INTO standup_orchestrator_inbox (from_user, message, priority)
           VALUES ($1, $2, $3)
           RETURNING *""",
        body.from_user,
        body.message,
        body.priority.value,
    )
    return _serialize_inbox(row)


@router.get(
    "/api/v1/orchestrator/inbox",
    tags=["Orchestrator Inbox"],
    summary="List orchestrator inbox messages",
    description="Retrieve messages, optionally filtered by status. Ordered by creation time, newest first.",
)
async def list_inbox_messages(
    status: Optional[str] = Query(
        None, description="Filter by status: pending, read, actioned, dismissed"
    ),
    limit: int = Query(50, ge=1, le=200),
):
    await _ensure_inbox_table()

    if status:
        rows = await fetch(
            "SELECT * FROM standup_orchestrator_inbox WHERE status = $1 ORDER BY created_at DESC LIMIT $2",
            status,
            limit,
        )
    else:
        rows = await fetch(
            "SELECT * FROM standup_orchestrator_inbox ORDER BY created_at DESC LIMIT $1",
            limit,
        )
    return {"items": [_serialize_inbox(r) for r in rows]}


@router.patch(
    "/api/v1/orchestrator/inbox/{message_id}",
    tags=["Orchestrator Inbox"],
    summary="Update an inbox message",
    description="Orchestrator marks a message as read/actioned/dismissed, optionally adds a response.",
)
async def update_inbox_message(
    message_id: str = Path(..., description="Message UUID"),
    body: InboxMessageUpdate = ...,
):
    await _ensure_inbox_table()

    existing = await fetchrow(
        "SELECT id FROM standup_orchestrator_inbox WHERE message_id = $1::uuid",
        message_id,
    )
    if not existing:
        raise HTTPException(404, f"Inbox message {message_id} not found")

    sets = []
    args = []
    idx = 1

    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "actioned":
            sets.append("actioned_at = NOW()")
    if body.response is not None:
        sets.append(f"response = ${idx}")
        args.append(body.response)
        idx += 1
    if body.actioned_in_sprint is not None:
        sets.append(f"actioned_in_sprint = ${idx}")
        args.append(body.actioned_in_sprint)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_orchestrator_inbox SET {', '.join(sets)} WHERE message_id = ${idx}::uuid",
        *args,
        message_id,
    )

    updated = await fetchrow(
        "SELECT * FROM standup_orchestrator_inbox WHERE message_id = $1::uuid",
        message_id,
    )
    return _serialize_inbox(updated)


