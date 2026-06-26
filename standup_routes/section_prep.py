# standup_routes/section_prep.py
"""StandupOS section_prep routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import (
    DoneSectionSubmit, WorkingOnSectionSubmit, MessagesSectionSubmit, DomainAssessmentSectionSubmit,
    FounderBriefingSectionSubmit, TrajectorySectionSubmit, InterdependenciesSectionSubmit, ConsultantEchoSectionSubmit,
    SectionResponse, SectionStatus,
)


router = APIRouter(prefix="", tags=["Section Prep"])

# ═════════════════════════════════════════════════════════════════════════════
#
# Instead of one massive JSON, agents submit 4 small sections independently.
# Each section is validated separately. Only failed sections need resubmission.
# Sections are stored in a dedicated table: standup_prep_sections
#
# CREATE TABLE IF NOT EXISTS standup_prep_sections (
#   id          SERIAL PRIMARY KEY,
#   sprint_id   TEXT NOT NULL,
#   agent       TEXT NOT NULL,
#   section     TEXT NOT NULL,          -- 'done' | 'working_on' | 'messages' | 'domain_assessment'
#   data        JSONB NOT NULL,
#   submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
#   UNIQUE(sprint_id, agent, section)
# );
# CREATE INDEX IF NOT EXISTS idx_prep_sections_sprint ON standup_prep_sections(sprint_id);
# CREATE INDEX IF NOT EXISTS idx_prep_sections_agent ON standup_prep_sections(agent);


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


def _validate_plain_english(items: list[dict], prefix: str) -> list[str]:
    """Check that every item in a list has a non-empty plain_english field."""
    errors = []
    for i, item in enumerate(items):
        if not item.get("plain_english", "").strip():
            errors.append(f"{prefix}[{i}].plain_english is required")
    return errors


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/done",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit done section",
    description="Agent submits what they completed since last meeting. Validates, audits synchronously, returns correction if needed.",
)
async def submit_done_section(sprint_id: str, body: DoneSectionSubmit):
    await _ensure_prep_sections_table()

    errors: list[str] = []

    # QG-001: shipped items without evidence are downgraded to "progressed"
    for item in body.done:
        if item.impact == "shipped":
            evidence = item.evidence
            has_evidence = evidence and (
                (evidence.prs and len(evidence.prs) > 0) or
                (evidence.commits and len(evidence.commits) > 0) or
                (evidence.deployments and len(evidence.deployments) > 0)
            )
            if not has_evidence:
                item.impact = "progressed"

    done_dicts = [d.model_dump() for d in body.done]

    # Validate plain_english on each item
    errors.extend(_validate_plain_english(done_dicts, "done"))

    # Validate github_issue format
    for i, item in enumerate(done_dicts):
        gi = item.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(f'done[{i}].github_issue must start with #. Got: "{gi}"')

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="done",
            status=SectionStatus.rejected,
            errors=errors,
        )

    # Store (upsert)
    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'done', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(done_dicts),
    )

    # Run audit SYNCHRONOUSLY — return correction directly to agent
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "done", done_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="done",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="done",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/working-on",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit working-on section",
    description="Agent submits what they will work on this sprint. Validates hours and deliverables.",
)
async def submit_working_on_section(sprint_id: str, body: WorkingOnSectionSubmit):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    tasks_dicts = [t.model_dump() for t in body.working_on]

    # Validate plain_english
    errors.extend(_validate_plain_english(tasks_dicts, "working_on"))

    # Validate hours
    total_hours = 0.0
    for i, task in enumerate(tasks_dicts):
        h = task.get("estimated_hours", 0)
        if isinstance(h, (int, float)) and h > 4:
            errors.append(f"working_on[{i}].estimated_hours cannot exceed 4h. Got: {h}h")
        if isinstance(h, (int, float)):
            total_hours += h
        gi = task.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(f'working_on[{i}].github_issue must start with #. Got: "{gi}"')

    if total_hours > 4:
        errors.append(f"Total estimated_hours is {total_hours}h — exceeds 4h sprint budget")

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="working_on",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'working_on', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(tasks_dicts),
    )

    # PIPELINE FIX: prep blockers with needs_from=founder auto-submit to founder queue
    try:
        for item in body.working_on:
            for blocker in (item.blockers or []):
                needs_from = getattr(blocker, 'needs_from', '') or ''
                if 'rozen' in needs_from.lower() or 'founder' in needs_from.lower():
                    from standup_routes.founder_queue import _ensure_founder_queue_table
                    await _ensure_founder_queue_table()
                    await execute("""
                        INSERT INTO founder_decision_queue (github_issue, title, plain_english, category, priority, blocked_agents, submitted_by)
                        VALUES ($1, $2, $3, 'approval', 'high', $4, $5)
                        ON CONFLICT (github_issue) DO NOTHING
                    """, item.github_issue or '#unknown',
                        blocker.description[:120] if hasattr(blocker, 'description') else 'Blocker needs founder',
                        blocker.description if hasattr(blocker, 'description') else f'{body.agent} blocked on founder approval',
                        [body.agent], body.agent)
    except Exception:
        pass  # Non-critical — don't break prep submission

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "working_on", tasks_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="working_on",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="working_on",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/messages",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit messages section",
    description="Agent submits messages to team members. Empty array is valid.",
)
async def submit_messages_section(
    sprint_id: str, body: MessagesSectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    msg_dicts = [m.model_dump() for m in body.messages]

    # Only validate plain_english if there are messages
    if msg_dicts:
        errors.extend(_validate_plain_english(msg_dicts, "messages"))

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="messages",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'messages', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(msg_dicts),
    )

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "messages", msg_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="messages",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="messages",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/domain-assessment",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit domain assessment section",
    description="Agent submits their 80/20 domain health assessment.",
)
async def submit_domain_assessment_section(
    sprint_id: str, body: DomainAssessmentSectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    da_dict = body.domain_assessment.model_dump()

    # Validate plain_english on domain assessment itself
    if not da_dict.get("plain_english", "").strip():
        errors.append("domain_assessment.plain_english is required")

    # Validate plain_english on each 80/20 issue
    issues = da_dict.get("issues_for_80_20", [])
    errors.extend(_validate_plain_english(issues, "domain_assessment.issues_for_80_20"))

    # Validate github_issue format on each issue
    for i, issue in enumerate(issues):
        gi = issue.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(
                f'domain_assessment.issues_for_80_20[{i}].github_issue must start with #. Got: "{gi}"'
            )

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="domain_assessment",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'domain_assessment', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(da_dict),
    )

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "domain_assessment", da_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="domain_assessment",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="domain_assessment",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/founder-briefing",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit founder briefing section",
    description="Agent submits a one-page briefing written for the founder — the answer to 'what do I need to know before walking into this meeting?'",
)
async def submit_founder_briefing_section(
    sprint_id: str, body: FounderBriefingSectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    fb_dict = body.founder_briefing.model_dump()

    # Validate required narrative fields are non-empty
    for field_name in ["one_sentence_state", "the_one_decision_i_need", "what_i_would_do_if_i_were_you"]:
        if not fb_dict.get(field_name, "").strip():
            errors.append(f"founder_briefing.{field_name} is required")

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="founder_briefing",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'founder_briefing', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(fb_dict),
    )

    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "founder_briefing", fb_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="founder_briefing",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="founder_briefing",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/trajectory",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit trajectory section",
    description="Agent submits the path from here to greatness — progress map showing milestone cascade.",
)
async def submit_trajectory_section(
    sprint_id: str, body: TrajectorySectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    traj_dict = body.trajectory.model_dump()

    for field_name in ["current_reality", "next_milestone", "milestone_requires", "honest_timeline_to_5000_dau"]:
        if not traj_dict.get(field_name, "").strip():
            errors.append(f"trajectory.{field_name} is required")

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="trajectory",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'trajectory', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(traj_dict),
    )

    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "trajectory", traj_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="trajectory",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="trajectory",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/interdependencies",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit interdependencies section",
    description="Agent submits cross-sprint dependency map — what this sprint blocks/unblocks.",
)
async def submit_interdependencies_section(
    sprint_id: str, body: InterdependenciesSectionSubmit
):
    await _ensure_prep_sections_table()

    inter_dict = body.interdependencies.model_dump()

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'interdependencies', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(inter_dict),
    )

    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "interdependencies", inter_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="interdependencies",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="interdependencies",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/consultant-echo",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit consultant echo section",
    description="Agent submits which advisor voices matter for this sprint and where they disagree.",
)
async def submit_consultant_echo_section(
    sprint_id: str, body: ConsultantEchoSectionSubmit
):
    await _ensure_prep_sections_table()

    echo_dict = body.consultant_echo.model_dump()

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'consultant_echo', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(echo_dict),
    )

    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "consultant_echo", echo_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="consultant_echo",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="consultant_echo",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@router.post(
    "/api/v1/sprints/{sprint_id}/prep/{section}/accept",
    tags=["Section Prep"],
    status_code=200,
    summary="Accept auditor correction",
    description="Agent accepts the LLM-produced correction and stores it as their submission.",
)
async def accept_correction(
    sprint_id: str,
    section: str,
    body: dict,  # flexible: accepts the corrected JSON directly
):
    """Accept a correction from the auditor and store it as the agent's submission."""
    valid_sections = {"done", "working_on", "messages", "domain_assessment"}
    if section not in valid_sections:
        return {"error": f"Invalid section. Must be one of: {valid_sections}"}

    # Determine which field key to use based on section
    section_key_map = {
        "done": "done",
        "working_on": "working_on",
        "messages": "messages",
        "domain_assessment": "domain_assessment",
    }
    data_key = section_key_map[section]

    # Extract agent name from body if present
    agent = body.get("agent", "")
    if not agent:
        return {"error": "agent field is required"}

    # Store the accepted correction
    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, $3, $4, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        agent,
        section,
        json.dumps(body.get(data_key, body)),
    )

    # Re-run audit on the accepted correction to confirm it passes
    section_data = body.get(data_key, body)
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, agent, section, section_data
    )

    return {
        "sprint_id": sprint_id,
        "agent": agent,
        "section": section,
        "status": "accepted",
        "verdict": audit.get("verdict"),
        "score": audit.get("score", 1.0),
    }
