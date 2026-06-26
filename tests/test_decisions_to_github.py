"""
Test spec: Goal 3 — Decisions captured + action items assigned to GitHub
========================================================================

Tests that meeting decisions → GitHub issues with proper labels and owners.

Run with:
    cd services/13-morning-meeting-service
    pytest tests/test_decisions_to_github.py -v

Prerequisites:
    - Decisions extracted from meeting recap
    - GitHub client wired into standup_api.py
    - /v1/decisions/{meeting_id} endpoint exists
"""

import uuid
from datetime import datetime

import httpx
import pytest


API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"


@pytest.mark.asyncio
async def test_decisions_stored_after_meeting():
    """
    ACCEPTANCE: Meeting ends → decisions stored in standup_decisions table.

    Currently FAILS because: no decision storage endpoint, recap_generator not wired.
    """
    # Create a completed meeting and verify decisions can be stored
    # This test verifies the API endpoint exists to store decisions
    meeting_id = f"test-decision-{uuid.uuid4().hex[:8]}"

    decision_payload = {
        "meeting_id": meeting_id,
        "decisions": [
            {
                "topic": "Retention strategy for Q2",
                "decision": "Focus on RN-to-RN referral program",
                "participants_involved": ["dan", "rafael"],
            },
            {
                "topic": "PNLE content priority",
                "decision": "Prioritize Medical-Surgical Nursing over Pharmacology",
                "participants_involved": ["shani", "alex"],
            },
        ],
        "action_items": [
            {
                "description": "Draft RN referral outreach template",
                "owner": "dan",
                "due_date": "2026-04-07",
            },
            {
                "description": "Create PNLE study guide for Medical-Surgical",
                "owner": "shani",
                "due_date": "2026-04-10",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v1/decisions/{meeting_id}",
            json=decision_payload,
        )

    if resp.status_code == 404:
        pytest.fail(
            "FAIL: /v1/decisions/{meeting_id} endpoint not found. "
            "Need to: (1) add decisions storage endpoint to standup_api.py, "
            "(2) wire recap_generator.extract_decisions() into meeting completion, "
            "(3) create standup_decisions table if not exists."
        )

    assert resp.status_code in (
        200,
        201,
    ), f"Decision storage failed: {resp.status_code} — {resp.text}"
    data = resp.json()
    assert data["meeting_id"] == meeting_id
    assert len(data["decisions"]) == 2


@pytest.mark.asyncio
async def test_decision_creates_github_issue():
    """
    ACCEPTANCE: Each decision → GitHub issue created with 'decision' label and owner.

    Currently FAILS because: GitHub client not wired to decision storage.
    """
    meeting_id = f"test-gh-{uuid.uuid4().hex[:8]}"

    decision_payload = {
        "meeting_id": meeting_id,
        "decisions": [
            {
                "topic": "Q2 retention priority",
                "decision": "Launch RN referral program in April",
                "participants_involved": ["dan"],
            },
        ],
        "action_items": [
            {
                "description": "Set up referral tracking spreadsheet",
                "owner": "dan",
                "due_date": "2026-04-07",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v1/decisions/{meeting_id}",
            json=decision_payload,
        )

    if resp.status_code == 404:
        pytest.skip("/v1/decisions/{meeting_id} endpoint not implemented yet")

    assert resp.status_code in (200, 201)
    data = resp.json()

    # Check that GitHub issues were created
    assert "github_issues" in data
    assert len(data["github_issues"]) >= 1

    # Each issue should have a URL pointing to GitHub
    for issue in data["github_issues"]:
        assert "github.com" in issue or issue.startswith("#")


@pytest.mark.asyncio
async def test_action_item_assigned_to_agent():
    """
    ACCEPTANCE: Action items from decisions → GitHub issues assigned to relevant agent.

    Currently FAILS because: no action item → GitHub issue mapping.
    """
    meeting_id = f"test-action-{uuid.uuid4().hex[:8]}"

    decision_payload = {
        "meeting_id": meeting_id,
        "decisions": [],
        "action_items": [
            {
                "description": "Audit Speak English Exam conversion funnel",
                "owner": "alex",
                "due_date": "2026-04-07",
            },
            {
                "description": "Create retention dashboard for Rafael",
                "owner": "rafael",
                "due_date": "2026-04-10",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/v1/decisions/{meeting_id}",
            json=decision_payload,
        )

    if resp.status_code == 404:
        pytest.skip("/v1/decisions/{meeting_id} endpoint not implemented yet")

    assert resp.status_code in (200, 201)
    data = resp.json()

    assert "action_items" in data
    assert len(data["action_items"]) == 2

    for item in data["action_items"]:
        assert "github_issue" in item
        assert item["owner"] in ["alex", "rafael"]
