"""
Pushover client for p0 Sentry events (Wave A — PR3, D-014).

What this does (plain English): when a critical (p0) error fires in Sentry,
this module pushes a phone notification to the founder via Pushover so the
issue gets eyes on it within minutes instead of hours.

- Reads PUSHOVER_TOKEN + PUSHOVER_USER from env. If either is missing we log
  a warning ONCE and become a no-op (do not crash the host process).
- Rate-limited to 6 notifications/hour PER agent_slug (in-memory token bucket
  with a threading.Lock). One noisy agent cannot drown the founder's phone.
- 3-second timeout on the HTTP POST. Errors are swallowed (log.warning) so a
  Pushover outage NEVER blocks Sentry from capturing the underlying event.
- Priority is 1 (high), NEVER 2 (emergency / requires ack).

Only the founder (PUSHOVER_USER from env) ever receives these. Do not extend
to multi-user broadcast without explicit founder approval.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional

try:
    import requests  # type: ignore
except Exception:  # pragma: no cover
    requests = None  # type: ignore

logger = logging.getLogger(__name__)

PUSHOVER_API_URL = "https://api.pushover.net/1/messages.json"
RATE_LIMIT_MAX = 6           # max notifs per slug per window
RATE_LIMIT_WINDOW_SEC = 3600  # 1 hour
HTTP_TIMEOUT_SEC = 3
PRIORITY_HIGH = 1

# Module-level rate-limiter state. Map of agent_slug -> deque of timestamps.
_RATE_LOCK = threading.Lock()
_RATE_BUCKET: Dict[str, Deque[float]] = {}

# Warn-once guard for missing env config.
_WARNED_MISSING_ENV = False


def _credentials() -> Optional[tuple[str, str]]:
    """Return (token, user) or None (and warn once) if either is missing."""
    global _WARNED_MISSING_ENV
    token = os.environ.get("PUSHOVER_TOKEN", "").strip()
    user = os.environ.get("PUSHOVER_USER", "").strip()
    if not token or not user:
        if not _WARNED_MISSING_ENV:
            logger.warning(
                "Pushover disabled: PUSHOVER_TOKEN/PUSHOVER_USER not set; "
                "p0 events will NOT page the founder."
            )
            _WARNED_MISSING_ENV = True
        return None
    return token, user


def _allow(agent_slug: str, now: Optional[float] = None) -> bool:
    """Token-bucket check. Returns True iff this slug is under the limit."""
    now = now if now is not None else time.time()
    with _RATE_LOCK:
        dq = _RATE_BUCKET.setdefault(agent_slug, deque())
        # drop expired
        cutoff = now - RATE_LIMIT_WINDOW_SEC
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= RATE_LIMIT_MAX:
            return False
        dq.append(now)
        return True


def _reset_rate_limit_for_tests() -> None:
    """Test hook: clear rate-limit state. Not for production use."""
    with _RATE_LOCK:
        _RATE_BUCKET.clear()


def notify_p0(
    title: str,
    message: str,
    sentry_issue_url: str,
    agent_slug: str = "unknown",
) -> Optional[dict]:
    """
    Send a high-priority Pushover notification. Fire-and-forget semantics:
    on ANY error we log.warning and return None — never raise.

    Returns the parsed JSON response on success, None otherwise.
    """
    creds = _credentials()
    if creds is None:
        return None
    if not _allow(agent_slug):
        logger.warning(
            "Pushover rate-limited: agent_slug=%s hit %d/hr cap",
            agent_slug,
            RATE_LIMIT_MAX,
        )
        return None

    token, user = creds
    payload = {
        "token": token,
        "user": user,
        "title": title[:250],
        "message": message[:1024],
        "url": sentry_issue_url,
        "url_title": "Open in Sentry",
        "priority": PRIORITY_HIGH,
    }
    try:
        if requests is None:
            raise RuntimeError("requests library not installed")
        resp = requests.post(PUSHOVER_API_URL, data=payload, timeout=HTTP_TIMEOUT_SEC)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:  # noqa: BLE001 — must never escape
        logger.warning("Pushover notify_p0 failed (swallowed): %r", e)
        return None
