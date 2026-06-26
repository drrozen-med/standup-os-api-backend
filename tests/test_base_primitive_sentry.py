"""
Wave A PR1 — A4 tests for primitives/base.py Sentry migration.

Two assertions:
  1. push_scope is gone — base.py uses sentry_sdk.new_scope() (deprecation gone).
  2. Triggering a Guard 3 critical-deny actually emits an event to Sentry that
     carries the security/primitive_name/agent_slug tags (real roundtrip).

The roundtrip test is gated on RUN_SENTRY_ROUNDTRIP=1 and SENTRY_DSN +
SENTRY_PERSONAL_AUTH_TOKEN. The deprecation-gone test runs always.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "apps" / "standup-os" / "ai-team-members"))
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(TESTS_DIR))


def test_base_primitive_no_push_scope_deprecation():
    """A4.deprecation-gone: base.py must not use the deprecated push_scope API."""
    base_path = REPO_ROOT / "apps" / "standup-os" / "ai-team-members" / "primitives" / "base.py"
    src = base_path.read_text()
    # We forbid the *call* (push_scope() or sentry_sdk.push_scope), not the word
    # itself (it's allowed in comments explaining the migration).
    assert "sentry_sdk.push_scope" not in src, (
        "primitives/base.py still calls deprecated sentry_sdk.push_scope; "
        "migrate to sentry_sdk.new_scope()."
    )
    assert "push_scope()" not in src, (
        "primitives/base.py still calls push_scope(); migrate to new_scope()."
    )
    assert "sentry_sdk.new_scope" in src, (
        "primitives/base.py must use sentry_sdk.new_scope()"
    )


@pytest.mark.sentry_roundtrip
def test_guard3_critical_deny_emits_to_sentry(monkeypatch):
    """A4.happy: a Guard 3 critical-deny capture survives the roundtrip with security tag."""
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip tests")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip tests")

    import sentry_sdk

    from sentry_init import init_sentry
    assert init_sentry() is True

    from primitives.base import BasePrimitive, PrimitiveInput, PrimitiveOutput
    from sentry_helpers import assert_sentry_event_arrived

    test_run_id = f"a4-guard3-{uuid.uuid4()}"

    class _TestDeniedPrimitive(BasePrimitive):
        name = "messenger_nudge"  # in CRITICAL_DENYLIST
        InputModel = PrimitiveInput
        OutputModel = PrimitiveOutput

        def _run(self, inputs):  # pragma: no cover — never runs (denied)
            return PrimitiveOutput()

    primitive = _TestDeniedPrimitive()

    # Call the alert helper directly with a wrapping scope that adds test_run_id.
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("test_kind", "a4_guard3")
        primitive._emit_security_event(agent_slug="test-agent-a4")

    sentry_sdk.flush(timeout=5)

    issue = assert_sentry_event_arrived(test_run_id, timeout=45)
    # Tag survival check via Sentry tags endpoint on the issue.
    import json
    import ssl
    import urllib.request
    from sentry_helpers import _CTX
    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    issue_id = issue["id"]
    url = f"https://sentry.io/api/0/issues/{issue_id}/tags/"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
        tags = json.loads(resp.read())
    tag_keys = {t.get("key"): t for t in tags}
    assert "security" in tag_keys, f"security tag missing from issue tags: {tag_keys.keys()}"
    assert "primitive_name" in tag_keys, "primitive_name tag missing"
    assert "agent_slug" in tag_keys, "agent_slug tag missing"
    # Value spot-check
    sec_vals = [v.get("value") for v in tag_keys["security"].get("topValues", [])]
    assert "guard3_critical_deny" in sec_vals, (
        f"security tag did not survive with expected value; got {sec_vals}"
    )
