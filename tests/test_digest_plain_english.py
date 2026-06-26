"""
#2659 Part A — plain-English digest formatter tests.

Pure-unit (no DB, no network). Validate the new format:
  - empty fleet does not crash
  - 5-7 bullets total max
  - sections in correct order
  - long descriptions truncated at first sentence (not 80 chars)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Stub DATABASE_URL so importing digest_routes (and through it standup_db) works.
os.environ.setdefault("DATABASE_URL", "postgresql://stub:stub@127.0.0.1/stub")

SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

from standup_routes import digest_routes  # noqa: E402


def _empty_payload() -> dict:
    return {
        "date_pht": "2026-04-28",
        "window_hours": 24,
        "cycles": {"per_agent": [], "total": 0, "failed": 0},
        "bleeding_points": {"new": [], "new_count": 0, "open_critical": [], "open_critical_count": 0},
        "hypotheses": {"new": [], "new_count": 0},
        "experiments": {"by_state": {}, "total": 0},
        "cost_usd": {"total_usd": 0.0, "source": "agent_cycles", "primitive_calls": 0},
        "stale_agents": [],
        "risks": [],
    }


def test_empty_fleet_does_not_crash_and_uses_plain_english():
    msg = digest_routes.format_digest_message(_empty_payload())
    assert "Good morning, Doctor Rozen" in msg
    assert "Nothing significant" in msg or "fleet is quiet" in msg
    for forbidden in ("CYCLES", "TOP RISKS", "BLEEDING POINTS:", "HYPOTHESES:"):
        assert forbidden not in msg, f"engineer-speak '{forbidden}' leaked into digest"
    assert "Cost yesterday" in msg


def test_populated_fleet_caps_bullets_and_orders_sections():
    payload = _empty_payload()
    payload["cycles"] = {
        "per_agent": [
            {"agent_slug": "rafael", "total": 16, "failed": 0, "completed": 16, "running": 0, "cost_usd": 0.80},
            {"agent_slug": "shani", "total": 4, "failed": 2, "completed": 2, "running": 0, "cost_usd": 0.10},
        ],
        "total": 20, "failed": 2,
    }
    payload["bleeding_points"] = {
        "new": [], "new_count": 5,
        "open_critical": [
            {"id": 5795, "domain": "pm", "metric_name": "streak_push_users_24h", "severity": "p0",
             "description": "0 of 100 users got the streak push despite us claiming it shipped. Fix proposed.",
             "detected_at": "2026-04-27T00:00:00Z"},
            {"id": 5800, "domain": "funnel", "metric_name": "signup", "severity": "high",
             "description": "Signup conversion at 1.6% on prod.",
             "detected_at": "2026-04-27T00:00:00Z"},
        ],
        "open_critical_count": 2,
    }
    payload["experiments"] = {"by_state": {"pending": 34, "running": 1, "shipped": 0}, "total": 35}
    payload["hypotheses"] = {"new": [], "new_count": 2}
    payload["stale_agents"] = []
    payload["cost_usd"] = {"total_usd": 0.90, "source": "agent_cycles", "primitive_calls": 42}

    msg = digest_routes.format_digest_message(payload)

    bullet_count = msg.count("  • ")
    assert 1 <= bullet_count <= 7, f"expected 1..7 bullets, got {bullet_count}\n{msg}"

    sections_present = []
    for header_key, marker in [
        ("noticed", "fleet noticed"),
        ("working", "fleet is working"),
        ("waiting", "Waiting on you"),
    ]:
        idx = msg.find(marker)
        if idx >= 0:
            sections_present.append((idx, header_key))
    assert sections_present == sorted(sections_present), (
        f"sections out of order: {sections_present}"
    )

    assert "BP #5795" in msg
    assert "metric_name=" not in msg


def test_long_description_truncated_at_first_sentence_not_80_chars():
    long_desc = (
        "The streak-push lie is sitting at #1. "
        "Detailed evidence: cron has fired 47 times across the last week, "
        "each claiming to push N=100 users, but downstream FCM delivery logs "
        "show zero matching message IDs in any window we sampled."
    )
    payload = _empty_payload()
    payload["bleeding_points"] = {
        "new": [], "new_count": 0,
        "open_critical": [{
            "id": 1, "domain": "pm", "metric_name": "streak_push", "severity": "p0",
            "description": long_desc, "detected_at": "2026-04-27T00:00:00Z",
        }],
        "open_critical_count": 1,
    }
    msg = digest_routes.format_digest_message(payload)
    assert "The streak-push lie is sitting at #1" in msg
    assert "Detailed evidence" not in msg
    assert "cron has fired 47 times" not in msg
