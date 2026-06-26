# standup_routes/attendance.py
"""StandupOS attendance confirmation routes."""

from fastapi import APIRouter, Path, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime

from standup_db import fetch, fetchrow, execute


router = APIRouter(prefix="", tags=["Attendance"])


async def _ensure_attendance_table():
    """Create standup_sprint_attendance table if it doesn't exist."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_sprint_attendance (
            id          SERIAL PRIMARY KEY,
            sprint_id   TEXT NOT NULL,
            agent       TEXT NOT NULL,
            confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            method      TEXT NOT NULL DEFAULT 'api'
                           CHECK (method IN ('api', 'mm', 'tmux')),
            status      TEXT NOT NULL DEFAULT 'confirmed'
                           CHECK (status IN ('confirmed', 'no_response', 'excluded')),
            UNIQUE(sprint_id, agent)
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_attendance_sprint ON standup_sprint_attendance(sprint_id)"
    )


class AttendanceConfirmRequest(BaseModel):
    method: str = "api"  # 'api' | 'mm' | 'tmux'


class AttendanceRecord(BaseModel):
    agent: str
    status: str
    confirmed_at: Optional[str]
    method: str


@router.post(
    "/api/v1/sprints/{sprint_id}/attendance/{agent}",
    tags=["Attendance"],
    status_code=200,
    summary="Confirm attendance for a sprint",
    description="Agent (or orchestrator on behalf of agent) confirms they are present and ready for the sprint.",
)
async def confirm_attendance(
    sprint_id: str = Path(..., description="Sprint ID"),
    agent: str = Path(..., description="Agent name"),
    body: Optional[AttendanceConfirmRequest] = None,
):
    await _ensure_attendance_table()

    method = body.method if body else "api"

    row = await fetchrow(
        """INSERT INTO standup_sprint_attendance (sprint_id, agent, status, method, confirmed_at)
           VALUES ($1, $2, 'confirmed', $3, NOW())
           ON CONFLICT (sprint_id, agent) DO UPDATE SET
             status = 'confirmed', confirmed_at = NOW(), method = EXCLUDED.method
           RETURNING *""",
        sprint_id,
        agent,
        method,
    )

    return {
        "sprint_id": sprint_id,
        "agent": agent,
        "status": "confirmed",
        "confirmed_at": row["confirmed_at"].isoformat() if row["confirmed_at"] else None,
        "method": row["method"],
    }


@router.get(
    "/api/v1/sprints/{sprint_id}/attendance",
    tags=["Attendance"],
    summary="Get attendance records for a sprint",
    description="Returns all attendance confirmations for a sprint.",
)
async def get_attendance(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_attendance_table()

    rows = await fetch(
        "SELECT agent, status, confirmed_at, method FROM standup_sprint_attendance WHERE sprint_id = $1 ORDER BY agent",
        sprint_id,
    )
    return {
        "sprint_id": sprint_id,
        "attendance": [
            {
                "agent": r["agent"],
                "status": r["status"],
                "confirmed_at": r["confirmed_at"].isoformat() if r["confirmed_at"] else None,
                "method": r["method"],
            }
            for r in rows
        ],
        "total": len(rows),
    }


@router.post(
    "/api/v1/sprints/{sprint_id}/attendance/{agent}/exclude",
    tags=["Attendance"],
    status_code=200,
    summary="Exclude an agent from the sprint",
    description="Mark an agent as excluded (did not confirm attendance in time).",
)
async def exclude_agent(
    sprint_id: str = Path(..., description="Sprint ID"),
    agent: str = Path(..., description="Agent name"),
):
    await _ensure_attendance_table()

    row = await fetchrow(
        """INSERT INTO standup_sprint_attendance (sprint_id, agent, status, method, confirmed_at)
           VALUES ($1, $2, 'excluded', 'none', NOW())
           ON CONFLICT (sprint_id, agent) DO UPDATE SET status = 'excluded'
           RETURNING *""",
        sprint_id,
        agent,
    )
    return {
        "sprint_id": sprint_id,
        "agent": agent,
        "status": "excluded",
        "confirmed_at": row["confirmed_at"].isoformat() if row["confirmed_at"] else None,
    }
