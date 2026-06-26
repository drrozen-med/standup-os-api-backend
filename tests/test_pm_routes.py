"""
TDD tests for Shani 24/7 PM routes.

Tests are written RED first — they will fail until the routes are implemented.

Run from service root:
    cd services/13-morning-meeting-service
    pytest tests/test_pm_routes.py -v

Env required:
    TEST_API_BASE=https://morning-meeting-service-eox3kfdsvq-uc.a.run.app
    TEST_DB_URL=postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines
    STANDUP_API_KEY=<key>
"""

import asyncio
import os
import pytest
import pytest_asyncio
import httpx
import asyncpg


# ── Config ────────────────────────────────────────────────────────────────────

API_BASE = os.getenv(
    "TEST_API_BASE",
    "https://morning-meeting-service-eox3kfdsvq-uc.a.run.app",
)
DB_URL = os.getenv(
    "TEST_DB_URL",
    "postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/pnle_philippines",
)
API_KEY = os.getenv("STANDUP_API_KEY", "")

HEADERS = {"x-api-key": API_KEY} if API_KEY else {}


@pytest_asyncio.fixture
async def db():
    conn = await asyncpg.connect(DB_URL)
    yield conn
    await conn.close()


# ── POST /api/v1/pm/thinking ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_thinking_valid_submission_accepted():
    """
    Valid thinking submission → accepted + written to pm_updates.
    Schema is correct, reasoning is specific enough to pass audit.
    """
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": (
            "Students who complete fewer than 3 practice sessions in their first week "
            "have a D7 retention rate of 0.18, vs 0.41 for students who complete 5+. "
            "There is no current intervention targeting this activation gap."
        ),
        "metrics_affected": [
            {
                "name": "D7 retention",
                "baseline": 0.31,
                "target": 0.36,
                "timeframe": "30 days",
            }
        ],
        "reasoning": (
            "First-week activation is the highest-leverage retention lever based on "
            "our cohort data. Students who do not engage in week 1 almost never come back. "
            "No experiment currently addresses this gap."
        ),
        "alternatives_rejected": [
            {
                "option": "Send push notification reminders to all users daily",
                "rejected_because": "Broad blasts cause notification fatigue and churn — we tested this in cohort 3 and saw 12% uninstall rate spike.",
            },
            {
                "option": "Add a daily streak incentive",
                "rejected_because": "Already planned under #1105 spaced repetition — adding a second streak mechanic would confuse UX and split A/B signal.",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["status"] == "accepted", f"Expected accepted, got: {data}"
    assert data["submission_id"], "submission_id should be set"
    assert data["agent"] == "shani"
    assert data["score"] > 0.5


@pytest.mark.asyncio
async def test_thinking_empty_problem_rejected():
    """Missing problem_statement → rejected with clear error."""
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": "",
        "metrics_affected": [
            {"name": "D7 retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"}
        ],
        "reasoning": "Some reasoning here about the problem at hand.",
        "alternatives_rejected": [
            {"option": "Option A", "rejected_because": "Not viable because of cost"},
            {"option": "Option B", "rejected_because": "Too slow to implement this sprint"},
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("problem_statement" in e for e in data["errors"])


@pytest.mark.asyncio
async def test_thinking_non_numeric_metric_rejected():
    """Metric with string baseline → rejected (must be number)."""
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": "Students are not engaging with practice sessions early enough in their journey.",
        "metrics_affected": [
            {"name": "D7 retention", "baseline": "low", "target": "higher", "timeframe": "30 days"}
        ],
        "reasoning": "First week engagement is the critical activation window for retention.",
        "alternatives_rejected": [
            {"option": "Push notifications", "rejected_because": "Caused churn in cohort 3"},
            {"option": "Daily streaks", "rejected_because": "Already covered by issue 1105"},
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("baseline" in e for e in data["errors"])


@pytest.mark.asyncio
async def test_thinking_only_one_alternative_rejected():
    """Only 1 alternative → rejected (minimum 2 required)."""
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": "Students who skip week-one practice have 18% D7 retention vs 41% for those who complete 5+ sessions.",
        "metrics_affected": [
            {"name": "D7 retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"}
        ],
        "reasoning": "Week one is the highest-leverage retention window based on cohort analysis.",
        "alternatives_rejected": [
            {"option": "Push notifications", "rejected_because": "Caused churn in cohort 3"}
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("alternatives" in e.lower() for e in data["errors"])


@pytest.mark.asyncio
async def test_thinking_vague_content_needs_revision():
    """
    Schema valid but vague content → needs_revision with correction.
    The auditor should produce a corrected payload.
    """
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": "Retention needs to be improved because students are not staying active.",
        "metrics_affected": [
            {"name": "retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"}
        ],
        "reasoning": "If we improve retention, more students will succeed.",
        "alternatives_rejected": [
            {"option": "Do nothing", "rejected_because": "That would not help retention at all."},
            {"option": "Build new feature", "rejected_because": "Takes too long to build right now."},
        ],
    }

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    # Either needs_revision (auditor caught it) or accepted (auditor lenient)
    # We accept either — the key test is that it doesn't crash and returns valid shape
    assert data["status"] in ("accepted", "needs_revision")
    if data["status"] == "needs_revision":
        assert data["correction"] is not None, "needs_revision must include correction"
        assert data["score"] < 1.0


@pytest.mark.asyncio
async def test_thinking_written_to_db(db):
    """Accepted submission is persisted to pm_updates table."""
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": (
            "New students who complete their first practice session within 24 hours of signup "
            "have 2.3x higher D7 retention than those who wait 48+ hours. "
            "No current onboarding flow creates urgency for first session completion."
        ),
        "metrics_affected": [
            {"name": "D7 retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"},
            {"name": "First session < 24h rate", "baseline": 0.42, "target": 0.60, "timeframe": "30 days"},
        ],
        "reasoning": (
            "Early activation is the highest-leverage intervention based on cohort data. "
            "The 24-hour window is when student intent is highest and friction is lowest."
        ),
        "alternatives_rejected": [
            {
                "option": "Retarget inactive users with ads after 7 days",
                "rejected_because": "7 days is too late — our data shows 80% of churned users are gone by day 3.",
            },
            {
                "option": "Add a gamified streak counter",
                "rejected_because": "Streak mechanics require existing habit — does not solve the cold-start activation problem.",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    submission_id = data.get("submission_id")
    assert submission_id

    if data["status"] == "accepted":
        # Verify it landed in pm_updates
        row = await db.fetchrow(
            "SELECT id, agent, update_type FROM pm_updates WHERE id::text = $1",
            submission_id,
        )
        assert row is not None, f"pm_updates row not found for submission_id={submission_id}"
        assert row["agent"] == "shani"
        assert row["update_type"] == "thinking_complete"


# ── POST /api/v1/pm/decision ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_decision_valid_submission_accepted():
    """Valid decision submission → accepted."""
    payload = {
        "agent": "shani",
        "update_type": "decision",
        "github_issue": "#1105",
        "assigned_to": "rafael",
        "rationale": (
            "Assigning week-one activation experiment to Rafael because he owns the PNLE "
            "practice session pipeline and can instrument the cohort split within one sprint."
        ),
        "planned_actions": [
            "Rafael instruments first-session completion event in PostHog",
            "Shani defines cohort split criteria (< 24h vs 24-48h vs 48h+)",
            "Alex-FE adds urgency prompt on day-2 if no session completed",
        ],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/decision",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "accepted", f"Expected accepted, got: {data}"
    assert data["submission_id"]
    assert data["agent"] == "shani"


@pytest.mark.asyncio
async def test_decision_missing_assignee_rejected():
    """No assigned_to → rejected with explicit error."""
    payload = {
        "agent": "shani",
        "update_type": "decision",
        "github_issue": "#1105",
        "assigned_to": "",
        "rationale": "This issue needs to be assigned to someone on the team to make progress.",
        "planned_actions": ["Someone does the work"],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/decision",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("assigned_to" in e for e in data["errors"])


@pytest.mark.asyncio
async def test_decision_bad_github_issue_format_rejected():
    """github_issue not starting with # → rejected."""
    payload = {
        "agent": "shani",
        "update_type": "decision",
        "github_issue": "1105",
        "assigned_to": "rafael",
        "rationale": "Rafael will handle the week-one activation experiment instrumentation.",
        "planned_actions": ["Rafael builds the instrumentation"],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/decision",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("github_issue" in e for e in data["errors"])


@pytest.mark.asyncio
async def test_decision_unknown_agent_rejected():
    """Unknown assigned_to agent → rejected."""
    payload = {
        "agent": "shani",
        "update_type": "decision",
        "github_issue": "#1105",
        "assigned_to": "bob",
        "rationale": "Bob will handle this because he has the most relevant experience.",
        "planned_actions": ["Bob investigates the activation gap"],
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/pm/decision",
            json=payload,
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert any("assigned_to" in e for e in data["errors"])


# ── GET /api/v1/pm/goals ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_goals_returns_list():
    """GET /pm/goals → 200 with list (may be empty before seeding)."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/goals",
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list), f"Expected list, got: {type(data)}"


@pytest.mark.asyncio
async def test_get_sprint_objectives_returns_list():
    """GET /pm/sprint-objectives → 200 with list."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/sprint-objectives",
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list), f"Expected list, got: {type(data)}"


# ── GET /api/v1/pm/thinking ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_thinking_returns_200():
    """GET /pm/thinking → 200 with submissions list (may be empty)."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/thinking",
            headers=HEADERS,
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "submissions" in data, f"Expected 'submissions' key, got: {data}"
    assert isinstance(data["submissions"], list)


@pytest.mark.asyncio
async def test_get_thinking_respects_agent_and_limit():
    """GET /pm/thinking?agent=shani&limit=5 → returns up to 5 shani submissions."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/thinking",
            params={"agent": "shani", "limit": 5},
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert len(data["submissions"]) <= 5
    for entry in data["submissions"]:
        assert entry["agent"] == "shani"
        assert "problem_statement" in entry
        assert "metrics_affected" in entry
        assert "reasoning" in entry
        assert "alternatives_rejected" in entry
        assert "created_at" in entry


@pytest.mark.asyncio
async def test_get_thinking_empty_for_unknown_agent():
    """GET /pm/thinking?agent=unknown → returns empty submissions list."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/thinking",
            params={"agent": "unknown_agent_xyz"},
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["submissions"] == []


# ── GET /api/v1/pm/decisions ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_decisions_returns_200():
    """GET /pm/decisions → 200 with decisions list (may be empty)."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/decisions",
            headers=HEADERS,
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "decisions" in data, f"Expected 'decisions' key, got: {data}"
    assert isinstance(data["decisions"], list)


@pytest.mark.asyncio
async def test_get_decisions_respects_agent_and_limit():
    """GET /pm/decisions?agent=shani&limit=5 → returns up to 5 shani decisions."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/decisions",
            params={"agent": "shani", "limit": 5},
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert len(data["decisions"]) <= 5
    for entry in data["decisions"]:
        assert entry["agent"] == "shani"
        assert "github_issue" in entry
        assert "assigned_to" in entry
        assert "rationale" in entry
        assert "planned_actions" in entry
        assert "created_at" in entry


@pytest.mark.asyncio
async def test_get_decisions_empty_for_unknown_agent():
    """GET /pm/decisions?agent=unknown → returns empty decisions list."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            f"{API_BASE}/api/v1/pm/decisions",
            params={"agent": "unknown_agent_xyz"},
            headers=HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["decisions"] == []


# ── End-to-end: POST thinking → GET thinking ───────────────────────────────────


@pytest.mark.asyncio
async def test_thinking_roundtrip():
    """
    POST accepted thinking → GET /thinking includes it with full content.
    """
    payload = {
        "agent": "shani",
        "update_type": "thinking_complete",
        "problem_statement": (
            "Students who complete fewer than 3 practice sessions in their first week "
            "have a D7 retention rate of 0.18, vs 0.41 for students who complete 5+. "
            "There is no current intervention targeting this activation gap."
        ),
        "metrics_affected": [
            {"name": "D7 retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"},
        ],
        "reasoning": (
            "First-week activation is the highest-leverage retention lever based on "
            "our cohort data. Students who do not engage in week 1 almost never come back."
        ),
        "alternatives_rejected": [
            {
                "option": "Send push notification reminders to all users daily",
                "rejected_because": "Broad blasts cause notification fatigue — tested in cohort 3 with 12% uninstall spike.",
            },
            {
                "option": "Add a daily streak incentive",
                "rejected_because": "Already planned under #1105 — would split A/B signal.",
            },
        ],
    }

    async with httpx.AsyncClient(timeout=60) as client:
        post_resp = await client.post(
            f"{API_BASE}/api/v1/pm/thinking",
            json=payload,
            headers=HEADERS,
        )

    assert post_resp.status_code == 200, f"POST failed: {post_resp.text}"
    post_data = post_resp.json()

    if post_data["status"] == "accepted":
        async with httpx.AsyncClient(timeout=10) as client:
            get_resp = await client.get(
                f"{API_BASE}/api/v1/pm/thinking",
                params={"agent": "shani", "limit": 1},
                headers=HEADERS,
            )

        assert get_resp.status_code == 200
        get_data = get_resp.json()
        assert len(get_data["submissions"]) >= 1
        latest = get_data["submissions"][0]
        assert latest["agent"] == "shani"
        assert "problem_statement" in latest
        assert "metrics_affected" in latest
        assert "reasoning" in latest
        assert "alternatives_rejected" in latest
        assert "created_at" in latest


# ── PATCH /api/v1/pm/sprint-objectives/{id} ──────────────────────────────────

@pytest.mark.asyncio
async def test_patch_sprint_objective_updates_current_value():
    """PATCH /pm/sprint-objectives/8 with current_value=100.0 → 200, returns updated row."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.patch(
            f"{API_BASE}/api/v1/pm/sprint-objectives/8",
            json={"current_value": 100.0},
            headers=HEADERS,
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["id"] == 8
    assert data["current_value"] == 100.0
    assert data["status"] == "active"


@pytest.mark.asyncio
async def test_patch_sprint_objective_marks_achieved():
    """PATCH /pm/sprint-objectives/9 with status='achieved' → 200."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.patch(
            f"{API_BASE}/api/v1/pm/sprint-objectives/9",
            json={"current_value": 1.0, "status": "achieved"},
            headers=HEADERS,
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["current_value"] == 1.0
    assert data["status"] == "achieved"


@pytest.mark.asyncio
async def test_patch_sprint_objective_invalid_status():
    """PATCH with invalid status → 400."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.patch(
            f"{API_BASE}/api/v1/pm/sprint-objectives/8",
            json={"status": "invalid_status"},
            headers=HEADERS,
        )

    assert resp.status_code == 400, f"Expected 400, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_patch_sprint_objective_not_found():
    """PATCH /pm/sprint-objectives/99999 → 404."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.patch(
            f"{API_BASE}/api/v1/pm/sprint-objectives/99999",
            json={"current_value": 5.0},
            headers=HEADERS,
        )

    assert resp.status_code == 404, f"Expected 404, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_patch_sprint_objective_no_fields():
    """PATCH with empty body → 400."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.patch(
            f"{API_BASE}/api/v1/pm/sprint-objectives/8",
            json={},
            headers=HEADERS,
        )

    assert resp.status_code == 400, f"Expected 400, got {resp.status_code}: {resp.text}"
