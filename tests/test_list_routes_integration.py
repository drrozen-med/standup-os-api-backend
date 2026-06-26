"""
Integration tests for QW-1 list routes — require a live PSQL.

Skipped when TEST_DATABASE_URL / DATABASE_URL is not set.

Covers per endpoint: happy / missing-field / invalid-state / unauthorized / dedup
plus the experiment state-machine trigger and state_log auto-write.

Note on auth: the X-API-Key middleware in standup_api.py is a global middleware,
not a per-route dependency. To exercise the auth path, we set STANDUP_API_KEY
in a fresh app instance below.
"""

import os
import importlib
import json
import uuid
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="No PSQL configured — integration tests skipped.",
)


VALID_RMQ: dict[str, Any] = {
    "source": "psql.events",
    "table": "events",
    "metric_fn": "conversion_rate",
    "group_by": ["variant"],
    "filter": {"event": "signup_completed", "since_offset_hours": 24},
    "min_sample_per_arm": 200,
}


# ─────────────────────────────────────────────────────────────────────────────
# bleeding_points
# ─────────────────────────────────────────────────────────────────────────────

def test_bp_happy(client):
    r = client.post("/api/v1/lists/bleeding-points", json={
        "domain": "pm", "detected_by": "test-spotter",
        "metric_name": "qw1-test-metric-bp-happy",
        "severity": "high", "description": "test happy",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["domain"] == "pm"
    assert body["status"] == "open"


def test_bp_missing_field_returns_422(client):
    r = client.post("/api/v1/lists/bleeding-points", json={
        "domain": "pm", "severity": "low",  # missing detected_by + description
    })
    assert r.status_code == 422


def test_bp_invalid_severity_returns_422(client):
    r = client.post("/api/v1/lists/bleeding-points", json={
        "domain": "pm", "detected_by": "x",
        "severity": "URGENT", "description": "x",
    })
    assert r.status_code == 422


def test_bp_dedup_via_unique_partial_index(client):
    payload = {
        "domain": "pm", "detected_by": "test-spotter",
        "metric_name": f"qw1-dedup-{uuid.uuid4().hex[:8]}",
        "severity": "medium", "description": "first",
        "metric_current": 0.10,
    }
    r1 = client.post("/api/v1/lists/bleeding-points", json=payload)
    assert r1.status_code == 201
    id1 = r1.json()["id"]
    # Re-submit with same (domain, metric_name) — should UPDATE not INSERT
    payload["metric_current"] = 0.20
    payload["description"] = "second"
    r2 = client.post("/api/v1/lists/bleeding-points", json=payload)
    assert r2.status_code == 201
    assert r2.json()["id"] == id1
    assert r2.json()["metric_current"] == 0.20


def test_bp_unauthorized_returns_401(db_url, monkeypatch):
    """When STANDUP_API_KEY is configured, a request without X-API-Key is 401."""
    monkeypatch.setenv("STANDUP_API_KEY", "secret-test-key")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE_URL_SYNC", db_url)
    from fastapi.testclient import TestClient
    import standup_api
    importlib.reload(standup_api)
    with TestClient(standup_api.app) as c:
        r = c.get("/api/v1/lists/bleeding-points")
        assert r.status_code == 401


def test_bp_get_list_filters(client):
    client.post("/api/v1/lists/bleeding-points", json={
        "domain": "funnel", "detected_by": "x",
        "metric_name": f"qw1-filter-{uuid.uuid4().hex[:8]}",
        "severity": "p0", "description": "x",
    })
    r = client.get("/api/v1/lists/bleeding-points", params={"domain": "funnel", "severity": "p0", "limit": 10})
    assert r.status_code == 200
    assert all(b["domain"] == "funnel" and b["severity"] == "p0" for b in r.json())


def test_bp_patch_status(client):
    r = client.post("/api/v1/lists/bleeding-points", json={
        "domain": "pm", "detected_by": "x",
        "metric_name": f"qw1-patch-{uuid.uuid4().hex[:8]}",
        "severity": "low", "description": "x",
    })
    bp_id = r.json()["id"]
    r2 = client.patch(f"/api/v1/lists/bleeding-points/{bp_id}", json={"status": "wont-fix"})
    assert r2.status_code == 200
    assert r2.json()["status"] == "wont-fix"


# ─────────────────────────────────────────────────────────────────────────────
# hypotheses
# ─────────────────────────────────────────────────────────────────────────────

def test_hypothesis_happy(client):
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "test-analyzer",
        "hypothesis": "Cap LCP <2s lifts retention 3%",
    })
    assert r.status_code == 201
    assert r.json()["status"] == "proposed"


def test_hypothesis_missing_text_returns_422(client):
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "x",
    })
    assert r.status_code == 422


def test_hypothesis_invalid_experiment_type_returns_422(client):
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "x", "hypothesis": "h",
        "proposed_experiment_type": "ui",
    })
    assert r.status_code == 422


def test_hypothesis_link_to_bleeding_point(client):
    bp = client.post("/api/v1/lists/bleeding-points", json={
        "domain": "pm", "detected_by": "x",
        "metric_name": f"qw1-link-{uuid.uuid4().hex[:8]}",
        "severity": "low", "description": "x",
    }).json()
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "x",
        "bleeding_point_id": bp["id"], "hypothesis": "h",
    })
    assert r.status_code == 201
    assert r.json()["bleeding_point_id"] == bp["id"]


def test_hypothesis_patch_status(client):
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "x", "hypothesis": "h",
    })
    h_id = r.json()["id"]
    r2 = client.patch(f"/api/v1/lists/hypotheses/{h_id}", json={"status": "approved"})
    assert r2.status_code == 200
    assert r2.json()["status"] == "approved"


def test_hypothesis_patch_invalid_status_422(client):
    r = client.post("/api/v1/lists/hypotheses", json={
        "domain": "pm", "generated_by": "x", "hypothesis": "h",
    })
    h_id = r.json()["id"]
    r2 = client.patch(f"/api/v1/lists/hypotheses/{h_id}", json={"status": "shipped"})
    assert r2.status_code == 422


# ─────────────────────────────────────────────────────────────────────────────
# experiments + state machine
# ─────────────────────────────────────────────────────────────────────────────

def _create_experiment(client, **overrides):
    payload = {
        "domain": "funnel", "authored_by": "test-builder",
        "problem_statement": "test ps",
        "retro_metric_query": VALID_RMQ,
    }
    payload.update(overrides)
    r = client.post("/api/v1/lists/experiments", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def test_experiment_happy(client):
    e = _create_experiment(client)
    assert e["state"] == "pending"
    assert e["min_sample_size"] == 200


def test_experiment_missing_retro_metric_query_422(client):
    r = client.post("/api/v1/lists/experiments", json={
        "domain": "pm", "authored_by": "x", "problem_statement": "p",
    })
    assert r.status_code == 422


def test_experiment_off_allowlist_table_422(client):
    bad = dict(VALID_RMQ); bad["table"] = "users"
    r = client.post("/api/v1/lists/experiments", json={
        "domain": "pm", "authored_by": "x", "problem_statement": "p",
        "retro_metric_query": bad,
    })
    assert r.status_code == 422


def test_experiment_legal_state_transition(client, db):
    """pending -> shipped is legal; trigger should write a state_log row."""
    e = _create_experiment(client)
    r = client.patch(f"/api/v1/lists/experiments/{e['id']}",
                     json={"state": "shipped", "agent_slug": "test-agent"})
    assert r.status_code == 200
    assert r.json()["state"] == "shipped"
    # Verify state_log row appended
    cur = db.cursor()
    cur.execute(
        "SELECT from_state, to_state, agent_slug FROM experiment_state_log WHERE experiment_id = %s",
        (e["id"],),
    )
    rows = cur.fetchall()
    assert any(r == ("pending", "shipped", "test-agent") for r in rows), rows


def test_experiment_illegal_state_transition_409(client):
    """pending -> analyzed is illegal; trigger must raise → 409."""
    e = _create_experiment(client)
    r = client.patch(f"/api/v1/lists/experiments/{e['id']}",
                     json={"state": "analyzed", "agent_slug": "test"})
    assert r.status_code == 409
    assert "Illegal state transition" in r.text


def test_experiment_get_list_filters(client):
    _create_experiment(client, domain="rnd", authored_by="dan-test")
    r = client.get("/api/v1/lists/experiments", params={"domain": "rnd", "authored_by": "dan-test", "limit": 5})
    assert r.status_code == 200
    assert all(x["domain"] == "rnd" for x in r.json())


def test_experiment_get_404(client):
    r = client.get(f"/api/v1/lists/experiments/{uuid.uuid4()}")
    assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# metric_alerts
# ─────────────────────────────────────────────────────────────────────────────

def test_alert_happy(client):
    r = client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": "test-spotter", "metric_name": "qw1.signup_rate",
        "baseline": 0.15, "current": 0.10, "severity": "high",
        "message": "30% drop",
    })
    assert r.status_code == 201
    assert r.json()["severity"] == "high"


def test_alert_missing_metric_name_422(client):
    r = client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": "x", "severity": "low",
    })
    assert r.status_code == 422


def test_alert_invalid_severity_422(client):
    r = client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": "x", "metric_name": "m", "severity": "critical",
    })
    assert r.status_code == 422


def test_alert_list_filter(client):
    client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": "qw1-alert-test", "metric_name": "x", "severity": "p0",
    })
    r = client.get("/api/v1/lists/metric-alerts",
                   params={"agent_slug": "qw1-alert-test", "limit": 5})
    assert r.status_code == 200
    assert all(a["agent_slug"] == "qw1-alert-test" for a in r.json())


def test_alert_recent_index_ordering(client):
    """List endpoint orders DESC by ts."""
    a1 = client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": f"qw1-order-{uuid.uuid4().hex[:6]}", "metric_name": "m", "severity": "low",
    }).json()
    a2 = client.post("/api/v1/lists/metric-alerts", json={
        "agent_slug": a1["agent_slug"], "metric_name": "m", "severity": "low",
    }).json()
    r = client.get("/api/v1/lists/metric-alerts",
                   params={"agent_slug": a1["agent_slug"], "limit": 10})
    ids = [a["id"] for a in r.json()]
    assert ids[0] == a2["id"]  # newest first
