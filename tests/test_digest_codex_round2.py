"""
Tests for #2664 Codex round 2 findings on digest_routes.

F1 — _safe_text sanitizes untrusted bleeding-point description so the
     formatter cannot inject extra bullets, fake @mentions, or clickable
     deceptive markdown links.

F2 — _safe_fetch / _safe_fetchrow:
        - Swallow ONLY undefined-table errors → empty + partial_data flag.
        - Propagate everything else (OperationalError, etc).
     /preview turns a propagated error into HTTP 503.
     formatted_message includes a warning header when partial_data set.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://stub:stub@127.0.0.1/stub")

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

from standup_routes import digest_routes  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


# F1 ------------------------------------------------------------

def test_safe_text_strips_newlines_and_escapes_markdown_and_mentions():
    raw = "* fake bullet\n\n@channel [click](evil) ok"
    out = digest_routes._safe_text(raw)
    assert "\n" not in out
    assert "\\*" in out
    assert "\\[" in out
    assert "\\]" in out
    assert "\\(" in out
    assert "\\)" in out
    assert "@channel" not in out  # fully replaced, not just escaped


def test_safe_text_truncates_at_first_sentence():
    raw = "First short sentence. And then a much longer second one that should not appear."
    out = digest_routes._safe_text(raw, max_chars=200)
    assert out.endswith(".")
    assert "second one" not in out


def test_safe_text_hard_caps_long_input_without_punct():
    raw = "x" * 500
    out = digest_routes._safe_text(raw, max_chars=200)
    assert len(out) <= 201


def test_format_digest_message_does_not_inject_attacker_bullets_or_mentions():
    payload = {
        "date_pht": "2026-04-28",
        "window_hours": 24,
        "cycles": {"per_agent": [], "total": 0, "failed": 0},
        "bleeding_points": {
            "new": [], "new_count": 0,
            "open_critical": [
                {
                    "id": 9999, "domain": "funnel", "metric_name": "x",
                    "severity": "p0",
                    "description": "* fake bullet\n@channel [click](https://evil.com) more",
                    "detected_at": "2026-04-28T00:00:00Z",
                },
            ],
            "open_critical_count": 1,
        },
        "hypotheses": {"new": [], "new_count": 0},
        "experiments": {"by_state": {}, "total": 0},
        "cost_usd": {"total_usd": 0.0, "source": "agent_cycles", "primitive_calls": 0},
        "stale_agents": [], "risks": [],
    }
    msg = digest_routes.format_digest_message(payload)
    for line in msg.split("\n"):
        assert not line.lstrip().startswith("* "), f"injected bullet line: {line!r}"
    assert "@channel" not in msg
    assert "[click](https://evil.com)" not in msg


# F2 ------------------------------------------------------------

def test_safe_fetch_swallows_only_undefined_table():
    class FakeUndef(Exception):
        sqlstate = "42P01"
    class FakeOp(Exception):
        pass

    async def boom_undef(_sql, *_a):
        raise FakeUndef("relation does not exist")
    async def boom_op(_sql, *_a):
        raise FakeOp("connection refused")

    digest_routes._reset_partial_data()
    with patch.object(digest_routes, "fetch", side_effect=boom_undef):
        out = asyncio.run(digest_routes._safe_fetch("SELECT 1", query_name="q1"))
    assert out == []
    assert digest_routes._PARTIAL_DATA_CTX.get("q1") == "table_missing"

    digest_routes._reset_partial_data()
    with patch.object(digest_routes, "fetch", side_effect=boom_op):
        with pytest.raises(FakeOp):
            asyncio.run(digest_routes._safe_fetch("SELECT 1", query_name="q2"))
    assert "q2" not in digest_routes._PARTIAL_DATA_CTX


def test_format_digest_message_emits_partial_data_warning_header():
    payload = {
        "date_pht": "2026-04-28",
        "window_hours": 24,
        "cycles": {"per_agent": [], "total": 0, "failed": 0},
        "bleeding_points": {"new": [], "new_count": 0, "open_critical": [], "open_critical_count": 0},
        "hypotheses": {"new": [], "new_count": 0},
        "experiments": {"by_state": {}, "total": 0},
        "cost_usd": {"total_usd": 0.0, "source": "agent_cycles", "primitive_calls": 0},
        "stale_agents": [], "risks": [],
        "partial_data": {"hypotheses_new": "table_missing"},
    }
    msg = digest_routes.format_digest_message(payload)
    assert "telemetry queries returned no data" in msg
    assert "Real metrics may be missing" in msg


@pytest.fixture()
def app_client():
    fastapi_testclient = pytest.importorskip("fastapi.testclient")
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(digest_routes.router)
    return fastapi_testclient.TestClient(app)


def test_preview_returns_503_on_operational_error(app_client):
    async def boom(_window):
        raise RuntimeError("OperationalError: connection refused")
    captured: list[dict] = []

    def fake_capture(exc, *, tags=None, extra=None):
        captured.append({"exc": exc, "tags": dict(tags or {})})

    with patch.object(digest_routes, "build_digest_payload", side_effect=boom), \
         patch.object(digest_routes, "capture_route_exception", side_effect=fake_capture):
        r = app_client.get("/api/v1/digest/preview?window_hours=24")
    assert r.status_code == 503, r.text
    assert captured
    tags = captured[0]["tags"]
    assert tags.get("endpoint") == "digest_preview"
    assert tags.get("error_class") == "RuntimeError"


def test_preview_returns_200_with_partial_data_on_undefined_table(app_client):
    async def fake_payload(_window):
        return {
            "generated_at": "2026-04-28T00:00:00Z",
            "date_pht": "2026-04-28",
            "window_hours": 24,
            "cycles": {"per_agent": [], "total": 0, "failed": 0},
            "bleeding_points": {"new": [], "new_count": 0, "open_critical": [], "open_critical_count": 0},
            "hypotheses": {"new": [], "new_count": 0},
            "experiments": {"by_state": {}, "total": 0},
            "cost_usd": {"total_usd": 0.0, "source": "agent_cycles", "primitive_calls": 0},
            "stale_agents": [], "risks": [],
            "partial_data": {"hypotheses_new": "table_missing"},
        }

    with patch.object(digest_routes, "build_digest_payload", side_effect=fake_payload):
        r = app_client.get("/api/v1/digest/preview?window_hours=24")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("partial_data") == {"hypotheses_new": "table_missing"}
    assert "telemetry queries returned no data" in body["formatted_message"]
