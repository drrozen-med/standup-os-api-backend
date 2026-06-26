"""
Test spec: Goal 1 — Audit loop end-to-end
==========================================

These tests define the acceptance criteria for the prep audit pipeline.
They should FAIL until the audit loop is fully working.

Run with:
    cd services/13-morning-meeting-service
    pytest tests/test_prep_audit_loop.py -v

Test env vars required:
    TEST_API_BASE=https://morning-meeting-service-972463294798.us-central1.run.app
    TEST_DB_URL=postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines
    OPENROUTER_API_KEY=...
    MATTERMOST_BOT_TOKEN=8wUolgWisRqKq7ERvQ2n7xvYFT
"""

import asyncio
import time
import uuid
from datetime import datetime

import asyncpg
import httpx
import pytest
import pytest_asyncio


# ── Fixtures ────────────────────────────────────────────────────────────────────

REAL_SPRINT = "2026-03-30T20-37-retention-exec-sprint"


@pytest.fixture
def sprint_id() -> str:
    """Use the live retention-exec sprint for e2e tests."""
    return REAL_SPRINT


@pytest.fixture
def test_agent() -> str:
    """Use 'dan' for live e2e test against real sprint."""
    return "dan"


@pytest.fixture
def api_base():
    return "https://morning-meeting-service-972463294798.us-central1.run.app"


@pytest_asyncio.fixture
async def db_conn():
    conn = await asyncpg.connect(
        "postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines"
    )
    yield conn
    await conn.close()


# ── Test 1: Submit section → audit appears in DB within 60s ───────────────────


@pytest.mark.asyncio
async def test_submit_done_audit_appears_in_db(api_base, sprint_id, test_agent, db_conn):
    """
    ACCEPTANCE: Submit a done section → audit record appears in standup_prep_audits
                within 60 seconds.

    Currently FAILS because: asyncio.create_task() dies when HTTP response returns.
    """
    done_payload = {
        "agent": test_agent,
        "done": [
            {
                "description": "Test item — Speak English Exam utils coverage improved",
                "github_issue": "#701",
                "evidence": {"commits": ["abc123"], "prs": [], "deployments": []},
                "impact": "progressed",
                "was_committed_last_sprint": False,
                "plain_english": "Improved test coverage for the English exam app utilities module.",
            }
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{api_base}/api/v1/sprints/{sprint_id}/prep/done",
            json=done_payload,
        )
    assert resp.status_code == 200, f"Submit failed: {resp.text}"
    data = resp.json()
    assert data["status"] == "accepted", f"Section rejected: {data['errors']}"

    # Poll DB for audit record
    audit = None
    for _ in range(12):  # 12 * 5s = 60s
        await asyncio.sleep(5)
        row = await db_conn.fetchrow(
            """SELECT verdict, score FROM standup_prep_audits
               WHERE sprint_id = $1 AND agent = $2 AND section = 'done'""",
            sprint_id,
            test_agent,
        )
        if row:
            audit = dict(row)
            break

    assert audit is not None, (
        "FAIL: No audit record found in DB after 60s. "
        "Background task is dying before completing."
    )
    assert audit["verdict"] in (
        "needs_revision",
        "ready_to_discuss",
    ), f"Invalid verdict: {audit['verdict']}"
    assert 0.0 <= audit["score"] <= 1.0


# ── Test 2: Agent receives DM with verdict ─────────────────────────────────────


@pytest.mark.asyncio
async def test_submit_done_agent_receives_dm(api_base, sprint_id, test_agent):
    """
    ACCEPTANCE: After submitting a section, agent receives a Mattermost DM
                with verdict + instructions within 120s.

    Currently FAILS because: audit never fires → no DM sent.
    """
    done_payload = {
        "agent": test_agent,
        "done": [
            {
                "description": "Test item — FRA onboarding research",
                "github_issue": "#944",
                "evidence": {"commits": [], "prs": [], "deployments": []},
                "impact": "investigated",
                "was_committed_last_sprint": False,
                "plain_english": "Researched FRA onboarding friction points.",
            }
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{api_base}/api/v1/sprints/{sprint_id}/prep/done",
            json=done_payload,
        )
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"

    # Wait for DM to arrive (bot posts to agent's DM channel)
    # This test would need to poll the Mattermost channel for new messages.
    # Skipping actual MM poll for now — marks as expected to fail.
    pytest.skip("DM delivery test requires Mattermost channel polling — not yet implemented")


# ── Test 3: Resubmit after needs_revision → improved score ───────────────────


@pytest.mark.asyncio
async def test_resubmit_after_needs_revision_improves_score(
    api_base, sprint_id, test_agent, db_conn
):
    """
    ACCEPTANCE: Submit a weak section → get needs_revision → resubmit improved version →
                new audit score is higher than the first.

    Currently FAILS because: audits never fire.
    """
    weak_payload = {
        "agent": test_agent,
        "done": [
            {
                "description": "Stuff",
                "github_issue": "#944",
                "evidence": {"commits": [], "prs": [], "deployments": []},
                "impact": "investigated",
                "was_committed_last_sprint": False,
                "plain_english": "Did things.",
            }
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp1 = await client.post(
            f"{api_base}/api/v1/sprints/{sprint_id}/prep/done",
            json=weak_payload,
        )
    assert resp1.status_code == 200

    # Wait for first audit
    await asyncio.sleep(15)
    row1 = await db_conn.fetchrow(
        """SELECT score FROM standup_prep_audits
           WHERE sprint_id = $1 AND agent = $2 AND section = 'done'""",
        sprint_id,
        test_agent,
    )

    if row1 is None:
        pytest.fail("First audit never appeared — background task problem confirmed")

    first_score = row1["score"]

    # Resubmit with stronger content
    strong_payload = {
        "agent": test_agent,
        "done": [
            {
                "description": "FRA onboarding research — identified 3 activation friction points",
                "github_issue": "#944",
                "evidence": {"commits": ["xyz789"], "prs": ["#55"], "deployments": []},
                "impact": "investigated",
                "was_committed_last_sprint": False,
                "plain_english": "Researched why FRA agencies sign up but never activate. Found 3 key friction points: slow verification, no sample data, unclear ROI messaging.",
            }
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp2 = await client.post(
            f"{api_base}/api/v1/sprints/{sprint_id}/prep/done",
            json=strong_payload,
        )
    assert resp2.status_code == 200

    # Wait for second audit
    await asyncio.sleep(15)
    row2 = await db_conn.fetchrow(
        """SELECT score FROM standup_prep_audits
           WHERE sprint_id = $1 AND agent = $2 AND section = 'done'""",
        sprint_id,
        test_agent,
    )

    assert row2 is not None, "Second audit never appeared"
    second_score = row2["score"]

    assert (
        second_score > first_score
    ), f"Score did not improve: first={first_score:.0%}, second={second_score:.0%}"


# ── Test 4: All 4 sections pass ready_to_discuss ──────────────────────────────


@pytest.mark.asyncio
async def test_all_sections_pass_ready_to_discuss(api_base, sprint_id, test_agent, db_conn):
    """
    ACCEPTANCE: Submit all 4 sections → all 4 receive ready_to_discuss verdict.

    Currently FAILS because: no audits fire.
    """
    sections = {
        "done": {
            "agent": test_agent,
            "done": [
                {
                    "description": "Test infrastructure — Speak English Exam coverage improved",
                    "github_issue": "#701",
                    "evidence": {"commits": ["abc123"], "prs": [], "deployments": []},
                    "impact": "progressed",
                    "was_committed_last_sprint": False,
                    "plain_english": "Added automated tests for the English exam app utility functions.",
                }
            ],
        },
        "working_on": {
            "agent": test_agent,
            "working_on": [
                {
                    "description": "Continue test coverage expansion",
                    "why": "Improve app reliability before next cohort",
                    "github_issue": "#701",
                    "requirements": ["pytest setup"],
                    "blockers": [],
                    "estimated_hours": 2,
                    "estimated_completion": "2026-04-02T18:00:00Z",
                    "deliverable": "3 more modules at 80%+ coverage",
                    "will_spawn_subagents": False,
                    "plain_english": "Keep adding tests to the English exam app to catch bugs before students see them.",
                }
            ],
        },
        "messages": {
            "agent": test_agent,
            "messages": [
                {
                    "to": "alex",
                    "type": "request",
                    "content": "Please review the audio pipeline architecture before we go to production.",
                    "urgency": "this_sprint",
                    "plain_english": "Alex, can you review the audio pipeline architecture?",
                }
            ],
        },
        "domain_assessment": {
            "agent": test_agent,
            "domain_assessment": {
                "domain": "Architecture",
                "health": "functional",
                "health_rationale": "Services work but communication patterns are ad-hoc.",
                "issues_for_80_20": [
                    {
                        "github_issue": "#886",
                        "title": "Service communication contracts",
                        "why_critical": "StandupOS needs reliable interfaces between services.",
                        "effort": "days",
                        "impact": "high",
                        "blocks": ["Service 13"],
                        "suggested_sprint": "now",
                        "plain_english": "Services are calling each other without clear agreements on data formats.",
                    }
                ],
                "plain_english": "Architecture works but needs formal service contracts.",
            },
        },
    }

    endpoint_map = {
        "done": "/prep/done",
        "working_on": "/prep/working-on",
        "messages": "/prep/messages",
        "domain_assessment": "/prep/domain-assessment",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        for sec, payload in sections.items():
            resp = await client.post(
                f"{api_base}/api/v1/sprints/{sprint_id}{endpoint_map[sec]}",
                json=payload,
            )
            assert resp.status_code == 200, f"{sec} submit failed: {resp.text}"
            assert resp.json()["status"] == "accepted", f"{sec} rejected: {resp.json()['errors']}"

    # Wait for all 4 audits (up to 2 minutes)
    await asyncio.sleep(120)

    rows = await db_conn.fetch(
        """SELECT section, verdict FROM standup_prep_audits
           WHERE sprint_id = $1 AND agent = $2""",
        sprint_id,
        test_agent,
    )

    verdicts = {r["section"]: r["verdict"] for r in rows}

    assert len(verdicts) == 4, f"Only {len(verdicts)} audits found: {verdicts}"

    for sec in ["done", "working_on", "messages", "domain_assessment"]:
        assert sec in verdicts, f"Missing audit for {sec}"
        assert (
            verdicts[sec] == "ready_to_discuss"
        ), f"{sec} got '{verdicts[sec]}' instead of ready_to_discuss"
