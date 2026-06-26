# standup_routes/memos_search_tasks.py
"""StandupOS memos_search_tasks routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import Decision, MemoCreate, SearchResponse, AgendaOpinionCreate, QualityGateRequest


router = APIRouter(prefix="", tags=["Memos Search Tasks"])

# ═════════════════════════════════════════════════════════════════════════════


@router.get("/api/v1/memos", tags=["Board Memos"], summary="List board memos")
async def list_memos(
    decision: Optional[Decision] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    conditions = []
    args = []
    idx = 1
    if decision:
        conditions.append(f"decision = ${idx}")
        args.append(decision.value)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(f"SELECT COUNT(*) as count FROM standup_board_memos {where}", *args)
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_board_memos {where} ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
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


@router.post("/api/v1/memos", tags=["Board Memos"], status_code=201, summary="Create board memo")
async def create_memo(memo: MemoCreate):
    await execute(
        """INSERT INTO standup_board_memos (session_id, brief_title, decision, vote_for, vote_against, memo_json, cost_usd, duration_seconds)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
        memo.session_id,
        memo.brief_title,
        memo.decision.value,
        memo.vote_for,
        memo.vote_against,
        json.dumps(memo.memo_json),
        memo.cost_usd,
        memo.duration_seconds,
    )
    return {"session_id": memo.session_id, "created": True}


@router.get("/api/v1/memos/{session_id}", tags=["Board Memos"], summary="Get board memo detail")
async def get_memo(session_id: str):
    row = await fetchrow("SELECT * FROM standup_board_memos WHERE session_id = $1", session_id)
    if not row:
        raise HTTPException(404, f"Memo {session_id} not found")
    return row



# ═════════════════════════════════════════════════════════════════════════════


@router.get(
    "/api/v1/search",
    tags=["Search"],
    response_model=SearchResponse,
    summary="Full-text search across all meeting artifacts",
    description="Searches prep reports (all JSONB fields), sprint goals, and board memos.",
)
async def search(
    q: str = Query(..., min_length=2, description="Search query"),
    type: Optional[str] = Query(None, description="Comma-separated: prep_reports,sprints,memos"),
):
    pattern = f"%{q}%"
    results: list[dict] = []
    search_types = type.split(",") if type else ["prep_reports", "sprints", "memos"]

    if "prep_reports" in search_types:
        rows = await fetch(
            """SELECT id, sprint_id, agent, created_at,
                      COALESCE(goal_alignment_v1, '') || ' ' || work_completed_v1::text || ' ' || blockers::text || ' ' || sprint_plan_v1::text || ' ' || done::text || ' ' || working_on::text || ' ' || messages::text AS content
               FROM standup_sprint_prep_reports
               WHERE COALESCE(goal_alignment_v1, '') ILIKE $1
                  OR work_completed_v1::text ILIKE $1
                  OR blockers::text ILIKE $1
                  OR sprint_plan_v1::text ILIKE $1
                  OR requests_v1::text ILIKE $1
                  OR done::text ILIKE $1
                  OR working_on::text ILIKE $1
                  OR messages::text ILIKE $1
                  OR risk_flag ILIKE $1
               ORDER BY created_at DESC LIMIT 20""",
            pattern,
        )
        for r in rows:
            content = r.get("content", "")
            # Find snippet around match
            lower = content.lower()
            pos = lower.find(q.lower())
            start = max(0, pos - 50)
            end = min(len(content), pos + len(q) + 50)
            snippet = content[start:end].strip()

            results.append(
                {
                    "type": "prep_report",
                    "id": r["id"],
                    "sprint_id": r["sprint_id"],
                    "agent": r["agent"],
                    "snippet": f"...{snippet}...",
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    if "sprints" in search_types:
        rows = await fetch(
            "SELECT id, sprint_id, goal_theme, created_at FROM standup_sprints WHERE goal_theme ILIKE $1 ORDER BY created_at DESC LIMIT 10",
            pattern,
        )
        for r in rows:
            results.append(
                {
                    "type": "sprint",
                    "id": r["id"],
                    "sprint_id": r["sprint_id"],
                    "agent": None,
                    "snippet": r["goal_theme"],
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    if "memos" in search_types:
        rows = await fetch(
            "SELECT id, session_id, brief_title, memo_json::text, created_at FROM standup_board_memos WHERE brief_title ILIKE $1 OR memo_json::text ILIKE $1 ORDER BY created_at DESC LIMIT 10",
            pattern,
        )
        for r in rows:
            results.append(
                {
                    "type": "memo",
                    "id": r["id"],
                    "sprint_id": r["session_id"],
                    "agent": None,
                    "snippet": r["brief_title"],
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    return {"query": q, "total": len(results), "items": results}



# ═════════════════════════════════════════════════════════════════════════════


@router.get(
    "/api/v1/tasks",
    tags=["Tasks"],
    summary="List action items from sprint plans",
    description="Extracts tasks from sprint_plan JSONB across all prep reports.",
)
async def list_tasks(
    agent: Optional[str] = None,
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1

    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, sprint_plan_v1, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at DESC LIMIT ${idx}",
        *args,
        page_size,
    )

    tasks = []
    for r in rows:
        plan = (
            r.get("working_on", [])
            if r.get("report_version", 1) >= 2
            else r.get("sprint_plan_v1", [])
        )
        if isinstance(plan, str):
            plan = json.loads(plan)
        for item in plan:
            tasks.append(
                {
                    "agent": r["agent"],
                    "sprint_id": r["sprint_id"],
                    "item": item.get("item", ""),
                    "github_issue": item.get("github_issue"),
                    "estimated_hours": item.get("estimated_hours", 0),
                    "deliverable": item.get("deliverable", ""),
                    "status": "pending",
                    "committed_at": r["created_at"],
                }
            )

    return {
        "items": tasks,
        "total": len(tasks),
        "page": page,
        "page_size": page_size,
        "has_more": False,
    }


@router.get(
    "/api/v1/tasks/accountability",
    tags=["Tasks"],
    summary="Accountability: committed vs delivered",
    description="Compares what agents committed in sprint plans vs what appeared in next sprint's work_completed.",
)
async def accountability(
    agent: Optional[str] = None,
    days: int = Query(14, ge=1, le=90),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1
    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, sprint_plan_v1, work_completed_v1, done, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY agent, created_at",
        *args,
    )

    # Group by agent
    by_agent: dict[str, list] = {}
    for r in rows:
        by_agent.setdefault(r["agent"], []).append(r)

    results = []
    for ag, reports in by_agent.items():
        total_committed = 0
        total_delivered = 0
        missed = []

        for i, r in enumerate(reports):
            plan = (
                r.get("working_on", [])
                if r.get("report_version", 1) >= 2
                else r.get("sprint_plan_v1", [])
            )
            if isinstance(plan, str):
                plan = json.loads(plan)
            total_committed += len(plan)

            work = (
                r.get("done", [])
                if r.get("report_version", 1) >= 2
                else r.get("work_completed_v1", [])
            )
            if isinstance(work, str):
                work = json.loads(work)
            total_delivered += len(work)

        rate = (total_delivered / total_committed * 100) if total_committed > 0 else 0
        results.append(
            {
                "agent": ag,
                "sprint_id": reports[-1]["sprint_id"] if reports else "",
                "committed_items": total_committed,
                "delivered_items": total_delivered,
                "delivery_rate": round(rate, 1),
                "missed_items": missed,
            }
        )

    return {"items": results}


