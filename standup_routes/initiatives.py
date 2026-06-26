# standup_routes/initiatives.py
"""StandupOS initiatives routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import InitiativeCreate


router = APIRouter(prefix="", tags=["Initiatives"])

# ═════════════════════════════════════════════════════════════════════════════

_initiatives_table_created = False


async def _ensure_initiative_tables():
    """Create strategic initiative tables if they don't exist (auto-migration)."""
    global _initiatives_table_created
    if _initiatives_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_strategic_initiatives (
            id               SERIAL       PRIMARY KEY,
            initiative_id    UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            category         TEXT         NOT NULL DEFAULT 'product'
                                         CHECK (category IN ('growth','revenue','product','infrastructure','measurement','competitive')),
            owner_agents     TEXT[]       DEFAULT '{}',
            status           TEXT         NOT NULL DEFAULT 'active'
                                         CHECK (status IN ('active','on_track','at_risk','blocked','completed','deferred')),
            priority         TEXT         NOT NULL DEFAULT 'high'
                                         CHECK (priority IN ('critical','high','medium','low')),
            target_date      DATE,
            target_metric    TEXT,
            current_metric   TEXT,
            the_80_20        TEXT,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            completed_at     TIMESTAMPTZ
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiatives_status ON standup_strategic_initiatives(status)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiatives_category ON standup_strategic_initiatives(category)"
    )

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_initiative_milestones (
            id               SERIAL       PRIMARY KEY,
            milestone_id     UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            initiative_id    UUID         NOT NULL,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            status           TEXT         NOT NULL DEFAULT 'pending'
                                         CHECK (status IN ('pending','in_progress','completed','blocked')),
            target_date      DATE,
            completed_at     TIMESTAMPTZ,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_milestones_initiative ON standup_initiative_milestones(initiative_id)"
    )

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_initiative_links (
            id               SERIAL       PRIMARY KEY,
            initiative_id    UUID         NOT NULL,
            entity_id        UUID,
            github_issue     TEXT,
            relationship     TEXT         DEFAULT 'contributes'
                                         CHECK (relationship IN ('contributes','blocks','validates','measures')),
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiative_links ON standup_initiative_links(initiative_id)"
    )
    _initiatives_table_created = True


def _serialize_initiative(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for an initiative."""
    return {
        "id": row["id"],
        "initiative_id": str(row["initiative_id"]),
        "title": row["title"],
        "plain_english": row["plain_english"],
        "category": row["category"],
        "owner_agents": row.get("owner_agents") or [],
        "status": row["status"],
        "priority": row["priority"],
        "target_date": row["target_date"].isoformat() if row.get("target_date") else None,
        "target_metric": row.get("target_metric"),
        "current_metric": row.get("current_metric"),
        "the_80_20": row.get("the_80_20"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "completed_at": row["completed_at"].isoformat() if row.get("completed_at") else None,
    }


def _serialize_milestone(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for a milestone."""
    return {
        "id": row["id"],
        "milestone_id": str(row["milestone_id"]),
        "initiative_id": str(row["initiative_id"]),
        "title": row["title"],
        "plain_english": row["plain_english"],
        "status": row["status"],
        "target_date": row["target_date"].isoformat() if row.get("target_date") else None,
        "completed_at": row["completed_at"].isoformat() if row.get("completed_at") else None,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


def _serialize_link(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for an initiative link."""
    return {
        "id": row["id"],
        "initiative_id": str(row["initiative_id"]),
        "entity_id": str(row["entity_id"]) if row.get("entity_id") else None,
        "github_issue": row.get("github_issue"),
        "relationship": row["relationship"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


@router.get(
    "/api/v1/initiatives",
    tags=["Strategic Initiatives"],
    summary="List strategic initiatives",
    description="List all strategic initiatives with optional filters by status, category, priority, or owner agent.",
)
async def list_initiatives(
    status: Optional[str] = Query(
        None,
        description="Filter by status: active, on_track, at_risk, blocked, completed, deferred",
    ),
    category: Optional[str] = Query(
        None,
        description="Filter by category: growth, revenue, product, infrastructure, measurement, competitive",
    ),
    priority: Optional[str] = Query(
        None, description="Filter by priority: critical, high, medium, low"
    ),
    owner_agent: Optional[str] = Query(None, description="Filter by owner agent name"),
):
    await _ensure_initiative_tables()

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
    if priority:
        conditions.append(f"priority = ${idx}")
        args.append(priority)
        idx += 1
    if owner_agent:
        conditions.append(f"${idx} = ANY(owner_agents)")
        args.append(owner_agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = await fetch(
        f"""SELECT * FROM standup_strategic_initiatives {where}
            ORDER BY
                CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
                created_at DESC""",
        *args,
    )
    return {"items": [_serialize_initiative(r) for r in rows]}


@router.post(
    "/api/v1/initiatives",
    tags=["Strategic Initiatives"],
    status_code=201,
    summary="Create strategic initiative",
    description="CEO or VPR&D creates a new strategic initiative that drives meeting priorities.",
)
async def create_initiative(body: InitiativeCreate):
    await _ensure_initiative_tables()

    from datetime import date as _date_type

    target_date_val = None
    if body.target_date:
        try:
            target_date_val = _date_type.fromisoformat(body.target_date)
        except (ValueError, TypeError):
            pass

    row = await fetchrow(
        """INSERT INTO standup_strategic_initiatives
           (title, plain_english, category, owner_agents, priority, target_date, target_metric, current_metric, the_80_20)
           VALUES ($1, $2, $3, $4::text[], $5, $6, $7, $8, $9)
           RETURNING *""",
        body.title,
        body.plain_english,
        body.category.value,
        body.owner_agents,
        body.priority.value,
        target_date_val,
        body.target_metric,
        body.current_metric,
        body.the_80_20,
    )
    return _serialize_initiative(row)


@router.get(
    "/api/v1/initiatives/dashboard",
    tags=["Strategic Initiatives"],
    summary="Initiative dashboard summary",
    description="Summary counts of initiatives by status for the CEO dashboard.",
)
async def initiatives_dashboard():
    await _ensure_initiative_tables()

    rows = await fetch(
        "SELECT status, COUNT(*) as count FROM standup_strategic_initiatives GROUP BY status ORDER BY status"
    )
    status_counts = {r["status"]: r["count"] for r in rows}

    total = await fetchrow("SELECT COUNT(*) as count FROM standup_strategic_initiatives")
    critical = await fetchrow(
        "SELECT COUNT(*) as count FROM standup_strategic_initiatives WHERE priority = 'critical' AND status NOT IN ('completed', 'deferred')"
    )

    return {
        "total": total["count"] if total else 0,
        "critical_active": critical["count"] if critical else 0,
        "by_status": status_counts,
    }


@router.get(
    "/api/v1/initiatives/drift",
    tags=["Strategic Initiatives"],
    summary="Drifting initiatives",
    description="Initiatives with no updated_at change in >3 days — signals stale or forgotten work.",
)
async def initiatives_drift():
    await _ensure_initiative_tables()

    rows = await fetch(
        """SELECT * FROM standup_strategic_initiatives
           WHERE status NOT IN ('completed', 'deferred')
             AND updated_at < NOW() - INTERVAL '3 days'
           ORDER BY updated_at ASC"""
    )
    return {"items": [_serialize_initiative(r) for r in rows], "total": len(rows)}

