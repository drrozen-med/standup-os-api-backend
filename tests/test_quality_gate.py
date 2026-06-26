"""
Test spec: Quality Gate for Agenda Opinions
==========================================

These tests define the acceptance criteria for the opinion quality gate.
An opinion must be relevant, coherent, evidence-backed, and on-topic
before it can be stored and used in the meeting.

Run with:
    cd services/13-morning-meeting-service
    pytest tests/test_quality_gate.py -v

Test env vars:
    TEST_API_BASE=https://morning-meeting-service-972463294798.us-central1.run.app
"""

import uuid

import pytest


# ── Test cases ────────────────────────────────────────────────────────────────


class TestQualityGate:
    """Quality gate must reject vague, off-topic, or incoherent opinions."""

    def test_rejects_vague_reasoning(self, quality_gate_client):
        """Reasoning that just says 'it's fine' or 'looks good' should be rejected."""
        result = quality_gate_client.validate(
            position="accept",
            reasoning="looks good to me, seems fine",
            evidence=[],
            suggestions=[],
            new_ideas=[],
            agenda_title="Fix auth bug",
            agenda_plain_english="Users can't log in on iOS",
        )
        assert result.decision == "rejected"
        assert len(result.feedback) > 10
        assert any(
            word in result.feedback.lower() for word in ["vague", "specific", "reason", "explain"]
        ), f"Feedback should flag vagueness, got: {result.feedback}"

    def test_rejects_off_topic(self, quality_gate_client):
        """Opinion about iOS auth bug should not discuss marketing copy."""
        result = quality_gate_client.validate(
            position="reject",
            reasoning="The marketing copy on the landing page is outdated and confusing users.",
            evidence=["#860"],
            suggestions=[],
            new_ideas=[],
            agenda_title="Fix auth bug",
            agenda_plain_english="Users can't log in on iOS",
        )
        assert result.decision == "rejected"
        assert any(
            word in result.feedback.lower() for word in ["topic", "off", "irrelevant", "auth"]
        ), f"Feedback should flag off-topic, got: {result.feedback}"

    def test_rejects_unsupported_evidence(self, quality_gate_client):
        """Evidence that doesn't support the claim should be flagged."""
        result = quality_gate_client.validate(
            position="reject",
            reasoning="This will break user trust completely. We need evidence it won't.",
            evidence=["#999", "#888"],  # issues that don't exist / don't relate
            suggestions=[],
            new_ideas=[],
            agenda_title="Launch v2 without auth fix",
            agenda_plain_english="Ship the new dashboard without resolving the auth regression",
        )
        assert result.decision == "rejected"
        assert any(
            word in result.feedback.lower() for word in ["evidence", "support", "claim", "relevant"]
        ), f"Feedback should flag evidence quality, got: {result.feedback}"

    def test_approves_good_opinion(self, quality_gate_client):
        """A well-reasoned opinion with relevant evidence should pass."""
        result = quality_gate_client.validate(
            position="reject",
            reasoning="Launching before fixing auth will create irreversible trust damage. We have #860 (auth regression ticket) and user reports showing 40% of login failures are on iOS. Trust damage at that scale is not recoverable.",
            evidence=["#860", "user reports showing 40% iOS login failures"],
            suggestions=["Fix auth first, launch dashboard in parallel"],
            new_ideas=["Consider magic link auth — lower friction, better for nursing students"],
            agenda_title="Launch v2 without auth fix",
            agenda_plain_english="Ship the new dashboard without resolving the auth regression",
        )
        assert result.decision == "approved", f"Should approve good opinion, got: {result.feedback}"

    def test_approves_conditional_with_conditions(self, quality_gate_client):
        """A conditional position with clear conditions should pass."""
        result = quality_gate_client.validate(
            position="conditional",
            reasoning="I can accept the risk if auth is resolved within 48h post-launch. Otherwise trust damage is permanent.",
            evidence=["#860"],
            conditions="Only if auth team confirms 48h turnaround",
            suggestions=["Get auth team sign-off before deciding"],
            new_ideas=[],
            agenda_title="Launch v2 without auth fix",
            agenda_plain_english="Ship the new dashboard without resolving the auth regression",
        )
        assert (
            result.decision == "approved"
        ), f"Conditional with conditions should pass, got: {result.feedback}"

    def test_rejects_conditional_without_conditions_field(self, quality_gate_client):
        """Conditional position without spelling out conditions should be rejected."""
        result = quality_gate_client.validate(
            position="conditional",
            reasoning="I'm worried about this but it might be fine",
            evidence=[],
            conditions=None,
            suggestions=[],
            new_ideas=[],
            agenda_title="Launch v2 without auth fix",
            agenda_plain_english="Ship the new dashboard without resolving the auth regression",
        )
        assert result.decision == "rejected"
        assert any(
            word in result.feedback.lower() for word in ["condition", "what", "change", "mind"]
        ), f"Feedback should flag missing conditions, got: {result.feedback}"


# ── Fixtures ─────────────────────────────────────────────────────────────────


class QualityGateClient:
    """Test client for the quality gate API."""

    def __init__(self, api_base: str):
        import httpx

        self.client = httpx.Client(base_url=api_base, timeout=30)

    def validate(self, **kwargs):
        """Call POST /api/v1/quality-gate/opinion and return the response."""
        response = self.client.post("/api/v1/quality-gate/opinion", json=kwargs)
        response.raise_for_status()
        data = response.json()
        return QualityGateResult(
            decision=data["decision"],
            feedback=data.get("feedback", ""),
        )


class QualityGateResult:
    def __init__(self, decision: str, feedback: str):
        self.decision = decision
        self.feedback = feedback


@pytest.fixture
def quality_gate_client(api_base: str) -> QualityGateClient:
    return QualityGateClient(api_base)


@pytest.fixture
def api_base() -> str:
    return "https://morning-meeting-service-972463294798.us-central1.run.app"
