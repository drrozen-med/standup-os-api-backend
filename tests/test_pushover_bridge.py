"""
Wave A PR3 — A7 tests for the Pushover bridge.

Per D-014, p0-severity Sentry events page the founder via Pushover (instead
of the deprecated Mattermost DM bridge).

Test-1 is a real Sentry roundtrip + real Pushover POST (gated on
RUN_SENTRY_ROUNDTRIP=1 plus the live secrets).
Tests 2-6 are pure-unit and run in CI without any secrets.

CRITICAL FINDING from PR #2641: Sentry's LoggingIntegration captures
`logger.exception` first and DedupeIntegration drops a later explicit capture
of the same exception. We use sentry_sdk.capture_exception inside a fresh
new_scope to avoid this trap.
"""
from __future__ import annotations

import importlib
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(TESTS_DIR))


@pytest.fixture(autouse=True)
def _isolate_pushover_module(monkeypatch):
    """Each test gets a fresh pushover_client module + cleared rate-limit state."""
    monkeypatch.setenv("PUSHOVER_TOKEN", "test-token")
    monkeypatch.setenv("PUSHOVER_USER", "test-user")
    if "pushover_client" in sys.modules:
        importlib.reload(sys.modules["pushover_client"])
    else:
        import pushover_client  # noqa: F401
    import pushover_client as pc
    pc._reset_rate_limit_for_tests()
    pc._WARNED_MISSING_ENV = False
    yield


# -----------------------------------------------------------------------------
# Test 1 — Real Pushover happy path + Sentry roundtrip (gated)
# -----------------------------------------------------------------------------

def test_pushover_real_p0_event_pages_founder_and_sentry_roundtrip():
    """A7.1 (real): a p0-tagged event sends a real Pushover notif + lands in Sentry."""
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable real Sentry+Pushover roundtrip")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN", "PUSHOVER_TOKEN", "PUSHOVER_USER"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for real Pushover roundtrip")

    from sentry_helpers import assert_sentry_event_arrived
    import sentry_sdk
    from sentry_init import init_sentry

    assert init_sentry() is True
    test_run_id = f"a7-pushover-{uuid.uuid4()}"
    title_marker = f"[smoke-A7-test1] {test_run_id}"

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("severity", "p0")
        scope.set_tag("agent_slug", "test-a7")
        scope.set_tag("test_run_id", test_run_id)
        try:
            raise RuntimeError(title_marker)
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    assert issue.get("id"), f"Sentry returned issue without id: {issue!r}"
    # Pushover side: the real POST happened in before_send. We don't have a
    # cheap server-side query API; the founder's phone is the verifier. We
    # log the status here for the PR-evidence scribe.
    print(f"[A7.1] Sentry issue id: {issue['id']}, test_run_id: {test_run_id}")


# -----------------------------------------------------------------------------
# Test 2 — Non-p0 events do NOT trigger Pushover
# -----------------------------------------------------------------------------

def test_non_p0_event_does_not_call_pushover():
    """A7.2: severity=high event passes through before_send without paging."""
    from sentry_init import _before_send

    with patch("pushover_client.notify_p0") as mock_notify:
        # Also re-import to ensure sentry_init's lazy import sees the patch.
        if "sentry_init" in sys.modules:
            importlib.reload(sys.modules["sentry_init"])
        from sentry_init import _before_send as fresh_before_send

        event = {
            "event_id": "deadbeef",
            "tags": {"severity": "high", "agent_slug": "x"},
            "exception": {"values": [{"type": "RuntimeError", "value": "nope"}]},
        }
        out = fresh_before_send(event, {})
        assert out is event  # always returned
        mock_notify.assert_not_called()


# -----------------------------------------------------------------------------
# Test 3 — Rate-limit: 7 events, 6 reach Pushover
# -----------------------------------------------------------------------------

def test_rate_limit_caps_at_six_per_hour_per_slug():
    """A7.3: 7 p0 events with same agent_slug → exactly 6 hit the API."""
    import pushover_client as pc

    with patch.object(pc, "requests", create=True) as mock_requests:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": 1, "request": "rid-test"}
        mock_resp.raise_for_status.return_value = None
        mock_requests.post.return_value = mock_resp

        for i in range(7):
            pc.notify_p0(
                title=f"t{i}",
                message=f"m{i}",
                sentry_issue_url="https://x",
                agent_slug="agent_a",
            )
        assert mock_requests.post.call_count == 6, (
            f"expected 6 Pushover POSTs, got {mock_requests.post.call_count}"
        )


# -----------------------------------------------------------------------------
# Test 4 — Per-slug rate-limit isolation
# -----------------------------------------------------------------------------

def test_rate_limit_is_per_slug():
    """A7.4: agent_a saturates; agent_b's first event still goes through."""
    import pushover_client as pc

    with patch.object(pc, "requests", create=True) as mock_requests:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": 1}
        mock_resp.raise_for_status.return_value = None
        mock_requests.post.return_value = mock_resp

        for i in range(7):
            pc.notify_p0("t", "m", "https://x", agent_slug="agent_a")
        # 6 sent, 7th dropped
        assert mock_requests.post.call_count == 6
        # agent_b should still go through
        pc.notify_p0("t", "m", "https://x", agent_slug="agent_b")
        assert mock_requests.post.call_count == 7


# -----------------------------------------------------------------------------
# Test 5 — Pushover failure does NOT block before_send / Sentry capture
# -----------------------------------------------------------------------------

def test_pushover_failure_does_not_block_sentry():
    """A7.5: requests.post raises → before_send still returns the event cleanly."""
    import pushover_client as pc

    with patch.object(pc, "requests", create=True) as mock_requests:
        mock_requests.post.side_effect = RuntimeError("network down")
        # Reload sentry_init AFTER the patch so its lazy import is fine; we
        # are not patching sentry_init directly — pushover_client owns the call.
        if "sentry_init" in sys.modules:
            importlib.reload(sys.modules["sentry_init"])
        from sentry_init import _before_send

        event = {
            "event_id": "feedface",
            "tags": {"severity": "p0", "agent_slug": "agent_x"},
            "exception": {"values": [{"type": "ValueError", "value": "boom"}]},
        }
        out = _before_send(event, {})
        # Must always return event unchanged at the top level
        assert out is event
        assert out["event_id"] == "feedface"


# -----------------------------------------------------------------------------
# Test 6 — Missing PUSHOVER_TOKEN → no crash, warning logged
# -----------------------------------------------------------------------------

def test_missing_pushover_token_is_safe_noop(monkeypatch, caplog):
    """A7.6: unset PUSHOVER_TOKEN → notify_p0 is a no-op + warns once."""
    monkeypatch.delenv("PUSHOVER_TOKEN", raising=False)
    import pushover_client as pc
    importlib.reload(pc)
    pc._reset_rate_limit_for_tests()
    pc._WARNED_MISSING_ENV = False

    with patch.object(pc, "requests", create=True) as mock_requests:
        with caplog.at_level(logging.WARNING, logger="pushover_client"):
            result = pc.notify_p0("t", "m", "https://x", agent_slug="agent_x")
        assert result is None
        mock_requests.post.assert_not_called()
        # Warning emitted at least once
        assert any("Pushover disabled" in r.getMessage() for r in caplog.records), (
            f"expected 'Pushover disabled' warning; got: {[r.getMessage() for r in caplog.records]}"
        )

    # Second call should NOT re-warn (warn-once)
    with caplog.at_level(logging.WARNING, logger="pushover_client"):
        caplog.clear()
        pc.notify_p0("t", "m", "https://x", agent_slug="agent_x")
    assert not any("Pushover disabled" in r.getMessage() for r in caplog.records), (
        "warn-once guard failed: second call re-warned"
    )
