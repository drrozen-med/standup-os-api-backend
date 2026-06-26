"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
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


@app.post(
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


@app.get(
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


@app.get(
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


@app.get(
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


@app.patch(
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


@app.post(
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


@app.patch(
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


@app.post(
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

    row = await fetchrow(
        """INSERT INTO standup_initiative_links
           (initiative_id, entity_id, github_issue, relationship)
           VALUES ($1::uuid, $2::uuid, $3, $4)
           RETURNING *""",
        initiative_id,
        body.entity_id,
        body.github_issue,
        body.relationship.value,
    )

    # Touch initiative updated_at
    await execute(
        "UPDATE standup_strategic_initiatives SET updated_at = NOW() WHERE initiative_id = $1::uuid",
        initiative_id,
    )
    return _serialize_link(row)


# ═════════════════════════════════════════════════════════════════════════════
# MEETING PROTOCOL — cabinet-style meeting minutes (#910)
# ═════════════════════════════════════════════════════════════════════════════
#
# Every statement in every meeting gets stored with timestamps.
# Like government cabinet meeting minutes — full audit trail.
#
# CREATE TABLE IF NOT EXISTS standup_meeting_protocol (
#   id SERIAL PRIMARY KEY,
#   protocol_id UUID NOT NULL DEFAULT gen_random_uuid(),
#   sprint_id TEXT NOT NULL,
#   entity_id UUID,
#   timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
#   meeting_minute INTEGER,
#   speaker TEXT NOT NULL,
#   addressed_to TEXT,
#   entry_type TEXT NOT NULL CHECK (entry_type IN (
#     'agenda_item','adversarial_prompt','agent_response','follow_up',
#     'cross_examination','human_input','decision','synthesis','backroom'
#   )),
#   content TEXT NOT NULL,
#   adversarial_variant TEXT,
#   response_chars INTEGER,
#   response_source TEXT CHECK (response_source IN ('api','tmux_capture','mattermost','human_fe')),
#   round_number INTEGER,
#   created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
# );

_protocol_table_created = False


async def _ensure_protocol_table():
    """Create meeting protocol table if it doesn't exist (auto-migration)."""
    global _protocol_table_created
    if _protocol_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_meeting_protocol (
            id                  SERIAL       PRIMARY KEY,
            protocol_id         UUID         NOT NULL DEFAULT gen_random_uuid(),
            sprint_id           TEXT         NOT NULL,
            entity_id           UUID,
            timestamp           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            meeting_minute      INTEGER,
            speaker             TEXT         NOT NULL,
            addressed_to        TEXT,
            entry_type          TEXT         NOT NULL CHECK (entry_type IN (
                'agenda_item','adversarial_prompt','agent_response','follow_up',
                'cross_examination','human_input','decision','synthesis','backroom'
            )),
            content             TEXT         NOT NULL,
            adversarial_variant TEXT,
            response_chars      INTEGER,
            response_source     TEXT         CHECK (response_source IN ('api','tmux_capture','mattermost','human_fe')),
            round_number        INTEGER,
            created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_protocol_sprint ON standup_meeting_protocol(sprint_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_protocol_entity ON standup_meeting_protocol(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_protocol_speaker ON standup_meeting_protocol(speaker)"
    )
    _protocol_table_created = True


def _serialize_protocol(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict."""
    return {
        "id": row["id"],
        "protocol_id": str(row["protocol_id"]),
        "sprint_id": row["sprint_id"],
        "entity_id": str(row["entity_id"]) if row.get("entity_id") else None,
        "timestamp": row["timestamp"].isoformat() if row.get("timestamp") else None,
        "meeting_minute": row.get("meeting_minute"),
        "speaker": row["speaker"],
        "addressed_to": row.get("addressed_to"),
        "entry_type": row["entry_type"],
        "content": row["content"],
        "adversarial_variant": row.get("adversarial_variant"),
        "response_chars": row.get("response_chars"),
        "response_source": row.get("response_source"),
        "round_number": row.get("round_number"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


@app.post(
    "/api/v1/protocol",