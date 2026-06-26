"""
Wave A PR1 — A1 tests for Sentry init in Service 13.

TDD-Sentry-roundtrip pattern: every test fires a real event with a unique
test_run_id and then queries the Sentry API to prove the event arrived.

Gated on RUN_SENTRY_ROUNDTRIP=1 so CI can opt-in. Requires:
    SENTRY_DSN (write — for sending the event)
    SENTRY_PERSONAL_AUTH_TOKEN (read — for verifying receipt)
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(TESTS_DIR))

from sentry_helpers import assert_sentry_event_arrived  # noqa: E402


pytestmark = [pytest.mark.sentry_roundtrip]


def _skip_if_not_opted_in() -> None:
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip tests")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip tests")


def _init_sentry_fresh() -> None:
    from sentry_init import init_sentry
    assert init_sentry() is True, "Sentry init returned False — DSN missing?"


def test_sentry_init_roundtrip_happy_path():
    """A1.happy: init Sentry, capture an exception, verify it lands in the project."""
    _skip_if_not_opted_in()
    import sentry_sdk

    _init_sentry_fresh()
    test_run_id = f"a1-happy-{uuid.uuid4()}"
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("test_kind", "a1_happy")
        try:
            raise RuntimeError(f"a1 happy path {test_run_id}")
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    assert issue.get("id"), f"Sentry returned issue without id: {issue!r}"


def test_sentry_pii_scrubber_drops_email_extra():
    """A1.scrubber: an event with extra={'student_email':...} must NOT carry that key."""
    _skip_if_not_opted_in()
    import sentry_sdk
    from sentry_helpers import SENTRY_ORG, SENTRY_PROJECT, _CTX
    import json
    import urllib.parse
    import urllib.request

    _init_sentry_fresh()
    test_run_id = f"a1-pii-{uuid.uuid4()}"
    # Build PII values dynamically so the literal strings never appear in
    # source-code context (which Sentry attaches per-frame independently).
    pii_marker = uuid.uuid4().hex
    secret_email = f"u{pii_marker}@x.test"
    secret_phone = f"+1555{pii_marker[:8]}"
    safe_field_value = f"safe-{uuid.uuid4().hex[:6]}"
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("test_kind", "a1_pii")
        scope.set_tag("pii_marker", pii_marker)
        scope.set_extra("student_email", secret_email)
        scope.set_extra("phone", secret_phone)
        scope.set_extra("safe_field", safe_field_value)
        try:
            raise RuntimeError(f"a1 pii {test_run_id}")
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    issue_id = issue["id"]

    # Fetch the latest event for this issue and inspect its `extra`.
    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    deadline = time.time() + 30
    event = None
    while time.time() < deadline and event is None:
        time.sleep(2)
        url = f"https://sentry.io/api/0/issues/{issue_id}/events/latest/"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
                event = json.loads(resp.read())
        except Exception:
            event = None
    assert event is not None, "Could not fetch event detail from Sentry"

    # We check the structured `extra` context only (not stack-frame source
    # `context` lines, which Sentry attaches independently of scope extras).
    # event['context'] is the merged extras dict in the issue-event API.
    extras = event.get("context") or {}
    extras_keys = set(extras.keys())
    extras_values_blob = json.dumps(extras)
    assert "student_email" not in extras_keys, (
        f"PII scrubber FAILED: 'student_email' key in extras: {extras_keys}"
    )
    assert "phone" not in extras_keys, (
        f"PII scrubber FAILED: 'phone' key in extras: {extras_keys}"
    )
    assert secret_email not in extras_values_blob, (
        "PII scrubber FAILED: student_email value leaked in extras"
    )
    assert secret_phone not in extras_values_blob, (
        "PII scrubber FAILED: phone value leaked in extras"
    )
    # safe_field should survive in extras
    assert "safe_field" in extras_keys, (
        f"Scrubber too aggressive: safe_field was dropped. extras={extras_keys}"
    )
    assert safe_field_value in extras_values_blob, (
        "safe_field value missing — scrubber damaged the payload"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Hardening tests for issue #2645 (Codex findings 3 + 6)
# ─────────────────────────────────────────────────────────────────────────────


def test_pii_scrubber_recurses_into_nested_payload():
    """
    Finding 3: PII keys must be dropped at every nesting level inside `extra`,
    not just at the top. A `safe` sibling key should survive.
    """
    _skip_if_not_opted_in()
    import json
    import sentry_sdk
    from sentry_helpers import _CTX
    import urllib.request

    _init_sentry_fresh()
    test_run_id = f"a1-pii-deep-{uuid.uuid4()}"
    pii_marker = uuid.uuid4().hex
    secret_email = f"u{pii_marker}@x.test"
    secret_phone = f"+639{pii_marker[:9]}"
    safe_value = f"safe-{uuid.uuid4().hex[:6]}"

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("test_kind", "a1_pii_deep")
        scope.set_extra(
            "payload",
            {
                "student_email": secret_email,
                "phone": secret_phone,
                "nested": {
                    "deeper": {
                        "student_email": secret_email,
                        "ok": safe_value,
                    },
                    "list_of_dicts": [
                        {"phone": secret_phone, "keep": safe_value},
                    ],
                },
                "ok": safe_value,
            },
        )
        try:
            raise RuntimeError(f"a1 pii deep {test_run_id}")
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    issue_id = issue["id"]

    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    deadline = time.time() + 30
    event = None
    while time.time() < deadline and event is None:
        time.sleep(2)
        url = f"https://sentry.io/api/0/issues/{issue_id}/events/latest/"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
                event = json.loads(resp.read())
        except Exception:
            event = None
    assert event is not None, "Could not fetch event detail from Sentry"

    blob = json.dumps(event)
    assert secret_email not in blob, "PII scrubber FAILED: nested student_email leaked"
    assert secret_phone not in blob, "PII scrubber FAILED: nested phone leaked"
    assert safe_value in blob, "Scrubber too aggressive: safe sibling values dropped"


def test_frame_vars_stripped_entirely():
    """
    Finding 3: per-frame `vars` must be dropped entirely. A local variable
    name like `student_data` must not appear in the captured event payload.
    """
    _skip_if_not_opted_in()
    import json
    import sentry_sdk
    from sentry_helpers import _CTX
    import urllib.request

    _init_sentry_fresh()
    test_run_id = f"a1-frame-vars-{uuid.uuid4()}"
    secret_marker = uuid.uuid4().hex

    def _trigger():
        student_data = {"email": f"x{secret_marker}@x.test"}  # noqa: F841
        raise RuntimeError(f"frame vars test {test_run_id}")

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("test_kind", "a1_frame_vars")
        try:
            _trigger()
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    issue_id = issue["id"]

    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    deadline = time.time() + 30
    event = None
    while time.time() < deadline and event is None:
        time.sleep(2)
        url = f"https://sentry.io/api/0/issues/{issue_id}/events/latest/"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
                event = json.loads(resp.read())
        except Exception:
            event = None
    assert event is not None, "Could not fetch event detail from Sentry"

    blob = json.dumps(event)
    assert secret_marker not in blob, (
        "frame['vars'] leaked: secret marker found in event payload"
    )


def test_logging_integration_not_active():
    """
    Finding 6: LoggingIntegration must NOT be in the active integration set,
    so logger.exception() in this service does not auto-capture untagged events.
    Pure unit test — runs without Sentry roundtrip.
    """
    # This test does not need real network. Skip the roundtrip gate but require
    # the SDK to be importable.
    pytest.importorskip("sentry_sdk")
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    # init_sentry is no-op when SENTRY_DSN is unset; force a fake DSN so we
    # actually hit the init path and inspect the integrations list.
    prev_dsn = os.environ.get("SENTRY_DSN")
    os.environ["SENTRY_DSN"] = (
        "https://public@o0.ingest.us.sentry.io/0"
        if not prev_dsn else prev_dsn
    )
    try:
        from sentry_init import init_sentry
        assert init_sentry() is True

        client = sentry_sdk.Hub.current.client
        assert client is not None, "sentry_sdk client was not initialized"
        integrations = client.integrations  # dict: name -> integration instance
        # LoggingIntegration is keyed by identifier "logging" by default.
        assert "logging" not in integrations, (
            f"LoggingIntegration must be disabled (#2645 finding 6); "
            f"got integrations={list(integrations)}"
        )
        # And there must not be an instance class match either.
        for inst in integrations.values():
            assert not isinstance(inst, LoggingIntegration), (
                "A LoggingIntegration instance is active — must be omitted."
            )
    finally:
        if prev_dsn is None:
            os.environ.pop("SENTRY_DSN", None)
        else:
            os.environ["SENTRY_DSN"] = prev_dsn
