"""
_sentry_capture.py — shared best-effort Sentry capture helper for route handlers.

Plain English: if something explodes inside an API handler, this helper reports
it to Sentry with the right tags so Dr. Rozen can see what broke and where —
without forcing the handler to import sentry_sdk and remember the scope dance.

Critical contract (PR #2641 finding): callers MUST use logger.warning (not
logger.exception) before invoking this helper, because logger.exception's
default behaviour can race the dedupe integration. LoggingIntegration is
disabled in sentry_init.py — but we keep the convention to be safe.

Never raises. Returns None (or event_id for capture_route_message).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger("standup.sentry_capture")


def capture_route_exception(
    exc: BaseException,
    *,
    tags: Optional[Dict[str, str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Capture an exception in a tagged Sentry scope. Best-effort.

    Args:
        exc: the exception raised inside the route handler.
        tags: e.g. {"endpoint": "pm_thinking", "agent": "shani"}.
        extra: optional extra context.
    """
    try:
        import sentry_sdk
        with sentry_sdk.new_scope() as scope:
            for k, v in (tags or {}).items():
                if v is not None:
                    scope.set_tag(k, str(v))
            for k, v in (extra or {}).items():
                scope.set_extra(k, v)
            sentry_sdk.capture_exception(exc)
        sentry_sdk.flush(timeout=2)
    except Exception as e:  # noqa: BLE001
        logger.warning("capture_route_exception swallowed: %r", e)


def capture_route_message(
    message: str,
    *,
    level: str = "info",
    tags: Optional[Dict[str, str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Capture a tagged message. Returns event_id or None."""
    try:
        import sentry_sdk
        with sentry_sdk.new_scope() as scope:
            for k, v in (tags or {}).items():
                if v is not None:
                    scope.set_tag(k, str(v))
            for k, v in (extra or {}).items():
                scope.set_extra(k, v)
            event_id = sentry_sdk.capture_message(message, level=level)
        sentry_sdk.flush(timeout=2)
        return event_id
    except Exception as e:  # noqa: BLE001
        logger.warning("capture_route_message swallowed: %r", e)
        return None
