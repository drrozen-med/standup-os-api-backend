"""
12-Hour Goal Loop — the executive cognition layer for StandupOS agents.

Every agent has AT MOST one active 12h goal. The goal links to a named metric.
Every 90 min, `companion-context-injection.sh` pulls the active goal via
`GET /api/v1/goals-12h/active?agent={name}` and injects it into the agent's
tmux session.

The Pydantic validators below ARE the Direction-A "brake":
- goal >= 30 chars and contains a number or date token
- rationale >= 80 chars
- metric_key must exist in metric_queries
- success_threshold must differ from current metric value (can't set a goal
  you've already hit)
- deadline must be 6h–24h in the future

SSOT: .claude/skills/twelve-hour-goals/SKILL.md
Spec: the sync-meeting report + 4 options + pick + inject loop
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Optional
import re

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from standup_db import fetch, fetchrow, execute

router = APIRouter(tags=["12h Goals"])


# ============================================================================
# Pydantic Models — THE BRAKE
# ============================================================================


class MetricQueryCreate(BaseModel):
    metric_key: str = Field(..., min_length=3, max_length=100)
    description: str = Field(..., min_length=10)
    query_type: Literal["sql", "posthog", "http"]
    query_body: str = Field(..., min_length=5)
    target_service: Optional[str] = None
    unit: Optional[str] = Field(None, max_length=20)
    direction: Literal["up", "down"]

    @field_validator("metric_key")
    @classmethod
    def check_key_format(cls, v: str) -> str:
        if not re.match(r"^[a-z][a-z0-9_]{2,99}$", v):
            raise ValueError(
                "metric_key must be snake_case, 3-100 chars, start with lowercase letter"
            )
        return v


class GoalCreate(BaseModel):
    """The brake lives here. Reject weak goals at schema level."""

    agent: str = Field(..., min_length=2, max_length=50)
    goal: str = Field(..., min_length=30, max_length=500)
    metric_key: str = Field(..., min_length=3, max_length=100)
    success_threshold: float
    deadline: datetime
    rationale: str = Field(..., min_length=80, max_length=2000)
    sync_id: Optional[str] = Field(None, max_length=100)

    @field_validator("goal")
    @classmethod
    def goal_must_have_number_or_date(cls, v: str) -> str:
        # A real goal mentions a number, percent, or deadline hint
        if not re.search(r"\d", v):
            raise ValueError(
                "goal too vague — must include at least one number "
                "(a percent, count, threshold, or time marker)"
            )
        return v

    @field_validator("rationale")
    @classmethod
    def rationale_must_justify_over_alternatives(cls, v: str) -> str:
        # Real rationale contrasts this pick vs alternatives or cites evidence
        lower = v.lower()
        has_contrast = any(
            marker in lower
            for marker in ["because", "vs ", "versus", "beats", "over", "instead", "rather", "compared"]
        )
        has_evidence = any(
            marker in lower
            for marker in ["data", "cohort", "trend", "last week", "yesterday", "posthog", "metric", "observed", "commit", "pr ", "issue #"]
        )
        if not (has_contrast or has_evidence):
            raise ValueError(
                "rationale must either (a) contrast this pick against alternatives "
                "('beats X', 'over Y', 'because...') or (b) cite evidence "
                "('data from', 'last week's trend', 'commit', 'issue #'). "
                "Generic rationales are rejected."
            )
        return v

    @field_validator("deadline")
    @classmethod
    def deadline_is_in_valid_window(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta = v - now
        if delta < timedelta(hours=6):
            raise ValueError(
                f"deadline must be at least 6h in the future (got {delta.total_seconds() / 3600:.1f}h)"
            )
        if delta > timedelta(hours=24):
            raise ValueError(
                f"deadline must be within 24h (got {delta.total_seconds() / 3600:.1f}h). "
                "If you need more than 24h, this is a Strategic Initiative, not a 12h goal."
            )
        return v


class GoalClose(BaseModel):
    status: Literal["completed", "missed", "cancelled"]
    closed_at: Optional[datetime] = None


class MetricSnapshotCreate(BaseModel):
    """Written by the cron job every ~5 min for each registered metric."""

    value: Optional[float] = None  # NULL when query fails
    error: Optional[str] = Field(None, max_length=1000)

    @model_validator(mode="after")
    def value_or_error_required(self) -> "MetricSnapshotCreate":
        if self.value is None and not self.error:
            raise ValueError("must provide either value or error")
        return self


# ============================================================================
# Helpers
# ============================================================================


async def _get_latest_metric_value(metric_key: str) -> Optional[float]:
    row = await fetchrow(
        """SELECT value FROM metric_snapshots
           WHERE metric_key = $1 AND error IS NULL
           ORDER BY computed_at DESC LIMIT 1""",
        metric_key,
    )
    return float(row["value"]) if row else None


async def _assert_metric_exists(metric_key: str) -> dict:
    row = await fetchrow(
        "SELECT * FROM metric_queries WHERE metric_key = $1", metric_key
    )
    if not row:
        raise HTTPException(
            status_code=422,
            detail=(
                f"metric_key '{metric_key}' not in registry. "
                "Register it first with POST /api/v1/metric-queries, "
                "or pick from GET /api/v1/metric-queries."
            ),
        )
    return row


def _serialize_goal(row: dict, metric: Optional[dict] = None, current_value: Optional[float] = None) -> dict:
    deadline = row["deadline"]
    now = datetime.now(timezone.utc)
    time_remaining_hours = None
    if deadline and row["status"] == "active":
        delta = deadline - now
        time_remaining_hours = round(delta.total_seconds() / 3600, 2)

    baseline = float(row["baseline_value"]) if row.get("baseline_value") is not None else None
    threshold = float(row["success_threshold"])
    progress_pct = None
    if current_value is not None and baseline is not None and threshold != baseline:
        progress_pct = round(100.0 * (current_value - baseline) / (threshold - baseline), 1)

    out = {
        "id": row["id"],
        "agent": row["agent"],
        "goal": row["goal"],
        "metric_key": row["metric_key"],
        "baseline_value": baseline,
        "success_threshold": threshold,
        "current_value": current_value,
        "progress_pct": progress_pct,
        "deadline": deadline.isoformat() if deadline else None,
        "time_remaining_hours": time_remaining_hours,
        "rationale": row["rationale"],
        "sync_id": row.get("sync_id"),
        "status": row["status"],
        "final_value": float(row["final_value"]) if row.get("final_value") is not None else None,
        "closed_at": row["closed_at"].isoformat() if row.get("closed_at") else None,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }
    if metric:
        out["metric"] = {
            "key": metric["metric_key"],
            "description": metric["description"],
            "unit": metric.get("unit"),
            "direction": metric["direction"],
        }
    return out


# ============================================================================
# metric_queries endpoints
# ============================================================================


@router.post("/api/v1/metric-queries", status_code=201, summary="Register a metric")
async def register_metric(body: MetricQueryCreate):
    existing = await fetchrow(
        "SELECT metric_key FROM metric_queries WHERE metric_key = $1", body.metric_key
    )
    if existing:
        raise HTTPException(
            status_code=409, detail=f"metric_key '{body.metric_key}' already registered"
        )

    row = await fetchrow(
        """INSERT INTO metric_queries
             (metric_key, description, query_type, query_body, target_service, unit, direction)
           VALUES ($1, $2, $3, $4, $5, $6, $7)
           RETURNING *""",
        body.metric_key,
        body.description,
        body.query_type,
        body.query_body,
        body.target_service,
        body.unit,
        body.direction,
    )
    return dict(row)


@router.get("/api/v1/metric-queries", summary="List registered metrics")
async def list_metrics():
    rows = await fetch("SELECT * FROM metric_queries ORDER BY metric_key")
    return {"items": [dict(r) for r in rows]}


@router.get("/api/v1/metric-queries/{metric_key}", summary="Get metric by key")
async def get_metric(metric_key: str):
    row = await _assert_metric_exists(metric_key)
    return dict(row)


@router.post(
    "/api/v1/metric-queries/{metric_key}/snapshot",
    status_code=201,
    summary="Write a snapshot (cron-internal)",
)
async def write_snapshot(metric_key: str, body: MetricSnapshotCreate):
    """Called by the compute-metric-snapshots cron every ~5 min."""
    await _assert_metric_exists(metric_key)
    row = await fetchrow(
        """INSERT INTO metric_snapshots (metric_key, value, error)
           VALUES ($1, $2, $3) RETURNING *""",
        metric_key,
        body.value,
        body.error,
    )
    return {
        "id": row["id"],
        "metric_key": row["metric_key"],
        "value": float(row["value"]) if row["value"] is not None else None,
        "computed_at": row["computed_at"].isoformat(),
        "error": row["error"],
    }


@router.get(
    "/api/v1/metric-queries/{metric_key}/value",
    summary="Current (cached) value for a metric",
)
async def get_metric_value(metric_key: str):
    metric = await _assert_metric_exists(metric_key)
    latest = await fetchrow(
        """SELECT value, computed_at, error FROM metric_snapshots
           WHERE metric_key = $1 ORDER BY computed_at DESC LIMIT 1""",
        metric_key,
    )
    if latest is None:
        return {
            "metric_key": metric_key,
            "value": None,
            "computed_at": None,
            "error": "no snapshot yet — wait for the next cron cycle (<5 min)",
            "unit": metric.get("unit"),
        }
    return {
        "metric_key": metric_key,
        "value": float(latest["value"]) if latest["value"] is not None else None,
        "computed_at": latest["computed_at"].isoformat() if latest["computed_at"] else None,
        "error": latest["error"],
        "unit": metric.get("unit"),
    }


# ============================================================================
# agent_goals_12h endpoints
# ============================================================================


@router.post("/api/v1/goals-12h", status_code=201, summary="Create a 12h goal")
async def create_goal(body: GoalCreate):
    metric = await _assert_metric_exists(body.metric_key)
    current_value = await _get_latest_metric_value(body.metric_key)

    # Additional guard: can't set a goal you've already hit
    if current_value is not None:
        direction = metric["direction"]
        if direction == "up" and body.success_threshold <= current_value:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"threshold {body.success_threshold} ≤ current value {current_value} "
                    f"for direction=up metric. Raise the bar."
                ),
            )
        if direction == "down" and body.success_threshold >= current_value:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"threshold {body.success_threshold} ≥ current value {current_value} "
                    f"for direction=down metric. Lower the bar."
                ),
            )

    # Enforce: one active goal per agent
    active = await fetchrow(
        "SELECT id, goal FROM agent_goals_12h WHERE agent = $1 AND status = 'active'",
        body.agent,
    )
    if active:
        raise HTTPException(
            status_code=409,
            detail=(
                f"agent '{body.agent}' already has an active goal (id={active['id']}). "
                f"Close it first with PATCH /api/v1/goals-12h/{active['id']}, then create a new one."
            ),
        )

    row = await fetchrow(
        """INSERT INTO agent_goals_12h
             (agent, goal, metric_key, baseline_value, success_threshold,
              deadline, rationale, sync_id)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
           RETURNING *""",
        body.agent,
        body.goal,
        body.metric_key,
        current_value,  # baseline captured at creation
        body.success_threshold,
        body.deadline,
        body.rationale,
        body.sync_id,
    )
    return _serialize_goal(dict(row), metric=metric, current_value=current_value)


@router.get("/api/v1/goals-12h/active", summary="Get active goal(s)")
async def get_active_goal(agent: Optional[str] = Query(None)):
    """
    If `agent` given: returns single goal dict or null.
    If not given: returns list of all active goals across all agents.
    """
    if agent:
        row = await fetchrow(
            "SELECT * FROM agent_goals_12h WHERE agent = $1 AND status = 'active'",
            agent,
        )
        if not row:
            return None
        metric = await fetchrow(
            "SELECT * FROM metric_queries WHERE metric_key = $1", row["metric_key"]
        )
        current = await _get_latest_metric_value(row["metric_key"])
        return _serialize_goal(dict(row), metric=dict(metric) if metric else None, current_value=current)

    # All agents
    rows = await fetch(
        "SELECT * FROM agent_goals_12h WHERE status = 'active' ORDER BY deadline"
    )
    out = []
    for r in rows:
        metric = await fetchrow(
            "SELECT * FROM metric_queries WHERE metric_key = $1", r["metric_key"]
        )
        current = await _get_latest_metric_value(r["metric_key"])
        out.append(_serialize_goal(dict(r), metric=dict(metric) if metric else None, current_value=current))
    return out


@router.patch("/api/v1/goals-12h/{goal_id}", summary="Close a goal")
async def close_goal(goal_id: int, body: GoalClose):
    existing = await fetchrow(
        "SELECT * FROM agent_goals_12h WHERE id = $1", goal_id
    )
    if not existing:
        raise HTTPException(status_code=404, detail=f"goal {goal_id} not found")
    if existing["status"] != "active":
        raise HTTPException(
            status_code=409,
            detail=f"goal {goal_id} already closed with status '{existing['status']}'",
        )

    closed_at = body.closed_at or datetime.now(timezone.utc)
    final_value = await _get_latest_metric_value(existing["metric_key"])

    row = await fetchrow(
        """UPDATE agent_goals_12h
              SET status = $1, closed_at = $2, final_value = $3
            WHERE id = $4
            RETURNING *""",
        body.status,
        closed_at,
        final_value,
        goal_id,
    )
    metric = await fetchrow(
        "SELECT * FROM metric_queries WHERE metric_key = $1", row["metric_key"]
    )
    return _serialize_goal(dict(row), metric=dict(metric) if metric else None, current_value=final_value)


@router.get("/api/v1/goals-12h/{goal_id}", summary="Get goal by id")
async def get_goal(goal_id: int):
    row = await fetchrow("SELECT * FROM agent_goals_12h WHERE id = $1", goal_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"goal {goal_id} not found")
    metric = await fetchrow(
        "SELECT * FROM metric_queries WHERE metric_key = $1", row["metric_key"]
    )
    current = await _get_latest_metric_value(row["metric_key"])
    return _serialize_goal(dict(row), metric=dict(metric) if metric else None, current_value=current)


@router.get("/api/v1/goals-12h", summary="List goals (history)")
async def list_goals(
    agent: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
):
    conditions = []
    args: list[Any] = []
    idx = 1
    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1
    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""SELECT * FROM agent_goals_12h {where}
              ORDER BY created_at DESC LIMIT {limit}"""
    rows = await fetch(sql, *args)
    return {"items": [dict(r) for r in rows]}
