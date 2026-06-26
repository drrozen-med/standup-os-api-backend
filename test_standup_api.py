"""
StandupOS API — Comprehensive Test Suite
==========================================

Tests all endpoints: CRUD, search, tasks, trends, agents, error handling.
Uses the real PostgreSQL database with test data.

Run: cd services/13-morning-meeting-service && python3 -m pytest test_standup_api.py -v
"""

import json
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from standup_api import app

# ═════════════════════════════════════════════════════════════════════════════
# FIXTURES
# ═════════════════════════════════════════════════════════════════════════════

TEST_SPRINT_ID = f"test-api-{int(datetime.now().timestamp())}"

@pytest.fixture(scope="module")
def client():
    """Sync test client — handles lifespan (pool init/shutdown) automatically.

    Sets STANDUP_API_KEY env var and passes X-API-Key header so auth middleware
    allows all /api/* requests through during testing.
    """
    import os
    test_key = "test-standup-key"
    os.environ["STANDUP_API_KEY"] = test_key
    with TestClient(app, headers={"X-API-Key": test_key}) as c:
        yield c
    os.environ.pop("STANDUP_API_KEY", None)
    # TestClient.__exit__ triggers lifespan shutdown which cleans up the pool


# ═════════════════════════════════════════════════════════════════════════════
# HEALTH
# ═════════════════════════════════════════════════════════════════════════════


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "healthy"
    assert data["db"] == "connected"


def test_status(client):
    r = client.get("/api/v1/status")
    assert r.status_code == 200
    data = r.json()
    assert "counts" in data
    assert "sprints" in data["counts"]


# ═════════════════════════════════════════════════════════════════════════════
# SPRINTS CRUD
# ═════════════════════════════════════════════════════════════════════════════


def test_create_sprint(client):
    r = client.post("/api/v1/sprints", json={
        "sprint_id": TEST_SPRINT_ID,
        "mode": "sprint",
        "goal_theme": "Test sprint goal — fix deep link handoff",
        "facilitator": "shani",
        "agents": ["rafael", "shani", "alex"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    assert r.status_code == 201
    assert r.json()["created"] is True


def test_list_sprints(client):
    # Create first
    client.post("/api/v1/sprints", json={
        "sprint_id": TEST_SPRINT_ID + "-list",
        "mode": "sprint",
        "goal_theme": "List test",
        "facilitator": "rafael",
        "agents": ["rafael"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.get("/api/v1/sprints")
    assert r.status_code == 200
    data = r.json()
    assert "items" in data
    assert "total" in data
    assert data["total"] >= 1


def test_list_sprints_filter_by_facilitator(client):
    client.post("/api/v1/sprints", json={
        "sprint_id": TEST_SPRINT_ID + "-filter",
        "mode": "sprint",
        "goal_theme": "Filter test",
        "facilitator": "itamar",
        "agents": ["itamar"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.get("/api/v1/sprints", params={"facilitator": "itamar"})
    assert r.status_code == 200
    items = r.json()["items"]
    for item in items:
        assert item["facilitator"] == "itamar"


def test_get_sprint_detail(client):
    sid = TEST_SPRINT_ID + "-detail"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid,
        "mode": "sprint",
        "goal_theme": "Detail test",
        "facilitator": "dan",
        "agents": ["dan"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.get(f"/api/v1/sprints/{sid}")
    assert r.status_code == 200
    assert r.json()["sprint_id"] == sid


def test_get_sprint_404(client):
    r = client.get("/api/v1/sprints/nonexistent-sprint")
    assert r.status_code == 404


def test_update_sprint(client):
    sid = TEST_SPRINT_ID + "-update"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid,
        "mode": "sprint",
        "goal_theme": "Update test",
        "facilitator": "shani",
        "agents": ["shani"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.patch(f"/api/v1/sprints/{sid}", json={
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "resolved_blockers": ["PostHog fixed"],
    })
    assert r.status_code == 200
    assert r.json()["updated"] is True


# ═════════════════════════════════════════════════════════════════════════════
# PREP REPORTS
# ═════════════════════════════════════════════════════════════════════════════


def test_submit_prep_report(client):
    sid = TEST_SPRINT_ID + "-prep"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid, "mode": "sprint", "goal_theme": "Prep test",
        "facilitator": "shani", "agents": ["rafael"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.post(f"/api/v1/sprints/{sid}/prep-reports", json={
        "agent": "rafael",
        "goal_alignment": "Working on funnel optimization",
        "work_completed": [{"description": "Fixed overlay", "github_issues": ["#812"], "commits": ["abc123"], "deployments": [], "impact": "shipped"}],
        "priority_issues": [{"issue_number": 815, "title": "Deep link bug", "repo": "${STANDUP_OS_ROOT}", "priority": "critical", "status": "in_progress", "estimated_hours": 2, "assigned_to": "rafael", "labels": ["bug"]}],
        "blockers": [],
        "sprint_plan": [{"item": "Fix deep link", "estimated_hours": 2, "will_spawn_subagents": False, "deliverable": "PR merged"}],
        "requests": [],
        "confidence": 80,
    })
    assert r.status_code == 201


def test_get_prep_report(client):
    sid = TEST_SPRINT_ID + "-prep-get"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid, "mode": "sprint", "goal_theme": "Get prep test",
        "facilitator": "dan", "agents": ["shani"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    client.post(f"/api/v1/sprints/{sid}/prep-reports", json={
        "agent": "shani", "goal_alignment": "PostHog dashboard",
        "work_completed": [], "priority_issues": [], "blockers": [],
        "sprint_plan": [{"item": "Build dashboard", "estimated_hours": 3, "will_spawn_subagents": True, "deliverable": "Dashboard live"}],
        "requests": [], "confidence": 65,
    })
    r = client.get(f"/api/v1/sprints/{sid}/prep-reports/shani")
    assert r.status_code == 200
    assert r.json()["agent"] == "shani"
    assert r.json()["confidence"] == 65


def test_prep_report_validation_bad_agent(client):
    sid = TEST_SPRINT_ID + "-bad-agent"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid, "mode": "sprint", "goal_theme": "Bad agent test",
        "facilitator": "dan", "agents": ["dan"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.post(f"/api/v1/sprints/{sid}/prep-reports", json={
        "agent": "nobody", "goal_alignment": "", "work_completed": [],
        "priority_issues": [], "blockers": [], "sprint_plan": [],
        "requests": [], "confidence": 50,
    })
    assert r.status_code == 422  # Validation error


def test_prep_report_validation_bad_confidence(client):
    sid = TEST_SPRINT_ID + "-bad-conf"
    client.post("/api/v1/sprints", json={
        "sprint_id": sid, "mode": "sprint", "goal_theme": "Bad confidence test",
        "facilitator": "dan", "agents": ["dan"],
        "started_at": datetime.now(timezone.utc).isoformat(),
    })
    r = client.post(f"/api/v1/sprints/{sid}/prep-reports", json={
        "agent": "rafael", "goal_alignment": "", "work_completed": [],
        "priority_issues": [], "blockers": [], "sprint_plan": [],
        "requests": [], "confidence": 150,  # Over 100
    })
    assert r.status_code == 422


def test_cross_sprint_prep_query(client):
    r = client.get("/api/v1/prep-reports", params={"days": 7})
    assert r.status_code == 200
    assert "items" in r.json()
    assert "total" in r.json()


# ═════════════════════════════════════════════════════════════════════════════
# BOARD MEMOS
# ═════════════════════════════════════════════════════════════════════════════


def test_create_memo(client):
    r = client.post("/api/v1/memos", json={
        "session_id": TEST_SPRINT_ID + "-memo",
        "brief_title": "Should we accept the acquisition offer?",
        "decision": "accept",
        "vote_for": ["rafael", "shani", "alex"],
        "vote_against": ["dan"],
        "memo_json": {"recommendation": "Accept at $12M", "conditions": ["retention earnout"]},
        "cost_usd": 2.50,
        "duration_seconds": 300,
    })
    assert r.status_code == 201


def test_get_memo(client):
    sid = TEST_SPRINT_ID + "-memo-get"
    client.post("/api/v1/memos", json={
        "session_id": sid, "brief_title": "Test memo",
        "decision": "defer", "vote_for": [], "vote_against": [],
        "memo_json": {"test": True},
    })
    r = client.get(f"/api/v1/memos/{sid}")
    assert r.status_code == 200
    assert r.json()["decision"] == "defer"


def test_memo_404(client):
    r = client.get("/api/v1/memos/nonexistent")
    assert r.status_code == 404


# ═════════════════════════════════════════════════════════════════════════════
# SEARCH
# ═════════════════════════════════════════════════════════════════════════════


def test_search_prep_reports(client):
    r = client.get("/api/v1/search", params={"q": "funnel"})
    assert r.status_code == 200
    data = r.json()
    assert "query" in data
    assert data["query"] == "funnel"
    assert "items" in data


def test_search_minimum_query_length(client):
    r = client.get("/api/v1/search", params={"q": "a"})
    assert r.status_code == 422  # Too short


def test_search_with_type_filter(client):
    r = client.get("/api/v1/search", params={"q": "test", "type": "sprints"})
    assert r.status_code == 200
    for item in r.json()["items"]:
        assert item["type"] == "sprint"


# ═════════════════════════════════════════════════════════════════════════════
# TASKS
# ═════════════════════════════════════════════════════════════════════════════


def test_list_tasks(client):
    r = client.get("/api/v1/tasks", params={"days": 30})
    assert r.status_code == 200
    assert "items" in r.json()


def test_accountability(client):
    r = client.get("/api/v1/tasks/accountability", params={"days": 30})
    assert r.status_code == 200
    assert "items" in r.json()


# ═════════════════════════════════════════════════════════════════════════════
# TRENDS
# ═════════════════════════════════════════════════════════════════════════════


def test_confidence_trend(client):
    r = client.get("/api/v1/trends/confidence", params={"days": 30})
    assert r.status_code == 200
    assert "items" in r.json()


def test_confidence_trend_by_agent(client):
    r = client.get("/api/v1/trends/confidence", params={"agent": "rafael", "days": 30})
    assert r.status_code == 200
    for item in r.json()["items"]:
        assert item["agent"] == "rafael"


def test_blocker_trends(client):
    r = client.get("/api/v1/trends/blockers", params={"days": 30})
    assert r.status_code == 200
    assert "items" in r.json()


def test_velocity_trend(client):
    r = client.get("/api/v1/trends/velocity", params={"days": 30})
    assert r.status_code == 200
    assert "items" in r.json()


# ═════════════════════════════════════════════════════════════════════════════
# AGENTS
# ═════════════════════════════════════════════════════════════════════════════


def test_list_agents(client):
    r = client.get("/api/v1/agents")
    assert r.status_code == 200
    data = r.json()
    assert "items" in data
    names = [a["name"] for a in data["items"]]
    assert "rafael" in names
    assert "shani" in names
    assert "itamar" in names


# ═════════════════════════════════════════════════════════════════════════════
# PAGINATION
# ═════════════════════════════════════════════════════════════════════════════


def test_pagination(client):
    r = client.get("/api/v1/sprints", params={"page": 1, "page_size": 2})
    assert r.status_code == 200
    data = r.json()
    assert data["page"] == 1
    assert data["page_size"] == 2
    assert len(data["items"]) <= 2


def test_pagination_out_of_range(client):
    r = client.get("/api/v1/sprints", params={"page": 999})
    assert r.status_code == 200
    assert r.json()["items"] == []


# ═════════════════════════════════════════════════════════════════════════════
# SWAGGER
# ═════════════════════════════════════════════════════════════════════════════


def test_swagger_docs(client):
    r = client.get("/docs")
    assert r.status_code == 200


def test_openapi_schema(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    schema = r.json()
    assert "paths" in schema
    assert "/api/v1/sprints" in schema["paths"]
    assert "/api/v1/search" in schema["paths"]
    assert "/api/v1/agents" in schema["paths"]
    assert "/api/v1/trends/confidence" in schema["paths"]
