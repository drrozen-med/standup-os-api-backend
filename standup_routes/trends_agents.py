# standup_routes/trends_agents.py
"""StandupOS trends_agents routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY


router = APIRouter(prefix="", tags=["Trends Agents"])

# ═════════════════════════════════════════════════════════════════════════════


@router.get(
    "/api/v1/trends/confidence",
    tags=["Trends"],
    summary="Agent confidence over time",
    description="Track each agent's confidence score across sprints.",
)
async def confidence_trend(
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
        f"SELECT agent, sprint_id, confidence, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at",
        *args,
    )
    return {
        "items": [
            {
                "agent": r["agent"],
                "sprint_id": r["sprint_id"],
                "confidence": r["confidence"],
                "date": r["created_at"],
            }
            for r in rows
        ]
    }


@router.get("/api/v1/trends/blockers", tags=["Trends"], summary="Recurring blockers across sprints")
async def blocker_trends(days: int = Query(14, ge=1, le=90)):
    rows = await fetch(
        f"SELECT agent, blockers, created_at FROM standup_sprint_prep_reports WHERE created_at > NOW() - INTERVAL '{days} days' AND jsonb_array_length(blockers) > 0 ORDER BY created_at"
    )

    blocker_map: dict[str, dict] = {}
    for r in rows:
        blockers = r.get("blockers", [])
        if isinstance(blockers, str):
            blockers = json.loads(blockers)
        for b in blockers:
            desc = b.get("description", "")[:100]
            key = f"{r['agent']}:{desc}"
            if key not in blocker_map:
                blocker_map[key] = {
                    "description": desc,
                    "agent": r["agent"],
                    "occurrences": 0,
                    "first_seen": r["created_at"],
                    "last_seen": r["created_at"],
                    "resolved": False,
                }
            blocker_map[key]["occurrences"] += 1
            blocker_map[key]["last_seen"] = r["created_at"]

    return {"items": sorted(blocker_map.values(), key=lambda x: x["occurrences"], reverse=True)}


@router.get("/api/v1/trends/velocity", tags=["Trends"], summary="Items completed per sprint per agent")
async def velocity_trend(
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
        f"SELECT agent, sprint_id, work_completed_v1, sprint_plan_v1, done, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at",
        *args,
    )

    items = []
    for r in rows:
        work = (
            r.get("done", []) if r.get("report_version", 1) >= 2 else r.get("work_completed_v1", [])
        )
        plan = (
            r.get("working_on", [])
            if r.get("report_version", 1) >= 2
            else r.get("sprint_plan_v1", [])
        )
        if isinstance(work, str):
            work = json.loads(work)
        if isinstance(plan, str):
            plan = json.loads(plan)
        items.append(
            {
                "agent": r["agent"],
                "sprint_id": r["sprint_id"],
                "completed": len(work),
                "planned": len(plan),
                "date": r["created_at"],
            }
        )

    return {"items": items}



# ═════════════════════════════════════════════════════════════════════════════


@router.get("/api/v1/agents", tags=["Agents"], summary="List all agents with latest status")
async def list_agents():
    agents = []
    for name, display in AGENT_DISPLAY.items():
        latest = await fetchrow(
            "SELECT sprint_id, confidence, blockers, sprint_plan_v1, working_on, report_version, created_at FROM standup_sprint_prep_reports WHERE agent = $1 ORDER BY created_at DESC LIMIT 1",
            name,
        )
        total = await fetchrow(
            "SELECT COUNT(*) as count FROM standup_sprint_prep_reports WHERE agent = $1", name
        )

        blockers = latest.get("blockers", []) if latest else []
        if isinstance(blockers, str):
            blockers = json.loads(blockers)
        plan = (
            (
                latest.get("working_on", [])
                if latest.get("report_version", 1) >= 2
                else latest.get("sprint_plan_v1", [])
            )
            if latest
            else []
        )
        if isinstance(plan, str):
            plan = json.loads(plan)

        agents.append(
            {
                "name": name,
                "display_name": display,
                "latest_sprint_id": latest["sprint_id"] if latest else None,
                "latest_confidence": latest["confidence"] if latest else None,
                "active_blockers": len(blockers),
                "pending_tasks": len(plan),
                "total_sprints_participated": total["count"] if total else 0,
            }
        )

    return {"items": agents}


