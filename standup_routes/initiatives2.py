# standup_routes/initiatives2.py
"""StandupOS initiatives2 routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import MilestoneCreate, MilestoneUpdate, InitiativeUpdate, InitiativeLinkCreate
from standup_routes.initiatives import (
    _ensure_initiative_tables,
    _serialize_initiative,
    _serialize_milestone,
    _serialize_link,
)


router = APIRouter(prefix="", tags=["Initiatives2"])


@router.get(
    "/api/v1/initiatives/{initiative_id}",
    tags=["Strategic Initiatives"],
    summary="Get initiative detail",
    description="Returns full initiative with milestones and links.",
)
async def get_initiative(initiative_id: str = Path(..., description="Initiative UUID")):
    await _ensure_initiative_tables()

    row = await fetchrow(
        "SELECT * FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    if not row:
        raise HTTPException(404, f"Initiative {initiative_id} not found")

    milestones = await fetch(
        "SELECT * FROM standup_initiative_milestones WHERE initiative_id = $1::uuid ORDER BY created_at ASC",
        initiative_id,
    )
    links = await fetch(
        "SELECT * FROM standup_initiative_links WHERE initiative_id = $1::uuid ORDER BY created_at ASC",
        initiative_id,
    )

    result = _serialize_initiative(row)
    result["milestones"] = [_serialize_milestone(m) for m in milestones]
    result["links"] = [_serialize_link(l) for l in links]
    return result


@router.patch(
    "/api/v1/initiatives/{initiative_id}",
    tags=["Strategic Initiatives"],
    summary="Update strategic initiative",
    description="Partially update an initiative's fields. Automatically sets updated_at and completed_at.",
)
async def update_initiative(
    initiative_id: str = Path(..., description="Initiative UUID"),
    body: InitiativeUpdate = ...,
):
    await _ensure_initiative_tables()

    existing = await fetchrow(
        "SELECT id FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    if not existing:
        raise HTTPException(404, f"Initiative {initiative_id} not found")

    sets = ["updated_at = NOW()"]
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
    if body.category is not None:
        sets.append(f"category = ${idx}")
        args.append(body.category.value)
        idx += 1
    if body.owner_agents is not None:
        sets.append(f"owner_agents = ${idx}")
        args.append(body.owner_agents)
        idx += 1
    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "completed":
            sets.append("completed_at = NOW()")
    if body.priority is not None:
        sets.append(f"priority = ${idx}")
        args.append(body.priority.value)
        idx += 1
    if body.target_date is not None:
        sets.append(f"target_date = ${idx}::date")
        args.append(body.target_date)
        idx += 1
    if body.target_metric is not None:
        sets.append(f"target_metric = ${idx}")
        args.append(body.target_metric)
        idx += 1
    if body.current_metric is not None:
        sets.append(f"current_metric = ${idx}")
        args.append(body.current_metric)
        idx += 1
    if body.the_80_20 is not None:
        sets.append(f"the_80_20 = ${idx}")
        args.append(body.the_80_20)
        idx += 1

    if len(sets) <= 1:  # only updated_at
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_strategic_initiatives SET {', '.join(sets)} WHERE initiative_id = ${idx}::uuid",
        *args,
        initiative_id,
    )

    updated = await fetchrow(
        "SELECT * FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    return _serialize_initiative(updated)


@router.post(
    "/api/v1/initiatives/{initiative_id}/milestones",
    tags=["Strategic Initiatives"],
    status_code=201,
    summary="Add milestone to initiative",
    description="Add a concrete milestone to track progress toward the initiative goal.",
)
async def create_milestone(
    initiative_id: str = Path(..., description="Initiative UUID"),
    body: MilestoneCreate = ...,
):
    await _ensure_initiative_tables()

    existing = await fetchrow(
        "SELECT id FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    if not existing:
        raise HTTPException(404, f"Initiative {initiative_id} not found")

    row = await fetchrow(
        """INSERT INTO standup_initiative_milestones
           (initiative_id, title, plain_english, target_date)
           VALUES ($1::uuid, $2, $3, $4::date)
           RETURNING *""",
        initiative_id,
        body.title,
        body.plain_english,
        body.target_date,
    )

    # Touch initiative updated_at
    await execute(
        "UPDATE standup_strategic_initiatives SET updated_at = NOW() WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    return _serialize_milestone(row)


@router.patch(
    "/api/v1/initiatives/{initiative_id}/milestones/{milestone_id}",
    tags=["Strategic Initiatives"],
    summary="Update milestone",
    description="Update a milestone's status, title, or target date.",
)
async def update_milestone(
    initiative_id: str = Path(..., description="Initiative UUID"),
    milestone_id: str = Path(..., description="Milestone UUID"),
    body: MilestoneUpdate = ...,
):
    await _ensure_initiative_tables()

    existing = await fetchrow(
        "SELECT id FROM standup_initiative_milestones WHERE milestone_id = $1::uuid AND initiative_id = $2::uuid",
        milestone_id,
        initiative_id,
    )
    if not existing:
        raise HTTPException(
            404, f"Milestone {milestone_id} not found for initiative {initiative_id}"
        )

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
        if body.status.value == "completed":
            sets.append("completed_at = NOW()")
    if body.target_date is not None:
        sets.append(f"target_date = ${idx}::date")
        args.append(body.target_date)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_initiative_milestones SET {', '.join(sets)} WHERE milestone_id = ${idx}::uuid",
        *args,
        milestone_id,
    )

    # Touch initiative updated_at
    await execute(
        "UPDATE standup_strategic_initiatives SET updated_at = NOW() WHERE initiative_id = $1::uuid",
        initiative_id,
    )

    updated = await fetchrow(
        "SELECT * FROM standup_initiative_milestones WHERE milestone_id = $1::uuid",
        milestone_id,
    )
    return _serialize_milestone(updated)


@router.post(
    "/api/v1/initiatives/{initiative_id}/links",
    tags=["Strategic Initiatives"],
    status_code=201,
    summary="Link initiative to entity or GitHub issue",
    description="Create a relationship between an initiative and an entity or GitHub issue.",
)
async def create_initiative_link(
    initiative_id: str = Path(..., description="Initiative UUID"),
    body: InitiativeLinkCreate = ...,
):
    await _ensure_initiative_tables()

    existing = await fetchrow(
        "SELECT id FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    if not existing:
        raise HTTPException(404, f"Initiative {initiative_id} not found")

    if not body.entity_id and not body.github_issue:
        raise HTTPException(400, "Either entity_id or github_issue must be provided")

    # Convert entity_id to UUID type on Python side — asyncpg cannot cast
    # an untyped NULL parameter to uuid in SQL, so we must pass a real
    # UUID object or None.
    import uuid as _uuid
    entity_uuid = _uuid.UUID(body.entity_id) if body.entity_id else None

    row = await fetchrow(
        """INSERT INTO standup_initiative_links
           (initiative_id, entity_id, github_issue, relationship)
           VALUES ($1::uuid, $2, $3, $4)
           RETURNING *""",
        initiative_id,
        entity_uuid,
        body.github_issue,
        body.relationship.value,
    )

    # Touch initiative updated_at
    await execute(
        "UPDATE standup_strategic_initiatives SET updated_at = NOW() WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    return _serialize_link(row)


