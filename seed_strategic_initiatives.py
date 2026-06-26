#!/usr/bin/env python3
"""Seed the 5 critical strategic initiatives from the 2026-03-27 audit.

Usage:
    # Against local service
    python seed_strategic_initiatives.py http://localhost:8013

    # Against deployed service
    python seed_strategic_initiatives.py https://morning-meeting-service-xxxxx.run.app
"""
import sys
import json
import urllib.request
import urllib.error

INITIATIVES = [
    {
        "title": "Fix Messenger→App Funnel (97.4% failure rate)",
        "plain_english": "Only 3 of 117 quiz completers actually open the app. We need to find where users drop off and fix the bridge from Messenger to the PNLE app.",
        "category": "growth",
        "owner_agents": ["rafael", "shani"],
        "priority": "critical",
        "target_date": "2026-04-10",
        "target_metric": "25% Messenger-to-app conversion rate",
        "current_metric": "2.6% (3/117)",
        "the_80_20": "Deep link bridge + cookie race fix (commit 0a59a091fc) deployed but not measured yet. Instrument and measure first.",
    },
    {
        "title": "Revenue Validation — First FRA Conversation",
        "plain_english": "We have zero revenue conversations with Filipino Recruitment Agencies. The entire business model depends on selling qualified RN leads to FRAs. We need at least one real conversation.",
        "category": "revenue",
        "owner_agents": ["rafael", "viktor"],
        "priority": "critical",
        "target_date": "2026-04-17",
        "target_metric": "3 FRA conversations, 1 LOI signed",
        "current_metric": "$0 revenue, 0 FRA conversations",
        "the_80_20": "Identify top 5 FRAs from CA intel pipeline, cold outreach with student pipeline pitch.",
    },
    {
        "title": "Microservice Sprawl — 37 Services for 500 Users",
        "plain_english": "We have 37 microservices but only 500 daily users. This wastes compute, increases complexity, and slows every developer. We need to consolidate.",
        "category": "infrastructure",
        "owner_agents": ["dan", "sergey"],
        "priority": "high",
        "target_date": "2026-05-01",
        "target_metric": "Consolidate to ≤15 services, 50% compute cost reduction",
        "current_metric": "37 services, ~$X/month compute",
        "the_80_20": "Audit which services have <10 requests/day. Merge dormant services into consolidated backends.",
    },
    {
        "title": "Agent Compute Allocation — 25% on Internal Tooling",
        "plain_english": "A quarter of our AI agent compute goes to internal tooling rather than student-facing features. We need to rebalance toward product work.",
        "category": "infrastructure",
        "owner_agents": ["dan"],
        "priority": "high",
        "target_date": "2026-04-15",
        "target_metric": "≤10% agent compute on internal tooling, ≥70% on product",
        "current_metric": "25% internal, unknown product split",
        "the_80_20": "Tag every agent session by domain (product/internal/ops). Measure first, then redirect.",
    },
    {
        "title": "Analytics Blind Spot — Organic Users Not Instrumented",
        "plain_english": "We cannot see what organic users do in the app. No event tracking, no funnels, no retention data for users who find us without Messenger.",
        "category": "measurement",
        "owner_agents": ["ori", "alex"],
        "priority": "critical",
        "target_date": "2026-04-10",
        "target_metric": "PostHog events firing for all critical user flows (quiz start, quiz complete, study plan create, progress save)",
        "current_metric": "Zero organic user instrumentation",
        "the_80_20": "PostHog is integrated (analytics audit running today). Verify events fire for the 5 critical flows.",
    },
]


def seed(base_url: str):
    """POST each initiative to the API."""
    endpoint = f"{base_url.rstrip('/')}/api/v1/initiatives"
    created = 0
    errors = 0

    for init in INITIATIVES:
        data = json.dumps(init).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read())
                print(f"  ✅ Created: {result.get('title', init['title'])} (id={result.get('initiative_id', '?')})")
                created += 1
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            print(f"  ❌ Failed: {init['title']} — {e.code}: {body[:200]}")
            errors += 1
        except Exception as e:
            print(f"  ❌ Failed: {init['title']} — {e}")
            errors += 1

    print(f"\nDone: {created} created, {errors} errors")
    return errors == 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python seed_strategic_initiatives.py <base_url>")
        print("  e.g. python seed_strategic_initiatives.py http://localhost:8013")
        sys.exit(1)

    base = sys.argv[1]
    print(f"Seeding 5 strategic initiatives to {base}...")
    ok = seed(base)
    sys.exit(0 if ok else 1)
