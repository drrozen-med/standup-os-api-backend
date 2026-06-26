"""
Seed script — populates pm_goals and pm_sprint_objectives with Q2 2026 Stickiness Sprint data.

Run:
    cd services/13-morning-meeting-service
    DATABASE_URL=postgresql://... python pm_seed.py

Sources:
    - Issue #1088: Q2 2026 Roadmap — Stickiness Sprint
    - Issue #1116: Student Cohort Retention Dashboard (DAU fix)
    - pm_migration.sql: table schemas
"""

import asyncio
import os
from datetime import datetime, timezone

try:
    import asyncpg
except ImportError:
    import subprocess
    subprocess.check_call(["pip", "install", "asyncpg"])
    import asyncpg


DB_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines",
)


def _deadline(s: str | None):
    if s is None:
        return None
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)


# ── pm_goals ───────────────────────────────────────────────────────────────────
# 7 north stars derived from #1088 (Stickiness Sprint) and #1116 (Retention)

GOALS = [
    # Retention
    {
        "type": "retention",
        "title": "D7 Retention ≥ 36%",
        "metric": "d7_retention_rate",
        "target_value": 0.36,
        "current_value": 0.31,   # from seed_pm_data.py (confirmed baseline)
        "owner": "shani",
        "status": "active",
    },
    {
        "type": "retention",
        "title": "D30 Retention ≥ 15%",
        "metric": "d30_retention_rate",
        "target_value": 0.15,
        "current_value": 0.08,   # TBD estimate — needs PostHog cohort data
        "owner": "shani",
        "status": "active",
    },
    # DAU / Stickiness
    {
        "type": "stickiness",
        "title": "DAU ≥ 400 by Jul 6",
        "metric": "dau",
        "target_value": 400.0,
        "current_value": 18.0,   # from #1088 baseline: DAU 18 / MAU 4,103 = 0.4%
        "owner": "shani",
        "status": "active",
    },
    {
        "type": "engagement",
        "title": "WAU/MAU Stickiness ≥ 10% by Jul 6",
        "metric": "wau_mau_ratio",
        "target_value": 0.10,
        "current_value": 0.004,  # 0.4% from #1088 roadmap baseline
        "owner": "shani",
        "status": "active",
    },
    # Engagement
    {
        "type": "engagement",
        "title": "Session Completion Rate ≥ 60%",
        "metric": "session_completion_pct",
        "target_value": 0.60,
        "current_value": 0.42,   # from seed_pm_data.py
        "owner": "shani",
        "status": "active",
    },
    # Funnel conversion
    {
        "type": "stickiness",
        "title": "Shoulder Tap Conversion ≥ 40%",
        "metric": "shoulder_tap_conv_pct",
        "target_value": 0.40,
        "current_value": 0.28,   # TBD estimate — needs funnel analysis
        "owner": "shani",
        "status": "active",
    },
    {
        "type": "stickiness",
        "title": "Wake-up Nudge Conversion ≥ 30%",
        "metric": "wake_up_conv_pct",
        "target_value": 0.30,
        "current_value": 0.22,   # TBD estimate — needs nudge analytics
        "owner": "shani",
        "status": "active",
    },
]


# ── pm_sprint_objectives ────────────────────────────────────────────────────────
# From #1088: Q2 2026 Stickiness Sprint
# Phase 1 gate PASSED (Apr 6–20)
# Phase 2 ACTIVE (Apr 20–May 4) — Gate: DAU ≥ 50, stickiness ≥ 1.2%
# Phase 3 (May 4–Jun 1) — Gate: DAU ≥ 150, stickiness ≥ 3.6%
# Phase 4 (Jun 1–Jun 29) — Gate: DAU ≥ 400, stickiness ≥ 10%, ≥ 5 paying customers

SPRINT_OBJECTIVES = [
    # Phase 1 — COMPLETE
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Wire PostHog feature flags via /decide (A/B unblocker)",
        "metric": "Feature flag delivery latency",
        "target": 1.0,
        "current_value": 1.0,
        "deadline": "2026-04-20",
        "status": "achieved",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Personalized Wrong-Answer Mastery Loop — spaced repetition of missed MCQs",
        "metric": "Wrong-answer re-attempt rate",
        "target": 0.65,
        "current_value": 0.65,
        "deadline": "2026-04-20",
        "status": "achieved",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Throttle + identity wiring for push notifications",
        "metric": "Throttle wiring complete",
        "target": 1.0,
        "current_value": 1.0,
        "deadline": "2026-04-20",
        "status": "achieved",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Micro-card decks (flashcard SCL primitive)",
        "metric": "Micro-cards deployed",
        "target": 1.0,
        "current_value": 1.0,
        "deadline": "2026-04-20",
        "status": "achieved",
    },

    # Phase 2 — ACTIVE
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "Streak push live in production (≥100 users behind throttle)",
        "metric": "Streak push users",
        "target": 100.0,
        "current_value": 0.0,
        "deadline": "2026-05-04",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "Daily 5-min 'Today''s Deck' home screen push at 19:00 PHT",
        "metric": "Daily deck push active",
        "target": 1.0,
        "current_value": 0.0,
        "deadline": "2026-05-04",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "Streak nudge copy 3-way A/B test",
        "metric": "A/B test variant win rate",
        "target": 0.50,
        "current_value": 0.0,
        "deadline": "2026-05-04",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "Med-Surg Ch 1–7 → flashcard decks",
        "metric": "Decks deployed",
        "target": 7.0,
        "current_value": 0.0,
        "deadline": "2026-05-04",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "WTP signals — 100 sessions captured via feedback modal",
        "metric": "WTP survey responses",
        "target": 100.0,
        "current_value": 0.0,
        "deadline": "2026-05-04",
        "status": "active",
    },

    # Phase 3 — Personalization
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase3",
        "title": "Lifecycle stages implementation (#1081)",
        "metric": "Lifecycle stages active",
        "target": 1.0,
        "current_value": 0.0,
        "deadline": "2026-06-01",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase3",
        "title": "Credit Economy integration (#1079/#1080)",
        "metric": "Credit economy live",
        "target": 1.0,
        "current_value": 0.0,
        "deadline": "2026-06-01",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase3",
        "title": "A/B framework fully activated (≥3 experiments)",
        "metric": "A/B experiments running",
        "target": 3.0,
        "current_value": 0.0,
        "deadline": "2026-06-01",
        "status": "active",
    },

    # Phase 4 — Quality + Moat
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase4",
        "title": "Content quality pipeline (#1085)",
        "metric": "Content quality score",
        "target": 1.0,
        "current_value": 0.0,
        "deadline": "2026-06-29",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase4",
        "title": "Social proof finished (#1084)",
        "metric": "Social proof active",
        "target": 1.0,
        "current_value": 0.0,
        "deadline": "2026-06-29",
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase4",
        "title": "Premium soft launch (≥5 paying customers)",
        "metric": "Paying customers",
        "target": 5.0,
        "current_value": 0.0,
        "deadline": "2026-06-29",
        "status": "active",
    },
]


async def seed():
    conn = await asyncpg.connect(DB_URL)
    try:
        # Clear existing Q2 sprint data for clean reseed
        await conn.execute(
            "DELETE FROM pm_sprint_objectives WHERE sprint_name = 'stickiness-sprint-2026-q2'"
        )
        await conn.execute(
            "DELETE FROM pm_goals WHERE owner = 'shani'"
        )

        # Insert goals
        for g in GOALS:
            await conn.execute(
                """INSERT INTO pm_goals (type, title, metric, target_value, current_value, owner, status)
                   VALUES ($1, $2, $3, $4, $5, $6, $7)""",
                g["type"], g["title"], g["metric"],
                g["target_value"], g["current_value"],
                g["owner"], g["status"],
            )
        print(f"Seeded {len(GOALS)} goals")

        # Insert sprint objectives
        for o in SPRINT_OBJECTIVES:
            await conn.execute(
                """INSERT INTO pm_sprint_objectives
                   (sprint_name, phase, title, metric, target, current_value, deadline, status)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                o["sprint_name"], o["phase"], o["title"],
                o["metric"], o["target"], o["current_value"],
                _deadline(o.get("deadline")), o["status"],
            )
        print(f"Seeded {len(SPRINT_OBJECTIVES)} sprint objectives")

        # Verify
        goal_count = await conn.fetchval("SELECT COUNT(*) FROM pm_goals WHERE status='active'")
        obj_count  = await conn.fetchval("SELECT COUNT(*) FROM pm_sprint_objectives WHERE status='active'")
        achieved   = await conn.fetchval("SELECT COUNT(*) FROM pm_sprint_objectives WHERE status='achieved'")
        print(f"\nVerification:")
        print(f"  active goals: {goal_count}")
        print(f"  active sprint objectives: {obj_count}")
        print(f"  achieved sprint objectives: {achieved}")

    finally:
        await conn.close()


if __name__ == "__main__":
    print(f"Connecting to: {DB_URL[:50]}...")
    asyncio.run(seed())