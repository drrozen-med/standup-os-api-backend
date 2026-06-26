"""
Wave A PR2 — A2 tests for cycle_telemetry.py Sentry capture.

Two assertions:
  1. happy: a cycle that raises an exception emits a Sentry event tagged with
     cycle_id + agent_slug + status=failed; roundtrip via the Sentry API.
  2. PII scrub: an `extra` containing a key that matches the PII regex
     (e.g. student_email) does NOT appear in the captured event payload.

Both gated on RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN.
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.request
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "apps" / "standup-os" / "ai-team-members"))
sys.path.insert(0, str(TESTS_DIR))


def _require_roundtrip_env():
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip tests")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip tests")


@pytest.mark.sentry_roundtrip
def test_cycle_failure_captured_to_sentry(monkeypatch):
    """A2.happy: an exception inside instrumented_cycle reaches Sentry with tags."""
    _require_roundtrip_env()
    # Telemetry is a no-op when DATABASE_URL is unset — that's fine for this test;
    # we only care about the Sentry capture path. Make sure DB calls don't run.
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import sentry_sdk
    import cycle_telemetry  # type: ignore

    # Reset module-level init flag so _maybe_init_sentry runs fresh per test.
    cycle_telemetry._SENTRY_INITED = False

    test_run_id = f"a2-cycle-{uuid.uuid4()}"
    agent = "test-agent-a2"

    class _BoomError(RuntimeError):
        pass

    with pytest.raises(_BoomError):
        with cycle_telemetry.instrumented_cycle(agent, cycle_kind="pulse") as ctx:
            ctx["sentry_tags"] = {"test_run_id": test_run_id, "test_kind": "a2_cycle_failure"}
            raise _BoomError("synthetic cycle failure for Sentry roundtrip")

    sentry_sdk.flush(timeout=10)

    from sentry_helpers import _CTX, assert_sentry_event_arrived

    issue = assert_sentry_event_arrived(test_run_id, timeout=60)

    # Verify the agent_slug + cycle_id + status tags survived.
    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    issue_id = issue["id"]
    url = f"https://sentry.io/api/0/issues/{issue_id}/tags/"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
        tags = json.loads(resp.read())
    tag_keys = {t.get("key"): t for t in tags}
    assert "agent_slug" in tag_keys, f"agent_slug missing; got {list(tag_keys)}"
    assert "cycle_id" in tag_keys, f"cycle_id missing; got {list(tag_keys)}"
    assert "status" in tag_keys, f"status missing; got {list(tag_keys)}"
    status_vals = [v.get("value") for v in tag_keys["status"].get("topValues", [])]
    assert "failed" in status_vals, f"status=failed not seen, got {status_vals}"


@pytest.mark.sentry_roundtrip
def test_cycle_pii_scrubbed(monkeypatch):
    """A2.scrub: extras with PII-named keys must NOT survive into the Sentry payload."""
    _require_roundtrip_env()
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import sentry_sdk
    import cycle_telemetry  # type: ignore

    cycle_telemetry._SENTRY_INITED = False

    test_run_id = f"a2-pii-{uuid.uuid4()}"
    secret_email = "should-not-appear@example.com"

    class _BoomError(RuntimeError):
        pass

    with pytest.raises(_BoomError):
        with cycle_telemetry.instrumented_cycle("test-agent-a2-pii", cycle_kind="pulse") as ctx:
            ctx["sentry_tags"] = {"test_run_id": test_run_id, "test_kind": "a2_pii_scrub"}
            ctx["sentry_extras"] = {
                "student_email": secret_email,  # MUST be scrubbed
                "safe_field": "ok",             # MUST survive
            }
            raise _BoomError("pii scrub test failure")

    sentry_sdk.flush(timeout=10)

    from sentry_helpers import _CTX, assert_sentry_event_arrived

    issue = assert_sentry_event_arrived(test_run_id, timeout=60)

    # Pull the first event for the issue and inspect its `extra`.
    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    issue_id = issue["id"]
    url = f"https://sentry.io/api/0/issues/{issue_id}/events/latest/"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
        event = json.loads(resp.read())
    # Sentry returns context as a list of {type:"extra", data:{...}} entries
    # in event["context"], or as a top-level "extra" dict, depending on shape.
    payload_blob = json.dumps(event)
    assert secret_email not in payload_blob, (
        "PII (student_email value) leaked into Sentry payload"
    )
    assert "student_email" not in payload_blob, (
        "PII key (student_email) leaked into Sentry payload"
    )
