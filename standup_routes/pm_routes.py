"""
Shani 24/7 PM routes.

Endpoints:
    POST /api/v1/pm/thinking   — submit thinking_complete (gate before GitHub issue)
    POST /api/v1/pm/decision   — submit decision (gate after issue created)
    GET  /api/v1/pm/goals      — get all active goals
    GET  /api/v1/pm/sprint-objectives — get all active sprint objectives

Pattern: POST → schema validate → reject with errors → store → LLM audit →
         accepted (score, stored) or needs_revision (correction provided).

Agent must get accepted before proceeding to next step.
"""

import json
import logging
import uuid
from typing import Any


def _json_parse(val):
    """Handle JSONB columns that may be stored as string (double-serialized) or dict."""
    if isinstance(val, str):
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return {}
    return val or {}

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from standup_db import execute, fetch, fetchrow
from standup_routes._sentry_capture import capture_route_exception
from shared.primitives.agent_api.response import AgentSubmissionResponse, SubmissionStatus
from shared.primitives.agent_api.validation import (
    validate_agent,
    validate_nonempty_string,
    validate_metrics_list,
    validate_alternatives,
    validate_github_issue_ref,
    validate_assignee,
)
from standup_routes.pm_models import (
    PMThinkingSubmit,
    PMDecisionSubmit,
    PMThinkingEntry,
    PMThinkingListResponse,
    PMDecisionEntry,
    PMDecisionListResponse,
    PMSprintObjectiveUpdate,
    PMMetric,
    PMAlternative,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/pm", tags=["PM 24/7"])

_TABLES_READY = False


async def _ensure_pm_tables():
    global _TABLES_READY
    if _TABLES_READY:
        return
    for stmt in [
        """CREATE TABLE IF NOT EXISTS pm_goals (
            id            SERIAL       PRIMARY KEY,
            type          TEXT         NOT NULL DEFAULT 'retention',
            title         TEXT         NOT NULL,
            metric        TEXT,
            target_value  REAL,
            current_value REAL,
            owner         TEXT         NOT NULL DEFAULT 'shani',
            status        TEXT         NOT NULL DEFAULT 'active'
                                       CHECK (status IN ('active','achieved','abandoned')),
            updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS pm_sprint_objectives (
            id            SERIAL       PRIMARY KEY,
            sprint_name   TEXT         NOT NULL,
            phase         TEXT,
            title         TEXT         NOT NULL,
            metric        TEXT,
            target        REAL,
            current_value REAL,
            deadline      TIMESTAMPTZ,
            status        TEXT         NOT NULL DEFAULT 'active'
                                       CHECK (status IN ('active','achieved','missed','dropped')),
            created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS pm_updates (
            id              SERIAL       PRIMARY KEY,
            agent           TEXT         NOT NULL DEFAULT 'shani',
            update_type     TEXT         NOT NULL
                                         CHECK (update_type IN ('thinking_complete','decision','sweep_complete')),
            current_focus   TEXT,
            goals_snapshot  JSONB,
            stats_snapshot  JSONB,
            planned_actions JSONB,
            decisions       JSONB,
            github_issues   JSONB,
            assigned_to     TEXT,
            blockers        TEXT,
            created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )""",
    ]:
        await execute(stmt)
    _TABLES_READY = True


# ── POST /api/v1/pm/thinking ──────────────────────────────────────────────────

@router.post(
    "/thinking",
    status_code=200,
    summary="Submit PM thinking (thinking_complete)",
    description=(
        "Shani documents her problem analysis BEFORE creating any GitHub issue. "
        "Must be accepted before she proceeds to create an issue."
    ),
)
async def submit_pm_thinking(body: PMThinkingSubmit) -> AgentSubmissionResponse:
    try:
        return await _submit_pm_thinking_impl(body)
    except Exception as exc:
        # PR #2641 lesson: warn (not exception) before tagged capture, because
        # LoggingIntegration could otherwise race the dedupe integration.
        log.warning(f"[pm_routes] /thinking exception: {exc!r}")
        capture_route_exception(
            exc,
            tags={"endpoint": "pm_thinking", "agent": getattr(body, "agent", None) or "unknown"},
        )
        raise


async def _submit_pm_thinking_impl(body: PMThinkingSubmit) -> AgentSubmissionResponse:
    await _ensure_pm_tables()

    submission_id = str(uuid.uuid4())
    errors: list[str] = []

    # ── Schema validation ──────────────────────────────────────────────────────
    errors.extend(validate_agent(body.agent))
    errors.extend(validate_nonempty_string(body.problem_statement, "problem_statement", min_words=10))
    errors.extend(validate_nonempty_string(body.reasoning, "reasoning", min_words=8))

    metrics_dicts = [m.model_dump() for m in body.metrics_affected]
    errors.extend(validate_metrics_list(metrics_dicts, "metrics_affected"))

    alts_dicts = [a.model_dump() for a in body.alternatives_rejected]
    errors.extend(validate_alternatives(alts_dicts, "alternatives_rejected"))

    # github_issue is optional but validated if provided
    if body.github_issue:
        errors.extend(validate_github_issue_ref(body.github_issue, "github_issue"))

    if errors:
        return AgentSubmissionResponse(
            submission_id=submission_id,
            agent=body.agent,
            submission_type="thinking_complete",
            status=SubmissionStatus.rejected,
            errors=errors,
        )

    # ── Store to DB ────────────────────────────────────────────────────────────
    data = body.model_dump()
    log.warning(f"[pm_routes] storing thinking for agent={body.agent}, statement_len={len(body.problem_statement)}")
    try:
        result = await execute(
            """INSERT INTO pm_updates (agent, update_type, current_focus, goals_snapshot, planned_actions, github_issues)
               VALUES ($1, $2, $3, $4, $5, $6)""",
            body.agent,
            "thinking_complete",
            body.problem_statement[:200],
            json.dumps({"problem_statement": body.problem_statement, "metrics_affected": metrics_dicts}),
            json.dumps({"reasoning": body.reasoning, "alternatives_rejected": alts_dicts}),
            json.dumps([body.github_issue]) if body.github_issue else None,
        )
        log.warning(f"[pm_routes] DB insert successful: {result}")
    except Exception as exc:
        log.error(f"[pm_routes] DB insert failed: {exc}")
        return JSONResponse(
            status_code=500,
            content={"error": "DB_INSERT_FAILED", "detail": str(exc)},
        )

    # Fetch the row id
    submission_id = str(uuid.uuid4())
    try:
        row = await fetchrow(
            "SELECT id FROM pm_updates WHERE agent=$1 AND update_type='thinking_complete' ORDER BY created_at DESC LIMIT 1",
            body.agent,
        )
        if row:
            submission_id = str(row["id"])
        log.warning(f"[pm_routes] fetchrow returned submission_id={submission_id}")
    except Exception as exc:
        log.error(f"[pm_routes] fetchrow failed: {exc}")
        # Non-fatal: use UUID submission_id

    # ── LLM Audit (synchronous) ────────────────────────────────────────────────
    from pm_audit import run_pm_audit
    log.warning("[pm_routes] calling run_pm_audit for thinking_complete")
    audit = {"verdict": "accepted", "score": 0.8, "issues": [], "correction": None}
    try:
        audit = await run_pm_audit("thinking_complete", data)
        log.warning(f"[pm_routes] run_pm_audit returned verdict={audit.get('verdict')}")
    except Exception as exc:
        log.error(f"[pm_routes] run_pm_audit failed: {exc}")
        audit = {"verdict": "accepted", "score": 0.7, "issues": [], "correction": None}

    if audit["verdict"] == "needs_revision":
        return AgentSubmissionResponse(
            submission_id=submission_id,
            agent=body.agent,
            submission_type="thinking_complete",
            status=SubmissionStatus.needs_revision,
            score=audit["score"],
            issues=audit["issues"],
            correction=audit["correction"],
        )

    return AgentSubmissionResponse(
        submission_id=submission_id,
        agent=body.agent,
        submission_type="thinking_complete",
        status=SubmissionStatus.accepted,
        score=audit["score"],
    )


# ── POST /api/v1/pm/decision ──────────────────────────────────────────────────

@router.post(
    "/decision",
    status_code=200,
    summary="Submit PM decision",
    description=(
        "Shani documents her decision: which issue she created and who owns it. "
        "Requires assigned_to to be a known worker agent."
    ),
)
async def submit_pm_decision(body: PMDecisionSubmit) -> AgentSubmissionResponse:
    try:
        return await _submit_pm_decision_impl(body)
    except Exception as exc:
        log.warning(f"[pm_routes] /decision exception: {exc!r}")
        capture_route_exception(
            exc,
            tags={"endpoint": "pm_decision", "agent": getattr(body, "agent", None) or "unknown"},
        )
        raise


async def _submit_pm_decision_impl(body: PMDecisionSubmit) -> AgentSubmissionResponse:
    await _ensure_pm_tables()

    submission_id = str(uuid.uuid4())
    errors: list[str] = []

    # ── Schema validation ──────────────────────────────────────────────────────
    errors.extend(validate_agent(body.agent))
    errors.extend(validate_github_issue_ref(body.github_issue, "github_issue"))
    errors.extend(validate_assignee(body.assigned_to, "assigned_to"))
    errors.extend(validate_nonempty_string(body.rationale, "rationale", min_words=8))

    if not body.planned_actions:
        errors.append("planned_actions must contain at least one concrete action")
    else:
        for i, action in enumerate(body.planned_actions):
            if len(action.strip().split()) < 3:
                errors.append(f"planned_actions[{i}] is too vague — be specific about what will happen")

    if errors:
        return AgentSubmissionResponse(
            submission_id=submission_id,
            agent=body.agent,
            submission_type="decision",
            status=SubmissionStatus.rejected,
            errors=errors,
        )

    # ── Store to DB ────────────────────────────────────────────────────────────
    data = body.model_dump()
    await execute(
        """INSERT INTO pm_updates (agent, update_type, github_issues, assigned_to, decisions, planned_actions)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        body.agent,
        "decision",
        json.dumps([body.github_issue]),
        body.assigned_to,
        json.dumps({"rationale": body.rationale}),
        json.dumps(body.planned_actions),
    )

    row = await fetchrow(
        "SELECT id FROM pm_updates WHERE agent=$1 AND update_type='decision' ORDER BY created_at DESC LIMIT 1",
        body.agent,
    )
    if row:
        submission_id = str(row["id"])

    # ── LLM Audit ─────────────────────────────────────────────────────────────
    from pm_audit import run_pm_audit
    audit = await run_pm_audit("decision", data)

    if audit["verdict"] == "needs_revision":
        return AgentSubmissionResponse(
            submission_id=submission_id,
            agent=body.agent,
            submission_type="decision",
            status=SubmissionStatus.needs_revision,
            score=audit["score"],
            issues=audit["issues"],
            correction=audit["correction"],
        )

    # ── Auto-assign GitHub issue ───────────────────────────────────────────────
    # Map agent names to GitHub usernames
    _AGENT_GH_USER = {
        "rafael": "rafael-ai-dev",
        "dan": "dan-ai-dev",
        "alex": "alexDevNB",
        "itamar": "itamar-ai-dev",
        "shani": "shani-ai-dev",
    }
    gh_assignee = _AGENT_GH_USER.get(body.assigned_to, body.assigned_to)
    issue_number = body.github_issue.lstrip("#")
    try:
        import subprocess
        result = subprocess.run(
            ["gh", "issue", "edit", issue_number, "--add-assignee", gh_assignee],
            capture_output=True, text=True, timeout=15,
            env={**dict(__import__("os").environ), "GH_TOKEN": os.getenv("GITHUB_TOKEN", "")},
        )
        if result.returncode == 0:
            log.warning(f"[pm_routes] Assigned issue #{issue_number} to {gh_assignee}")
        else:
            log.warning(f"[pm_routes] Failed to assign issue #{issue_number}: {result.stderr}")
    except Exception as exc:
        log.warning(f"[pm_routes] Could not assign GitHub issue: {exc}")

    return AgentSubmissionResponse(
        submission_id=submission_id,
        agent=body.agent,
        submission_type="decision",
        status=SubmissionStatus.accepted,
        score=audit["score"],
    )


# ── GET /api/v1/pm/thinking/status ───────────────────────────────────────────

@router.get(
    "/thinking/status",
    status_code=200,
    summary="Check if agent posted thinking_complete in the last 2 hours",
)
async def get_thinking_status(agent: str = "shani") -> dict:
    await _ensure_pm_tables()
    row = await fetchrow(
        """SELECT id FROM pm_updates
           WHERE agent=$1 AND update_type='thinking_complete'
             AND created_at > NOW() - INTERVAL '2 hours'
           ORDER BY created_at DESC LIMIT 1""",
        agent,
    )
    return {"agent": agent, "posted_this_cycle": row is not None}


# ── GET /api/v1/pm/decisions ─────────────────────────────────────────────────

@router.get(
    "/decisions",
    status_code=200,
    summary="Get recent decisions for an agent (for dedup in thinker cycles)",
)
async def get_recent_decisions(agent: str = "shani", limit: int = 5) -> list[dict]:
    await _ensure_pm_tables()
    rows = await fetch(
        """SELECT id, agent, github_issues, assigned_to, decisions, planned_actions, created_at
           FROM pm_updates
           WHERE agent=$1 AND update_type='decision'
           ORDER BY created_at DESC LIMIT $2""",
        agent,
        limit,
    )
    return [
        {
            "id": str(r["id"]),
            "github_issue": (r["github_issues"] or [None])[0] if r["github_issues"] else None,
            "assigned_to": r["assigned_to"],
            "rationale": (r["decisions"] or {}).get("rationale", ""),
            "planned_actions": r["planned_actions"] or [],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


# ── GET /api/v1/pm/goals ──────────────────────────────────────────────────────

@router.get(
    "/goals",
    status_code=200,
    summary="Get all active PM goals",
)
async def get_pm_goals() -> list[dict]:
    await _ensure_pm_tables()
    rows = await fetch(
        "SELECT id, type, title, metric, target_value, current_value, owner, status, updated_at "
        "FROM pm_goals WHERE status='active' ORDER BY id"
    )
    return [dict(r) for r in rows]


# ── GET /api/v1/pm/sprint-objectives ─────────────────────────────────────────

@router.get(
    "/sprint-objectives",
    status_code=200,
    summary="Get all active sprint objectives",
)
async def get_sprint_objectives() -> list[dict]:
    await _ensure_pm_tables()
    rows = await fetch(
        "SELECT id, sprint_name, phase, title, metric, target, current_value, deadline, status, created_at "
        "FROM pm_sprint_objectives WHERE status='active' ORDER BY id"
    )
    return [dict(r) for r in rows]


# ── PATCH /api/v1/pm/sprint-objectives/{id} ───────────────────────────────────

@router.patch(
    "/sprint-objectives/{objective_id}",
    status_code=200,
    summary="Update a sprint objective's current_value and/or status",
)
async def update_sprint_objective(
    objective_id: int,
    update: PMSprintObjectiveUpdate,
) -> dict:
    """
    Update progress on a sprint objective.

    Call this AFTER a feature is deployed and verified live — not at merge time.

    - `current_value`: set to 0 if not started, target if achieved, or
      intermediate value if partially done.
    - `status`: set to 'achieved' when the objective is fully met.
    - `note`: optional context stored in updated_at only (not persisted as a column).
    """
    await _ensure_pm_tables()

    if update.status is not None and update.status not in ("active", "achieved", "missed", "dropped"):
        return JSONResponse(status_code=400, content={"detail": f"Invalid status: {update.status}"})

    set_clauses = ["updated_at = NOW()"]
    params: list = []
    param_idx = 1

    if update.current_value is not None:
        set_clauses.append(f"current_value = ${param_idx}")
        params.append(update.current_value)
        param_idx += 1

    if update.status is not None:
        set_clauses.append(f"status = ${param_idx}")
        params.append(update.status)
        param_idx += 1

    if not params:
        return JSONResponse(status_code=400, content={"detail": "No fields to update"})

    params.append(objective_id)
    query = f"""
        UPDATE pm_sprint_objectives
        SET {', '.join(set_clauses)}
        WHERE id = ${param_idx}
        RETURNING id, sprint_name, title, metric, target, current_value, status, updated_at
    """
    rows = await fetch(query, *params)
    if not rows:
        return JSONResponse(status_code=404, content={"detail": f"Sprint objective {objective_id} not found"})

    return dict(rows[0])


# ── GET /api/v1/pm/thinking ──────────────────────────────────────────────────

@router.get(
    "/thinking",
    status_code=200,
    summary="Retrieve thinking history for an agent",
    response_model=PMThinkingListResponse,
)
async def get_pm_thinking(agent: str = "shani", limit: int = 10) -> PMThinkingListResponse:
    """
    Query accepted thinking submissions for an agent.

    Returns full problem_statement, metrics, reasoning, and alternatives
    from pm_updates where update_type='thinking_complete', ordered by
    created_at DESC, capped at `limit`.
    """
    await _ensure_pm_tables()
    limit = max(1, min(limit, 100))  # clamp to 1-100
    rows = await fetch(
        """SELECT id, agent, current_focus, goals_snapshot, planned_actions, created_at
           FROM pm_updates
           WHERE agent=$1 AND update_type='thinking_complete'
           ORDER BY created_at DESC
           LIMIT $2""",
        agent,
        limit,
    )

    submissions: list[PMThinkingEntry] = []
    for row in rows:
        goals = _json_parse(row["goals_snapshot"])
        actions = _json_parse(row["planned_actions"])
        # github_issues may be stored in decisions JSONB on linked decision rows
        # (not available at thinking time — set to None here)
        submissions.append(
            PMThinkingEntry(
                id=str(row["id"]),
                agent=row["agent"],
                problem_statement=goals.get("problem_statement", row["current_focus"] or ""),
                metrics_affected=[
                    PMMetric(**m) for m in (goals.get("metrics_affected") or [])
                ],
                reasoning=actions.get("reasoning", ""),
                alternatives_rejected=[
                    PMAlternative(**a) for a in (actions.get("alternatives_rejected") or [])
                ],
                created_at=str(row["created_at"]),
                github_issue=None,
            )
        )

    return PMThinkingListResponse(submissions=submissions)


# ── GET /api/v1/pm/decisions ───────────────────────────────────────────────────

@router.get(
    "/decisions",
    status_code=200,
    summary="Retrieve decision history for an agent",
    response_model=PMDecisionListResponse,
)
async def get_pm_decisions(agent: str = "shani", limit: int = 10) -> PMDecisionListResponse:
    """
    Query decisions for an agent.

    Returns github_issue, assigned_to, rationale, and planned_actions
    from pm_updates where update_type='decision', ordered by created_at DESC,
    capped at `limit`.
    """
    await _ensure_pm_tables()
    limit = max(1, min(limit, 100))
    rows = await fetch(
        """SELECT id, agent, github_issues, decisions, planned_actions, assigned_to, created_at
           FROM pm_updates
           WHERE agent=$1 AND update_type='decision'
           ORDER BY created_at DESC
           LIMIT $2""",
        agent,
        limit,
    )

    decisions: list[PMDecisionEntry] = []
    for row in rows:
        github_issues = _json_parse(row["github_issues"])
        decisions_json = _json_parse(row["decisions"])
        planned_acts = _json_parse(row["planned_actions"])
        decisions.append(
            PMDecisionEntry(
                id=str(row["id"]),
                agent=row["agent"],
                github_issue=github_issues[0] if isinstance(github_issues, list) and github_issues else "",
                assigned_to=row["assigned_to"] or "",
                rationale=decisions_json.get("rationale", ""),
                planned_actions=planned_acts if isinstance(planned_acts, list) else [],
                created_at=str(row["created_at"]),
            )
        )

    return PMDecisionListResponse(decisions=decisions)


# ── DEBUG /api/v1/pm/test-insert ─────────────────────────────────────────────

@router.get(
    "/test-insert",
    status_code=200,
    summary="Debug: test DB insert directly",
)
async def test_db_insert() -> dict:
    """Test if we can insert into pm_updates directly."""
    await _ensure_pm_tables()
    try:
        result = await execute(
            """INSERT INTO pm_updates (agent, update_type, current_focus, goals_snapshot, planned_actions)
               VALUES ($1, $2, $3, $4, $5)""",
            "debug-agent",
            "thinking_complete",
            "test focus",
            json.dumps({"test": "data"}),
            json.dumps({"test": "actions"}),
        )
        log.warning(f"[pm_routes] test-insert DB result: {result}")

        row = await fetchrow(
            "SELECT id FROM pm_updates WHERE agent=$1 ORDER BY created_at DESC LIMIT 1",
            "debug-agent",
        )
        log.warning(f"[pm_routes] test-insert fetchrow result: {row}")

        return {"success": True, "db_result": str(result), "row": dict(row) if row else None}
    except Exception as exc:
        log.error(f"[pm_routes] test-insert failed: {exc}")
        return {"success": False, "error": str(exc)}
