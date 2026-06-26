"""
Tests for the Fleet Control toolbelt (#2665).

Coverage:
  1. trigger-cycle on shani-validator → fires + creates agent_cycles row     [real PSQL]
  2. trigger-cycle dry_run → no DB write side-effect on experiments         [real PSQL]
  3. trigger-cycle on agent without orchestrator_module → 400 + Sentry      [TDD-Sentry-roundtrip, opt]
  4. trigger-cycle on unknown slug → 404                                    [unit]
  5. run-retro-now happy path (real shipped exp) → outcome populated         [real PSQL]
  6. run-retro-now dry_run → no DB writes                                    [real PSQL]
  7. last-cycle returns most recent of 2 cycles, with duration               [real PSQL]
  8. last-cycle on agent with no cycles → 200 + last_cycle=null              [real PSQL]

Tests gated on DATABASE_URL/TEST_DATABASE_URL use the `client` fixture from
tests/conftest.py and are auto-skipped without a configured DB.

Sentry-roundtrip test (#3) is gated on RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN +
SENTRY_PERSONAL_AUTH_TOKEN per the existing convention in
test_cycle_telemetry_sentry.py.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

import pytest

# Make sure both the service module and the tests dir are importable.
SERVICE_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVICE_DIR))
sys.path.insert(0, str(TESTS_DIR))


# ── Helpers ─────────────────────────────────────────────────────────────────


def _seed_committed(db_url: str, sql: str, *params) -> None:
    """Insert/update with autocommit so the API route (separate asyncpg pool)
    can see the row. Caller is responsible for cleanup."""
    import psycopg2
    conn = psycopg2.connect(db_url)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
    finally:
        conn.close()


def _delete_committed(db_url: str, sql: str, *params) -> None:
    _seed_committed(db_url, sql, *params)


# ── Test 4 — unknown slug → 404 ─────────────────────────────────────────────


def test_trigger_cycle_unknown_slug_returns_404(client):
    """Adversarial input — no Sentry capture expected."""
    resp = client.post(
        "/api/v1/agents/__definitely_not_a_real_agent__/trigger-cycle",
        json={"dry_run": True},
    )
    assert resp.status_code == 404, resp.text
    assert "not found" in str(resp.json()).lower()


# ── Test 8 — last-cycle with no cycles → null ───────────────────────────────


def test_last_cycle_returns_null_when_no_cycles(client, db_url):
    slug = f"fleetctl-test-empty-{uuid.uuid4().hex[:8]}"
    _seed_committed(
        db_url,
        """INSERT INTO agents (slug, name, agent_class, status, is_active)
           VALUES (%s, %s, 'worker', 'idle', true)
           ON CONFLICT (slug) DO NOTHING""",
        slug, "fleetctl test empty",
    )
    try:
        resp = client.get(f"/api/v1/agents/{slug}/last-cycle")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["slug"] == slug
        assert data["last_cycle"] is None
    finally:
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)


# ── Test 7 — last-cycle returns most recent + duration ──────────────────────


def test_last_cycle_returns_most_recent_with_duration(client, db_url):
    slug = f"fleetctl-test-mr-{uuid.uuid4().hex[:8]}"
    _seed_committed(
        db_url,
        """INSERT INTO agents (slug, name, agent_class, status, is_active)
           VALUES (%s, %s, 'worker', 'idle', true)
           ON CONFLICT (slug) DO NOTHING""",
        slug, "fleetctl test mr",
    )
    older_id = str(uuid.uuid4())
    newer_id = str(uuid.uuid4())
    try:
        _seed_committed(
            db_url,
            """INSERT INTO agent_cycles (id, agent_slug, cycle_kind, started_at, ended_at,
                                          status, output_summary)
               VALUES (%s, %s, 'pulse', now() - interval '1 hour',
                       now() - interval '58 minutes', 'completed', 'older summary')""",
            older_id, slug,
        )
        _seed_committed(
            db_url,
            """INSERT INTO agent_cycles (id, agent_slug, cycle_kind, started_at, ended_at,
                                          status, output_summary)
               VALUES (%s, %s, 'pulse', now() - interval '5 minutes',
                       now() - interval '4 minutes', 'completed', 'newer summary')""",
            newer_id, slug,
        )

        resp = client.get(f"/api/v1/agents/{slug}/last-cycle")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        lc = data["last_cycle"]
        assert lc is not None
        assert lc["cycle_id"] == newer_id
        assert lc["output_summary"] == "newer summary"
        assert lc["duration_seconds"] is not None
        assert 30 <= lc["duration_seconds"] <= 300, lc["duration_seconds"]
    finally:
        _delete_committed(db_url,
                          "DELETE FROM agent_cycles WHERE id IN (%s, %s)",
                          older_id, newer_id)
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)


# ── Test 1 + 2 — trigger-cycle on shani-validator (real + dry_run) ──────────


def _make_validator_agent_row(db_url: str, slug: str) -> None:
    _seed_committed(
        db_url,
        """INSERT INTO agents (slug, name, agent_class, status,
                                orchestrator_module, is_active)
           VALUES (%s, %s, 'thinker', 'idle', %s, true)
           ON CONFLICT (slug) DO UPDATE SET orchestrator_module = EXCLUDED.orchestrator_module""",
        slug, "fleetctl validator", "validator-orchestrator.py",
    )


def test_trigger_cycle_shani_validator_creates_cycle_row(client, db_url, monkeypatch):
    """The validator's run_cycle is callable in-process and inserts an
    agent_cycles row via instrumented_cycle. We don't need any 'ready'
    experiments for this — an empty cycle still records telemetry.
    """
    monkeypatch.setenv("DATABASE_URL", db_url)
    slug = f"fleetctl-validator-{uuid.uuid4().hex[:8]}"
    _make_validator_agent_row(db_url, slug)
    try:
        resp = client.post(
            f"/api/v1/agents/{slug}/trigger-cycle",
            json={"cycle_kind": "validator", "dry_run": True},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["slug"] == slug
        assert body["cycle_kind"] == "validator"
        assert body["dry_run"] is True
        assert body["cycle_id"], "cycle_id should come from agent_cycles"

        import psycopg2
        conn = psycopg2.connect(db_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, cycle_kind FROM agent_cycles "
                    "WHERE agent_slug = %s ORDER BY started_at DESC LIMIT 1",
                    (slug,),
                )
                row = cur.fetchone()
            assert row is not None
            assert row[0] in ("completed", "running")
            assert row[1] == "validator"
        finally:
            conn.close()
    finally:
        _delete_committed(db_url, "DELETE FROM agent_cycles WHERE agent_slug = %s", slug)
        _delete_committed(db_url, "DELETE FROM agent_heartbeats WHERE agent_slug = %s", slug)
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)


def test_trigger_cycle_dry_run_does_not_advance_experiments(client, db_url, monkeypatch):
    """dry_run=True → validator must NOT mutate any experiments.state.

    Seed a 'shipped' experiment past its signal window, fire dry-run trigger,
    assert state is still 'shipped' and outcome_metric is still NULL.
    """
    monkeypatch.setenv("DATABASE_URL", db_url)
    slug = f"fleetctl-validator-dry-{uuid.uuid4().hex[:8]}"
    _make_validator_agent_row(db_url, slug)
    exp_id = str(uuid.uuid4())
    retro_query = json.dumps({
        "source": "psql.events",
        "table": "events",
        "metric_fn": "count_distinct",
        "filter": {"event": "fleetctl_synthetic_event"},
        "min_sample_per_arm": 1,
    })
    _seed_committed(
        db_url,
        """INSERT INTO experiments
             (id, domain, authored_by, problem_statement, hypothesis,
              retro_metric_query, min_sample_size, expected_signal_hours,
              state, shipped_at, baseline_metric)
           VALUES (%s, 'pm', 'fleetctl-test', 'p', 'h',
                   %s::jsonb, 1, 1, 'shipped',
                   now() - interval '2 hours', 1.0)""",
        exp_id, retro_query,
    )
    try:
        resp = client.post(
            f"/api/v1/agents/{slug}/trigger-cycle",
            json={"cycle_kind": "validator", "dry_run": True},
        )
        assert resp.status_code == 200, resp.text
        import psycopg2
        conn = psycopg2.connect(db_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT state, outcome_metric FROM experiments WHERE id = %s",
                    (exp_id,),
                )
                state, outcome = cur.fetchone()
        finally:
            conn.close()
        assert state == "shipped", f"dry_run leaked a state change: {state}"
        assert outcome is None, f"dry_run leaked outcome_metric: {outcome}"
    finally:
        _delete_committed(db_url, "DELETE FROM experiments WHERE id = %s", exp_id)
        _delete_committed(db_url, "DELETE FROM agent_cycles WHERE agent_slug = %s", slug)
        _delete_committed(db_url, "DELETE FROM agent_heartbeats WHERE agent_slug = %s", slug)
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)


# ── Test 3 — missing orchestrator → 400 (and Sentry capture if DSN set) ─────


def test_trigger_cycle_missing_orchestrator_returns_400(client, db_url):
    slug = f"fleetctl-no-orch-{uuid.uuid4().hex[:8]}"
    _seed_committed(
        db_url,
        """INSERT INTO agents (slug, name, agent_class, status, is_active,
                                orchestrator_module)
           VALUES (%s, %s, 'worker', 'idle', true, NULL)
           ON CONFLICT (slug) DO NOTHING""",
        slug, "fleetctl no orch",
    )
    try:
        resp = client.post(f"/api/v1/agents/{slug}/trigger-cycle",
                           json={"dry_run": True})
        assert resp.status_code == 400, resp.text
        detail = resp.json().get("detail")
        assert isinstance(detail, dict)
        assert detail.get("error") == "MISSING_ORCHESTRATOR"
        if os.environ.get("SENTRY_DSN"):
            assert detail.get("sentry_event_id"), "expected sentry_event_id"
    finally:
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)


@pytest.mark.sentry_roundtrip
def test_trigger_cycle_missing_orchestrator_sentry_roundtrip(client, db_url):
    """TDD-Sentry-roundtrip: the 400 path emits a tagged event the Sentry HTTP
    API can find. Gated on RUN_SENTRY_ROUNDTRIP=1 + DSN + token.
    """
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip tests")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip tests")

    test_run_id = f"fleetctl-no-orch-{uuid.uuid4()}"

    import sentry_sdk
    import standup_routes.fleet_control as fc
    fc._SENTRY_INITED = False
    fc._maybe_init_sentry()
    sentry_sdk.set_tag("test_run_id", test_run_id)

    slug = f"fleetctl-rt-{uuid.uuid4().hex[:8]}"
    _seed_committed(
        db_url,
        """INSERT INTO agents (slug, name, agent_class, status, is_active,
                                orchestrator_module)
           VALUES (%s, %s, 'worker', 'idle', true, NULL)
           ON CONFLICT (slug) DO NOTHING""",
        slug, "fleetctl rt",
    )
    try:
        resp = client.post(f"/api/v1/agents/{slug}/trigger-cycle",
                           json={"dry_run": True})
        assert resp.status_code == 400
    finally:
        _delete_committed(db_url, "DELETE FROM agents WHERE slug = %s", slug)

    sentry_sdk.flush(timeout=10)
    from sentry_helpers import assert_sentry_event_arrived
    issue = assert_sentry_event_arrived(test_run_id, timeout=60)
    assert issue is not None


# ── Test 5 + 6 — run-retro-now happy + dry_run ──────────────────────────────


def _seed_shipped_experiment_with_count_query(db_url: str, exp_id: str) -> None:
    retro_query = json.dumps({
        "source": "psql.events",
        "table": "events",
        "metric_fn": "count_distinct",
        "filter": {"event": "fleetctl_retro_event", "since_offset_hours": 0,
                   "until_offset_hours": 72},
        "min_sample_per_arm": 1,
    })
    _seed_committed(
        db_url,
        """INSERT INTO experiments
             (id, domain, authored_by, problem_statement, hypothesis,
              retro_metric_query, min_sample_size, expected_signal_hours,
              state, shipped_at, baseline_metric)
           VALUES (%s, 'pm', 'fleetctl-test', 'retro p', 'retro h',
                   %s::jsonb, 1, 72, 'shipped',
                   now() - interval '2 hours', 0)""",
        exp_id, retro_query,
    )


def test_run_retro_now_happy_path(client, db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    exp_id = str(uuid.uuid4())
    _seed_shipped_experiment_with_count_query(db_url, exp_id)
    try:
        resp = client.post(f"/api/v1/experiments/{exp_id}/run-retro-now",
                           json={"dry_run": False})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["experiment_id"] == exp_id
        assert "outcome_metric" in body
        assert "outcome_summary" in body
        assert body["dry_run"] is False
        assert isinstance(body["statistical_floor_met"], bool)

        import psycopg2
        conn = psycopg2.connect(db_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT state, outcome_metric, outcome_summary "
                    "FROM experiments WHERE id = %s",
                    (exp_id,),
                )
                state, outcome, summary = cur.fetchone()
        finally:
            conn.close()
        assert state == "analyzed"
        assert outcome is not None
        assert summary is not None
    finally:
        _delete_committed(db_url, "DELETE FROM experiments WHERE id = %s", exp_id)


def test_run_retro_now_dry_run_does_not_write(client, db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    exp_id = str(uuid.uuid4())
    _seed_shipped_experiment_with_count_query(db_url, exp_id)
    try:
        resp = client.post(f"/api/v1/experiments/{exp_id}/run-retro-now",
                           json={"dry_run": True})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["dry_run"] is True

        import psycopg2
        conn = psycopg2.connect(db_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT state, outcome_metric FROM experiments WHERE id = %s",
                    (exp_id,),
                )
                state, outcome = cur.fetchone()
        finally:
            conn.close()
        assert state == "shipped", f"dry_run wrote state: {state}"
        assert outcome is None, f"dry_run wrote outcome_metric: {outcome}"
    finally:
        _delete_committed(db_url, "DELETE FROM experiments WHERE id = %s", exp_id)
