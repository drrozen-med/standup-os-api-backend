"""
Tests for QW-3 backfill (#2584).

Six tests minimum:
  1. extract_bleeding_points: empty source row → empty list
  2. extract_bleeding_points: malformed JSONB (string, list, None) → safe fallback
  3. extract_hypothesis: missing reasoning → None
  4. classify_severity: bucket boundaries
  5. real-DB smoke: dry-run scans real pm_updates, returns >=1 hypothesis
  6. real-DB idempotency: applying twice does NOT duplicate counts on the
     2nd run (count assertion).

Tests #5/#6 use the `db` fixture from conftest.py — they are skipped if no
DATABASE_URL is set, and they use SAVEPOINT semantics so prod data is not
mutated permanently.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Make scripts/ importable
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backfill_pm_thinking as bp  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# 1. Empty source row → empty list (no crash)
# ─────────────────────────────────────────────────────────────────────────────

def test_extract_bleeding_points_empty_row():
    row = {"id": 1, "goals_snapshot": None, "planned_actions": None, "current_focus": None}
    assert bp.extract_bleeding_points(row) == []


# ─────────────────────────────────────────────────────────────────────────────
# 2. Malformed JSONB shapes do not crash
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "goals,planned",
    [
        ("not json", "{also-not}"),                          # malformed strings
        ([1, 2, 3], None),                                    # wrong top-level type
        ({"metrics_affected": "not a list"}, None),           # wrong inner type
        ({"metrics_affected": [None, 42, {"name": ""}]}, None),  # garbage entries
    ],
)
def test_extract_bleeding_points_malformed(goals, planned):
    row = {"id": 9, "goals_snapshot": goals, "planned_actions": planned, "current_focus": "x"}
    out = bp.extract_bleeding_points(row)
    assert out == []  # nothing usable


def test_extract_bleeding_points_happy_path():
    row = {
        "id": 100,
        "goals_snapshot": {
            "problem_statement": "signups dropped",
            "metrics_affected": [
                {"name": "signup_rate", "baseline": 0.31, "target": 0.36},
                {"name": "wake_up_conv", "baseline": 0.22, "target": 0.30},
            ],
        },
        "planned_actions": {"reasoning": "fix nudges"},
        "current_focus": "...",
    }
    out = bp.extract_bleeding_points(row)
    assert len(out) == 2
    assert {b.metric_name for b in out} == {"signup_rate", "wake_up_conv"}
    assert all("[pm_update:100]" in b.description for b in out)
    assert all(b.domain == "pm" for b in out)
    assert all(b.detected_by == "backfill_pm_thinking" for b in out)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Missing reasoning → no hypothesis
# ─────────────────────────────────────────────────────────────────────────────

def test_extract_hypothesis_missing_reasoning_returns_none():
    row = {"id": 5, "goals_snapshot": {}, "planned_actions": {}, "current_focus": ""}
    assert bp.extract_hypothesis(row) is None


def test_extract_hypothesis_happy():
    row = {
        "id": 7,
        "goals_snapshot": {"problem_statement": "P"},
        "planned_actions": {
            "reasoning": "we should ship the streak fix first because retention",
            "alternatives_rejected": [{"option": "wait", "rejected_because": "decay"}],
        },
        "current_focus": "",
    }
    h = bp.extract_hypothesis(row)
    assert h is not None
    assert h.domain == "pm"
    assert "[pm_update:7]" in h.evidence
    assert "alternatives_rejected" in h.evidence


# ─────────────────────────────────────────────────────────────────────────────
# 4. classify_severity bucket boundaries
# ─────────────────────────────────────────────────────────────────────────────

def test_classify_severity_buckets():
    assert bp.classify_severity(0.0, 1.0) == "high"     # 100% gap
    assert bp.classify_severity(0.7, 1.0) == "medium"   # 30%
    assert bp.classify_severity(0.95, 1.0) == "low"     # 5%
    assert bp.classify_severity(None, 1.0) == "medium"  # safe default
    assert bp.classify_severity("nan", "x") == "medium"


# ─────────────────────────────────────────────────────────────────────────────
# 5. Real-DB smoke: dry-run scans prod pm_updates and counts >=1 row
# ─────────────────────────────────────────────────────────────────────────────

def test_dry_run_scans_real_pm_updates(db):
    """Real DB read. dry-run does not write."""
    summary = bp.run_backfill(db, days=60, apply=False)
    assert summary["applied"] is False
    assert summary["scanned_pm_thinking_rows"] >= 1, (
        "expected at least one pm_thinking row in last 60 days on this DB"
    )
    # If we have rows we should also have at least 1 candidate hypothesis
    assert summary["hypotheses_inserted"] >= 1


# ─────────────────────────────────────────────────────────────────────────────
# 6. Real-DB idempotency + count assertion
# ─────────────────────────────────────────────────────────────────────────────

_SYNTHETIC_METRIC = "qw3_test_idempotency_metric"
_SYNTHETIC_AGENT = "shani-qw3-test"


def _seed_synthetic_pm_updates(cur, n: int = 2) -> None:
    """Insert N pm_updates rows with the synthetic test agent/metric."""
    for i in range(n):
        cur.execute(
            """
            INSERT INTO pm_updates (agent, update_type, current_focus, goals_snapshot, planned_actions)
            VALUES (%s, 'thinking_complete', %s, %s::jsonb, %s::jsonb)
            """,
            (
                _SYNTHETIC_AGENT,
                f"focus-{i}",
                f'{{"problem_statement":"P{i}","metrics_affected":[{{"name":"{_SYNTHETIC_METRIC}_{i}","baseline":0.1,"target":0.5}}]}}',
                f'{{"reasoning":"qw3-reasoning-{i}"}}',
            ),
        )


def test_apply_then_reapply_is_idempotent(db):
    """
    Seed N synthetic pm_thinking rows, apply backfill twice, verify:
      - 1st run inserts >= N rows in each list
      - 2nd run inserts 0 (idempotent)
    No commit happens (run_backfill no longer commits) — rollback in fixture
    teardown reverts everything.
    """
    cur = db.cursor()
    n = 3
    _seed_synthetic_pm_updates(cur, n=n)

    # Need to filter to just our synthetic rows. Patch fetch to scope by agent.
    original_fetch = bp.fetch_pm_thinking_rows

    def scoped_fetch(conn, days):
        c = conn.cursor()
        c.execute(
            """
            SELECT id, agent, update_type, current_focus, goals_snapshot, planned_actions, created_at
            FROM pm_updates
            WHERE update_type = 'thinking_complete' AND agent = %s
            ORDER BY created_at DESC
            """,
            (_SYNTHETIC_AGENT,),
        )
        cols = [d[0] for d in c.description]
        rows = [dict(zip(cols, r)) for r in c.fetchall()]
        c.close()
        return rows

    bp.fetch_pm_thinking_rows = scoped_fetch
    try:
        first = bp.run_backfill(db, days=1, apply=True)
        assert first["applied"] is True
        assert first["scanned_pm_thinking_rows"] == n
        assert first["bleeding_inserted"] == n
        assert first["hypotheses_inserted"] == n

        second = bp.run_backfill(db, days=1, apply=True)
        assert second["scanned_pm_thinking_rows"] == n
        assert second["bleeding_inserted"] == 0, (
            f"expected 0 new bleeding_points on 2nd run, got {second['bleeding_inserted']}"
        )
        assert second["hypotheses_inserted"] == 0, (
            f"expected 0 new hypotheses on 2nd run, got {second['hypotheses_inserted']}"
        )
    finally:
        bp.fetch_pm_thinking_rows = original_fetch
        cur.close()


# ─────────────────────────────────────────────────────────────────────────────
# Bonus: dedup within a single run — two pm_updates rows referencing the same
# metric_name produce only one bleeding_point insert.
# ─────────────────────────────────────────────────────────────────────────────

def test_intra_run_dedup_via_partial_unique_index(db):
    """
    Insert two synthetic pm_updates rows that emit the SAME metric_name; the
    partial unique index `idx_bleeding_unique_open` must dedup so only 1
    bleeding_point lands.
    """
    metric = "qw3_dedup_collision_metric"
    agent = "shani-qw3-dedup"
    cur = db.cursor()
    for i in range(2):
        cur.execute(
            """
            INSERT INTO pm_updates (agent, update_type, current_focus, goals_snapshot, planned_actions)
            VALUES (%s, 'thinking_complete', %s, %s::jsonb, %s::jsonb)
            """,
            (
                agent, f"f{i}",
                f'{{"problem_statement":"p{i}","metrics_affected":[{{"name":"{metric}","baseline":0.{i+1},"target":0.5}}]}}',
                f'{{"reasoning":"r{i}"}}',
            ),
        )

    original_fetch = bp.fetch_pm_thinking_rows

    def scoped_fetch(conn, days):
        c = conn.cursor()
        c.execute(
            "SELECT id, agent, update_type, current_focus, goals_snapshot, planned_actions, created_at "
            "FROM pm_updates WHERE update_type='thinking_complete' AND agent=%s ORDER BY created_at DESC",
            (agent,),
        )
        cols = [d[0] for d in c.description]
        rows = [dict(zip(cols, r)) for r in c.fetchall()]
        c.close()
        return rows

    bp.fetch_pm_thinking_rows = scoped_fetch
    try:
        cur.execute("SELECT COUNT(*) FROM bleeding_points WHERE metric_name=%s", (metric,))
        before = cur.fetchone()[0]
        summary = bp.run_backfill(db, days=1, apply=True)
        cur.execute("SELECT COUNT(*) FROM bleeding_points WHERE metric_name=%s", (metric,))
        after = cur.fetchone()[0]
        # Exactly 1 inserted despite 2 source rows (dedup'd)
        assert after - before == 1
        assert summary["bleeding_inserted"] == 1
        # But two hypotheses (no dedup index) — both reasoning rows persist
        assert summary["hypotheses_inserted"] == 2
    finally:
        bp.fetch_pm_thinking_rows = original_fetch
        cur.close()
