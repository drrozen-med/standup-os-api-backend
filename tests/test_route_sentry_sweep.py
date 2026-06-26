"""
#2659 Part B — Sentry 100% coverage sweep tests.

Validates that route handlers with try/except wrappers actually fire tagged
Sentry events when their inner work raises.

Pattern: monkeypatch the inner impl to raise, call the route handler, and
observe capture_route_exception was called with the right tags.

The roundtrip tests (gated on RUN_SENTRY_ROUNDTRIP=1) verify the event lands
in Sentry via assert_sentry_event_arrived.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

# Stub DB URL so route modules import cleanly without a live DB.
os.environ.setdefault("DATABASE_URL", "postgresql://stub:stub@127.0.0.1/stub")

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "apps" / "standup-os" / "ai-team-members"))
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(TESTS_DIR))


def _sentry_env_ready() -> bool:
    return (
        os.environ.get("RUN_SENTRY_ROUNDTRIP") == "1"
        and bool(os.environ.get("SENTRY_DSN"))
        and bool(os.environ.get("SENTRY_PERSONAL_AUTH_TOKEN"))
    )


def _new_run_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4()}"


def _run(coro):
    """Run a coroutine in a fresh event loop — pytest-asyncio not required."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ─────────────────────────────────────────────────────────────────────────────
# 1: capture helper survives missing/broken sentry_sdk
# ─────────────────────────────────────────────────────────────────────────────

def test_capture_helper_swallows_when_sentry_unavailable():
    from standup_routes._sentry_capture import capture_route_exception
    try:
        raise RuntimeError("synthetic")
    except RuntimeError as e:
        capture_route_exception(e, tags={"endpoint": "test_helper"})


# ─────────────────────────────────────────────────────────────────────────────
# 2-5: each wrapper captures with proper tags
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def capture_calls():
    calls: list[dict] = []

    def fake_capture(exc, *, tags=None, extra=None):
        calls.append({"exc_type": type(exc).__name__, "tags": dict(tags or {}), "extra": dict(extra or {})})

    targets = [
        "standup_routes.pm_routes.capture_route_exception",
        "standup_routes.list_routes.capture_route_exception",
        "standup_routes.digest_routes.capture_route_exception",
    ]
    patchers = [patch(t, side_effect=fake_capture) for t in targets]
    for p in patchers:
        p.start()
    yield calls
    for p in patchers:
        p.stop()


def test_pm_thinking_wrapper_captures_with_tags(capture_calls):
    from standup_routes import pm_routes

    async def boom_impl(body):
        raise RuntimeError("synthetic-thinking-fail")

    class _Body:
        agent = "shani"

    with patch.object(pm_routes, "_submit_pm_thinking_impl", new=boom_impl):
        with pytest.raises(RuntimeError):
            _run(pm_routes.submit_pm_thinking(_Body()))

    matched = [c for c in capture_calls if c["tags"].get("endpoint") == "pm_thinking"]
    assert matched, f"pm_thinking capture not found: {capture_calls}"
    assert matched[0]["tags"].get("agent") == "shani"


def test_pm_decision_wrapper_captures_with_tags(capture_calls):
    from standup_routes import pm_routes

    async def boom_impl(body):
        raise ValueError("synthetic-decision-fail")

    class _Body:
        agent = "rafael"

    with patch.object(pm_routes, "_submit_pm_decision_impl", new=boom_impl):
        with pytest.raises(ValueError):
            _run(pm_routes.submit_pm_decision(_Body()))

    matched = [c for c in capture_calls if c["tags"].get("endpoint") == "pm_decision"]
    assert matched
    assert matched[0]["tags"].get("agent") == "rafael"


def test_list_bleeding_points_wrapper_captures_with_tags(capture_calls):
    from standup_routes import list_routes

    async def boom_impl(body):
        raise RuntimeError("synthetic-bp-fail")

    class _Body:
        domain = "pm"

    with patch.object(list_routes, "_create_bleeding_point_impl", new=boom_impl):
        with pytest.raises(RuntimeError):
            _run(list_routes.create_bleeding_point(_Body()))

    matched = [c for c in capture_calls if c["tags"].get("endpoint") == "lists_bleeding_points"]
    assert matched
    assert matched[0]["tags"].get("domain") == "pm"


def test_digest_preview_wrapper_captures_with_tag(capture_calls):
    from standup_routes import digest_routes

    async def boom_build(window_hours):
        raise RuntimeError("synthetic-digest-fail")

    with patch.object(digest_routes, "build_digest_payload", new=boom_build):
        with pytest.raises(RuntimeError):
            _run(digest_routes.preview(window_hours=24))

    matched = [c for c in capture_calls if c["tags"].get("endpoint") == "digest_preview"]
    assert matched, f"digest_preview capture missing: {capture_calls}"


# ─────────────────────────────────────────────────────────────────────────────
# 6: /api/__sentry_health endpoint passes tags
# ─────────────────────────────────────────────────────────────────────────────

def test_sentry_health_endpoint_returns_run_id():
    from standup_routes import health_routes

    health_routes._reset_rate_state()
    seen: dict = {}

    def fake_msg(message, *, level="info", tags=None, extra=None):
        seen["message"] = message
        seen["level"] = level
        seen["tags"] = dict(tags or {})
        return "evt-123"

    # #2664 F3: must be UUID4 shape to be echoed; non-UUID is silently replaced.
    valid_uuid = str(uuid.uuid4())

    class _FakeReq:
        headers = {"X-API-Key": "test-sweep-key-1"}

    with patch.object(health_routes, "capture_route_message", side_effect=fake_msg):
        result = _run(health_routes.sentry_health(_FakeReq(), test_run_id=valid_uuid))

    assert result["event_fired"] is True
    assert result["test_run_id"] == valid_uuid
    assert result["event_id"] == "evt-123"
    assert seen["tags"]["endpoint"] == "__sentry_health"
    assert seen["tags"]["test_run_id"] == valid_uuid


# ─────────────────────────────────────────────────────────────────────────────
# 7: launch-agent.sh trap fires real Sentry event (gated)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.sentry_roundtrip
def test_launch_agent_trap_fires_real_sentry_event():
    if not _sentry_env_ready():
        pytest.skip("RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN required")

    import subprocess
    from sentry_helpers import assert_sentry_event_arrived

    test_run_id = _new_run_id("launch-agent-trap")
    launcher = REPO_ROOT / "apps" / "standup-os" / "ai-team-members" / "launch-agent.sh"

    env = {
        **os.environ,
        "SENTRY_FORCE_FAIL": "1",
        "SENTRY_TEST_RUN_ID": test_run_id,
    }
    rc = subprocess.run(
        ["bash", str(launcher), "test-slug-2659"],
        env=env, capture_output=True, text=True,
    )
    assert rc.returncode != 0, "launcher should have exited non-zero on SENTRY_FORCE_FAIL"
    assert_sentry_event_arrived(test_run_id, timeout=60)


# ─────────────────────────────────────────────────────────────────────────────
# 8: __sentry_health roundtrip (gated)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.sentry_roundtrip
def test_sentry_health_roundtrip_with_explicit_run_id():
    if not _sentry_env_ready():
        pytest.skip("RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN required")

    import sentry_sdk
    from sentry_init import init_sentry
    from sentry_helpers import assert_sentry_event_arrived
    from standup_routes import health_routes

    assert init_sentry() is True
    health_routes._reset_rate_state()
    # #2664 F3: test_run_id must be UUID4 shape to be echoed.
    test_run_id = str(uuid.uuid4())

    class _FakeReq:
        headers = {"X-API-Key": "roundtrip-key"}

    result = _run(health_routes.sentry_health(_FakeReq(), test_run_id=test_run_id))
    assert result["event_fired"] is True
    assert result["test_run_id"] == test_run_id
    sentry_sdk.flush(timeout=5)
    assert_sentry_event_arrived(test_run_id, timeout=45)


# ─────────────────────────────────────────────────────────────────────────────
# 9: pm_thinking real Sentry roundtrip on simulated DB error (gated)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.sentry_roundtrip
def test_pm_thinking_real_roundtrip_on_simulated_db_error():
    if not _sentry_env_ready():
        pytest.skip("RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN required")

    import sentry_sdk
    from sentry_init import init_sentry
    from sentry_helpers import assert_sentry_event_arrived
    from standup_routes import pm_routes

    assert init_sentry() is True
    test_run_id = _new_run_id("pm-thinking-roundtrip")

    async def boom_impl(body):
        raise RuntimeError(f"db kapow {test_run_id}")

    class _Body:
        agent = "shani"

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        with patch.object(pm_routes, "_submit_pm_thinking_impl", new=boom_impl):
            with pytest.raises(RuntimeError):
                _run(pm_routes.submit_pm_thinking(_Body()))

    sentry_sdk.flush(timeout=5)
    assert_sentry_event_arrived(test_run_id, timeout=45)


# ─────────────────────────────────────────────────────────────────────────────
# 10: PII scrubber regression — must still drop email/phone/psid
# ─────────────────────────────────────────────────────────────────────────────

def test_pii_scrubber_still_drops_student_email():
    from sentry_init import _scrub

    payload = {
        "context": {
            "student_email": "x@y.com",
            "phone": "+639171234567",
            "psid": "12345",
            "harmless": "ok",
        },
        "nested": [
            {"email": "leak@bad", "value": 1},
        ],
    }
    out = _scrub(payload)
    assert "student_email" not in out["context"]
    assert "phone" not in out["context"]
    assert "psid" not in out["context"]
    assert out["context"]["harmless"] == "ok"
    assert "email" not in out["nested"][0]
    assert out["nested"][0]["value"] == 1
