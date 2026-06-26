"""
Sentry SDK initialization for Service 13 (morning-meeting-service).

Project: nursebridge/standup-os-fleet
DSN: gcloud secret STANDUP_OS_FLEET_SENTRY_DSN, injected as SENTRY_DSN env var.

What this does (plain English): when our service crashes or wants to scream,
this code wires it to Sentry so Dr. Rozen can see the error in the Sentry
dashboard. It also scrubs any student PII (email/phone/PSID/etc) before the
event leaves our process — so we never ship real student data to Sentry.

PII SCRUB CONTRACT (issue #2645, finding 3 — deepened):
  We RECURSIVELY walk every nested dict/list in `extra`, `contexts`, and
  `request`, dropping any key that matches the PII regex at any depth. We
  also:
    - drop `frame['vars']` entirely from every stack frame (locals can leak
      anything; we don't even try to filter)
    - drop the entire `event['user']` block
    - drop `event['request']['cookies']` and `event['request']['query_string']`
    - keep only an allowlist of `event['request']['headers']`:
        host, user-agent, x-forwarded-for
      (everything else is dropped — Authorization, Cookie, X-Hub-Signature, etc.)

INTEGRATIONS (issue #2645, finding 6):
  We pass `default_integrations=False` and an explicit list:
      [FastApiIntegration(), DedupeIntegration()]
  We deliberately OMIT LoggingIntegration. Reason: when LoggingIntegration is
  active, `logger.exception(...)` auto-captures an event with the call site's
  default scope (no tags). DedupeIntegration then suppresses our subsequent
  explicit `capture_exception(...)` call that has the proper tags
  (webhook=github, test_run_id, etc.). The result is ghost events without our
  tags, and the tagged events get dropped. By disabling LoggingIntegration
  entirely, every Sentry event in this service is an explicit, tagged capture.

Tag conventions:
    service=morning-meeting-service
    release=<git sha or "dev">
    environment=production|dev
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)

# Regex that matches keys we never want to ship to Sentry. Case-insensitive.
_PII_KEY_RE = re.compile(
    r"(?i)(email|phone|psid|student_id|student_data|message_body|content_body|"
    r"password|token|secret|authorization|cookie)"
)

# Allowlist of request headers we're willing to ship. Everything else is dropped.
_HEADER_ALLOWLIST = {"host", "user-agent", "x-forwarded-for"}


def _scrub(value: Any) -> Any:
    """Recursively scrub PII keys from nested dicts/lists. Returns a new structure."""
    if isinstance(value, dict):
        return {
            k: _scrub(v)
            for k, v in value.items()
            if not (isinstance(k, str) and _PII_KEY_RE.search(k))
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub(item) for item in value)
    return value


def _scrub_extra(extra: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Top-level scrub helper, kept for backwards-compat with callers/tests."""
    if not extra or not isinstance(extra, dict):
        return extra
    scrubbed = _scrub(extra)
    return scrubbed if isinstance(scrubbed, dict) else extra


def _scrub_request(request: Dict[str, Any]) -> None:
    """Mutate `request` in place: drop sensitive fields, allowlist headers."""
    request.pop("data", None)
    request.pop("cookies", None)
    request.pop("query_string", None)
    headers = request.get("headers")
    if isinstance(headers, dict):
        request["headers"] = {
            k: v for k, v in headers.items()
            if isinstance(k, str) and k.lower() in _HEADER_ALLOWLIST
        }
    elif isinstance(headers, list):
        # Sentry sometimes ships headers as list of [name, value] pairs.
        request["headers"] = [
            pair for pair in headers
            if (
                isinstance(pair, (list, tuple))
                and len(pair) == 2
                and isinstance(pair[0], str)
                and pair[0].lower() in _HEADER_ALLOWLIST
            )
        ]
    else:
        request.pop("headers", None)


def _event_severity(event: Dict[str, Any]) -> Optional[str]:
    """Read the `severity` tag from a Sentry event, regardless of tag shape."""
    tags = event.get("tags")
    if isinstance(tags, dict):
        v = tags.get("severity")
        return v if isinstance(v, str) else None
    if isinstance(tags, list):
        for t in tags:
            if isinstance(t, dict) and t.get("key") == "severity":
                v = t.get("value")
                return v if isinstance(v, str) else None
            if isinstance(t, (list, tuple)) and len(t) == 2 and t[0] == "severity":
                return t[1] if isinstance(t[1], str) else None
    return None


def _event_tag(event: Dict[str, Any], key: str) -> Optional[str]:
    """Generic tag-lookup mirror of `_event_severity` for any tag key."""
    tags = event.get("tags")
    if isinstance(tags, dict):
        v = tags.get(key)
        return v if isinstance(v, str) else None
    if isinstance(tags, list):
        for t in tags:
            if isinstance(t, dict) and t.get("key") == key:
                v = t.get("value")
                return v if isinstance(v, str) else None
            if isinstance(t, (list, tuple)) and len(t) == 2 and t[0] == key:
                return t[1] if isinstance(t[1], str) else None
    return None


def _try_pushover(event: Dict[str, Any]) -> None:
    """Fire-and-forget Pushover notify for a p0 event. Never raises."""
    try:
        from pushover_client import notify_p0
    except Exception as e:  # noqa: BLE001
        logger.warning("pushover_client import failed (swallowed): %r", e)
        return
    try:
        agent_slug = _event_tag(event, "agent_slug") or "unknown"
        exc_values = (event.get("exception", {}) or {}).get("values", []) or []
        if exc_values:
            top = exc_values[-1]
            err_class = top.get("type") or "Error"
            err_msg = top.get("value") or ""
        else:
            err_class = event.get("level", "error")
            err_msg = event.get("message") or ""

        event_id = event.get("event_id") or ""
        if event_id:
            issue_url = f"https://nursebridge.sentry.io/?query=event_id%3A{event_id}"
        else:
            issue_url = "https://nursebridge.sentry.io/"

        title = f"[p0] {agent_slug}: {err_class}"
        message = (err_msg or "(no message)")[:900]
        notify_p0(title=title, message=message, sentry_issue_url=issue_url, agent_slug=agent_slug)
    except Exception as e:  # noqa: BLE001 — must never block Sentry capture
        logger.warning("_try_pushover failed (swallowed): %r", e)


def _before_send(event: Dict[str, Any], hint: Dict[str, Any]) -> Dict[str, Any]:
    """PII scrubber + p0 Pushover bridge. Always returns the event.

    Hardened per issue #2645 finding 3: recursive scrub, drop frame['vars'],
    drop user, drop cookies/query_string, allowlist request headers.
    """
    # Drop user block entirely — Sentry's default user payload can include
    # IP, email, username, geo. We never want any of it.
    event.pop("user", None)

    # Request: drop sensitive fields + allowlist headers.
    request = event.get("request")
    if isinstance(request, dict):
        _scrub_request(request)

    # extra: recursive scrub.
    if isinstance(event.get("extra"), dict):
        event["extra"] = _scrub(event["extra"])

    # contexts: recursive scrub at every depth.
    contexts = event.get("contexts")
    if isinstance(contexts, dict):
        for ctx_name, ctx_val in list(contexts.items()):
            if isinstance(ctx_val, dict):
                contexts[ctx_name] = _scrub(ctx_val)

    # Per-frame locals can leak anything. Drop entirely (do not try to filter).
    for exc in (event.get("exception", {}) or {}).get("values", []) or []:
        for frame in (exc.get("stacktrace", {}) or {}).get("frames", []) or []:
            if "vars" in frame:
                frame.pop("vars", None)

    # p0 → Pushover bridge (D-014). Fire-and-forget; must not block capture.
    if _event_severity(event) == "p0":
        _try_pushover(event)

    return event


def init_sentry() -> bool:
    """
    Initialize sentry_sdk. Safe to call multiple times (no-op on duplicate).

    Per issue #2645 finding 6: we explicitly disable default integrations and
    enable only FastApiIntegration + DedupeIntegration. LoggingIntegration is
    deliberately OMITTED so logger.exception() in this service does NOT
    auto-capture untagged events that DedupeIntegration would then use to
    shadow our explicit, tagged captures.

    Returns True if Sentry was initialized, False otherwise.
    """
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        logger.info("Sentry init skipped: SENTRY_DSN not set")
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.dedupe import DedupeIntegration
    except Exception as e:
        logger.warning("Sentry init skipped: sentry_sdk import failed: %s", e)
        return False

    release = os.environ.get("RELEASE_SHA", "dev")
    environment = "production" if os.environ.get("K_SERVICE") else "dev"

    sentry_sdk.init(
        dsn=dsn,
        release=release,
        environment=environment,
        traces_sample_rate=0,
        send_default_pii=False,
        include_local_variables=False,
        default_integrations=False,
        integrations=[
            FastApiIntegration(),
            DedupeIntegration(),
        ],
        before_send=_before_send,
    )
    sentry_sdk.set_tag("service", "morning-meeting-service")
    logger.info("Sentry initialized: release=%s env=%s", release, environment)
    return True
