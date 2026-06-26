"""
Tests for QW-5 daily founder digest (#2586).

Covers:
  1. format_digest_message — empty fleet payload (pure unit)
  2. format_digest_message — populated payload with risks
  3. _pick_risks — caps at 3 and severity ordering
  4. preview endpoint — real PSQL smoke (skipped if no DB)
  5. send endpoint — dry_run does NOT call MM
  6. send endpoint — error path when FOUNDER_DM_CHANNEL_ID unset
"""

from __future__ import annotations

import os
from unittest.mock import patch, AsyncMock

import pytest

from standup_routes import digest_routes


# ─────────────────────────────────────────────────────────────────────────────
# 1 — empty payload formatting (pure unit, no DB)
# ─────────────────────────────────────────────────────────────────────────────

def test_format_empty_fleet():
    payload = {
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
    msg = digest_routes.format_digest_message(payload)
    # #2659: plain-English digest. No "Fleet Status" header anymore.
    assert "Good morning" in msg
    assert "Doctor Rozen" in msg
    assert "Nothing significant" in msg or "fleet is quiet" in msg
    assert "Cost yesterday" in msg


# ─────────────────────────────────────────────────────────────────────────────
# 2 — populated payload formatting + length sanity
# ─────────────────────────────────────────────────────────────────────────────

def test_format_populated_with_risks_and_length_bound():
    payload = {
        "date_pht": "2026-04-28",
        "window_hours": 24,
        "cycles": {
            "per_agent": [
                {"agent_slug": "rafael", "total": 16, "failed": 0, "completed": 16, "running": 0, "cost_usd": 0.80},
                {"agent_slug": "shani", "total": 1, "failed": 1, "completed": 0, "running": 0, "cost_usd": 0.10},
            ],
            "total": 17, "failed": 1,
        },
        "bleeding_points": {
            "new": [], "new_count": 0,
            "open_critical": [
                {"domain": "funnel", "metric_name": "signup_conversion", "severity": "p0",
                 "description": "Conversion at 1.6%", "detected_at": "2026-04-27T00:00:00Z"},
            ],
            "open_critical_count": 1,
        },
        "hypotheses": {"new": [], "new_count": 2},
        "experiments": {"by_state": {"shipped": 1, "pending": 0}, "total": 1},
        "cost_usd": {"total_usd": 0.90, "source": "agent_cycles", "primitive_calls": 42},
        "stale_agents": [],
        "risks": [
            {"kind": "bleeding_point", "severity": "p0",
             "summary": "funnel/signup_conversion: Conversion at 1.6%"},
            {"kind": "cycle_failures", "severity": "p2",
             "summary": "shani: 1/1 cycles failed"},
        ],
    }
    msg = digest_routes.format_digest_message(payload)
    # #2659 plain-English assertions:
    assert "Good morning" in msg
    # Bleeding p0 surfaces in plain English with reference at end
    assert "1.6%" in msg or "BP #" in msg
    # 5-7 bullets total max
    assert msg.count("  • ") <= 7
    # No engineer-speak headers
    assert "TOP RISKS" not in msg
    assert "TOTAL: " not in msg
    # mobile-readable bound
    assert len(msg) <= 4000


# ─────────────────────────────────────────────────────────────────────────────
# 3 — risk picker caps and ordering
# ─────────────────────────────────────────────────────────────────────────────

def test_pick_risks_caps_at_three():
    open_bleeds = [
        {"domain": "d", "metric_name": f"m{i}", "severity": "p0", "description": f"desc{i}"}
        for i in range(5)
    ]
    cycles = {"per_agent": [{"agent_slug": "x", "total": 10, "failed": 5}]}
    stale = [{"agent_slug": "y", "age_seconds": 9999, "cadence_seconds": 60}]
    risks = digest_routes._pick_risks(open_bleeds, cycles, stale)
    assert len(risks) == digest_routes.MAX_HIGHLIGHTED_RISKS == 3
    # bleeding points come first
    assert all(r["kind"] == "bleeding_point" for r in risks)


# ─────────────────────────────────────────────────────────────────────────────
# 4 — preview endpoint real-DB smoke
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="No PSQL configured — smoke test skipped.",
)
def test_preview_smoke_real_db(client):
    r = client.get("/api/v1/digest/preview?window_hours=24")
    assert r.status_code == 200, r.text
    body = r.json()
    # required top-level keys
    for k in ("generated_at", "date_pht", "cycles", "bleeding_points",
              "hypotheses", "experiments", "cost_usd", "risks", "formatted_message"):
        assert k in body, f"missing key: {k}"
    assert isinstance(body["risks"], list)
    assert len(body["risks"]) <= 3
    assert "Good morning" in body["formatted_message"]


# ─────────────────────────────────────────────────────────────────────────────
# 5 — send dry_run does NOT call Mattermost
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="No PSQL — needs DB for build_digest_payload.",
)
def test_send_dry_run_does_not_post_to_mm(client, monkeypatch):
    monkeypatch.setenv("FOUNDER_DM_CHANNEL_ID", "test-founder-dm-channel")
    with patch.object(digest_routes, "_post_to_mattermost", new=AsyncMock(side_effect=AssertionError(
        "MM must NOT be called on dry_run"
    ))):
        r = client.post("/api/v1/digest/send", json={"dry_run": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dry_run"] is True
    assert body["channel_id"] == "test-founder-dm-channel"
    assert "message" in body and len(body["message"]) > 0


# ─────────────────────────────────────────────────────────────────────────────
# 6 — error path: missing FOUNDER_DM_CHANNEL_ID
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="No PSQL — needs DB for build_digest_payload.",
)
def test_send_refuses_without_channel(client, monkeypatch):
    monkeypatch.delenv("FOUNDER_DM_CHANNEL_ID", raising=False)
    r = client.post("/api/v1/digest/send", json={"dry_run": False})
    assert r.status_code == 400, r.text
    assert "FOUNDER_DM_CHANNEL_ID" in r.json()["detail"]
