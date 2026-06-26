#!/usr/bin/env python3
"""
Test script to check data gathering for overnight briefing.

Run with:
  cd services/13-morning-meeting-service
  python test_briefing.py

This tests:
1. Can we connect to the database?
2. Do the required tables exist?
3. What data is actually available?
4. Can we generate a briefing from real data?
"""

import asyncio
import os
import sys
import json
from datetime import datetime, timezone
from pprint import pprint

# Add service to path
sys.path.insert(0, os.path.dirname(__file__))

import asyncpg
from standup_db import DATABASE_URL


async def main():
    """Test data gathering."""
    print("=" * 80)
    print("OVERNIGHT BRIEFING DATA GATHERING TEST")
    print("=" * 80)

    # Connect to DB
    db_url = DATABASE_URL.replace("postgresql://", "postgres://")
    print(f"\n1. Connecting to: {db_url[:60]}...")

    try:
        pool = await asyncpg.create_pool(
            db_url,
            min_size=1,
            max_size=2,
            timeout=10.0,
        )
        print("   ✓ Connected")
    except Exception as e:
        print(f"   ✗ Connection failed: {e}")
        return

    async with pool.acquire() as conn:
        # Check which tables exist
        print("\n2. Checking required tables...")
        required = [
            "pm_goals",
            "pm_updates",
            "pm_sprint_objectives",
            "founder_decision_queue",
            "standup_health_escalations",
            "standup_strategic_observations",
        ]

        tables = await conn.fetch("""
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'public'
        """)
        table_names = [t["tablename"] for t in tables]

        for table in required:
            exists = table in table_names
            status = "✓" if exists else "✗"
            print(f"   {status} {table}")

        # Try to gather data from each table that exists
        print("\n3. Gathering data...")

        # Goals
        if "pm_goals" in table_names:
            try:
                rows = await conn.fetch("SELECT * FROM pm_goals LIMIT 5")
                print(f"   ✓ pm_goals: {len(rows)} rows")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ pm_goals: {e}")

        # PM Updates
        if "pm_updates" in table_names:
            try:
                rows = await conn.fetch("""
                    SELECT * FROM pm_updates
                    WHERE created_at > NOW() - INTERVAL '12 hours'
                    LIMIT 5
                """)
                print(f"   ✓ pm_updates: {len(rows)} rows (last 12h)")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ pm_updates: {e}")

        # Sprint objectives
        if "pm_sprint_objectives" in table_names:
            try:
                rows = await conn.fetch("""
                    SELECT * FROM pm_sprint_objectives
                    WHERE created_at > NOW() - INTERVAL '12 hours'
                    LIMIT 5
                """)
                print(f"   ✓ pm_sprint_objectives: {len(rows)} rows (last 12h)")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ pm_sprint_objectives: {e}")

        # Founder queue
        if "founder_decision_queue" in table_names:
            try:
                rows = await conn.fetch("""
                    SELECT id, github_issue, title, priority, status, submitted_at
                    FROM founder_decision_queue
                    WHERE status = 'pending'
                    LIMIT 5
                """)
                print(f"   ✓ founder_decision_queue: {len(rows)} pending items")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ founder_decision_queue: {e}")

        # Health escalations
        if "standup_health_escalations" in table_names:
            try:
                rows = await conn.fetch("""
                    SELECT * FROM standup_health_escalations
                    WHERE created_at > NOW() - INTERVAL '12 hours'
                    LIMIT 5
                """)
                print(f"   ✓ standup_health_escalations: {len(rows)} rows (last 12h)")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ standup_health_escalations: {e}")

        # Strategic observations
        if "standup_strategic_observations" in table_names:
            try:
                rows = await conn.fetch("""
                    SELECT * FROM standup_strategic_observations
                    WHERE created_at > NOW() - INTERVAL '12 hours'
                    LIMIT 5
                """)
                print(f"   ✓ standup_strategic_observations: {len(rows)} rows (last 12h)")
                if rows:
                    print(f"      Sample: {dict(rows[0])}")
            except Exception as e:
                print(f"   ✗ standup_strategic_observations: {e}")

    await pool.close()

    print("\n" + "=" * 80)
    print("DATA GATHERING TEST COMPLETE")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
