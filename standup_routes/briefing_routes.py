# standup_routes/briefing_routes.py
"""
StandupOS Overnight Briefing — Audio Summary for Founder

Generates a structured overnight briefing for Dr. Rozen (founder) summarizing:
- North Star metrics (DAU, retention, etc.)
- Agent overnight activity (thinking cycles, key decisions)
- Founder decision queue (items awaiting input)
- Agent health (incidents, restarts)

Output is optimized for TTS (Text-to-Speech) on a bicycle commute —
plain English, no jargon, 2-3 minute listen.

Endpoints:
  GET /api/v1/briefing/overnight — Full overnight briefing (cached 6h)
"""

import logging
import json
import os
from datetime import datetime, timezone, timedelta
from typing import Optional
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from pydantic import BaseModel, Field

from standup_db import fetch, fetchrow, execute
from .briefing_llm import (
    generate_full_briefing_via_llm,
    format_raw_data_for_llm,
    enhance_metric_summary,
    enhance_agent_intro,
    enhance_item_narration,
    enhance_health_summary,
    enhance_founder_inbox_item,
    narrate_single_item,
)
import asyncio

logger = logging.getLogger("standup.briefing")

router = APIRouter(prefix="", tags=["Briefing"])

# ═════════════════════════════════════════════════════════════════════════════
# Cache table
# ═════════════════════════════════════════════════════════════════════════════

_CACHE_READY = False


async def _ensure_briefing_cache_table():
    """Create the briefing cache table if it doesn't exist."""
    global _CACHE_READY
    if _CACHE_READY:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_briefing_cache (
            id              SERIAL PRIMARY KEY,
            briefing_date   DATE NOT NULL UNIQUE,
            briefing_json   JSONB NOT NULL,
            generated_at    TIMESTAMPTZ DEFAULT NOW(),
            expires_at      TIMESTAMPTZ DEFAULT NOW() + INTERVAL '6 hours'
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_briefing_cache_date ON standup_briefing_cache(briefing_date)"
    )
    _CACHE_READY = True


# ═════════════════════════════════════════════════════════════════════════════
# Response models
# ═════════════════════════════════════════════════════════════════════════════


class NorthStarMetric(BaseModel):
    """A single north star metric (e.g., DAU, D7 retention)."""
    name: str = Field(..., description="e.g. 'DAU'")
    current: float
    target: float
    unit: str = Field(..., description="e.g. '%' or 'users'")
    direction: str = Field(..., description="'up' | 'down' | 'flat'")
    status: str = Field(..., description="'on_track' | 'at_risk' | 'off_track'")

    class Config:
        json_schema_extra = {
            "example": {
                "name": "DAU",
                "current": 18,
                "target": 400,
                "unit": "users",
                "direction": "up",
                "status": "at_risk",
            }
        }


class NorthStar(BaseModel):
    """North star metrics summary."""
    metrics: list[NorthStarMetric]
    tts_summary: str = Field(
        ...,
        description="1-2 sentence spoken summary of metrics status",
    )


class BriefingItem(BaseModel):
    """Single work item or observation from overnight activity."""
    title: str = Field(..., description="3-5 word issue title")
    plain_english: str = Field(..., description="12-word subtitle explaining why it matters")
    tts_text: str = Field(..., description="2-4 sentences for spoken narration")
    extended_tts_text: str = Field(..., description="5-8 sentences: deeper context, root causes, related issues, consequences of inaction")
    github_issues: list[str] = Field(default_factory=list, description="e.g. ['#1017', '#1018']")
    type: str = Field(
        "observation",
        description="'thinking' | 'decision' | 'observation'",
    )


class AgentBriefing(BaseModel):
    """Summary of one agent's overnight activity."""
    name: str
    role: str = Field(..., description="e.g. 'Product Manager'")
    thinking_cycles: int = Field(0, description="# of thinking cycles run")
    decisions_made: int = Field(0, description="# of decisions made")
    observations: int = Field(0, description="# of strategic observations")
    voice_id: str = Field(..., description="TTS voice identifier for this agent (e.g., 'en-GB-SoniaNeural')")
    tts_intro: str = Field(
        ...,
        description="'Overnight, {name} ran {N} cycles...' — speaking intro",
    )
    items: list[BriefingItem] = Field(
        default_factory=list,
        description="Key work items to brief on",
    )


class FounderInboxItem(BaseModel):
    """Item in founder decision queue."""
    id: int
    github_issue: str
    title: str
    plain_english: str
    options: str = Field(
        "",
        description="2-3 lettered A/B/C concrete options for the founder to pick from",
    )
    priority: str = Field(..., description="'urgent' | 'high' | 'normal' | 'low'")
    category: str = Field(..., description="'decision' | 'approval' | 'input' | 'review'")
    blocked_agents: list[str] = Field(default_factory=list)
    days_waiting: float


class AgentHealth(BaseModel):
    """Agent system health overnight."""
    total_incidents: int
    incidents_by_agent: dict[str, int]
    tts_summary: str


class OvernightBriefing(BaseModel):
    """Complete overnight briefing for the founder."""
    generated_at: datetime
    time_window: str = Field(..., description="e.g. '22:00 → 06:00 PHT'")
    north_star: NorthStar
    agents: list[AgentBriefing]
    founder_inbox: list[FounderInboxItem]
    agent_health: AgentHealth
    briefing_duration_minutes: int = Field(
        ...,
        description="Estimated listen time on bicycle",
    )

    class Config:
        json_schema_extra = {
            "example": {
                "generated_at": "2026-04-11T06:00:00Z",
                "time_window": "22:00 → 06:00 PHT",
                "north_star": {
                    "metrics": [
                        {
                            "name": "DAU",
                            "current": 18,
                            "target": 400,
                            "unit": "users",
                            "direction": "up",
                            "status": "at_risk",
                        }
                    ],
                    "tts_summary": "DAU is at 18 out of our 400 target, significantly under goal.",
                },
                "agents": [],
                "founder_inbox": [],
                "agent_health": {
                    "total_incidents": 0,
                    "incidents_by_agent": {},
                    "tts_summary": "All agents healthy overnight.",
                },
                "briefing_duration_minutes": 3,
            }
        }


# ═════════════════════════════════════════════════════════════════════════════
# Data gathering functions
# ═════════════════════════════════════════════════════════════════════════════


async def gather_pm_goals() -> list[dict]:
    """Fetch active north star goals.

    Real schema: id, type, title, metric, target_value, current_value, owner, status, updated_at
    We derive unit and direction from the metric name.
    """
    rows = await fetch("""
        SELECT id, title AS goal_name, metric AS metric_name,
               current_value, target_value,
               CASE
                   WHEN metric LIKE '%rate%' OR metric LIKE '%pct%' OR metric LIKE '%ratio%' OR metric LIKE '%conv%'
                       THEN '%'
                   ELSE 'users'
               END AS unit,
               'up' AS direction,
               status, updated_at AS last_updated_at
        FROM pm_goals
        WHERE status = 'active'
        ORDER BY id ASC
        LIMIT 10
    """)
    return rows or []


async def gather_pm_updates(since_hours: int = 12) -> list[dict]:
    """
    Fetch PM updates from overnight window.

    Real schema: id, agent, update_type, current_focus, goals_snapshot, stats_snapshot,
                 planned_actions, decisions, github_issues, assigned_to, blockers, created_at

    We keep raw JSONB columns (decisions, planned_actions) as text so the LLM layer can
    decode them properly rather than receiving a pre-mangled string.
    """
    rows = await fetch("""
        SELECT id,
               agent AS agent_name,
               update_type,
               current_focus AS problem_statement,
               decisions::text       AS decisions_raw,
               planned_actions::text AS planned_actions_raw,
               github_issues,
               created_at
        FROM pm_updates
        WHERE update_type IN ('thinking_complete', 'decision')
        AND created_at > NOW() - INTERVAL '%s hours'
        ORDER BY created_at DESC
    """ % since_hours)
    return rows or []


async def gather_pm_sprint_objectives(since_hours: int = 12) -> list[dict]:
    """Fetch current sprint objectives and their progress.

    Real schema: id, sprint_name, phase, title, metric, target, current_value, deadline, status, created_at, updated_at
    """
    rows = await fetch("""
        SELECT id,
               NULL AS agent_name,
               title AS objective_text,
               metric AS metric_key,
               target AS target_value,
               current_value,
               status,
               created_at
        FROM pm_sprint_objectives
        WHERE created_at > NOW() - INTERVAL '%s hours'
        ORDER BY created_at DESC
        LIMIT 20
    """ % since_hours)
    return rows or []


async def gather_founder_queue() -> list[dict]:
    """Fetch pending founder decision items."""
    rows = await fetch("""
        SELECT id, github_issue, title, plain_english, category, priority,
               blocked_agents, submitted_at,
               EXTRACT(EPOCH FROM (NOW() - submitted_at)) / 86400.0 AS days_waiting
        FROM founder_decision_queue
        WHERE status = 'pending'
        ORDER BY
            CASE priority
                WHEN 'urgent' THEN 1
                WHEN 'high'   THEN 2
                WHEN 'normal' THEN 3
                WHEN 'low'    THEN 4
                ELSE 5
            END,
            submitted_at ASC
        LIMIT 20
    """)
    return rows or []


async def gather_standup_health_escalations(since_hours: int = 12) -> list[dict]:
    """Fetch agent health incidents (restarts, crashes) from overnight.

    Real schema: id, ts, agent, role, tier, result, pulse_age_seconds, terminal_snapshot, detail
    """
    rows = await fetch("""
        SELECT id,
               agent AS agent_name,
               tier AS incident_type,
               COALESCE(detail, result, 'health check') AS description,
               CASE WHEN tier >= 3 THEN 'high' ELSE 'medium' END AS severity,
               result AS status,
               ts AS created_at
        FROM standup_health_escalations
        WHERE ts > NOW() - INTERVAL '%s hours'
        ORDER BY ts DESC
    """ % since_hours)
    return rows or []


async def gather_standup_strategic_observations(since_hours: int = 12) -> list[dict]:
    """Fetch strategic observations from overnight meetings.

    Real schema: id, agent, verdict, observation (jsonb with 'text' key),
                 action_taken, strategic_reasoning, github_issues, domain, severity, created_at
    """
    rows = await fetch("""
        SELECT id,
               agent AS agent_name,
               COALESCE(observation->>'text', verdict, '') AS observation,
               COALESCE(domain, 'product') AS impact_area,
               severity AS confidence_level,
               created_at
        FROM standup_strategic_observations
        WHERE created_at > NOW() - INTERVAL '%s hours'
        AND observation IS NOT NULL
        AND (observation->>'text') IS NOT NULL
        AND (observation->>'text') != ''
        ORDER BY created_at DESC
    """ % since_hours)
    return rows or []


# ═════════════════════════════════════════════════════════════════════════════
# Formatting & TTS text generation
# ═════════════════════════════════════════════════════════════════════════════


def format_metric_status(current: float, target: float, direction: str) -> str:
    """Determine metric status: on_track, at_risk, off_track."""
    if current == 0 and target == 0:
        return "flat"
    if target == 0:
        return "flat"

    pct = (current / target) * 100
    if direction == "up":
        if pct >= 95:
            return "on_track"
        elif pct >= 60:
            return "at_risk"
        else:
            return "off_track"
    elif direction == "down":
        if pct <= 120:
            return "on_track"
        elif pct <= 150:
            return "at_risk"
        else:
            return "off_track"
    return "flat"


def metric_tts_text(metric: NorthStarMetric) -> str:
    """Generate TTS text for a single metric."""
    current_str = f"{metric.current:.0f}" if isinstance(metric.current, (int, float)) else str(metric.current)
    target_str = f"{metric.target:.0f}" if isinstance(metric.target, (int, float)) else str(metric.target)

    if metric.status == "on_track":
        return f"{metric.name} is at {current_str} {metric.unit}, on track for {target_str}."
    elif metric.status == "at_risk":
        return f"{metric.name} is at {current_str} {metric.unit} out of {target_str} target — at risk."
    else:  # off_track
        return f"{metric.name} is significantly below target at {current_str} out of {target_str} {metric.unit}."


def _calculate_briefing_duration(
    north_star: NorthStar,
    agent_briefings: list[AgentBriefing],
    founder_inbox: list[FounderInboxItem],
) -> int:
    """
    Calculate estimated briefing duration in minutes.

    At ~150 words/minute spoken at 1x speed, estimate duration from character count.
    Roughly 5 characters per word average.

    Minimum 1 minute, maximum 12 minutes (founder's commute limit).
    """
    total_chars = 0

    # Count metrics summary
    total_chars += len(north_star.tts_summary or "")

    # Count agent content
    for agent in agent_briefings:
        total_chars += len(agent.tts_intro or "")
        for item in agent.items:
            total_chars += len(item.tts_text or "")
            # Don't count extended_tts_text in duration — it's optional "tell me more"

    # Count inbox items (rough estimate: title + plain_english)
    for item in founder_inbox:
        total_chars += len(item.title or "") + len(item.plain_english or "")

    # Convert characters to estimated words (5 chars/word average)
    estimated_words = total_chars / 5.0

    # At 150 words per minute spoken at 1x, calculate duration
    duration_minutes = estimated_words / 150.0

    # Round to nearest minute, with bounds
    duration_rounded = max(1, min(12, round(duration_minutes)))

    return duration_rounded


async def generate_north_star_briefing(goals: list[dict]) -> NorthStar:
    """Generate north star metrics briefing from goal data."""
    if not goals:
        return NorthStar(
            metrics=[],
            tts_summary="No metrics available. Check PM goals data.",
        )

    metrics = []
    tts_parts = []

    for goal in goals:
        current_raw = float(goal.get("current_value", 0) or 0)
        target_raw = float(goal.get("target_value", 1) or 1)
        direction = goal.get("direction", "up")
        unit = goal.get("unit", "")
        name = goal.get("goal_name") or goal.get("metric_name", "Unknown")

        # Normalize percentage metrics: DB stores as 0.31, display as 31
        if unit == "%" and abs(current_raw) <= 1.5 and abs(target_raw) <= 1.5:
            current = current_raw * 100
            target = target_raw * 100
        else:
            current = current_raw
            target = target_raw

        status = format_metric_status(current, target, direction)

        metric = NorthStarMetric(
            name=name,
            current=current,
            target=target,
            unit=unit,
            direction=direction,
            status=status,
        )
        metrics.append(metric)

        # Try LLM enhancement, fall back to simple text
        try:
            enhanced = await enhance_metric_summary({
                "name": name,
                "current": current,
                "target": target,
                "unit": unit,
                "status": status,
            })
            tts_parts.append(enhanced)
        except Exception as e:
            logger.debug("LLM enhancement failed for metric %s: %s", name, e)
            tts_parts.append(metric_tts_text(metric))

    tts_summary = " ".join(tts_parts[:3]) if tts_parts else "Metrics stable."
    if len(tts_parts) > 3:
        tts_summary += f" Plus {len(tts_parts) - 3} more metrics."

    return NorthStar(metrics=metrics, tts_summary=tts_summary)


async def generate_agent_briefing_with_per_item_narration(
    agent_updates: list[dict],
    agent_name: str,
) -> AgentBriefing:
    """
    Generate briefing for a single agent with 1:1 item mapping and per-item narration.

    Strategy: Each raw pm_update becomes exactly one briefing item. Each item
    is narrated independently via OpenRouter for granular quality.

    Limits to 8 items per agent (per-item calls are in parallel with asyncio.gather).
    """

    thinking_cycles = len([u for u in agent_updates if u.get("update_type") == "thinking_complete"])
    decisions = len([u for u in agent_updates if u.get("update_type") == "decision"])
    observations = len([u for u in agent_updates if u.get("update_type") == "observation"])

    role_map = {
        "shani": "Product Manager",
        "itamar": "VP R&D",
        "rafael": "Business Development",
        "alex": "Engineering",
        "dan": "Architecture",
    }
    role = role_map.get(agent_name, "Agent")

    voice_map = {
        "shani": "en-GB-SoniaNeural",      # Female British
        "itamar": "en-AU-WilliamNeural",   # Male Australian
        "rafael": "en-US-GuyNeural",       # Male American
        "alex": "en-US-ChristopherNeural", # Male American (different)
        "dan": "en-GB-RyanNeural",         # Male British
    }
    voice_id = voice_map.get(agent_name, "en-GB-RyanNeural")

    # Narrate all items in parallel
    updates_to_narrate = agent_updates[:8]  # Up to 8 items per agent
    narration_tasks = [
        narrate_single_item({
            "problem_statement": u.get("problem_statement") or "",
            "decisions_raw": u.get("decisions_raw") or "",
            "planned_actions_raw": u.get("planned_actions_raw") or "",
            "update_type": u.get("update_type", "observation"),
        })
        for u in updates_to_narrate
    ]

    # Run all narrations in parallel
    narrations = await asyncio.gather(*narration_tasks, return_exceptions=True)

    # Build items from narrations
    items = []
    for update, narration in zip(updates_to_narrate, narrations):
        update_type = update.get("update_type", "observation")

        # Handle exception from narrate_single_item
        if isinstance(narration, Exception):
            logger.debug("Narration failed for item: %s", narration)
            problem = (update.get("problem_statement") or "Issue")[:100]
            narration = {
                "title": problem[:50],
                "plain_english": problem[:120],
                "tts_text": problem,
                "extended_tts_text": problem,
            }

        # Parse github_issues (may be JSON string from DB)
        raw_issues = update.get("github_issues") or []
        if isinstance(raw_issues, str):
            try:
                raw_issues = json.loads(raw_issues)
            except Exception:
                raw_issues = []

        items.append(BriefingItem(
            title=narration.get("title", "Issue")[:100],
            plain_english=narration.get("plain_english", "")[:120],
            tts_text=narration.get("tts_text", ""),
            extended_tts_text=narration.get("extended_tts_text", narration.get("tts_text", "")),
            github_issues=raw_issues if isinstance(raw_issues, list) else [],
            type=update_type,
        ))

    # Try LLM enhancement for intro
    try:
        tts_intro = await enhance_agent_intro(agent_name, thinking_cycles, decisions)
    except Exception as e:
        logger.debug("LLM enhancement failed for agent intro: %s", e)
        tts_intro = f"Overnight, {agent_name} ran {thinking_cycles} thinking cycles"
        if decisions > 0:
            tts_intro += f", made {decisions} decisions"
        if observations > 0:
            tts_intro += f", and logged {observations} observations"
        tts_intro += "."

    return AgentBriefing(
        name=agent_name,
        role=role,
        thinking_cycles=thinking_cycles,
        decisions_made=decisions,
        observations=observations,
        voice_id=voice_id,
        tts_intro=tts_intro,
        items=items,
    )


async def generate_agent_briefing(
    agent_updates: list[dict],
    agent_name: str,
) -> AgentBriefing:
    """Generate briefing for a single agent from their overnight updates.

    (Legacy function — now delegates to per-item narration approach.)
    """
    return await generate_agent_briefing_with_per_item_narration(agent_updates, agent_name)


async def generate_agent_health_briefing(
    incidents: list[dict],
) -> AgentHealth:
    """Generate agent health summary from incidents."""
    if not incidents:
        return AgentHealth(
            total_incidents=0,
            incidents_by_agent={},
            tts_summary="All agents healthy overnight.",
        )

    by_agent = {}
    for incident in incidents:
        agent = incident.get("agent_name", "unknown")
        by_agent[agent] = by_agent.get(agent, 0) + 1

    # Try LLM enhancement for health summary
    try:
        tts_summary = await enhance_health_summary({
            "total": len(incidents),
            "by_agent": by_agent,
        })
    except Exception as e:
        logger.debug("LLM enhancement failed for health summary: %s", e)
        tts_summary = f"Detected {len(incidents)} incident(s) overnight: "
        tts_summary += ", ".join(f"{agent} ({count})" for agent, count in sorted(by_agent.items()))
        tts_summary += "."

    return AgentHealth(
        total_incidents=len(incidents),
        incidents_by_agent=by_agent,
        tts_summary=tts_summary,
    )


# ═════════════════════════════════════════════════════════════════════════════
# Main briefing generation
# ═════════════════════════════════════════════════════════════════════════════


async def _generate_overnight_briefing_data(since_hours: int = 24) -> OvernightBriefing:
    """Generate a fresh overnight briefing from all data sources.

    Strategy: HYBRID approach for maximum granularity:

    1. North Star metrics — single-call LLM for tts_summary (works well for rollup)
    2. Agent items — 1:1 mapping from raw pm_updates with per-item OpenRouter narration
       - Each raw pm_update becomes exactly one BriefingItem
       - All items narrated in parallel via asyncio.gather()
       - Falls back to simple text extraction if OpenRouter unavailable
    3. Founder inbox — use single-call LLM for options generation
    4. Agent health — use single-call LLM for tts_summary

    Rationale: The old single-call approach condensed 19 raw items into 4,
    losing granular visibility. Per-item narration preserves all raw data
    while enriching each item with LLM-generated spoken English.
    """

    # ── Gather all data ──
    goals = await gather_pm_goals()
    updates = await gather_pm_updates(since_hours=since_hours)
    queue_items = await gather_founder_queue()
    incidents = await gather_standup_health_escalations(since_hours=since_hours)

    # Group updates by agent
    updates_by_agent: dict[str, list[dict]] = {}
    for update in updates:
        agent = update.get("agent_name", "unknown")
        updates_by_agent.setdefault(agent, []).append(update)

    # ── Try ONE LLM call for the whole briefing ──
    try:
        llm_result = await generate_full_briefing_via_llm(
            goals=goals,
            updates_by_agent=updates_by_agent,
            queue_items=queue_items,
            incidents=incidents,
        )
    except Exception as e:
        logger.warning("Single-call LLM failed: %s", e)
        llm_result = None

    if llm_result:
        # ── Parse LLM output into our Pydantic models ──
        try:
            ns = llm_result.get("north_star", {})
            north_star = NorthStar(
                metrics=_build_metrics_from_goals(goals),
                tts_summary=ns.get("tts_summary", "Metrics data unavailable."),
            )

            # ── Agent items: always use 1:1 per-item narration (not LLM list) ──
            # Rationale: single-call LLM merges/condenses items. Per-item gives
            # granular 1:1 mapping from raw pm_updates → briefing items.
            agent_briefing_tasks = [
                generate_agent_briefing_with_per_item_narration(
                    agent_updates=updates_by_agent[agent_name],
                    agent_name=agent_name,
                )
                for agent_name in sorted(updates_by_agent.keys())
            ]
            agent_briefings = list(await asyncio.gather(*agent_briefing_tasks, return_exceptions=False))

            inbox_items = []
            for fi in llm_result.get("founder_inbox", []):
                options = fi.get("options", [])
                if isinstance(options, list):
                    options_str = "\n".join(options)
                else:
                    options_str = str(options)
                inbox_items.append(FounderInboxItem(
                    id=int(fi.get("id", 0)),
                    github_issue=str(fi.get("github_issue", "")),
                    title=fi.get("title", ""),
                    plain_english=fi.get("plain_english", ""),
                    options=options_str,
                    priority=fi.get("priority", "normal"),
                    category=fi.get("category", "decision"),
                    blocked_agents=fi.get("blocked_agents", []),
                    days_waiting=float(fi.get("days_waiting", 0)),
                ))

            ah = llm_result.get("agent_health", {})
            agent_health = AgentHealth(
                total_incidents=int(ah.get("total_incidents", len(incidents))),
                incidents_by_agent={},
                tts_summary=ah.get("tts_summary", "Health data unavailable."),
            )

            total_items = len(agent_briefings) + len(inbox_items)
            briefing_duration_minutes = _calculate_briefing_duration(north_star, agent_briefings, inbox_items)
            return OvernightBriefing(
                generated_at=datetime.now(timezone.utc),
                time_window="22:00 → 06:00 PHT",
                north_star=north_star,
                agents=agent_briefings,
                founder_inbox=inbox_items,
                agent_health=agent_health,
                briefing_duration_minutes=briefing_duration_minutes,
            )

        except Exception as e:
            logger.warning("Failed to parse LLM result, falling back: %s", e)

    # ── Fallback: per-field generation (no LLM or LLM failed) ──
    logger.info("Using fallback per-field briefing generation")
    north_star = await generate_north_star_briefing(goals)

    agent_briefings = []
    for agent_name in sorted(updates_by_agent.keys()):
        briefing = await generate_agent_briefing(updates_by_agent[agent_name], agent_name)
        agent_briefings.append(briefing)

    inbox_items = []
    for item in queue_items:
        category = item.get("category", "decision")
        if category not in ("decision", "approval", "input"):
            continue
        title = item.get("title", "Untitled")
        raw_pe = item.get("plain_english", "") or ""
        first_line = next(
            (ln.strip().lstrip("#- ") for ln in raw_pe.splitlines()
             if ln.strip() and not ln.strip().startswith("#") and len(ln.strip()) > 5),
            raw_pe[:150],
        )
        clean_pe = first_line[:120] if first_line else f"Decision needed: {title[:80]}"
        inbox_items.append(FounderInboxItem(
            id=item.get("id", 0),
            github_issue=item.get("github_issue", ""),
            title=title,
            plain_english=clean_pe,
            options="",
            priority=item.get("priority", "normal"),
            category=category,
            blocked_agents=item.get("blocked_agents") or [],
            days_waiting=float(item.get("days_waiting", 0) or 0),
        ))

    agent_health = await generate_agent_health_briefing(incidents)
    total_items = len(agent_briefings) + len(inbox_items)
    briefing_duration_minutes = _calculate_briefing_duration(north_star, agent_briefings, inbox_items)

    return OvernightBriefing(
        generated_at=datetime.now(timezone.utc),
        time_window="22:00 → 06:00 PHT",
        north_star=north_star,
        agents=agent_briefings,
        founder_inbox=inbox_items,
        agent_health=agent_health,
        briefing_duration_minutes=briefing_duration_minutes,
    )


def _build_metrics_from_goals(goals: list[dict]) -> list[NorthStarMetric]:
    """Build NorthStarMetric list from raw goals (for structured data alongside LLM text)."""
    metrics = []
    for g in goals:
        cur = float(g.get("current_value", 0) or 0)
        tgt = float(g.get("target_value", 1) or 1)
        unit = g.get("unit", "")
        name = g.get("goal_name") or g.get("metric_name", "Unknown")
        direction = g.get("direction", "up")
        if unit == "%" and abs(cur) <= 1.5 and abs(tgt) <= 1.5:
            cur, tgt = cur * 100, tgt * 100
        status = format_metric_status(cur, tgt, direction)
        metrics.append(NorthStarMetric(
            name=name, current=cur, target=tgt,
            unit=unit, direction=direction, status=status,
        ))
    return metrics


async def generate_briefing(conn, since_hours: int = 12) -> OvernightBriefing:
    """
    Public entry point for scripts and tests.

    Accepts an asyncpg connection (or pool) so callers can wire up their own
    connection lifecycle. Internally sets the module-level pool so the
    existing fetch/fetchrow helpers work without modification.

    Usage:
        pool = await get_db_pool()
        async with pool.acquire() as conn:
            briefing = await generate_briefing(conn, since_hours=24)
    """
    import standup_db as _db

    # If a pool was passed directly, use it; if a connection was passed,
    # wrap it so the module helpers can acquire from it.
    if hasattr(conn, "acquire"):
        # It's a pool — assign it directly
        _db.pool = conn
    elif _db.pool is None:
        # It's a bare connection — create a minimal pool as fallback
        _db.pool = await _db.get_db_pool()

    return await _generate_overnight_briefing_data(since_hours=since_hours)


# ═════════════════════════════════════════════════════════════════════════════
# Cache management
# ═════════════════════════════════════════════════════════════════════════════


async def _get_cached_briefing() -> Optional[OvernightBriefing]:
    """Fetch today's cached briefing if it exists and is fresh (<6h)."""
    await _ensure_briefing_cache_table()

    today = datetime.now(timezone.utc).date()
    row = await fetchrow(
        """
        SELECT briefing_json, generated_at, expires_at
        FROM standup_briefing_cache
        WHERE briefing_date = $1 AND expires_at > NOW()
        """,
        today,
    )
    if not row:
        return None

    try:
        data = json.loads(row["briefing_json"])
        return OvernightBriefing(**data)
    except Exception as e:
        logger.warning("Failed to deserialize cached briefing: %s", e)
        return None


async def _cache_briefing(briefing: OvernightBriefing):
    """Store briefing in cache for 6 hours."""
    await _ensure_briefing_cache_table()

    today = datetime.now(timezone.utc).date()
    briefing_json = briefing.model_dump_json()

    await execute(
        """
        INSERT INTO standup_briefing_cache (briefing_date, briefing_json, expires_at)
        VALUES ($1, $2, NOW() + INTERVAL '6 hours')
        ON CONFLICT (briefing_date) DO UPDATE SET
            briefing_json = EXCLUDED.briefing_json,
            expires_at = EXCLUDED.expires_at,
            generated_at = NOW()
        """,
        today,
        briefing_json,
    )


# ═════════════════════════════════════════════════════════════════════════════
# Endpoints
# ═════════════════════════════════════════════════════════════════════════════


@router.get(
    "/api/v1/briefing/overnight",
    response_model=OvernightBriefing,
    tags=["Briefing"],
    summary="Get overnight briefing for founder",
    description=(
        "Comprehensive overnight briefing summarizing agent activity, "
        "north star metrics, decisions pending, and system health. "
        "Cached for 6 hours. Optimized for TTS (Text-to-Speech) on bicycle commute."
    ),
)
async def get_overnight_briefing(
    cached: bool = Query(True, description="Use cached version if available"),
    force_refresh: bool = Query(False, description="Force regeneration (ignores cache)"),
):
    """
    Get the overnight briefing for Dr. Rozen.

    If `cached=true` and a fresh cache exists, returns it immediately.
    If `cached=false` or cache is stale, generates a fresh briefing and caches it.
    If `force_refresh=true`, regenerates even if cache is fresh.

    Returns an OvernightBriefing optimized for TTS narration on a bicycle commute.
    """
    await _ensure_briefing_cache_table()

    # Check cache first (unless force_refresh)
    if cached and not force_refresh:
        cached_briefing = await _get_cached_briefing()
        if cached_briefing:
            logger.info("Returning cached overnight briefing")
            return cached_briefing

    # Generate fresh briefing
    logger.info("Generating fresh overnight briefing")
    try:
        briefing = await _generate_overnight_briefing_data()
        await _cache_briefing(briefing)
        return briefing
    except Exception as e:
        logger.error("Failed to generate briefing: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate briefing: {str(e)[:200]}",
        )


@router.post(
    "/api/v1/briefing/generate",
    tags=["Briefing"],
    summary="Manually trigger briefing generation",
    description="Force immediate regeneration of the overnight briefing (ignores cache).",
)
async def trigger_briefing_generation(background_tasks: BackgroundTasks):
    """
    Trigger immediate briefing generation as a background task.

    Useful for cron-driven or on-demand refreshes. Returns immediately with
    operation status; actual generation happens in the background.
    """
    await _ensure_briefing_cache_table()

    async def _bg_generate():
        try:
            briefing = await _generate_overnight_briefing_data()
            await _cache_briefing(briefing)
            logger.info("Background briefing generation completed")
        except Exception as e:
            logger.error("Background briefing generation failed: %s", e, exc_info=True)

    background_tasks.add_task(_bg_generate)

    return {
        "status": "queued",
        "message": "Briefing generation triggered in background",
    }


@router.get(
    "/api/v1/briefing/health",
    tags=["Briefing"],
    summary="Check briefing generation health",
    description="Returns cache status and data availability.",
)
async def briefing_health():
    """Check if briefing generation is healthy and cache is warm."""
    await _ensure_briefing_cache_table()

    today = datetime.now(timezone.utc).date()
    cache_row = await fetchrow(
        """
        SELECT generated_at, expires_at FROM standup_briefing_cache
        WHERE briefing_date = $1
        ORDER BY generated_at DESC LIMIT 1
        """,
        today,
    )

    if not cache_row:
        return {
            "status": "cache_empty",
            "briefing_date": str(today),
            "last_generated": None,
            "cache_expired": None,
        }

    return {
        "status": "healthy",
        "briefing_date": str(today),
        "last_generated": cache_row["generated_at"].isoformat(),
        "cache_expires": cache_row["expires_at"].isoformat() if cache_row.get("expires_at") else None,
    }
