# standup_routes/entities.py
"""StandupOS entities routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import (
    EntityCreate, EntityUpdate, EntityReferenceCreate,
    EntityCommentCreate, AgendaOpinionCreate, QualityGateRequest,
    QualityGateResponse, QualityGateDecision, BulkResolveRequest,
    PaginatedResponse,
)

router = APIRouter(prefix="", tags=["Entities"])

# ═════════════════════════════════════════════════════════════════════════════


async def _ensure_entity_tables():
    """Create entity tables if they don't exist (auto-migration)."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_issue_entities (
            id           SERIAL       PRIMARY KEY,
            entity_id    UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title        TEXT         NOT NULL,
            plain_english TEXT        NOT NULL,
            status       TEXT         NOT NULL DEFAULT 'open'
                                     CHECK (status IN ('open','investigating','resolved','deferred','escalated')),
            github_issues TEXT[]      DEFAULT '{}',
            owner_agent  TEXT,
            priority     TEXT         DEFAULT 'medium'
                                     CHECK (priority IN ('critical','high','medium','low')),
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            resolved_at  TIMESTAMPTZ
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_status ON standup_issue_entities(status)"
    )
    await execute(
        """CREATE TABLE IF NOT EXISTS standup_agenda_opinions (
            id             SERIAL       PRIMARY KEY,
            opinion_id     UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            entity_id      UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
            sprint_id      TEXT         NOT NULL,
            agent          TEXT         NOT NULL,
            position       TEXT         NOT NULL CHECK (position IN ('accept','reject','conditional')),
            reasoning      TEXT         NOT NULL,
            evidence       TEXT[]       DEFAULT '{}',
            conditions     TEXT,
            suggestions    TEXT[]       DEFAULT '{}',
            new_ideas      TEXT[]       DEFAULT '{}',
            quality_status TEXT         NOT NULL DEFAULT 'approved'
                              CHECK (quality_status IN ('approved', 'rejected')),
            submitted_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            UNIQUE (entity_id, sprint_id, agent)
        )
    """
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_entity ON standup_entity_references(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_sprint ON standup_entity_references(sprint_id)"
    )

    # meeting_state column: per-entity-per-sprint discussion tracking
    await execute("""
        ALTER TABLE standup_entity_references
        ADD COLUMN IF NOT EXISTS meeting_state TEXT
        DEFAULT 'scheduled'
        CHECK (meeting_state IN ('scheduled','pending','approved','discussed'))
    """)

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_entity_comments (
            id           SERIAL       PRIMARY KEY,
            entity_id    UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
            sprint_id    TEXT,
            author       TEXT         NOT NULL DEFAULT 'dr_rozen',
            comment      TEXT         NOT NULL,
            action_taken TEXT,
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_comments_entity ON standup_entity_comments(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_opinions_entity ON standup_agenda_opinions(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_opinions_sprint ON standup_agenda_opinions(sprint_id)"
    )


@router.get(
    "/api/v1/entities",
    tags=["Issue Entities"],
    response_model=PaginatedResponse,
    summary="List issue entities",
    description="List all issue entities with optional filters by status, agent, priority.",
)
async def list_entities(
    status: Optional[str] = Query(
        None, description="Filter by status: open, investigating, resolved, deferred, escalated"
    ),
    agent: Optional[str] = Query(None, description="Filter by owner_agent"),
    priority: Optional[str] = Query(
        None, description="Filter by priority: critical, high, medium, low"
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    await _ensure_entity_tables()

    conditions = []
    args = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    if agent:
        conditions.append(f"owner_agent = ${idx}")
        args.append(agent)
        idx += 1
    if priority:
        conditions.append(f"priority = ${idx}")
        args.append(priority)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_issue_entities {where}", *args
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_issue_entities {where} ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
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
    "/api/v1/entities/by-github/{issue_number}",
    tags=["Issue Entities"],
    summary="Find entity by GitHub issue number",
    description="Look up entities that reference a specific GitHub issue number (e.g. '#815').",
)
async def get_entity_by_github(
    issue_number: str = Path(..., description="GitHub issue number, e.g. '#815' or '815'"),
):
    await _ensure_entity_tables()

    # Normalize: accept both '#815' and '815'
    normalized = issue_number if issue_number.startswith("#") else f"#{issue_number}"

    rows = await fetch(
        "SELECT * FROM standup_issue_entities WHERE $1 = ANY(github_issues) ORDER BY created_at DESC",
        normalized,
    )

    if not rows:
        raise HTTPException(404, f"No entity references GitHub issue {normalized}")
    return {"items": rows, "total": len(rows)}


@router.get(
    "/api/v1/entities/{entity_id}",
    tags=["Issue Entities"],
    summary="Get entity with references and comments",
    description="Full entity detail including all agent references and human comments.",
)
async def get_entity(entity_id: str = Path(..., description="Entity UUID")):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT * FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    references = await fetch(
        "SELECT * FROM standup_entity_references WHERE entity_id = $1::uuid ORDER BY created_at DESC",
        entity_id,
    )
    comments = await fetch(
        "SELECT * FROM standup_entity_comments WHERE entity_id = $1::uuid ORDER BY created_at DESC",
        entity_id,
    )

    entity["references"] = references
    entity["comments"] = comments
    return entity


@router.post(
    "/api/v1/entities",
    tags=["Issue Entities"],
    status_code=201,
    summary="Create issue entity",
    description="Create a new persistent issue entity that can be referenced across sprints.",
)
async def create_entity(body: EntityCreate):
    await _ensure_entity_tables()

    row = await fetchrow(
        """INSERT INTO standup_issue_entities (title, plain_english, github_issues, owner_agent, priority)
           VALUES ($1, $2, $3, $4, $5)
           RETURNING entity_id, id""",
        body.title,
        body.plain_english,
        body.github_issues,
        body.owner_agent,
        body.priority.value,
    )
    return {"entity_id": str(row["entity_id"]), "id": row["id"], "created": True}


@router.patch(
    "/api/v1/entities/{entity_id}",
    tags=["Issue Entities"],
    summary="Update issue entity",
    description="Partial update: status, plain_english, owner, priority, github_issues, title.",
)
async def update_entity(entity_id: str, body: EntityUpdate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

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
        if body.status.value == "resolved":
            sets.append("resolved_at = NOW()")
    if body.github_issues is not None:
        sets.append(f"github_issues = ${idx}")
        args.append(body.github_issues)
        idx += 1
    if body.owner_agent is not None:
        sets.append(f"owner_agent = ${idx}")
        args.append(body.owner_agent)
        idx += 1
    if body.priority is not None:
        sets.append(f"priority = ${idx}")
        args.append(body.priority.value)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    sets.append("updated_at = NOW()")
    await execute(
        f"UPDATE standup_issue_entities SET {', '.join(sets)} WHERE entity_id = ${idx}::uuid",
        *args,
        entity_id,
    )
    return {"entity_id": entity_id, "updated": True}


@router.post(
    "/api/v1/entities/{entity_id}/references",
    tags=["Issue Entities"],
    status_code=201,
    summary="Add entity reference",
    description="An agent adds their perspective on an entity for a specific sprint.",
)
async def add_entity_reference(entity_id: str, body: EntityReferenceCreate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    await execute(
        """INSERT INTO standup_entity_references (entity_id, sprint_id, agent, section, perspective, sentiment)
           VALUES ($1::uuid, $2, $3, $4, $5, $6)
           ON CONFLICT (entity_id, sprint_id, agent, section) DO NOTHING""",
        entity_id,
        body.sprint_id,
        body.agent,
        body.section,
        body.perspective,
        body.sentiment.value,
    )
    return {
        "entity_id": entity_id,
        "agent": body.agent,
        "sprint_id": body.sprint_id,
        "created": True,
    }


@router.post(
    "/api/v1/entities/{entity_id}/comments",
    tags=["Issue Entities"],
    status_code=201,
    summary="Add human comment",
    description="Dr. Rozen or another human adds a comment or decision to an entity.",
)
async def add_entity_comment(entity_id: str, body: EntityCommentCreate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    await execute(
        """INSERT INTO standup_entity_comments (entity_id, sprint_id, author, comment)
           VALUES ($1::uuid, $2, $3, $4)""",
        entity_id,
        body.sprint_id,
        body.author,
        body.comment,
    )
    return {"entity_id": entity_id, "author": body.author, "created": True}


@router.post(
    "/api/v1/entities/resolve",
    tags=["Issue Entities"],
    summary="Bulk resolve entities",
    description="Mark multiple entities as resolved in one call.",
)
async def bulk_resolve_entities(body: BulkResolveRequest):
    await _ensure_entity_tables()

    resolved_count = 0
    for eid in body.entity_ids:
        result = await execute(
            "UPDATE standup_issue_entities SET status = 'resolved', resolved_at = NOW(), updated_at = NOW() WHERE entity_id = $1::uuid AND status != 'resolved'",
            eid,
        )
        # asyncpg execute returns 'UPDATE N' string
        if result and "UPDATE 1" in result:
            resolved_count += 1

    return {"resolved": resolved_count, "requested": len(body.entity_ids)}


class MeetingStateUpdate(BaseModel):
    sprint_id: str
    meeting_state: str = Field(..., description="scheduled | pending | approved | discussed")


@router.patch(
    "/api/v1/entities/{entity_id}/meeting-state",
    tags=["Issue Entities"],
    summary="Update meeting state for an entity reference",
    description="Track an entity's progress through the meeting: scheduled → pending → approved → discussed. Used by the orchestrator for gradual disclosure.",
)
async def update_meeting_state(entity_id: str, body: MeetingStateUpdate):
    await _ensure_entity_tables()

    valid_states = {"scheduled", "pending", "approved", "discussed"}
    if body.meeting_state not in valid_states:
        raise HTTPException(400, f"meeting_state must be one of: {', '.join(valid_states)}")

    result = await execute(
        """UPDATE standup_entity_references
           SET meeting_state = $1
           WHERE entity_id = $2::uuid AND sprint_id = $3""",
        body.meeting_state,
        entity_id,
        body.sprint_id,
    )

    updated = result and "UPDATE" in result
    return {
        "entity_id": entity_id,
        "sprint_id": body.sprint_id,
        "meeting_state": body.meeting_state,
        "updated": updated,
    }


@router.get(
    "/api/v1/sprints/{sprint_id}/agenda",
    tags=["Issue Entities"],
    summary="Get meeting agenda",
    description="Returns entities with references for this sprint, ordered by priority. Detects sentiment contradictions.",
)
async def get_sprint_agenda(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

