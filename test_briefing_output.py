#!/usr/bin/env python3
"""
Test briefing generation with mock data.

This shows what the briefing endpoint returns without needing actual database.

Run with:
  cd services/13-morning-meeting-service
  python test_briefing_output.py
"""

import asyncio
import json
from datetime import datetime, timezone
import sys
import os

# Temporarily disable DB requirement
os.environ["DATABASE_URL"] = "postgresql://user:pass@localhost/db"

from standup_routes.briefing_routes import (
    NorthStarMetric,
    NorthStar,
    BriefingItem,
    AgentBriefing,
    FounderInboxItem,
    AgentHealth,
    OvernightBriefing,
    generate_north_star_briefing,
    generate_agent_briefing,
    generate_agent_health_briefing,
    format_metric_status,
    metric_tts_text,
)


async def main():
    """Test briefing generation with mock data."""
    print("=" * 80)
    print("OVERNIGHT BRIEFING — MOCK OUTPUT TEST")
    print("=" * 80)

    # Create mock data
    print("\n1. Creating mock north star goals...")
    mock_goals = [
        {
            "id": 1,
            "goal_name": "DAU",
            "metric_name": "Daily Active Users",
            "current_value": 18,
            "target_value": 400,
            "unit": "users",
            "direction": "up",
            "status": "at_risk",
            "last_updated_at": datetime.now(timezone.utc),
        },
        {
            "id": 2,
            "goal_name": "D7 Retention",
            "metric_name": "7-day retention",
            "current_value": 31,
            "target_value": 36,
            "unit": "%",
            "direction": "up",
            "status": "at_risk",
            "last_updated_at": datetime.now(timezone.utc),
        },
        {
            "id": 3,
            "goal_name": "MCQ Completion",
            "metric_name": "MCQs completed (30+)",
            "current_value": 4,
            "target_value": 50,
            "unit": "students",
            "direction": "up",
            "status": "off_track",
            "last_updated_at": datetime.now(timezone.utc),
        },
    ]
    print(f"   ✓ Created {len(mock_goals)} goals")

    # Generate north star briefing
    print("\n2. Generating north star briefing...")
    north_star = await generate_north_star_briefing(mock_goals)
    print(f"   ✓ Generated {len(north_star.metrics)} metrics")
    print(f"   TTS Summary: {north_star.tts_summary[:100]}...")

    # Create mock agent updates
    print("\n3. Creating mock agent updates...")
    mock_updates = [
        {
            "id": 1,
            "agent_name": "shani",
            "update_type": "thinking_complete",
            "problem_statement": "Student funnel leakage analysis",
            "metrics_affected": "DAU retention",
            "reasoning": "Analyzed 10K sessions and found 60% drop at assessment stage. Root cause: difficulty rating. Proposed personalized difficulty scaling.",
            "decision_text": None,
            "github_issues": ["#1215", "#1216"],
            "created_at": datetime.now(timezone.utc),
        },
        {
            "id": 2,
            "agent_name": "shani",
            "update_type": "decision",
            "problem_statement": "Implement adaptive difficulty",
            "metrics_affected": "Expected 25% retention gain",
            "reasoning": "Approved moving forward with A/B test in Philippines. Test will run for 1 week with 20% of new users.",
            "decision_text": "Approved for A/B test",
            "github_issues": ["#1217"],
            "created_at": datetime.now(timezone.utc),
        },
        {
            "id": 3,
            "agent_name": "alex",
            "update_type": "thinking_complete",
            "problem_statement": "Cloud Run deployment latency",
            "metrics_affected": "API response time",
            "reasoning": "Investigated 50ms latency spike in morning meeting service. Found N+1 query in section prep. Optimized with batch fetch.",
            "decision_text": None,
            "github_issues": ["#1210"],
            "created_at": datetime.now(timezone.utc),
        },
        {
            "id": 4,
            "agent_name": "alex",
            "update_type": "decision",
            "problem_statement": "Add query caching layer",
            "metrics_affected": "99th percentile latency",
            "reasoning": "Deployed Redis cache for section prep data. Reduced cache miss latency from 500ms to 50ms.",
            "decision_text": "Deployed to production",
            "github_issues": ["#1211"],
            "created_at": datetime.now(timezone.utc),
        },
        {
            "id": 5,
            "agent_name": "rafael",
            "update_type": "observation",
            "problem_statement": "FRA outreach metrics",
            "metrics_affected": "Recruitment pipeline",
            "reasoning": "Outreach to 12 FRAs in Metro Manila. 3 responded positively. Follow-up meetings scheduled for next week.",
            "decision_text": None,
            "github_issues": [],
            "created_at": datetime.now(timezone.utc),
        },
    ]
    print(f"   ✓ Created {len(mock_updates)} updates")

    # Generate per-agent briefings
    print("\n4. Generating agent briefings...")
    agents_dict = {}
    for update in mock_updates:
        agent = update.get("agent_name", "unknown")
        if agent not in agents_dict:
            agents_dict[agent] = []
        agents_dict[agent].append(update)

    agent_briefings = []
    for agent_name in sorted(agents_dict.keys()):
        briefing = await generate_agent_briefing(agents_dict[agent_name], agent_name)
        agent_briefings.append(briefing)
        print(f"   ✓ {agent_name}: {briefing.thinking_cycles} cycles, {briefing.decisions_made} decisions")

    # Create mock founder inbox
    print("\n5. Creating mock founder queue items...")
    mock_queue = [
        {
            "id": 1,
            "github_issue": "#1220",
            "title": "Approve MCQ replacement budget",
            "plain_english": "Need $800 for replacing 20 low-quality MCQs with new content.",
            "priority": "high",
            "category": "approval",
            "blocked_agents": ["shani"],
            "submitted_at": datetime.now(timezone.utc),
            "days_waiting": 2.5,
        },
        {
            "id": 2,
            "github_issue": "#1221",
            "title": "Prioritize FRA partnership vs organic growth",
            "plain_english": "Should we focus engineering on FRA API or student onboarding funnel?",
            "priority": "urgent",
            "category": "decision",
            "blocked_agents": ["alex", "rafael"],
            "submitted_at": datetime.now(timezone.utc),
            "days_waiting": 0.5,
        },
    ]
    print(f"   ✓ Created {len(mock_queue)} queue items")

    inbox_items = [
        FounderInboxItem(
            id=item.get("id"),
            github_issue=item.get("github_issue", "unknown"),
            title=item.get("title", "Untitled"),
            plain_english=item.get("plain_english", ""),
            priority=item.get("priority", "normal"),
            category=item.get("category", "decision"),
            blocked_agents=item.get("blocked_agents") or [],
            days_waiting=float(item.get("days_waiting", 0) or 0),
        )
        for item in mock_queue
    ]

    # Create mock incidents
    print("\n6. Creating mock health incidents...")
    mock_incidents = [
        {
            "id": 1,
            "agent_name": "alex",
            "incident_type": "timeout",
            "description": "Cloud Run request timeout during sync",
            "severity": "warning",
            "status": "resolved",
            "created_at": datetime.now(timezone.utc),
        },
    ]
    print(f"   ✓ Created {len(mock_incidents)} incidents")

    agent_health = await generate_agent_health_briefing(mock_incidents)

    # Build complete briefing
    print("\n7. Building complete briefing...")
    briefing = OvernightBriefing(
        generated_at=datetime.now(timezone.utc),
        time_window="22:00 → 06:00 PHT",
        north_star=north_star,
        agents=agent_briefings,
        founder_inbox=inbox_items,
        agent_health=agent_health,
        briefing_duration_minutes=5,
    )
    print(f"   ✓ Briefing complete")

    # Print summary
    print("\n" + "=" * 80)
    print("BRIEFING SUMMARY")
    print("=" * 80)
    print(f"\nGenerated: {briefing.generated_at.isoformat()}")
    print(f"Duration: ~{briefing.briefing_duration_minutes} minutes")
    print(f"\nNorth Star Status:")
    print(f"  {briefing.north_star.tts_summary}")

    print(f"\nAgent Activity ({len(briefing.agents)} agents):")
    for agent in briefing.agents:
        print(f"  • {agent.name} ({agent.role}): {agent.thinking_cycles} cycles, {agent.decisions_made} decisions")
        print(f"    → {agent.tts_intro}")

    print(f"\nFounder Inbox ({len(briefing.founder_inbox)} items):")
    for item in briefing.founder_inbox:
        print(f"  • [{item.priority.upper()}] {item.title} ({item.github_issue})")
        print(f"    Waiting: {item.days_waiting:.1f} days | Blocked: {', '.join(item.blocked_agents)}")

    print(f"\nAgent Health:")
    print(f"  {briefing.agent_health.tts_summary}")

    # Print full JSON
    print("\n" + "=" * 80)
    print("FULL JSON RESPONSE")
    print("=" * 80)
    briefing_json = briefing.model_dump_json(indent=2)
    print(briefing_json[:2000])
    if len(briefing_json) > 2000:
        print(f"\n... (truncated, total {len(briefing_json)} chars)")


if __name__ == "__main__":
    asyncio.run(main())
