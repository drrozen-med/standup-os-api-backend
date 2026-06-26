"""
health_routes.py — admin health/observability endpoints (issue #2659, #2664).

Plain English: this exposes a tiny endpoint Dr. Rozen (or a cron) can ping to
prove the Sentry pipeline is alive end-to-end. It fires a tagged Sentry event
synchronously and returns the test_run_id so a caller can poll Sentry for it.

Auth: lives under /api/__sentry_health which the X-API-Key middleware in
standup_api.py protects automatically (any path under /api/ requires the key).

#2664 (F3) hardening — defend Sentry budget from a compromised admin key:
  - test_run_id MUST match UUID4 shape; invalid → server mints a fresh one.
    This caps tag cardinality (no `<script>`/long strings forwarded as tags).
  - In-memory rate limit: 10 calls per rolling hour, per X-API-Key.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid as _uuid
from collections import deque
from typing import Deque, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from standup_routes._sentry_capture import capture_route_message

logger = logging.getLogger("standup.health")

router = APIRouter(prefix="/api", tags=["health"])

# UUID canonical form: 8-4-4-4-12 hex with dashes (36 chars total).
UUID_REGEX = re.compile(r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")

# Rate limit: per X-API-Key, 10 calls per rolling 60min.
RATE_LIMIT_MAX_CALLS = 10
RATE_LIMIT_WINDOW_SEC = 3600

_rate_state: Dict[str, Deque[float]] = {}
_rate_lock = threading.Lock()


def _time_now() -> float:
    """Indirection so tests can monkeypatch time forward."""
    return time.time()


def _check_rate_limit(api_key: str) -> Optional[int]:
    """None if allowed; else seconds until oldest call expires (retry_after)."""
    now = _time_now()
    cutoff = now - RATE_LIMIT_WINDOW_SEC
    with _rate_lock:
        dq = _rate_state.get(api_key)
        if dq is None:
            dq = deque()
            _rate_state[api_key] = dq
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= RATE_LIMIT_MAX_CALLS:
            retry_after = int(max(1, RATE_LIMIT_WINDOW_SEC - (now - dq[0])))
            return retry_after
        dq.append(now)
        return None


def _reset_rate_state() -> None:
    """Test helper — never called from request path."""
    with _rate_lock:
        _rate_state.clear()


@router.get("/__sentry_health")
async def sentry_health(
    request: Request,
    test_run_id: Optional[str] = Query(None),
) -> dict:
    """Fire a tagged Sentry smoke event. Returns the test_run_id used.

    Behavior (#2664 F3):
      - test_run_id must match UUID4 shape; otherwise server mints fresh one.
      - Per-API-key rate limit: 10/hour (HTTP 429 with retry_after_seconds).
    """
    api_key = (
        request.headers.get("X-API-Key")
        or request.headers.get("x-api-key")
        or "anon"
    )
    retry_after = _check_rate_limit(api_key)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "rate_limited",
                "retry_after_seconds": retry_after,
                "limit": RATE_LIMIT_MAX_CALLS,
                "window_seconds": RATE_LIMIT_WINDOW_SEC,
            },
        )

    if test_run_id is not None and isinstance(test_run_id, str) and UUID_REGEX.match(test_run_id):
        run_id = test_run_id
    else:
        run_id = str(_uuid.uuid4())

    event_id = capture_route_message(
        "sentry_health smoke event",
        level="info",
        tags={
            "endpoint": "__sentry_health",
            "test_run_id": run_id,
            "smoke": "1",
        },
    )
    return {
        "event_fired": event_id is not None,
        "event_id": event_id,
        "test_run_id": run_id,
    }
