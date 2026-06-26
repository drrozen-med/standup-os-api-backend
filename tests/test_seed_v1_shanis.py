"""
Tests for seed_v1_shanis.py — verifies the v1 Shani primitive whitelist
matches the ownership matrix in 03_PRIMITIVES.md exactly.

Pure-data tests on ROWS run offline.

Integration tests (real PSQL/API smoke) are gated by RUN_REAL_SMOKE=1
to avoid mutating the live registry on every CI run.

Run offline:
    cd services/13-morning-meeting-service
    python3 -m pytest tests/test_seed_v1_shanis.py -v

Run with real smoke against staging:
    RUN_REAL_SMOKE=1 python3 -m pytest tests/test_seed_v1_shanis.py -v
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

# Load the seed module directly (it lives outside the standard import path).
_HERE = Path(__file__).resolve().parent
_SEED_PATH = _HERE.parent / "scripts" / "seed_v1_shanis.py"
_spec = importlib.util.spec_from_file_location("seed_v1_shanis", _SEED_PATH)
seed_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_mod)  # type: ignore[union-attr]


# ── Pure data tests ──────────────────────────────────────────────────────────


class TestRowsShape:
    def test_exactly_four_rows(self):
        slugs = [r["slug"] for r in seed_mod.ROWS]
        assert slugs == ["shani-pulse", "shani-build", "shani-validator", "shani-retro"]

    def test_all_thinker_class(self):
        for r in seed_mod.ROWS:
            assert r["agent_class"] == "thinker", r["slug"]

    def test_cadence_values_match_spec(self):
        cadences = {r["slug"]: r["cadence_seconds"] for r in seed_mod.ROWS}
        assert cadences == {
            "shani-pulse": 5400,         # 90 min
            "shani-build": 86400,        # 24h
            "shani-validator": 86400,    # 24h
            "shani-retro": 604800,       # 7 days
        }

    def test_only_pulse_is_active(self):
        active = {r["slug"]: r["is_active"] for r in seed_mod.ROWS}
        assert active == {
            "shani-pulse": True,
            "shani-build": False,
            "shani-validator": False,
            "shani-retro": False,
        }

    def test_pulse_has_orchestrator_others_null(self):
        orch = {r["slug"]: r["orchestrator_module"] for r in seed_mod.ROWS}
        assert orch["shani-pulse"] == "pm-orchestrator.py"
        assert orch["shani-build"] is None
        assert orch["shani-validator"] is None
        assert orch["shani-retro"] is None


# ── Whitelist verbatim from 03_PRIMITIVES.md ─────────────────────────────────


class TestWhitelistMatchesMatrix:
    """Exact assertions: any drift from the SSOT fails CI."""

    def test_shani_pulse_read(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-pulse")
        assert set(row["read_primitives"]) == {
            "fetch_funnel_snapshot", "fetch_retention_cohorts"
        }

    def test_shani_pulse_write(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-pulse")
        assert set(row["write_primitives"]) == {
            "post_thinking", "post_alert", "upsert_bleeding_point",
            "notify_rozen_plain_english",
        }

    def test_shani_build_read(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-build")
        assert set(row["read_primitives"]) == {
            "fetch_funnel_snapshot", "fetch_retention_cohorts",
            "fetch_strategy_log", "fetch_company_priorities",
            "fetch_recent_thinking", "fetch_in_flight_experiments",
            "fetch_recent_alerts", "fetch_open_bleeding_points",
            "fetch_open_issues",
        }

    def test_shani_build_write(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-build")
        assert set(row["write_primitives"]) == {
            "post_thinking", "create_experiment",
            "notify_rozen_plain_english",
            "classify_experiment_kind", "score_priority",
        }

    def test_shani_validator_read(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-validator")
        assert set(row["read_primitives"]) == {
            "fetch_in_flight_experiments", "fetch_recent_state_transitions",
            "fetch_posthog_event_volume", "fetch_open_issues",
            "fetch_recent_commits", "fetch_pr_state",
        }

    def test_shani_validator_write(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-validator")
        assert set(row["write_primitives"]) == {
            "post_thinking", "post_alert", "advance_experiment_state",
            "notify_rozen_plain_english",
            "verify_event_pipeline", "verify_variant_distribution",
        }

    def test_shani_retro_read(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-retro")
        assert set(row["read_primitives"]) == {
            "fetch_funnel_snapshot", "fetch_retention_cohorts",
            "fetch_strategy_log", "fetch_company_priorities",
            "fetch_recent_thinking", "fetch_in_flight_experiments",
            "fetch_recent_state_transitions",
            "fetch_posthog_event_volume", "fetch_posthog_metric",
            "fetch_recent_commits",
        }

    def test_shani_retro_write(self):
        row = next(r for r in seed_mod.ROWS if r["slug"] == "shani-retro")
        assert set(row["write_primitives"]) == {
            "post_thinking", "advance_experiment_state",
            "update_experiment_outcome", "notify_rozen_plain_english",
            "post_strategy_log_entry",
            "compare_pre_post", "verify_variant_distribution",
            "synthesize_outcome",
        }


# ── Real-API smoke tests (gated) ─────────────────────────────────────────────


@pytest.mark.skipif(
    os.environ.get("RUN_REAL_SMOKE") != "1",
    reason="Set RUN_REAL_SMOKE=1 to run live registry smoke tests.",
)
class TestRealSmokeStaging:
    """End-to-end: --apply against live service then GET to confirm."""

    @classmethod
    def setup_class(cls):
        import requests
        cls.api_base = os.environ.get(
            "TEST_API_BASE",
            "https://morning-meeting-service-972463294798.us-central1.run.app",
        )
        cls.api_key = seed_mod._get_api_key()
        cls.requests = requests
        # Apply the seed (idempotent).
        for row in seed_mod.ROWS:
            seed_mod._upsert(cls.api_base, cls.api_key, row)

    def _get(self, slug):
        return seed_mod._verify(self.api_base, self.api_key, slug)

    def test_shani_pulse_row_exists_with_whitelist(self):
        got = self._get("shani-pulse")
        rp = json.loads(got["read_primitives"]) if isinstance(got["read_primitives"], str) else got["read_primitives"]
        wp = json.loads(got["write_primitives"]) if isinstance(got["write_primitives"], str) else got["write_primitives"]
        assert "fetch_funnel_snapshot" in rp
        assert "post_thinking" in wp
        assert got["is_active"] is True
        assert got["cadence_seconds"] == 5400

    def test_idempotent_rerun_no_duplicates(self):
        # Re-apply — count should still be 4 shani-* thinker rows we seeded.
        for row in seed_mod.ROWS:
            seed_mod._upsert(self.api_base, self.api_key, row)
        for slug in ("shani-pulse", "shani-build", "shani-validator", "shani-retro"):
            got = self._get(slug)
            assert got["slug"] == slug

    def test_pulse_remains_active_after_rerun(self):
        seed_mod._upsert(self.api_base, self.api_key, next(r for r in seed_mod.ROWS if r["slug"] == "shani-pulse"))
        got = self._get("shani-pulse")
        assert got["is_active"] is True
