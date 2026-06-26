"""
Tests for QW-10 backfill (#2591).

Six tests minimum (per parent task spec):
  1. empty source — no pm_updates, no gh_issues → all counters zero
  2. idempotency — running apply twice inserts on first, no-ops on second
  3. state mapping — closed→archived, shipped label→shipped, else→pending
  4. dedup — same (thinking_id, github_issue) is not double-inserted
  5. real-DB smoke — dry-run scans real pm_updates and finds GH refs
  6. malformed input — JSONB strings, missing fields, garbage shapes

Tests #2/#4/#5 use the `db` fixture from conftest.py — they are skipped if
no DATABASE_URL is set, and they use SAVEPOINT/rollback semantics so prod
data is not mutated permanently.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Make scripts/ importable
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import backfill_experiments_from_gh as bf  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# 1. Empty source — no inputs anywhere → all counters zero
# ─────────────────────────────────────────────────────────────────────────────


def test_empty_source_dry_run(db):
    """No pm_updates, no gh issues → nothing scanned, nothing inserted."""
    summary = bf.run_backfill(
        db,
        apply=False,
        skip_gh=True,
        pm_updates_override=[],
        gh_issues_override=[],
    )
    assert summary["scanned_pm_updates"] == 0
    assert summary["scanned_gh_issues"] == 0
    assert summary["inserted_from_pm_updates"] == 0
    assert summary["inserted_from_gh_only"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 3. State mapping (pure, no DB)
# ─────────────────────────────────────────────────────────────────────────────


def test_state_mapping():
    assert bf.derive_state(is_closed=True, labels=[]) == "archived"
    assert bf.derive_state(is_closed=True, labels=["shipped"]) == "archived"  # closed wins
    assert bf.derive_state(is_closed=False, labels=["shipped"]) == "shipped"
    assert bf.derive_state(is_closed=False, labels=["SHIPPED"]) == "shipped"  # case-insensitive
    assert bf.derive_state(is_closed=False, labels=["p1", "thinker-fleet"]) == "pending"
    assert bf.derive_state(is_closed=False, labels=[]) == "pending"


# ─────────────────────────────────────────────────────────────────────────────
# 6. Malformed input — extract_issue_refs + _safe_json + builder don't crash
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "texts,expected",
    [
        (("",), []),
        ((None, None), []),                              # None tolerated
        (("see #1102 and also #1102",), [1102]),         # dedup
        (("foo #482 bar #2466 baz",), [482, 2466]),
        (("commit abc123 not an issue", "#"), []),       # bare # ignored
        (("#1", "#99"), [99]),                            # 1-digit skipped, 2-digit kept (regex {2,6})
        (("#12", "#999999"), [12, 999999]),              # boundary widths
    ],
)
def test_extract_issue_refs(texts, expected):
    assert bf.extract_issue_refs(*texts) == expected


def test_build_row_from_pm_update_with_garbage_jsonb():
    """JSONB stored as a string, missing fields, weird shapes — should not raise."""
    pm = {
        "id": 99,
        "agent": "shani",
        "current_focus": "fix #1234",
        "goals_snapshot": "not-json-at-all",
        "planned_actions": [1, 2, 3],          # wrong top-level type
    }
    row = bf.build_row_from_pm_update(pm, 1234, issue_meta=None)
    assert row.github_issue == 1234
    assert row.thinking_id == 99
    assert row.state == "pending"              # no meta → pending
    assert row.problem_statement                # non-empty fallback
    assert "[backfill_gh:1234]" in row.outcome_summary


def test_build_row_from_gh_issue_no_pm():
    issue = {
        "number": 2591,
        "title": "[QW-10] backfill experiments",
        "body": "Scope...",
        "state": "OPEN",
        "labels": [{"name": "shipped"}],
    }
    row = bf.build_row_from_gh_issue(issue)
    assert row.github_issue == 2591
    assert row.thinking_id is None
    assert row.state == "shipped"
    assert "[backfill_gh:2591]" in row.outcome_summary


# ─────────────────────────────────────────────────────────────────────────────
# 5. Real-DB smoke — dry-run scans real pm_updates
# ─────────────────────────────────────────────────────────────────────────────


def test_dry_run_scans_real_pm_updates(db):
    """Real DB read, gh path skipped (deterministic, no network)."""
    summary = bf.run_backfill(db, apply=False, skip_gh=True)
    assert summary["applied"] is False
    assert summary["scanned_pm_updates"] >= 1, (
        "expected pm_updates rows referencing #NNN on this DB"
    )
    # Some of those rows must yield at least one candidate insert
    assert summary["inserted_from_pm_updates"] >= 1


# ─────────────────────────────────────────────────────────────────────────────
# 2. Idempotency + 4. Dedup — synthetic rows scoped to a fake agent name
# ─────────────────────────────────────────────────────────────────────────────


_AGENT = "shani-qw10-test"
_ISSUES = [987001, 987002]


def _fixture_pm_updates():
    """Two synthetic pm_updates-shaped dicts, each referencing one fake issue."""
    return [
        {
            "id": 901,
            "agent": _AGENT,
            "current_focus": f"work on #{_ISSUES[0]}",
            "goals_snapshot": {"problem_statement": "P1"},
            "planned_actions": {"reasoning": "R1"},
        },
        {
            "id": 902,
            "agent": _AGENT,
            "current_focus": f"work on #{_ISSUES[1]}",
            "goals_snapshot": {"problem_statement": "P2"},
            "planned_actions": {"reasoning": "R2"},
        },
    ]


def _fake_meta_lookup(n: int):
    return {
        "number": n,
        "state": "OPEN",
        "title": f"fake #{n}",
        "labels": [{"name": "thinker-fleet"}],
    }


def test_apply_then_reapply_is_idempotent(db):
    """First run inserts 2 rows; second run inserts 0 (dedup hit)."""
    pm_rows = _fixture_pm_updates()

    first = bf.run_backfill(
        db,
        apply=True,
        skip_gh=True,
        pm_updates_override=pm_rows,
        gh_issues_override=[],
        issue_meta_lookup=_fake_meta_lookup,
    )
    assert first["inserted_from_pm_updates"] == 2
    assert first["skipped_dedup"] == 0

    second = bf.run_backfill(
        db,
        apply=True,
        skip_gh=True,
        pm_updates_override=pm_rows,
        gh_issues_override=[],
        issue_meta_lookup=_fake_meta_lookup,
    )
    assert second["inserted_from_pm_updates"] == 0
    assert second["skipped_dedup"] == 2


def test_dedup_orphan_gh_path(db):
    """Orphan-issue path: re-running the same gh-issues list inserts no dups."""
    issues = [
        {
            "number": 987003,
            "title": "fake closed issue",
            "body": "body",
            "state": "CLOSED",
            "labels": [],
        }
    ]
    first = bf.run_backfill(
        db,
        apply=True,
        skip_gh=True,
        pm_updates_override=[],
        gh_issues_override=issues,
    )
    assert first["inserted_from_gh_only"] == 1

    second = bf.run_backfill(
        db,
        apply=True,
        skip_gh=True,
        pm_updates_override=[],
        gh_issues_override=issues,
    )
    assert second["inserted_from_gh_only"] == 0
    assert second["skipped_dedup"] == 1

    # Verify state was 'archived' (closed)
    cur = db.cursor()
    cur.execute("SELECT state FROM experiments WHERE github_issue = %s", (987003,))
    assert cur.fetchone()[0] == "archived"
    cur.close()
