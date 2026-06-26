# standup_routes/protocol_observations.py
"""StandupOS protocol_observations routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY
from standup_models import ProtocolEntry


router = APIRouter(prefix="", tags=["Protocol Observations"])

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


@router.post(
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


@router.get(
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


@router.post(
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


@router.get(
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


@router.patch(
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


