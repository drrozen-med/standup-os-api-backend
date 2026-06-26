"""
Seed script — populates pm_goals and pm_sprint_objectives with Stickiness Sprint data.

Run once:
    cd services/13-morning-meeting-service
    DATABASE_URL=postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines \
    python seed_pm_data.py
"""

import asyncio
import os
import asyncpg


DB_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines",
)


GOALS = [
    {
        "type": "retention",
        "title": "Improve D7 retention from 31% to 36%",
        "metric": "D7 retention rate",
        "target_value": 0.36,
        "current_value": 0.31,
        "owner": "shani",
        "status": "active",
    },
    {
        "type": "engagement",
        "title": "Increase first-week session completion rate to 60%",
        "metric": "First session < 24h rate",
        "target_value": 0.60,
        "current_value": 0.42,
        "owner": "shani",
        "status": "active",
    },
    {
        "type": "stickiness",
        "title": "Increase WAU/MAU stickiness ratio from 0.28 to 0.38",
        "metric": "WAU/MAU ratio",
        "target_value": 0.38,
        "current_value": 0.28,
        "owner": "shani",
        "status": "active",
    },
]

SPRINT_OBJECTIVES = [
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Wire PostHog feature flags via /decide (A/B unblocker)",
        "metric": "Feature flag delivery latency",
        "target": 1.0,
        "current_value": 0.0,
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase1",
        "title": "Personalized Wrong-Answer Mastery Loop — spaced repetition of missed MCQs",
        "metric": "Wrong-answer re-attempt rate",
        "target": 0.65,
        "current_value": 0.0,
        "status": "active",
    },
    {
        "sprint_name": "stickiness-sprint-2026-q2",
        "phase": "phase2",
        "title": "Phase 1 verification report → founder inbox",
        "metric": "Phase 1 KPIs met",
        "target": 1.0,
        "current_value": 0.0,
        "status": "active",
    },
]


async def seed():
    conn = await asyncpg.connect(DB_URL)
    try:
        # Goals
        for g in GOALS:
            await conn.execute(
                """INSERT INTO pm_goals (type, title, metric, target_value, current_value, owner, status)
                   VALUES ($1, $2, $3, $4, $5, $6, $7)
                   ON CONFLICT DO NOTHING""",
                g["type"], g["title"], g["metric"],
                g["target_value"], g["current_value"],
                g["owner"], g["status"],
            )
        print(f"Seeded {len(GOALS)} goals")

        # Sprint objectives
        for o in SPRINT_OBJECTIVES:
            await conn.execute(
                """INSERT INTO pm_sprint_objectives
                   (sprint_name, phase, title, metric, target, current_value, status)
                   VALUES ($1, $2, $3, $4, $5, $6, $7)
                   ON CONFLICT DO NOTHING""",
                o["sprint_name"], o["phase"], o["title"],
                o["metric"], o["target"], o["current_value"],
                o["status"],
            )
        print(f"Seeded {len(SPRINT_OBJECTIVES)} sprint objectives")

        # Verify
        goal_count = await conn.fetchval("SELECT COUNT(*) FROM pm_goals WHERE status='active'")
        obj_count = await conn.fetchval("SELECT COUNT(*) FROM pm_sprint_objectives WHERE status='active'")
        print(f"\nVerification: {goal_count} active goals, {obj_count} active sprint objectives")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(seed())
