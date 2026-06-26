"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
    tags=["Agenda Opinions"],
    status_code=201,
    summary="Submit a structured opinion on an agenda item",
    description="Participants submit positions, reasoning, evidence, and new ideas during the prep phase.",
)
async def submit_agenda_opinion(
    entity_id: str = Path(..., description="Entity/agenda item UUID"),
    body: AgendaOpinionCreate = ...,
):
    await _ensure_entity_tables()

    opinion_id = str(uuid.uuid4())
    sprint_id = body.target_sprint_id

    entity_row = await fetchrow(
        "SELECT entity_id, title, plain_english FROM standup_issue_entities WHERE entity_id = $1::uuid",
        entity_id,
    )
    if not entity_row:
        raise HTTPException(404, f"Entity {entity_id} not found")

    if sprint_id is None:
        sprint_row = await fetchrow(
            "SELECT sprint_id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
        )
        if not sprint_row:
            raise HTTPException(404, f"Entity {entity_id} not found")
        sprint_id = str(sprint_row["sprint_id"])

    from quality_gate import validate_opinion

    decision, feedback = await validate_opinion(
        position=body.position.value,
        reasoning=body.reasoning,
        evidence=body.evidence,
        conditions=body.conditions,
        suggestions=body.suggestions,
        new_ideas=body.new_ideas,
        agenda_title=entity_row["title"],
        agenda_plain_english=entity_row["plain_english"],
    )

    if decision == "rejected":
        raise HTTPException(
            status_code=422,
            detail={
                "opinion_id": None,
                "entity_id": entity_id,
                "state": "rejected",
                "feedback": feedback,
                "message": "Opinion rejected by quality gate. Revise and resubmit.",
            },
        )

    now = datetime.utcnow()
    await execute(
        """INSERT INTO standup_agenda_opinions
           (opinion_id, entity_id, sprint_id, agent, position, reasoning, evidence, conditions, suggestions, new_ideas, quality_status, submitted_at)
            VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, 'approved', $11)
           ON CONFLICT (entity_id, sprint_id, agent)
           DO UPDATE SET
               position = EXCLUDED.position,
               reasoning = EXCLUDED.reasoning,
               evidence = EXCLUDED.evidence,
               conditions = EXCLUDED.conditions,
               suggestions = EXCLUDED.suggestions,
               new_ideas = EXCLUDED.new_ideas,
               quality_status = 'approved',
               submitted_at = EXCLUDED.submitted_at""",
        opinion_id,
        entity_id,
        sprint_id,
        body.agent,
        body.position.value,
        body.reasoning,
        body.evidence,
        body.conditions,
        body.suggestions,
        body.new_ideas,
        now,
    )

    return {
        "opinion_id": opinion_id,
        "entity_id": entity_id,
        "sprint_id": sprint_id,
        "submitted_at": now.isoformat(),
        "state": "approved",
    }


@app.get(
    "/api/v1/sprints/{sprint_id}/agenda-with-opinions",
    tags=["Agenda Opinions"],
    summary="Get agenda items with all submitted opinions attached",
)
async def get_agenda_with_opinions(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    refs = await fetch(
        """SELECT r.*, e.title, e.plain_english, e.status, e.priority, e.github_issues, e.owner_agent
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
           ORDER BY CASE e.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END""",
        sprint_id,
    )

    entity_map: dict = {}
    for r in refs:
        eid = str(r["entity_id"])
        if eid not in entity_map:
            entity_map[eid] = {
                "entity_id": eid,
                "title": r["title"],
                "plain_english": r["plain_english"],
                "status": r["status"],
                "priority": r["priority"],
                "github_issues": r["github_issues"] or [],
                "owner_agent": r["owner_agent"],
                "has_contradiction": False,
                "contradiction_detected": False,
                "human_comments": [],
                "perspectives": [],
                "opinions": [],
                "suggestions": [],
                "new_ideas": [],
            }
        entity_map[eid]["perspectives"].append(
            {
                "agent": r["agent"],
                "section": r["section"],
                "sentiment": r["sentiment"],
                "text": r["perspective"],
            }
        )

    opinion_rows = await fetch(
        """SELECT * FROM standup_agenda_opinions WHERE sprint_id = $1 ORDER BY submitted_at""",
        sprint_id,
    )

    for row in opinion_rows:
        eid = str(row["entity_id"])
        if eid in entity_map:
            opinion = {
                "opinion_id": str(row["opinion_id"]),
                "entity_id": eid,
                "sprint_id": sprint_id,
                "agent": row["agent"],
                "position": row["position"],
                "reasoning": row["reasoning"],
                "evidence": row["evidence"] or [],
                "conditions": row["conditions"],
                "suggestions": row["suggestions"] or [],
                "new_ideas": row["new_ideas"] or [],
                "submitted_at": row["submitted_at"].isoformat()
                if row.get("submitted_at")
                else None,
            }
            entity_map[eid]["opinions"].append(opinion)
            entity_map[eid]["suggestions"].extend(row["suggestions"] or [])
            entity_map[eid]["new_ideas"].extend(row["new_ideas"] or [])

    positions_by_entity = {}
    for eid, item in entity_map.items():
        positions_by_entity[eid] = {o["position"] for o in item["opinions"]}
        if (
            {"accept", "reject"} <= positions_by_entity[eid]
            or {"accept", "conditional"} <= positions_by_entity[eid]
            or {"reject", "conditional"} <= positions_by_entity[eid]
        ):
            item["contradiction_detected"] = True
            item["has_contradiction"] = True

        sentiments = {p["sentiment"] for p in item["perspectives"]}
        positive_s = {"fixed", "progressing"}
        negative_s = {"broken", "blocked"}
        if sentiments & positive_s and sentiments & negative_s:
            item["contradiction_detected"] = True
            item["has_contradiction"] = True

    return {
        "sprint_id": sprint_id,
        "agenda_items": list(entity_map.values()),
        "total": len(entity_map),
    }


@app.get(
    "/api/v1/sprints/{sprint_id}/meeting-readiness",
    tags=["Agenda Opinions"],
    summary="Check if sprint is ready to start live discussion",
    description="Returns readiness status based on 80% of agenda items having approved opinions. Meeting gate prevents starting discussion without sufficient prep.",
)
async def meeting_readiness(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    # Get all agenda items for this sprint
    refs = await fetch(
        """SELECT r.entity_id, e.title, e.plain_english, e.status, e.priority
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
           ORDER BY CASE e.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END""",
        sprint_id,
    )

    total_items = len(refs)

    # Get all approved opinions for this sprint
    opinions = await fetch(
        """SELECT DISTINCT entity_id
           FROM standup_agenda_opinions
           WHERE sprint_id = $1 AND quality_status = 'approved'""",
        sprint_id,
    )

    items_with_opinions = len({row["entity_id"] for row in opinions})
    readiness_percentage = (items_with_opinions / total_items) * 100 if total_items > 0 else 0

    # Meeting is ready if 80%+ of items have approved opinions
    ready_to_meet = readiness_percentage >= 80.0

    return {
        "sprint_id": sprint_id,
        "ready_to_meet": ready_to_meet,
        "readiness_percentage": round(readiness_percentage, 1),
        "total_agenda_items": total_items,
        "items_with_opinions": items_with_opinions,
        "items_needed_for_80_percent": int(total_items * 0.8),
        "gaps": total_items - items_with_opinions,
    }


@app.post(
    "/api/v1/sprints/{sprint_id}/agenda",
    tags=["Issue Entities"],
    status_code=201,
    summary="Build meeting agenda from prep reports",
    description="Orchestrator calls this to build the agenda. Extracts entity references from all prep reports for this sprint and links them to entities.",
)
async def build_sprint_agenda(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    # Check sprint exists (or at least has prep data)
    reports = await fetch(
        "SELECT agent, done, working_on, messages FROM standup_sprint_prep_reports WHERE sprint_id = $1",
        sprint_id,
    )

    # Also check section-based submissions
    if not reports:
        try:
            sections = await fetch(
                "SELECT agent, section, data FROM standup_prep_sections WHERE sprint_id = $1",
                sprint_id,
            )
            if not sections:
                raise HTTPException(404, f"No prep reports found for sprint {sprint_id}")
        except Exception as e:
            if "404" in str(e):
                raise
            # Table may not exist — that's OK, just means no section data either
            raise HTTPException(404, f"No prep reports found for sprint {sprint_id}")

    # Return the built agenda (entities are linked via POST /entities/{id}/references by the orchestrator)
    # This endpoint signals that the agenda-building phase is complete for this sprint
    return await get_sprint_agenda(sprint_id)


# ═════════════════════════════════════════════════════════════════════════════
# STANDUP TOPICS QUEUE — founder / orchestrator injected meeting topics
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


@app.get(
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


@app.get(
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


@app.post(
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


@app.patch(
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


@app.delete(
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
# ORCHESTRATOR INBOX — founder directives to the meeting orchestrator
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


@app.post(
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


@app.get(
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


@app.patch(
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


# ═════════════════════════════════════════════════════════════════════════════
# STRATEGIC INITIATIVES — CEO/VPR&D meta-backbone above entity layer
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


@app.get(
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
    tags=["Protocol"],
    status_code=201,
    summary="Record a protocol entry",
    description="Record a single statement/event in the meeting protocol. Auto-creates table on first call.",
)
async def create_protocol_entry(entry: ProtocolEntry):
    await _ensure_protocol_table()
    row = await fetchrow(
        """INSERT INTO standup_meeting_protocol
           (sprint_id, entity_id, meeting_minute, speaker, addressed_to,
            entry_type, content, adversarial_variant, response_chars, response_source, round_number)
           VALUES ($1, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, $11)
           RETURNING *""",
        entry.sprint_id,
        entry.entity_id,
        entry.meeting_minute,
        entry.speaker,
        entry.addressed_to,
        entry.entry_type,
        entry.content,
        entry.adversarial_variant,
        entry.response_chars,
        entry.response_source,
        entry.round_number,
    )
    return _serialize_protocol(row)


@app.get(
    "/api/v1/protocol",
    tags=["Protocol"],
    summary="Query meeting protocol",
    description="Full meeting transcript ordered by timestamp. Filter by sprint_id, entity_id, speaker, entry_type.",
)
async def list_protocol(
    sprint_id: Optional[str] = Query(None, description="Filter by sprint ID"),
    entity_id: Optional[str] = Query(None, description="Filter by entity UUID"),
    speaker: Optional[str] = Query(None, description="Filter by speaker name"),
    entry_type: Optional[str] = Query(None, description="Filter by entry type"),
    limit: int = Query(200, ge=1, le=1000, description="Max entries to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    await _ensure_protocol_table()

    conditions = []
    args = []
    idx = 1

    if sprint_id:
        conditions.append(f"sprint_id = ${idx}")
        args.append(sprint_id)
        idx += 1
    if entity_id:
        conditions.append(f"entity_id = ${idx}::uuid")
        args.append(entity_id)
        idx += 1
    if speaker:
        conditions.append(f"speaker = ${idx}")
        args.append(speaker)
        idx += 1
    if entry_type:
        conditions.append(f"entry_type = ${idx}")
        args.append(entry_type)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_meeting_protocol {where}", *args
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_meeting_protocol {where} ORDER BY timestamp ASC, id ASC LIMIT ${idx} OFFSET ${idx + 1}",
        *args,
        limit,
        offset,
    )

    return {
        "items": [_serialize_protocol(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + limit < total,
    }


# ═════════════════════════════════════════════════════════════════════════════
# STRATEGIC OBSERVATIONS (Unit 81 debrief findings from worker loops)
# ═════════════════════════════════════════════════════════════════════════════

_observations_table_created = False


async def _ensure_observations_table():
    """Create strategic observations table if it doesn't exist (auto-migration)."""
    global _observations_table_created
    if _observations_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_strategic_observations (
            id                  SERIAL       PRIMARY KEY,
            observation_id      UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            agent               TEXT         NOT NULL,
            verdict             TEXT         NOT NULL DEFAULT 'finding',
            observation         JSONB        NOT NULL DEFAULT '{}',
            action_taken        TEXT,
            strategic_reasoning TEXT,
            github_issues       JSONB        NOT NULL DEFAULT '[]',
            domain              TEXT,
            severity            TEXT         NOT NULL DEFAULT 'medium',
            surfaced_in_sprint  TEXT,
            created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    _observations_table_created = True


def _serialize_observation(row) -> dict:
    d = dict(row)
    for k in (
        "observation_id",
        "agent",
        "verdict",
        "action_taken",
        "strategic_reasoning",
        "domain",
        "severity",
        "surfaced_in_sprint",
    ):
        if k in d and d[k] is not None:
            d[k] = str(d[k])
    if "created_at" in d and d["created_at"]:
        d["created_at"] = d["created_at"].isoformat()
    for k in ("observation", "github_issues"):
        if k in d and isinstance(d[k], str):
            import json as _json

            try:
                d[k] = _json.loads(d[k])
            except Exception:
                pass
    return d


@app.post(
    "/api/v1/observations",
    tags=["Strategic Observations"],
    summary="Submit a strategic observation from a worker debrief loop",
)
async def create_observation(body: dict):
    await _ensure_observations_table()
    agent = body.get("agent", "")
    if not agent:
        return JSONResponse({"error": "agent is required"}, status_code=400)

    import json as _json

    observation = body.get("observation", {})
    if isinstance(observation, str):
        observation = {"text": observation}

    row = await fetchrow(
        """
        INSERT INTO standup_strategic_observations
            (agent, verdict, observation, action_taken, strategic_reasoning, github_issues, domain, severity)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        RETURNING *
    """,
        agent,
        body.get("verdict", "finding"),
        _json.dumps(observation),
        body.get("action_taken"),
        body.get("strategic_reasoning"),
        _json.dumps(body.get("github_issues", [])),
        body.get("domain"),
        body.get("severity", "medium"),
    )
    return JSONResponse(_serialize_observation(row), status_code=201)


@app.get(
    "/api/v1/observations",
    tags=["Strategic Observations"],
    summary="List strategic observations, optionally filtered by agent/unsurfaced",
)
async def list_observations(
    agent: str | None = None,
    unsurfaced: bool = False,
    severity: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    await _ensure_observations_table()

    conditions = []
    args: list = []
    idx = 0

    if agent:
        idx += 1
        conditions.append(f"agent = ${idx}")
        args.append(agent)
    if unsurfaced:
        conditions.append("surfaced_in_sprint IS NULL")
    if severity:
        idx += 1
        conditions.append(f"severity = ${idx}")
        args.append(severity)

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    idx += 1
    limit_idx = idx
    idx += 1
    offset_idx = idx

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_strategic_observations {where}", *args
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_strategic_observations {where} ORDER BY created_at DESC LIMIT ${limit_idx} OFFSET ${offset_idx}",
        *args,
        limit,
        offset,
    )

    return {
        "items": [_serialize_observation(r) for r in rows],
        "total": total,
    }


@app.patch(
    "/api/v1/observations/{observation_id}",
    tags=["Strategic Observations"],
    summary="Mark observation as surfaced in a sprint",
)
async def update_observation(observation_id: str, body: dict):
    await _ensure_observations_table()

    sets = []
    args: list = []
    idx = 0

    if "surfaced_in_sprint" in body:
        idx += 1
        sets.append(f"surfaced_in_sprint = ${idx}")
        args.append(body["surfaced_in_sprint"])
    if "verdict" in body:
        idx += 1
        sets.append(f"verdict = ${idx}")
        args.append(body["verdict"])

    if not sets:
        return JSONResponse({"error": "No fields to update"}, status_code=400)

    idx += 1
    args.append(observation_id)
    row = await fetchrow(
        f"UPDATE standup_strategic_observations SET {', '.join(sets)} WHERE observation_id = ${idx} RETURNING *",
        *args,
    )
    if not row:
        return JSONResponse({"error": "Observation not found"}, status_code=404)
    return _serialize_observation(row)


# ═════════════════════════════════════════════════════════════════════════════
# MEETING SCHEDULER (Goal 2)
# ═════════════════════════════════════════════════════════════════════════════

scheduler_started = False

