# standup_routes/entities2.py
"""StandupOS entities2 routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import AgendaOpinionCreate, QualityGateRequest
from standup_routes.entities import _ensure_entity_tables


router = APIRouter(prefix="", tags=["Entities2"])


async def get_sprint_agenda(sprint_id: str):
    """Build agenda items from entity references for a sprint."""
    # Get all references for this sprint
    refs = await fetch(
        """SELECT r.*, e.title, e.plain_english, e.status, e.priority, e.github_issues, e.owner_agent
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
           ORDER BY
             CASE e.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
             e.created_at""",
        sprint_id,
    )

    # Group by entity_id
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
                "perspectives": [],
                "contradiction_detected": False,
                "human_comments": [],
            }
        entity_map[eid]["perspectives"].append(
            {
                "agent": r["agent"],
                "section": r["section"],
                "perspective": r["perspective"],
                "sentiment": r["sentiment"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
            }
        )

    # Detect contradictions: if sentiments for the same entity diverge meaningfully
    positive_sentiments = {"fixed", "progressing"}
    negative_sentiments = {"broken", "blocked"}
    for item in entity_map.values():
        sentiments = {p["sentiment"] for p in item["perspectives"]}
        if sentiments & positive_sentiments and sentiments & negative_sentiments:
            item["contradiction_detected"] = True

    # Load human comments for these entities
    if entity_map:
        entity_ids = list(entity_map.keys())
        for eid in entity_ids:
            comments = await fetch(
                "SELECT * FROM standup_entity_comments WHERE entity_id = $1::uuid ORDER BY created_at DESC",
                eid,
            )
            entity_map[eid]["human_comments"] = [
                {
                    "author": c["author"],
                    "comment": c["comment"],
                    "action_taken": c.get("action_taken"),
                    "sprint_id": c.get("sprint_id"),
                    "created_at": c["created_at"].isoformat() if c.get("created_at") else None,
                }
                for c in comments
            ]

    return {
        "sprint_id": sprint_id,
        "agenda_items": list(entity_map.values()),
        "total": len(entity_map),
    }


@router.post(
    "/api/v1/quality-gate/opinion",
    tags=["Quality Gate"],
    summary="Validate an opinion before submission",
    description="Calls Gemini Flash to quality-gate the opinion. Returns approved/rejected with specific feedback. Use this before calling submit_agenda_opinion.",
)
async def quality_gate_opinion(body: QualityGateRequest):
    from quality_gate import validate_opinion

    decision, feedback = await validate_opinion(
        position=body.position.value,
        reasoning=body.reasoning,
        evidence=body.evidence,
        conditions=body.conditions,
        suggestions=body.suggestions,
        new_ideas=body.new_ideas,
        agenda_title=body.agenda_title,
        agenda_plain_english=body.agenda_plain_english,
    )

    return {"decision": decision, "feedback": feedback}


@router.post(
    "/api/v1/agenda-items/{entity_id}/opinions",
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
        # Stage 4 brake — return 422 with gate_decision + retry_allowed so
        # agent retry loops (agent_meeting_prep.py) can parse and retry.
        # Mirrors the goals_12h brake pattern.
        raise HTTPException(
            status_code=422,
            detail={
                "detail": feedback or "Opinion rejected by quality gate.",
                "gate_decision": "reject",
                "retry_allowed": True,
                # Legacy fields retained for back-compat with older clients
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


@router.get(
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


@router.get(
    "/api/v1/sprints/{sprint_id}/meeting-readiness",
    tags=["Agenda Opinions"],
    summary="Check if a sprint meeting is ready to start (≥80% agenda items have approved opinions)",
    description=(
        "Returns the percentage of agenda items with at least one approved opinion. "
        "ready=true when pct_approved >= 0.8. Used by orchestrator to gate live discussion."
    ),
)
async def get_meeting_readiness(
    sprint_id: str = Path(..., description="Sprint ID"),
    threshold: float = Query(0.8, ge=0.0, le=1.0, description="Minimum approval ratio to be ready"),
):
    await _ensure_entity_tables()

    # Total distinct agenda items for this sprint
    total_row = await fetchrow(
        """SELECT COUNT(DISTINCT entity_id) AS total
           FROM standup_entity_references
           WHERE sprint_id = $1""",
        sprint_id,
    )
    total = int(total_row["total"]) if total_row and total_row["total"] is not None else 0

    if total == 0:
        return {
            "sprint_id": sprint_id,
            "ready": False,
            "threshold": threshold,
            "approved_count": 0,
            "total_count": 0,
            "pct_approved": 0.0,
            "items_missing_opinions": [],
            "reason": "No agenda items found for this sprint. Build agenda first.",
        }

    # Distinct agenda items that have at least one opinion (opinions are stored only after quality gate approval)
    approved_rows = await fetch(
        """SELECT DISTINCT entity_id
           FROM standup_agenda_opinions
           WHERE sprint_id = $1""",
        sprint_id,
    )
    approved_ids = {str(r["entity_id"]) for r in approved_rows}
    approved_count = len(approved_ids)

    # All agenda entity ids for this sprint, with title for missing-list reporting
    all_items = await fetch(
        """SELECT DISTINCT r.entity_id, e.title
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1""",
        sprint_id,
    )
    missing = [
        {"entity_id": str(item["entity_id"]), "title": item["title"]}
        for item in all_items
        if str(item["entity_id"]) not in approved_ids
    ]

    pct = approved_count / total if total > 0 else 0.0
    ready = pct >= threshold

    return {
        "sprint_id": sprint_id,
        "ready": ready,
        "threshold": threshold,
        "approved_count": approved_count,
        "total_count": total,
        "pct_approved": round(pct, 4),
        "items_missing_opinions": missing,
    }


@router.get(
    "/api/v1/sprints/{sprint_id}/next-agenda-item",
    tags=["Agenda Opinions"],
    summary="Get the next undiscussed agenda item (gradual disclosure)",
    description=(
        "Returns ONE agenda item at a time so the orchestrator can drive the meeting "
        "sequentially instead of dumping the whole agenda. Selection order: "
        "(1) items with sentiment/position contradictions first, "
        "(2) then by priority (critical→high→medium→low), "
        "(3) then by entity created_at. "
        "Items in meeting_state='discussed' are skipped. "
        "If advance=true (default), the returned item is transitioned scheduled→pending so the next call won't return the same item again."
    ),
)
async def get_next_agenda_item(
    sprint_id: str = Path(..., description="Sprint ID"),
    advance: bool = Query(True, description="If true, transition the returned item from scheduled→pending so the orchestrator advances the queue."),
):
    await _ensure_entity_tables()

    # Pull all candidate items (not yet discussed) for this sprint with full opinion data
    refs = await fetch(
        """SELECT r.entity_id, r.meeting_state,
                  e.title, e.plain_english, e.status, e.priority, e.github_issues, e.owner_agent, e.created_at
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
             AND COALESCE(r.meeting_state, 'scheduled') != 'discussed'""",
        sprint_id,
    )

    if not refs:
        return {
            "sprint_id": sprint_id,
            "item": None,
            "remaining": 0,
            "reason": "All agenda items for this sprint are already discussed (or no agenda exists).",
        }

    # Deduplicate by entity_id (multiple references per entity possible)
    by_entity: dict = {}
    for r in refs:
        eid = str(r["entity_id"])
        if eid not in by_entity:
            by_entity[eid] = {
                "entity_id": eid,
                "title": r["title"],
                "plain_english": r["plain_english"],
                "status": r["status"],
                "priority": r["priority"],
                "github_issues": r["github_issues"] or [],
                "owner_agent": r["owner_agent"],
                "meeting_state": r["meeting_state"] or "scheduled",
                "created_at": r["created_at"],
            }

    candidate_ids = list(by_entity.keys())

    # Pull all opinions for candidates in one query
    opinion_rows = await fetch(
        """SELECT * FROM standup_agenda_opinions
           WHERE sprint_id = $1 AND entity_id::text = ANY($2::text[])
           ORDER BY submitted_at""",
        sprint_id,
        candidate_ids,
    )

    opinions_by_entity: dict = {eid: [] for eid in candidate_ids}
    positions_by_entity: dict = {eid: set() for eid in candidate_ids}
    for row in opinion_rows:
        eid = str(row["entity_id"])
        opinions_by_entity[eid].append(
            {
                "opinion_id": str(row["opinion_id"]),
                "agent": row["agent"],
                "position": row["position"],
                "reasoning": row["reasoning"],
                "evidence": row["evidence"] or [],
                "conditions": row["conditions"],
                "suggestions": row["suggestions"] or [],
                "new_ideas": row["new_ideas"] or [],
                "submitted_at": row["submitted_at"].isoformat() if row.get("submitted_at") else None,
            }
        )
        positions_by_entity[eid].add(row["position"])

    # Pull perspectives (sentiment) per candidate
    persp_rows = await fetch(
        """SELECT entity_id, agent, section, perspective, sentiment
           FROM standup_entity_references
           WHERE sprint_id = $1 AND entity_id::text = ANY($2::text[])""",
        sprint_id,
        candidate_ids,
    )
    perspectives_by_entity: dict = {eid: [] for eid in candidate_ids}
    sentiments_by_entity: dict = {eid: set() for eid in candidate_ids}
    for p in persp_rows:
        eid = str(p["entity_id"])
        perspectives_by_entity[eid].append(
            {
                "agent": p["agent"],
                "section": p["section"],
                "perspective": p["perspective"],
                "sentiment": p["sentiment"],
            }
        )
        if p["sentiment"]:
            sentiments_by_entity[eid].add(p["sentiment"])

    # Score each candidate: contradiction first, then priority, then created_at
    priority_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    positive_s = {"fixed", "progressing"}
    negative_s = {"broken", "blocked"}

    def has_contradiction(eid: str) -> bool:
        positions = positions_by_entity[eid]
        if (
            {"accept", "reject"} <= positions
            or {"accept", "conditional"} <= positions
            or {"reject", "conditional"} <= positions
        ):
            return True
        sents = sentiments_by_entity[eid]
        return bool(sents & positive_s and sents & negative_s)

    def sort_key(eid: str):
        item = by_entity[eid]
        return (
            0 if has_contradiction(eid) else 1,
            priority_rank.get((item["priority"] or "low"), 3),
            item["created_at"] or datetime.min,
        )

    candidate_ids.sort(key=sort_key)
    next_eid = candidate_ids[0]
    next_item = by_entity[next_eid]
    next_item["created_at"] = next_item["created_at"].isoformat() if next_item["created_at"] else None
    next_item["opinions"] = opinions_by_entity[next_eid]
    next_item["perspectives"] = perspectives_by_entity[next_eid]
    next_item["has_contradiction"] = has_contradiction(next_eid)
    next_item["contradiction_detected"] = next_item["has_contradiction"]

    transitioned = False
    if advance and next_item["meeting_state"] == "scheduled":
        await execute(
            """UPDATE standup_entity_references
               SET meeting_state = 'pending'
               WHERE entity_id = $1::uuid AND sprint_id = $2 AND COALESCE(meeting_state,'scheduled') = 'scheduled'""",
            next_eid,
            sprint_id,
        )
        next_item["meeting_state"] = "pending"
        transitioned = True

    return {
        "sprint_id": sprint_id,
        "item": next_item,
        "remaining": len(candidate_ids),
        "advanced": transitioned,
    }


@router.post(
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


@router.patch(
    "/api/v1/entities/{entity_id}/meeting-state",
    tags=["Issue Entities"],
    summary="Update meeting state for an agenda item",
    description="Orchestrator calls this to track gradual disclosure during discussion.",
)
async def update_entity_meeting_state(
    entity_id: str = Path(..., description="Entity UUID"),
    body: dict = None,
):
    await _ensure_entity_tables()

    sprint_id = body.get("sprint_id")
    meeting_state = body.get("meeting_state")

    # Validate meeting_state
    valid_states = ["NOT_STARTED", "IN_PROGRESS", "DEFERRED", "RESOLVED"]
    if meeting_state not in valid_states:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid meeting_state: {meeting_state}. Valid: {valid_states}",
        )

    # Update the entity's meeting_state
    await execute(
        """UPDATE standup_issue_entities
           SET meeting_state = $1
           WHERE entity_id = $2::uuid""",
        meeting_state,
        entity_id,
    )

    # Also update entity_references if sprint_id provided (for gradual disclosure tracking)
    if sprint_id:
        await execute(
            """UPDATE standup_entity_references
               SET meeting_state = $1
               WHERE entity_id = $2::uuid AND sprint_id = $3""",
            meeting_state,
            entity_id,
            sprint_id,
        )

    return {"entity_id": entity_id, "meeting_state": meeting_state, "sprint_id": sprint_id}


