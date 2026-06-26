"""
Tests for #2634 — POST /api/v1/webhooks/github auto-advances experiments.shipped_at.

Coverage (≥6 cases):
  1. happy path           — merged PR matches a 'pending' experiment → state='shipped', shipped_at set
  2. PR not merged        — action=closed + merged=false → no DB writes
  3. PR with no match     — merged but no experiment row references it → 200 + empty updated_ids
  4. signature mismatch   — bad HMAC → 401
  5. signature missing    — header absent → 401
  6. bad payload + Sentry — malformed JSON → 400 AND a Sentry event survives the roundtrip

Tests 1/2/3 require a real PSQL connection (TEST_DATABASE_URL or DATABASE_URL).
Test 6 is gated on RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN.
Tests 4/5 (signature checks) are pure and run without any external dep.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict

import pytest

# Make service root importable for `import sentry_init`, etc.
SERVICE_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(TESTS_DIR))


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

WEBHOOK_PATH = "/api/v1/webhooks/github"
TEST_SECRET = "test-webhook-secret-do-not-use-in-prod"


def _sign(body: bytes, secret: str = TEST_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _pr_payload(pr_number: int, action: str = "closed", merged: bool = True) -> bytes:
    return json.dumps(
        {
            "action": action,
            "pull_request": {"number": pr_number, "merged": merged},
            "repository": {"full_name": "drrozen-med/${STANDUP_OS_ROOT}"},
        }
    ).encode()


@pytest.fixture()
def webhook_secret(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", TEST_SECRET)
    return TEST_SECRET


# ─────────────────────────────────────────────────────────────────────────────
# 4. signature mismatch → 401   (pure, no DB)
# ─────────────────────────────────────────────────────────────────────────────


def test_signature_mismatch_returns_401(client, webhook_secret):
    body = _pr_payload(99999)
    bad_sig = "sha256=" + "0" * 64
    resp = client.post(
        WEBHOOK_PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": bad_sig,
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["error"] == "invalid_signature"


# ─────────────────────────────────────────────────────────────────────────────
# 5. signature missing → 401   (pure, no DB)
# ─────────────────────────────────────────────────────────────────────────────


def test_signature_missing_returns_401(client, webhook_secret):
    body = _pr_payload(99998)
    resp = client.post(
        WEBHOOK_PATH,
        content=body,
        headers={
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["error"] == "missing_signature"


# ─────────────────────────────────────────────────────────────────────────────
# DB-backed tests use a unique synthetic PR number per test and clean up
# their inserted experiment rows in a finally block. They never touch student
# tables (critical denylist).
# ─────────────────────────────────────────────────────────────────────────────


def _unique_pr() -> int:
    # Above any plausible real PR number, namespaced for tests.
    return 9_000_000 + (uuid.uuid4().int % 900_000)


def _insert_experiment(db, pr_number: int, state: str = "pending") -> str:
    cur = db.cursor()
    cur.execute(
        """
        INSERT INTO experiments
          (domain, authored_by, problem_statement, retro_metric_query,
           github_pr, state)
        VALUES ('pm', 'test-suite', 'webhook test', '{}'::jsonb, %s, %s)
        RETURNING id
        """,
        (pr_number, state),
    )
    row = cur.fetchone()
    db.commit()
    return str(row[0])


def _delete_experiment(db, exp_id: str) -> None:
    cur = db.cursor()
    cur.execute("DELETE FROM experiments WHERE id = %s", (exp_id,))
    db.commit()


def _read_state(db, exp_id: str) -> tuple[str, Any]:
    cur = db.cursor()
    cur.execute("SELECT state, shipped_at FROM experiments WHERE id = %s", (exp_id,))
    return cur.fetchone()


# ─────────────────────────────────────────────────────────────────────────────
# 1. happy path → state advances + shipped_at populated
# ─────────────────────────────────────────────────────────────────────────────


def test_merged_pr_advances_matching_experiment_to_shipped(client, db, webhook_secret):
    pr = _unique_pr()
    exp_id = _insert_experiment(db, pr, state="pending")
    try:
        body = _pr_payload(pr, action="closed", merged=True)
        resp = client.post(
            WEBHOOK_PATH,
            content=body,
            headers={
                "X-Hub-Signature-256": _sign(body),
                "X-GitHub-Event": "pull_request",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["pr_number"] == pr
        assert exp_id in data["updated_ids"]

        state, shipped_at = _read_state(db, exp_id)
        assert state == "shipped"
        assert shipped_at is not None
    finally:
        _delete_experiment(db, exp_id)


# ─────────────────────────────────────────────────────────────────────────────
# 2. PR not merged → no-op (state unchanged)
# ─────────────────────────────────────────────────────────────────────────────


def test_closed_but_not_merged_is_noop(client, db, webhook_secret):
    pr = _unique_pr()
    exp_id = _insert_experiment(db, pr, state="pending")
    try:
        body = _pr_payload(pr, action="closed", merged=False)
        resp = client.post(
            WEBHOOK_PATH,
            content=body,
            headers={
                "X-Hub-Signature-256": _sign(body),
                "X-GitHub-Event": "pull_request",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["updated_ids"] == []

        state, shipped_at = _read_state(db, exp_id)
        assert state == "pending"
        assert shipped_at is None
    finally:
        _delete_experiment(db, exp_id)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Merged PR with no matching experiment → 200 + empty updated_ids
# ─────────────────────────────────────────────────────────────────────────────


def test_merged_pr_with_no_match_returns_empty(client, db, webhook_secret):
    pr = _unique_pr()  # nothing inserted for this PR
    body = _pr_payload(pr, action="closed", merged=True)
    resp = client.post(
        WEBHOOK_PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": _sign(body),
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["pr_number"] == pr
    assert data["updated_ids"] == []


# ─────────────────────────────────────────────────────────────────────────────
# 6. Bad payload → 400 + Sentry roundtrip
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.sentry_roundtrip
def test_bad_payload_returns_400_and_captures_sentry(client, webhook_secret, monkeypatch):
    """
    Malformed payload (valid JSON but missing required fields) should:
      - return 400
      - emit a Sentry event tagged webhook=github + test_run_id=<uuid>
    The roundtrip is gated on RUN_SENTRY_ROUNDTRIP=1.
    """
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip test")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip test")

    # Ensure Sentry is initialized inside the test process.
    from sentry_init import init_sentry
    assert init_sentry() is True

    test_run_id = f"webhook-2634-{uuid.uuid4()}"

    # Valid JSON, but missing pull_request / merged → KeyError in handler.
    bad_body = json.dumps({"action": "closed"}).encode()
    resp = client.post(
        WEBHOOK_PATH,
        content=bad_body,
        headers={
            "X-Hub-Signature-256": _sign(bad_body),
            "X-GitHub-Event": "pull_request",
            "X-Test-Run-Id": test_run_id,
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "bad_payload"

    # Flush + verify the event hit Sentry.
    import sentry_sdk
    sentry_sdk.flush(timeout=5)

    from sentry_helpers import assert_sentry_event_arrived
    issue = assert_sentry_event_arrived(test_run_id, timeout=120)
    assert issue is not None


# ─────────────────────────────────────────────────────────────────────────────
# Hardening tests for issue #2645 (Codex findings 1+2)
# ─────────────────────────────────────────────────────────────────────────────


def test_mixed_state_only_advances_pending_leaves_smoke_passed_untouched(
    client, db, webhook_secret
):
    """
    Finding 1: a PR matching one 'pending' row + one 'smoke_passed' row should
    advance the pending row to 'shipped' and leave the smoke_passed row alone.
    Response must list both ids in the appropriate buckets.
    """
    pr = _unique_pr()
    pending_id = _insert_experiment(db, pr, state="pending")
    smoke_id = _insert_experiment(db, pr, state="smoke_passed")
    try:
        body = _pr_payload(pr, action="closed", merged=True)
        resp = client.post(
            WEBHOOK_PATH,
            content=body,
            headers={
                "X-Hub-Signature-256": _sign(body),
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": f"mixed-{uuid.uuid4()}",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["pr_number"] == pr
        assert pending_id in data["updated_ids"]
        assert smoke_id not in data["updated_ids"]
        assert smoke_id in data["skipped_smoke_passed"]

        # DB state confirms.
        pending_state, pending_shipped = _read_state(db, pending_id)
        assert pending_state == "shipped"
        assert pending_shipped is not None

        smoke_state, smoke_shipped = _read_state(db, smoke_id)
        assert smoke_state == "smoke_passed"
        assert smoke_shipped is None
    finally:
        _delete_experiment(db, pending_id)
        _delete_experiment(db, smoke_id)


def test_db_failure_returns_503_for_redelivery(client, webhook_secret, monkeypatch):
    """
    Finding 2: when the DB UPDATE raises a non-state-machine error, return 503
    so GitHub will redeliver the webhook (instead of swallowing as 200).
    """
    import standup_routes.webhook_routes as wr

    class FakePostgresError(Exception):
        pass

    async def boom(*_args, **_kwargs):
        raise FakePostgresError("simulated db outage")

    monkeypatch.setattr(wr, "fetch", boom)

    pr = _unique_pr()
    body = _pr_payload(pr, action="closed", merged=True)
    resp = client.post(
        WEBHOOK_PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": _sign(body),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": f"db-fail-{uuid.uuid4()}",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 503, resp.text
    data = resp.json()
    assert data["error"] == "db_update_failed"
    assert data["retryable"] is True


def test_idempotent_replay_does_not_hit_db_twice(client, webhook_secret, monkeypatch):
    """
    Finding 2 idempotency: same X-GitHub-Delivery sent twice → DB hit at most
    once. Second response is the cached first response.
    """
    import standup_routes.webhook_routes as wr

    call_count = {"n": 0}
    original_fetch = wr.fetch

    async def counting_fetch(*args, **kwargs):
        call_count["n"] += 1
        return []  # no matching experiments → empty result

    monkeypatch.setattr(wr, "fetch", counting_fetch)

    pr = _unique_pr()
    delivery_id = f"idem-{uuid.uuid4()}"
    body = _pr_payload(pr, action="closed", merged=True)
    headers = {
        "X-Hub-Signature-256": _sign(body),
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": delivery_id,
        "Content-Type": "application/json",
    }

    r1 = client.post(WEBHOOK_PATH, content=body, headers=headers)
    r2 = client.post(WEBHOOK_PATH, content=body, headers=headers)

    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json() == r2.json()
    # Each happy-path call makes 2 fetch() calls (UPDATE + smoke_passed probe).
    # A second hit would push us to 4. Idempotency must keep us at 2.
    assert call_count["n"] == 2, (
        f"expected 2 DB calls (one happy path, replay cached); got {call_count['n']}"
    )

    # Restore for any later tests in the same session.
    monkeypatch.setattr(wr, "fetch", original_fetch)
