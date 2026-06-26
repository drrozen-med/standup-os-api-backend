# standup_routes/scheduler_decisions.py
"""StandupOS scheduler_decisions routes."""

from fastapi import APIRouter, Path, Query, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
import json, logging, uuid
from datetime import datetime

from standup_db import pool, fetch, fetchrow, execute, AGENT_DISPLAY


router = APIRouter(prefix="", tags=["Scheduler Decisions"])

# ═════════════════════════════════════════════════════════════════════════════

scheduler_started = False


@router.get("/v1/scheduler/health", tags=["Scheduler"])
async def scheduler_health():
    """Check if the meeting scheduler is running."""
    return {
        "scheduler_running": scheduler_started,
        "service": "morning-meeting-service",
    }


class ScheduleMeetingRequest(BaseModel):
    meeting_id: str
    cron_expression: str | None = None
    scheduled_time: str | None = None
    participants: list[str] = []
    specialists: list[str] = []
    meeting_config: dict = {}


@router.post("/v1/schedule", tags=["Scheduler"], status_code=201)
async def schedule_meeting(request: ScheduleMeetingRequest):
    """
    Schedule a meeting. Cloud Scheduler calls this endpoint at the configured cron time.

    For now: stores the schedule in DB. Full APScheduler integration pending.
    """
    scheduled_dt = None
    if request.scheduled_time:
        scheduled_dt = datetime.fromisoformat(request.scheduled_time.replace("Z", "+00:00"))

    await execute(
        """INSERT INTO standup_scheduled_meetings
           (meeting_id, cron_expression, scheduled_time, participants, specialists, meeting_config, status)
           VALUES ($1, $2, $3, $4, $5, $6, 'scheduled')
           ON CONFLICT (meeting_id) DO UPDATE SET
               cron_expression=EXCLUDED.cron_expression,
               scheduled_time=EXCLUDED.scheduled_time,
               participants=EXCLUDED.participants,
               specialists=EXCLUDED.specialists,
               meeting_config=EXCLUDED.meeting_config,
               status='scheduled',
               updated_at=NOW()""",
        request.meeting_id,
        request.cron_expression,
        scheduled_dt,
        request.participants,
        request.specialists,
        json.dumps(request.meeting_config),
    )

    return {"status": "scheduled", "meeting_id": request.meeting_id}



# ═════════════════════════════════════════════════════════════════════════════


async def _ensure_decisions_table():
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_decisions (
            id                  SERIAL PRIMARY KEY,
            meeting_id          TEXT NOT NULL,
            decision_topic      TEXT NOT NULL,
            decision_text       TEXT NOT NULL,
            participants        TEXT[] NOT NULL DEFAULT '{}',
            github_issue_url   TEXT,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_action_items (
            id                  SERIAL PRIMARY KEY,
            meeting_id          TEXT NOT NULL,
            description         TEXT NOT NULL,
            owner               TEXT NOT NULL,
            due_date            DATE,
            github_issue_url    TEXT,
            status              TEXT NOT NULL DEFAULT 'open',
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


class DecisionItem(BaseModel):
    topic: str
    decision: str
    participants_involved: list[str] = []


class ActionItemInput(BaseModel):
    description: str
    owner: str
    due_date: str | None = None


class DecisionsRequest(BaseModel):
    meeting_id: str
    decisions: list[DecisionItem] = []
    action_items: list[ActionItemInput] = []


@router.post("/v1/decisions/{meeting_id}", tags=["Decisions"], status_code=201)
async def store_decisions(meeting_id: str, request: DecisionsRequest):
    """
    Store meeting decisions and action items, then create GitHub issues.

    Called after a meeting ends — extracts decisions and creates GitHub issues
    with 'decision' label assigned to relevant agents.
    """
    github_issues = []
    action_item_results = []

    for decision in request.decisions:
        await execute(
            """INSERT INTO standup_decisions (meeting_id, decision_topic, decision_text, participants)
               VALUES ($1, $2, $3, $4)""",
            meeting_id,
            decision.topic,
            decision.decision,
            decision.participants_involved,
        )

        try:
            gh = __import__(
                "shared.github_client", fromlist=["get_github_client"]
            ).get_github_client()
            assignees = [
                p for p in decision.participants_involved if p in ("dan", "rafael", "shani", "alex")
            ]
            issue = await gh.create_issue(
                title=f"[Decision] {decision.topic}",
                body=f"## Decision\n\n{decision.decision}\n\n**Meeting:** `{meeting_id}`\n**Participants:** {', '.join(decision.participants_involved)}",
                labels=["decision"],
                assignees=assignees if assignees else None,
            )
            github_issues.append(issue["url"])

            await execute(
                """UPDATE standup_decisions
                   SET github_issue_url = $1
                   WHERE meeting_id = $2 AND decision_topic = $3
                   ORDER BY created_at DESC LIMIT 1""",
                issue["url"],
                meeting_id,
                decision.topic,
            )
        except Exception as e:
            logging.warning(f"Failed to create GitHub issue for decision: {e}")

    for item in request.action_items:
        await execute(
            """INSERT INTO standup_action_items (meeting_id, description, owner, due_date)
               VALUES ($1, $2, $3, $4)""",
            meeting_id,
            item.description,
            item.owner,
            datetime.fromisoformat(item.due_date) if item.due_date else None,
        )

        try:
            gh = __import__(
                "shared.github_client", fromlist=["get_github_client"]
            ).get_github_client()
            issue = await gh.create_issue(
                title=f"[Action Item] {item.description[:80]}",
                body=f"## Action Item\n\n{item.description}\n\n**Owner:** {item.owner}\n**Meeting:** `{meeting_id}`\n**Due:** {item.due_date or 'Not set'}",
                labels=["action-item"],
                assignees=[item.owner]
                if item.owner in ("dan", "rafael", "shani", "alex")
                else None,
            )
            github_issues.append(issue["url"])
            action_item_results.append(
                {
                    "description": item.description,
                    "owner": item.owner,
                    "github_issue": issue["url"],
                }
            )

            await execute(
                """UPDATE standup_action_items
                   SET github_issue_url = $1
                   WHERE meeting_id = $2 AND description = $3
                   ORDER BY created_at DESC LIMIT 1""",
                issue["url"],
                meeting_id,
                item.description,
            )
        except Exception as e:
            logging.warning(f"Failed to create GitHub issue for action item: {e}")
            action_item_results.append(
                {
                    "description": item.description,
                    "owner": item.owner,
                    "github_issue": None,
                }
            )

    seen = set()
    deduped_action_items = []
    for item in action_item_results:
        key = (item["description"], item["owner"])
        if key not in seen:
            seen.add(key)
            deduped_action_items.append(item)

    return {
        "meeting_id": meeting_id,
        "decisions": [
            {"topic": d.topic, "github_issue": gh_issue_url}
            for d, gh_issue_url in zip(
                request.decisions,
                [url for url in github_issues if url in github_issues][: len(request.decisions)],
            )
        ],
        "github_issues": github_issues,
        "action_items": deduped_action_items,
    }


