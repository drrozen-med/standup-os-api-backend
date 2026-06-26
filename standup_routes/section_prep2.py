# standup_routes/section_prep2.py
"""StandupOS section_prep2 routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime
from standup_db import execute

async def _ensure_prep_sections_table():
    """Create the standup_prep_sections table if it doesn't exist."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_prep_sections (
            id          SERIAL PRIMARY KEY,
            sprint_id   TEXT NOT NULL,
            agent       TEXT NOT NULL,
            section     TEXT NOT NULL,
            data        JSONB NOT NULL,
            submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(sprint_id, agent, section)
        )
    """)

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import AgentSectionStatus, PrepStatusResponse
from standup_responses import SprintReadinessResponse, SectionAuditStatus, AgentPrepReadiness, PrepAuditResponse

import json

router = APIRouter(prefix="", tags=["Section Prep2"])


@router.get(
    "/api/v1/sprints/{sprint_id}/prep/status",
    tags=["Section Prep"],
    summary="Section submission status",
    description="Returns which sections each agent has submitted for this sprint.",
)
async def prep_section_status(sprint_id: str):
    await _ensure_prep_sections_table()

    rows = await fetch(
        "SELECT agent, section FROM standup_prep_sections WHERE sprint_id = $1",
        sprint_id,
    )

    # Build a map: agent -> set of submitted sections
    agent_sections: dict[str, set[str]] = {}
    for r in rows:
        agent_sections.setdefault(r["agent"], set()).add(r["section"])

    all_sections = {"done", "working_on", "messages", "domain_assessment", "founder_briefing", "trajectory", "interdependencies", "consultant_echo"}
    agents = []
    for agent_name, sections in sorted(agent_sections.items()):
        agents.append(
            AgentSectionStatus(
                agent=agent_name,
                done="done" in sections,
                working_on="working_on" in sections,
                messages="messages" in sections,
                domain_assessment="domain_assessment" in sections,
                founder_briefing="founder_briefing" in sections,
                trajectory="trajectory" in sections,
                interdependencies="interdependencies" in sections,
                consultant_echo="consultant_echo" in sections,
                all_complete=sections >= all_sections,
            )
        )

    return PrepStatusResponse(sprint_id=sprint_id, agents=agents)


@router.get(
    "/api/v1/sprints/{sprint_id}/prep/{agent}/{section}/audit",
    tags=["Section Prep"],
    summary="Get prep section audit result",
    description="Returns the LLM audit result for a specific agent/section in a sprint.",
    response_model=PrepAuditResponse,
)
async def get_prep_audit(
    sprint_id: str,
    agent: str = Path(..., description="Agent name"),
    section: str = Path(..., description="Section name: done, working_on, messages, or domain_assessment"),
):
    audit = await __import__("prep_audit").get_latest_audit(sprint_id, agent, section)
    if not audit:
        raise HTTPException(status_code=404, detail=f"No audit found for {agent}/{section} in {sprint_id}")
    return PrepAuditResponse(sprint_id=sprint_id, agent=agent, section=section, **audit)


@router.get(
    "/api/v1/sprints/{sprint_id}/prep/readiness",
    tags=["Section Prep"],
    summary="Check if all agents are ready to meet",
    description="Returns readiness per agent — True only if all 4 sections passed the LLM audit (verdict=ready_to_discuss).",
    response_model=SprintReadinessResponse,
)
async def sprint_prep_readiness(sprint_id: str):
    await __import__("prep_audit")._ensure_audit_table()
    all_sections_ready_fn = __import__("prep_audit").all_sections_ready
    get_latest_audit_fn = __import__("prep_audit").get_latest_audit

    rows = await fetch(
        "SELECT DISTINCT agent FROM standup_prep_sections WHERE sprint_id=$1",
        sprint_id,
    )
    agents_readiness = []
    all_ready = True
    for row in rows:
        agent = row["agent"]
        ready = await all_sections_ready_fn(sprint_id, agent)
        if not ready:
            all_ready = False
        section_names = ["done", "working_on", "messages", "domain_assessment", "founder_briefing", "trajectory", "interdependencies", "consultant_echo"]
        section_statuses = []
        for sec in section_names:
            audit = await get_latest_audit_fn(sprint_id, agent, sec)
            section_statuses.append(
                SectionAuditStatus(
                    section=sec,
                    submitted=True,
                    verdict=audit["verdict"] if audit else "pending",
                    score=float(audit["score"]) if audit else 0.0,
                    ready_to_discuss=(audit.get("verdict") == "ready_to_discuss") if audit else False,
                )
            )
        agents_readiness.append(
            AgentPrepReadiness(agent=agent, all_sections_ready=ready, sections=section_statuses)
        )
    return SprintReadinessResponse(sprint_id=sprint_id, ready_to_meet=all_ready, agents=agents_readiness)


@router.get(
    "/api/v1/sprints/{sprint_id}/prep/sections",
    tags=["Section Prep"],
    summary="Get all section data for a sprint",
    description="Returns the actual JSONB data for all submitted sections, grouped by agent. Used by the FE to render founder-facing prep sections.",
)
async def get_all_sections(sprint_id: str):
    await _ensure_prep_sections_table()
    rows = await fetch(
        "SELECT agent, section, data, submitted_at FROM standup_prep_sections WHERE sprint_id = $1",
        sprint_id,
    )
    result: dict[str, dict] = {}
    for r in rows:
        agent = r["agent"]
        if agent not in result:
            result[agent] = {}
        data = r["data"]
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except Exception:
                pass
        result[agent][r["section"]] = data
    return {"sprint_id": sprint_id, "sections": result}


