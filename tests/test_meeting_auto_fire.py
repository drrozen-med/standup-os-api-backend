"""
Test spec: Goal 2 — Meeting fires on schedule
==============================================

Tests that a scheduled meeting fires automatically without human intervention.

Run with:
    cd services/13-morning-meeting-service
    pytest tests/test_meeting_auto_fire.py -v

Prerequisites:
    - autonomous/ directory bundled in Docker image
    - MeetingScheduler initialized on service startup
    - Cloud Scheduler (or test trigger) hits /v1/schedule endpoint
"""

import uuid
from datetime import datetime, timedelta

import httpx
import pytest


API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"


@pytest.mark.asyncio
async def test_schedule_meeting_via_api():
    """
    ACCEPTANCE: POST to /v1/schedule → meeting record created in DB.

    This is the entry point that Cloud Scheduler would call.
    Currently FAILS because: autonomous/ not in Docker image, scheduler not running.
    """
    meeting_id = f"test-auto-{uuid.uuid4().hex[:8]}"
    now = datetime.utcnow()
    scheduled_time = (now + timedelta(minutes=5)).isoformat() + "Z"

    payload = {
        "meeting_id": meeting_id,
        "cron_expression": None,
        "scheduled_time": scheduled_time,
        "participants": ["dan", "rafael", "shani"],
        "specialists": [],
        "meeting_config": {"duration_minutes": 30},
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{API_BASE}/v1/schedule", json=payload)

    # The endpoint might not exist yet - that's fine for TDD
    if resp.status_code == 404:
        pytest.fail(
            "FAIL: /v1/schedule endpoint not found. "
            "MeetingScheduler not wired into standup_api.py. "
            "Need to: (1) add autonomous/ to Dockerfile, "
            "(2) initialize MeetingScheduler in lifespan, "
            "(3) add /v1/schedule endpoint to standup_api.py."
        )

    assert resp.status_code in (200, 201), f"Schedule failed: {resp.status_code} — {resp.text}"
    data = resp.json()
    assert data["status"] == "scheduled"
    assert data["meeting_id"] == meeting_id


@pytest.mark.asyncio
async def test_scheduler_initialized_on_startup():
    """
    ACCEPTANCE: When Cloud Run starts, MeetingScheduler is initialized and running.

    Currently FAILS because: autonomous/ not bundled in Docker image.
    """
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(f"{API_BASE}/health")
        assert resp.status_code == 200

    # Check if scheduler health endpoint exists
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(f"{API_BASE}/v1/scheduler/health")

    if resp.status_code == 404:
        pytest.fail(
            "FAIL: /v1/scheduler/health not found. "
            "MeetingScheduler not initialized on startup. "
            "Need to: (1) add autonomous/ to Dockerfile, "
            "(2) call scheduler.start() in lifespan."
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data.get("scheduler_running") is True


@pytest.mark.asyncio
async def test_agents_notified_on_meeting_start():
    """
    ACCEPTANCE: When meeting fires, agents receive Mattermost DM notification.

    Currently FAILS because: meeting doesn't fire automatically.
    """
    # This test would need to:
    # 1. Have a scheduled meeting in the DB
    # 2. Trigger it (via test clock or Cloud Scheduler)
    # 3. Poll Mattermost DM channels for notifications
    pytest.skip("Needs Mattermost DM polling + scheduled meeting in DB")
