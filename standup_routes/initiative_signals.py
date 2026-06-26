# standup_routes/initiative_signals.py
"""StandupOS initiative signal status routes (ongoing-prep aggregator).

Stores per-initiative signal snapshots synthesized every ~2 hours from git,
GitHub, Mattermost and observation sources. Each POST inserts a NEW row
(audit trail — not upsert) so we can trend signal velocity over time.

Tables:
    standup_initiative_signal_status — append-only signal snapshots

See SSOT: docs/SSOTs/STANDUP_OS_SSOT.md § 5 "Initiative Signal Status (v0.11)"
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from standup_db import execute, fetch, fetchrow

logger = logging.getLogger("standup_api.initiative_signals")

router = APIRouter(prefix="", tags=["Initiative Signal Status"])

# ═════════════════════════════════════════════════════════════════════════════
# Auto-migration
# ═════════════════════════════════════════════════════════════════════════════

_signal_status_table_created = False


async def _ensure_signal_status_table() -> None:
    """Create the standup_initiative_signal_status table if it doesn't exist.

    Follows the auto-migration pattern from section_prep2.py /
    initiatives.py — first call creates the table, subsequent calls are
    short-circuited via a module-level flag.

    Note on the FK: the task spec wrote
        FOREIGN KEY (initiative_id) REFERENCES standup_strategic_initiatives(id)
    but in the live schema `standup_strategic_initiatives.id` is SERIAL while
    `initiative_id` is the UUID with UNIQUE. We target the UUID column because
    every other initiative route keys off `initiative_id` (see initiatives2.py).
    """
    global _signal_status_table_created
    if _signal_status_table_created:
        return

    await execute(
        """
        CREATE TABLE IF NOT EXISTS standup_initiative_signal_status (
            id                 SERIAL PRIMARY KEY,
            initiative_id      UUID NOT NULL,
            owner_agent        TEXT NOT NULL,
            computed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            window_hours       INTEGER NOT NULL DEFAULT 2,

            -- Signal counts
            git_commits        INTEGER NOT NULL DEFAULT 0,
            gh_comments        INTEGER NOT NULL DEFAULT 0,
            gh_issues_touched  INTEGER NOT NULL DEFAULT 0,
            mm_messages        INTEGER NOT NULL DEFAULT 0,
            observations       INTEGER NOT NULL DEFAULT 0,

            -- Derived
            total_signals      INTEGER NOT NULL DEFAULT 0,
            has_drift          BOOLEAN NOT NULL DEFAULT false,
            drift_hours        NUMERIC(6,2) DEFAULT 0,
            last_signal_at     TIMESTAMPTZ,

            -- Optional rich data
            git_messages       JSONB DEFAULT '[]',
            metadata           JSONB DEFAULT '{}',

            FOREIGN KEY (initiative_id)
                REFERENCES standup_strategic_initiatives(initiative_id)
                ON DELETE CASCADE
        )
        """
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_signal_status_initiative "
        "ON standup_initiative_signal_status(initiative_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_signal_status_computed "
        "ON standup_initiative_signal_status(computed_at DESC)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_signal_status_drift "
        "ON standup_initiative_signal_status(has_drift) "
        "WHERE has_drift = true"
    )
    _signal_status_table_created = True


# ═════════════════════════════════════════════════════════════════════════════
# Pydantic models (local — kept co-located since they're tightly coupled)
# ═════════════════════════════════════════════════════════════════════════════


class SignalStatusRequest(BaseModel):
    """Payload to submit a new signal status snapshot for an initiative."""

    owner_agent: str = Field(..., min_length=1, description="Agent that owns the initiative")
    window_hours: int = Field(2, ge=1, le=168, description="Window covered by this snapshot")

    git_commits: int = Field(0, ge=0, description="Git commits in the window")
    gh_comments: int = Field(0, ge=0, description="GitHub issue comments in the window")
    gh_issues_touched: int = Field(0, ge=0, description="Distinct GitHub issues touched")
    mm_messages: int = Field(0, ge=0, description="Mattermost messages in the window")
    observations: int = Field(0, ge=0, description="Strategic observations in the window")

    git_messages: list[str] = Field(default_factory=list, description="Commit subjects seen")
    last_signal_at: Optional[datetime] = Field(
        None, description="Timestamp of the most recent signal (any source)"
    )
    metadata: dict[str, Any] = Field(default_factory=dict, description="Free-form extras")

    model_config = {
        "json_schema_extra": {
            "example": {
                "owner_agent": "rafael",
                "window_hours": 2,
                "git_commits": 3,
                "gh_comments": 2,
                "gh_issues_touched": 2,
                "mm_messages": 1,
                "observations": 0,
                "git_messages": [
                    "fix(funnel): deep link bridge",
                    "feat(streak): nudge cron",
                ],
                "last_signal_at": "2026-04-06T11:30:00Z",
                "metadata": {},
            }
        }
    }


class SignalStatusResponse(BaseModel):
    """Serialized signal status row."""

    id: int
    initiative_id: str
    owner_agent: str
    computed_at: datetime
    window_hours: int

    git_commits: int
    gh_comments: int
    gh_issues_touched: int
    mm_messages: int
    observations: int

    total_signals: int
    has_drift: bool
    drift_hours: float
    last_signal_at: Optional[datetime]

    git_messages: list[str]
    metadata: dict[str, Any]


class DriftedInitiative(BaseModel):
    """Summary row for an initiative that has drifted."""

    initiative_id: str
    title: str
    owner_agent: str
    owner_agents: list[str]
    status: str
    priority: str
    drift_hours: float
    last_signal_at: Optional[datetime]
    computed_at: datetime
    total_signals: int


# ═════════════════════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════════════════════

DRIFT_THRESHOLD_HOURS = 24.0


def _compute_drift(last_signal_at: Optional[datetime], now: datetime) -> tuple[bool, float]:
    """Return (has_drift, drift_hours).

    has_drift == true iff last_signal_at is null OR more than 24h old.
    drift_hours is the elapsed hours since last_signal_at (0 if null).
    """
    if last_signal_at is None:
        return True, 0.0

    # Normalize tz — asyncpg returns aware datetimes; request body may send naive.
    if last_signal_at.tzinfo is None:
        last_signal_at = last_signal_at.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    delta = now - last_signal_at
    hours = max(0.0, delta.total_seconds() / 3600.0)
    return (hours >= DRIFT_THRESHOLD_HOURS), round(hours, 2)


def _coerce_jsonb(value: Any, default: Any) -> Any:
    """asyncpg returns JSONB as str in some versions; normalize to python."""
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return default


def _serialize_signal_row(row: dict) -> dict:
    """Convert asyncpg record to a JSON-safe dict matching SignalStatusResponse."""
    return {
        "id": row["id"],
        "initiative_id": str(row["initiative_id"]),
        "owner_agent": row["owner_agent"],
        "computed_at": row["computed_at"],
        "window_hours": row["window_hours"],
        "git_commits": row["git_commits"],
        "gh_comments": row["gh_comments"],
        "gh_issues_touched": row["gh_issues_touched"],
        "mm_messages": row["mm_messages"],
        "observations": row["observations"],
        "total_signals": row["total_signals"],
        "has_drift": row["has_drift"],
        "drift_hours": float(row["drift_hours"]) if row["drift_hours"] is not None else 0.0,
        "last_signal_at": row.get("last_signal_at"),
        "git_messages": _coerce_jsonb(row.get("git_messages"), []),
        "metadata": _coerce_jsonb(row.get("metadata"), {}),
    }


async def _initiative_exists(initiative_id: str) -> Optional[dict]:
    """Return the initiative row if the UUID matches, else None."""
    try:
        row = await fetchrow(
            "SELECT initiative_id, title, owner_agents, status, priority "
            "FROM standup_strategic_initiatives WHERE initiative_id = $1::uuid",
            initiative_id,
        )
    except Exception as exc:  # malformed UUID, etc.
        logger.warning("initiative lookup failed for %s: %s", initiative_id, exc)
        return None
    return row


# ═════════════════════════════════════════════════════════════════════════════
# Routes
# ═════════════════════════════════════════════════════════════════════════════


@router.post(
    "/api/v1/initiatives/{initiative_id}/signal-status",
    tags=["Initiative Signal Status"],
    status_code=201,
    summary="Submit a signal status snapshot",
    description=(
        "Append a new signal-status snapshot for an initiative. "
        "total_signals, has_drift and drift_hours are auto-computed server-side."
    ),
    response_model=SignalStatusResponse,
)
async def submit_signal_status(
    body: SignalStatusRequest,
    initiative_id: str = Path(..., description="Initiative UUID"),
):
    await _ensure_signal_status_table()

    initiative = await _initiative_exists(initiative_id)
    if not initiative:
        raise HTTPException(status_code=404, detail=f"Initiative {initiative_id} not found")

    total_signals = (
        body.git_commits
        + body.gh_comments
        + body.gh_issues_touched
        + body.mm_messages
        + body.observations
    )
    now = datetime.now(timezone.utc)
    has_drift, drift_hours = _compute_drift(body.last_signal_at, now)

    row = await fetchrow(
        """
        INSERT INTO standup_initiative_signal_status (
            initiative_id, owner_agent, window_hours,
            git_commits, gh_comments, gh_issues_touched, mm_messages, observations,
            total_signals, has_drift, drift_hours, last_signal_at,
            git_messages, metadata
        )
        VALUES (
            $1::uuid, $2, $3,
            $4, $5, $6, $7, $8,
            $9, $10, $11, $12,
            $13::jsonb, $14::jsonb
        )
        RETURNING *
        """,
        initiative_id,
        body.owner_agent,
        body.window_hours,
        body.git_commits,
        body.gh_comments,
        body.gh_issues_touched,
        body.mm_messages,
        body.observations,
        total_signals,
        has_drift,
        drift_hours,
        body.last_signal_at,
        json.dumps(body.git_messages),
        json.dumps(body.metadata),
    )
    return _serialize_signal_row(row)


@router.get(
    "/api/v1/initiatives/signal-status/all",
    tags=["Initiative Signal Status"],
    summary="Latest signal status for all active initiatives",
    description=(
        "Returns the most recent signal status row per initiative, joined with "
        "initiative metadata. Use ?has_drift=true to restrict to drifted initiatives."
    ),
)
async def all_latest_signal_status(
    has_drift: Optional[bool] = Query(
        None, description="If true, only return initiatives with has_drift=true in their latest snapshot"
    ),
):
    await _ensure_signal_status_table()

    # DISTINCT ON picks the most recent row per initiative.
    base_sql = """
        SELECT DISTINCT ON (s.initiative_id)
            s.*,
            i.title        AS initiative_title,
            i.owner_agents AS initiative_owner_agents,
            i.status       AS initiative_status,
            i.priority     AS initiative_priority
        FROM standup_initiative_signal_status s
        JOIN standup_strategic_initiatives i
          ON i.initiative_id = s.initiative_id
        WHERE i.status NOT IN ('completed', 'deferred')
        ORDER BY s.initiative_id, s.computed_at DESC
    """

    rows = await fetch(base_sql)

    items = []
    for r in rows:
        if has_drift is True and not r["has_drift"]:
            continue
        if has_drift is False and r["has_drift"]:
            continue
        snapshot = _serialize_signal_row(r)
        snapshot["initiative_title"] = r["initiative_title"]
        snapshot["initiative_owner_agents"] = list(r["initiative_owner_agents"] or [])
        snapshot["initiative_status"] = r["initiative_status"]
        snapshot["initiative_priority"] = r["initiative_priority"]
        items.append(snapshot)

    return {"items": items, "total": len(items)}


@router.get(
    "/api/v1/initiatives/signal-status/drift",
    tags=["Initiative Signal Status"],
    summary="Drifted initiatives",
    description=(
        "Initiatives whose latest signal snapshot has has_drift=true AND "
        f"drift_hours >= {int(DRIFT_THRESHOLD_HOURS)}. Includes initiative title and owner."
    ),
    response_model=list[DriftedInitiative],
)
async def drifted_initiatives():
    await _ensure_signal_status_table()

    rows = await fetch(
        """
        SELECT DISTINCT ON (s.initiative_id)
            s.initiative_id,
            s.owner_agent,
            s.drift_hours,
            s.last_signal_at,
            s.computed_at,
            s.total_signals,
            s.has_drift,
            i.title,
            i.owner_agents,
            i.status,
            i.priority
        FROM standup_initiative_signal_status s
        JOIN standup_strategic_initiatives i
          ON i.initiative_id = s.initiative_id
        WHERE i.status NOT IN ('completed', 'deferred')
        ORDER BY s.initiative_id, s.computed_at DESC
        """
    )

    drifted: list[dict] = []
    for r in rows:
        if not r["has_drift"]:
            continue
        drift_h = float(r["drift_hours"] or 0.0)
        if drift_h < DRIFT_THRESHOLD_HOURS:
            continue
        drifted.append(
            {
                "initiative_id": str(r["initiative_id"]),
                "title": r["title"],
                "owner_agent": r["owner_agent"],
                "owner_agents": list(r["owner_agents"] or []),
                "status": r["status"],
                "priority": r["priority"],
                "drift_hours": drift_h,
                "last_signal_at": r["last_signal_at"],
                "computed_at": r["computed_at"],
                "total_signals": r["total_signals"],
            }
        )

    # Sort worst-drifted first
    drifted.sort(key=lambda x: x["drift_hours"], reverse=True)
    return drifted


# NOTE: The single-initiative GET must come AFTER the more specific
# /signal-status/all and /signal-status/drift routes above so FastAPI does
# not swallow "all"/"drift" as an initiative_id path parameter.
@router.get(
    "/api/v1/initiatives/{initiative_id}/signal-status",
    tags=["Initiative Signal Status"],
    summary="Latest signal status for one initiative",
    description=(
        "Returns the most recent signal-status snapshot for the given initiative. "
        "Pass ?history=true to return the last 20 snapshots instead."
    ),
)
async def get_signal_status(
    initiative_id: str = Path(..., description="Initiative UUID"),
    history: bool = Query(False, description="If true, return the last 20 snapshots"),
):
    await _ensure_signal_status_table()

    initiative = await _initiative_exists(initiative_id)
    if not initiative:
        raise HTTPException(status_code=404, detail=f"Initiative {initiative_id} not found")

    if history:
        rows = await fetch(
            """
            SELECT * FROM standup_initiative_signal_status
            WHERE initiative_id = $1::uuid
            ORDER BY computed_at DESC
            LIMIT 20
            """,
            initiative_id,
        )
        return {
            "initiative_id": initiative_id,
            "items": [_serialize_signal_row(r) for r in rows],
            "total": len(rows),
        }

    row = await fetchrow(
        """
        SELECT * FROM standup_initiative_signal_status
        WHERE initiative_id = $1::uuid
        ORDER BY computed_at DESC
        LIMIT 1
        """,
        initiative_id,
    )
    if not row:
        raise HTTPException(
            status_code=404,
            detail=f"No signal status recorded yet for initiative {initiative_id}",
        )
    return _serialize_signal_row(row)
