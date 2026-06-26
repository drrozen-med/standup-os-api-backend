"""
Tests for #2664 F3 — /__sentry_health input bounds + per-key rate limit.
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://stub:stub@127.0.0.1/stub")

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

from standup_routes import health_routes  # noqa: E402

UUID4_RE = re.compile(r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")


def _run(coro):
    return asyncio.run(coro)


class _FakeReq:
    def __init__(self, key: str):
        self.headers = {"X-API-Key": key}


@pytest.fixture(autouse=True)
def _reset_state():
    health_routes._reset_rate_state()
    yield
    health_routes._reset_rate_state()


def _patched_capture():
    return patch.object(health_routes, "capture_route_message", return_value="evt-test")


def test_invalid_test_run_id_is_replaced_with_server_uuid():
    with _patched_capture():
        result = _run(health_routes.sentry_health(
            _FakeReq("k-invalid-1"),
            test_run_id="abc<script>alert(1)</script>",
        ))
    rid = result["test_run_id"]
    assert UUID4_RE.match(rid), f"server-minted should be UUID4, got: {rid}"


def test_no_test_run_id_means_server_mints_one():
    with _patched_capture():
        result = _run(health_routes.sentry_health(_FakeReq("k-none-1")))
    assert UUID4_RE.match(result["test_run_id"])


def test_valid_uuid4_is_echoed_back():
    rid_in = str(uuid.uuid4())
    with _patched_capture():
        result = _run(health_routes.sentry_health(_FakeReq("k-valid-1"), test_run_id=rid_in))
    assert result["test_run_id"] == rid_in


def test_eleventh_call_returns_429():
    key = "k-rate-1"
    rid = str(uuid.uuid4())
    with _patched_capture():
        for _ in range(10):
            _run(health_routes.sentry_health(_FakeReq(key), test_run_id=rid))
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _run(health_routes.sentry_health(_FakeReq(key), test_run_id=rid))
    assert ei.value.status_code == 429
    detail = ei.value.detail
    assert isinstance(detail, dict)
    assert detail["error"] == "rate_limited"
    assert isinstance(detail["retry_after_seconds"], int)
    assert detail["retry_after_seconds"] > 0
    assert detail["limit"] == 10


def test_rate_limit_isolated_per_api_key():
    rid = str(uuid.uuid4())
    with _patched_capture():
        for _ in range(10):
            _run(health_routes.sentry_health(_FakeReq("key-A"), test_run_id=rid))
        result = _run(health_routes.sentry_health(_FakeReq("key-B"), test_run_id=rid))
    assert result["test_run_id"] == rid


def test_counter_resets_after_window():
    key = "k-reset-1"
    rid = str(uuid.uuid4())
    base_t = 1_700_000_000.0
    times = [base_t + i for i in range(10)]
    next_idx = {"i": 0}

    def fake_now():
        i = next_idx["i"]
        next_idx["i"] = i + 1
        return times[i] if i < len(times) else times[-1]

    with _patched_capture(), patch.object(health_routes, "_time_now", side_effect=fake_now):
        for _ in range(10):
            _run(health_routes.sentry_health(_FakeReq(key), test_run_id=rid))

    from fastapi import HTTPException
    with _patched_capture(), patch.object(health_routes, "_time_now", return_value=base_t + 30):
        with pytest.raises(HTTPException) as ei:
            _run(health_routes.sentry_health(_FakeReq(key), test_run_id=rid))
        assert ei.value.status_code == 429

    with _patched_capture(), patch.object(
        health_routes, "_time_now",
        return_value=base_t + health_routes.RATE_LIMIT_WINDOW_SEC + 100,
    ):
        result = _run(health_routes.sentry_health(_FakeReq(key), test_run_id=rid))
    assert result["test_run_id"] == rid
