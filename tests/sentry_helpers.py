"""
Sentry roundtrip helper for TDD. Verifies that an event with a given
`test_run_id` tag actually arrived in the nursebridge/standup-os-fleet
project by querying the Sentry HTTP API.

Why this exists (plain English): "the SDK accepted my event" is not proof.
The only proof is the dashboard sees it. This helper polls the Sentry issues
endpoint until it finds an issue tagged with our unique test_run_id.

Required env: SENTRY_PERSONAL_AUTH_TOKEN (has read access to the project).
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.parse
import urllib.request

try:
    import certifi  # type: ignore
    _CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:  # pragma: no cover
    _CTX = ssl.create_default_context()

SENTRY_ORG = "nursebridge"
SENTRY_PROJECT = "standup-os-fleet"


def assert_sentry_event_arrived(test_run_id: str, timeout: int = 30) -> dict:
    """Poll Sentry until an issue with `test_run_id:<id>` shows up. Raises on timeout."""
    deadline = time.time() + timeout
    token = os.environ.get("SENTRY_PERSONAL_AUTH_TOKEN")
    if not token:
        raise RuntimeError(
            "SENTRY_PERSONAL_AUTH_TOKEN not set; cannot verify Sentry roundtrip"
        )
    last_err: Exception | None = None
    while time.time() < deadline:
        time.sleep(3)
        q = urllib.parse.urlencode(
            {"query": f"test_run_id:{test_run_id}", "statsPeriod": "24h"}
        )
        url = (
            f"https://sentry.io/api/0/projects/{SENTRY_ORG}/{SENTRY_PROJECT}"
            f"/issues/?{q}"
        )
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {token}"}
        )
        try:
            with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
                issues = json.loads(resp.read())
            if issues:
                return issues[0]
        except Exception as e:  # network blip — keep polling
            last_err = e
    raise AssertionError(
        f"Sentry roundtrip FAILED: test_run_id={test_run_id} not found within {timeout}s "
        f"(last error: {last_err!r})"
    )
