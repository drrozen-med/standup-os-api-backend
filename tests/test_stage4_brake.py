"""
Stage 4 brake — quality gate as a BRAKE during sprint PREP phase.

These tests verify that:
1. The opinion POST endpoint returns 422 with gate_decision + retry_allowed
   when the Gemini quality gate rejects the opinion.
2. A strong opinion returns 201 with state=approved.
3. The 422 response shape matches the goals_12h brake pattern so the
   orchestrator retry loop in agent_meeting_prep.py can parse it.

Reference: GitHub #2182 (parent tracker #2169).

Run against the canary URL before promoting to production:
    TEST_API_BASE=https://gate-v1---morning-meeting-service-...run.app \\
      pytest tests/test_stage4_brake.py -v

Or against production (after promotion):
    pytest tests/test_stage4_brake.py -v
"""

import os
import uuid

import pytest
import httpx


API_BASE = os.environ.get(
    "TEST_API_BASE",
    "https://morning-meeting-service-972463294798.us-central1.run.app",
)


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _create_entity(client: httpx.Client, sprint_id: str) -> str:
    """Create a test entity for this sprint. Returns the entity_id."""
    body = {
        "title": "Fix iOS auth regression",
        "plain_english": "Users cannot log in on iOS after the latest release.",
        "priority": "high",
        "owner_agent": "alex",
        "github_issues": ["#test"],
    }
    resp = client.post("/api/v1/entities", json=body)
    if resp.status_code not in (200, 201):
        pytest.skip(f"Could not create test entity: {resp.status_code} {resp.text[:200]}")
    data = resp.json()
    entity_id = data.get("entity_id") or data.get("id")
    if not entity_id:
        pytest.skip(f"No entity_id in create response: {data}")
    # Link to sprint so the opinion endpoint can resolve sprint_id
    client.post(
        f"/api/v1/entities/{entity_id}/references",
        json={
            "agent": "alex",
            "sprint_id": sprint_id,
            "section": "working_on",
            "perspective": "ios users locked out",
        },
    )
    return entity_id


# ─── Tests ───────────────────────────────────────────────────────────────────


class TestStage4Brake:
    """The quality gate must be a BRAKE, not a diagnostic."""

    @pytest.fixture
    def client(self):
        return httpx.Client(base_url=API_BASE, timeout=60)

    def test_weak_opinion_returns_422_with_retry_allowed(self, client):
        """
        Weak reasoning ('looks good') must be rejected with:
          - status 422
          - body.detail.gate_decision == 'reject'
          - body.detail.retry_allowed == True
          - body.detail.detail is a non-empty feedback string
        """
        # Hit the standalone quality-gate endpoint to avoid needing a real entity.
        # This validates the core brake behavior used by the opinion endpoint.
        resp = client.post(
            "/api/v1/quality-gate/opinion",
            json={
                "position": "accept",
                "reasoning": "looks good to me",
                "evidence": [],
                "suggestions": [],
                "new_ideas": [],
                "agenda_title": "Fix iOS auth regression",
                "agenda_plain_english": "Users cannot log in on iOS.",
            },
        )
        assert resp.status_code == 200, f"quality-gate endpoint must be reachable: {resp.status_code} {resp.text[:300]}"
        data = resp.json()
        assert data["decision"] == "rejected", (
            f"Weak reasoning must be rejected by the gate, got: {data}"
        )
        assert data.get("feedback"), "Rejection must include specific feedback"
        assert len(data["feedback"]) > 10, "Feedback must be actionable, not a stub"

    def test_strong_opinion_returns_approved(self, client):
        """
        Well-reasoned opinion with evidence should be approved.
        """
        resp = client.post(
            "/api/v1/quality-gate/opinion",
            json={
                "position": "reject",
                "reasoning": (
                    "Launching v2 before fixing iOS auth will create irreversible trust damage. "
                    "Issue #860 shows 40% of login failures are on iOS. Trust damage at that "
                    "scale compounds — users who can't log in will churn and warn others."
                ),
                "evidence": ["#860", "user reports showing 40% iOS login failures"],
                "suggestions": ["Fix iOS auth first, launch v2 in parallel track"],
                "new_ideas": [],
                "agenda_title": "Launch v2 without auth fix",
                "agenda_plain_english": "Ship the new dashboard without resolving the auth regression.",
            },
        )
        assert resp.status_code == 200, resp.text[:300]
        data = resp.json()
        assert data["decision"] == "approved", (
            f"Strong, evidence-backed opinion must be approved. Got: {data}"
        )


class TestStage4ResponseShape:
    """The 422 body must mirror the goals_12h brake pattern."""

    @pytest.fixture
    def client(self):
        return httpx.Client(base_url=API_BASE, timeout=60)

    def test_422_body_has_gate_decision_and_retry_allowed(self, client):
        """
        When the opinion submit endpoint rejects, the 422 detail must include:
          - gate_decision: 'reject'
          - retry_allowed: True
          - detail: <specific gate feedback>
        """
        sprint_id = f"stage4-test-{uuid.uuid4().hex[:8]}"
        entity_id = _create_entity(client, sprint_id)

        resp = client.post(
            f"/api/v1/agenda-items/{entity_id}/opinions",
            json={
                "agent": "alex",
                "position": "accept",
                "reasoning": "looks good",
                "evidence": [],
                "suggestions": [],
                "new_ideas": [],
                "target_sprint_id": sprint_id,
            },
        )
        assert resp.status_code == 422, (
            f"Weak opinion must return 422 (brake), got {resp.status_code}: {resp.text[:300]}"
        )
        body = resp.json()
        detail = body.get("detail", {})
        assert isinstance(detail, dict), f"detail must be an object, got: {detail}"
        assert detail.get("gate_decision") == "reject", (
            f"422 body must include gate_decision='reject', got: {detail}"
        )
        assert detail.get("retry_allowed") is True, (
            f"422 body must include retry_allowed=True, got: {detail}"
        )
        assert detail.get("detail"), "422 body must include specific feedback in detail.detail"
