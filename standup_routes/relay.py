"""
Async Thinking-Gate Relay — replaces synchronous meeting system.

Endpoints:
    POST /api/v1/pm/relay            — Agent A requests input from Agent B
    GET  /api/v1/pm/relay/pending    — Agent B fetches pending relays
    POST /api/v1/pm/relay/{id}/respond — Agent B responds to a relay
    GET  /api/v1/pm/relay/digest     — Daily decision digest

Pattern:
    Agent A hits decision point → POST /relay → Agent B picks up on next cycle →
    responds via /relay/{id}/respond → result persisted to JSONL + DB.

Replaces: run-meeting.sh (Mattermost chat threads, unstructured prose).
See: #1473
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from standup_db import execute, fetch, fetchrow

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/pm/relay", tags=["Async Relay"])

TZ_TLV = timezone(timedelta(hours=3))
_decisions_env = os.environ.get("DECISIONS_DIR")
if _decisions_env:
    DECISIONS_DIR = Path(_decisions_env)
else:
    try:
        DECISIONS_DIR = Path(__file__).resolve().parents[3] / "apps" / "standup-os" / "decisions"
    except IndexError:
        DECISIONS_DIR = Path("/tmp/decisions")

_TABLE_READY = False

KNOWN_AGENTS = frozenset({"rafael", "shani", "alex", "dan", "itamar", "david"})


async def _ensure_relay_table():
    global _TABLE_READY
    if _TABLE_READY:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS pm_relays (
            id              TEXT         PRIMARY KEY,
            from_agent      TEXT         NOT NULL,
            to_agent        TEXT         NOT NULL,
            decision_context TEXT        NOT NULL,
            question        TEXT         NOT NULL,
            deadline_at     TIMESTAMPTZ  NOT NULL,
            status          TEXT         NOT NULL DEFAULT 'pending'
                                         CHECK (status IN ('pending','responded','expired')),
            response        JSONB,
            created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            responded_at    TIMESTAMPTZ
        )
    """)
    _TABLE_READY = True


# ── POST /api/v1/pm/relay ───────────────────────────────────────────────────

@router.post(
    "",
    status_code=201,
    summary="Create a relay request from Agent A to Agent B",
)
async def create_relay(
    from_agent: str,
    to_agent: str,
    decision_context: str,
    question: str,
    deadline_minutes: int = 60,
) -> dict:
    await _ensure_relay_table()

    errors: list[str] = []
    if from_agent not in KNOWN_AGENTS:
        errors.append(f"from_agent '{from_agent}' not recognized")
    if to_agent not in KNOWN_AGENTS:
        errors.append(f"to_agent '{to_agent}' not recognized")
    if from_agent == to_agent:
        errors.append("from_agent and to_agent must differ")
    if len(decision_context.split()) < 5:
        errors.append("decision_context too short — need at least 5 words")
    if len(question.split()) < 3:
        errors.append("question too short — need at least 3 words")
    if deadline_minutes < 5 or deadline_minutes > 1440:
        errors.append("deadline_minutes must be 5–1440")

    if errors:
        return JSONResponse(status_code=422, content={"errors": errors})

    relay_id = str(uuid.uuid4())[:12]
    deadline_at = datetime.now(timezone.utc) + timedelta(minutes=deadline_minutes)

    await execute(
        """INSERT INTO pm_relays (id, from_agent, to_agent, decision_context, question, deadline_at)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        relay_id, from_agent, to_agent, decision_context, question, deadline_at,
    )

    log.warning(f"[relay] {from_agent} → {to_agent}: relay {relay_id} (deadline {deadline_minutes}m)")

    return {
        "relay_id": relay_id,
        "from_agent": from_agent,
        "to_agent": to_agent,
        "deadline_at": deadline_at.isoformat(),
        "status": "pending",
    }


# ── GET /api/v1/pm/relay/pending ────────────────────────────────────────────

@router.get(
    "/pending",
    status_code=200,
    summary="Get pending relays for an agent",
)
async def get_pending_relays(agent: str = Query(..., description="Agent slug")) -> list[dict]:
    await _ensure_relay_table()

    rows = await fetch(
        """SELECT id, from_agent, to_agent, decision_context, question, deadline_at, created_at
           FROM pm_relays
           WHERE to_agent = $1 AND status = 'pending' AND deadline_at > NOW()
           ORDER BY created_at ASC""",
        agent,
    )
    return rows


# ── POST /api/v1/pm/relay/{relay_id}/respond ────────────────────────────────

@router.post(
    "/{relay_id}/respond",
    status_code=200,
    summary="Respond to a pending relay",
)
async def respond_to_relay(
    relay_id: str,
    agent: str,
    problem_statement: str,
    reasoning: str,
    recommendation: str,
) -> dict:
    await _ensure_relay_table()

    row = await fetchrow(
        "SELECT * FROM pm_relays WHERE id = $1", relay_id,
    )
    if not row:
        return JSONResponse(status_code=404, content={"error": f"Relay {relay_id} not found"})
    if row["status"] != "pending":
        return JSONResponse(status_code=409, content={"error": f"Relay {relay_id} already {row['status']}"})
    if row["to_agent"] != agent:
        return JSONResponse(status_code=403, content={"error": f"Relay {relay_id} is for {row['to_agent']}, not {agent}"})

    errors: list[str] = []
    if len(reasoning.split()) < 5:
        errors.append("reasoning too short — need at least 5 words")
    if len(recommendation.split()) < 3:
        errors.append("recommendation too short — need at least 3 words")
    if errors:
        return JSONResponse(status_code=422, content={"errors": errors})

    response_data = {
        "problem_statement": problem_statement,
        "reasoning": reasoning,
        "recommendation": recommendation,
        "responded_by": agent,
        "responded_at": datetime.now(timezone.utc).isoformat(),
    }

    await execute(
        """UPDATE pm_relays SET status = 'responded', response = $1, responded_at = NOW()
           WHERE id = $2""",
        json.dumps(response_data), relay_id,
    )

    # Persist to JSONL decision log
    _persist_decision(row, response_data)

    log.warning(f"[relay] {agent} responded to relay {relay_id} from {row['from_agent']}")

    return {
        "relay_id": relay_id,
        "status": "responded",
        "response": response_data,
    }


def _persist_decision(relay: dict, response: dict):
    """Append decision to daily JSONL file."""
    DECISIONS_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now(TZ_TLV).strftime("%Y-%m-%d")
    path = DECISIONS_DIR / f"{today}.jsonl"

    entry = {
        "relay_id": relay["id"],
        "from_agent": relay["from_agent"],
        "to_agent": relay["to_agent"],
        "question": relay["question"],
        "context": relay["decision_context"][:200],
        "recommendation": response["recommendation"],
        "reasoning": response["reasoning"],
        "timestamp": response["responded_at"],
    }

    with open(path, "a") as f:
        f.write(json.dumps(entry, default=str) + "\n")

    log.warning(f"[relay] Decision persisted to {path}")


# ── GET /api/v1/pm/relay/digest ─────────────────────────────────────────────

@router.get(
    "/digest",
    status_code=200,
    summary="Daily decision digest — all responded relays for today",
)
async def get_daily_digest(date: str = Query(None, description="YYYY-MM-DD, defaults to today TLV")) -> dict:
    await _ensure_relay_table()

    if not date:
        date = datetime.now(TZ_TLV).strftime("%Y-%m-%d")

    rows = await fetch(
        """SELECT id, from_agent, to_agent, question, response, created_at, responded_at
           FROM pm_relays
           WHERE status = 'responded'
             AND responded_at::date = $1::date
           ORDER BY responded_at ASC""",
        date,
    )

    # Also check JSONL file
    jsonl_path = DECISIONS_DIR / f"{date}.jsonl"
    jsonl_count = 0
    if jsonl_path.exists():
        jsonl_count = sum(1 for _ in open(jsonl_path))

    return {
        "date": date,
        "decisions_count": len(rows),
        "jsonl_entries": jsonl_count,
        "decisions": rows,
    }


# ── Expiry (called by cron or startup) ──────────────────────────────────────

@router.post(
    "/expire-stale",
    status_code=200,
    summary="Mark expired relays (past deadline, still pending)",
)
async def expire_stale_relays() -> dict:
    await _ensure_relay_table()

    result = await execute(
        """UPDATE pm_relays SET status = 'expired'
           WHERE status = 'pending' AND deadline_at < NOW()"""
    )
    count = int(result.split()[-1]) if result else 0
    if count:
        log.warning(f"[relay] Expired {count} stale relays")
    return {"expired": count}
