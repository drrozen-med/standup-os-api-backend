"""
GitHub PR-merge webhook → experiments.shipped_at auto-advance.

Issue: #2634 (D-016 ratified). Hardening: #2645 (Codex findings 1+2).

Endpoint: POST /api/v1/webhooks/github

What this does in plain English:
  When a pull request is merged on GitHub, GitHub sends us a webhook. We look up
  any rows in the `experiments` table whose `github_pr` matches the merged PR
  number and bump their state to 'shipped' with `shipped_at = now()`. The state
  machine trigger (migration 007) writes a row in `experiment_state_log`
  automatically.

Hardening (issue #2645):
  - Finding 1: only update legal source state ('pending'). Rows already in
    'smoke_passed' for the same PR are reported separately (no state mutation),
    and a Sentry warning is captured. Previously a single illegal row would
    cause the trigger to abort the whole UPDATE statement, blocking legal rows
    from advancing.
  - Finding 2: persistence failures now return HTTP 503 so GitHub redelivers
    the webhook. We also dedupe redeliveries via X-GitHub-Delivery (in-memory
    LRU, single-instance scope — cross-instance dedupe is out of scope).

Why a separate file from `github_webhook.py`:
  The existing handler at /api/v1/github/webhook owns issue/comment routing.
  This webhook is a single-purpose, narrow contract for the experiments ledger.

Auth:
  - This path is added to `_PUBLIC_PATHS` in standup_api.py so the X-API-Key
    middleware does not gate it. Auth is via GitHub HMAC-SHA256 signature
    (X-Hub-Signature-256 header) using the `GITHUB_WEBHOOK_SECRET` env var.
  - If the secret is unset OR the signature is missing/invalid → 401.
    No Sentry capture for 401s — invalid signatures are expected adversarial
    input and would pollute Sentry.

Critical denylist:
  This handler ONLY UPDATEs the `experiments` table. No student-facing tables.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from collections import OrderedDict
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from standup_db import fetch

logger = logging.getLogger("webhook_routes")

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


# Path string used by standup_api.py to whitelist this route from the
# X-API-Key middleware. Kept as a module constant for a single source of truth.
PUBLIC_PATH = "/api/v1/webhooks/github"


# In-memory idempotency cache, keyed on X-GitHub-Delivery. Bounded LRU so a
# noisy sender can't grow this unbounded. Cross-instance dedupe is out of
# scope (Cloud Run is single-instance for this service today).
_IDEMPOTENCY_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_IDEMPOTENCY_CAP = 1000


def _idempotency_get(delivery_id: str) -> Optional[Dict[str, Any]]:
    if not delivery_id:
        return None
    if delivery_id in _IDEMPOTENCY_CACHE:
        # LRU touch
        _IDEMPOTENCY_CACHE.move_to_end(delivery_id)
        return _IDEMPOTENCY_CACHE[delivery_id]
    return None


def _idempotency_put(delivery_id: str, response: Dict[str, Any]) -> None:
    if not delivery_id:
        return
    _IDEMPOTENCY_CACHE[delivery_id] = response
    _IDEMPOTENCY_CACHE.move_to_end(delivery_id)
    while len(_IDEMPOTENCY_CACHE) > _IDEMPOTENCY_CAP:
        _IDEMPOTENCY_CACHE.popitem(last=False)


def _verify_signature(body: bytes, header: Optional[str], secret: str) -> bool:
    """Verify GitHub's X-Hub-Signature-256 header (HMAC-SHA256, hex)."""
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def _capture_sentry(
    *,
    exc: Optional[BaseException] = None,
    message: Optional[str] = None,
    level: str = "error",
    tags: Optional[Dict[str, str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Best-effort Sentry capture. Never raises."""
    try:
        import sentry_sdk
        with sentry_sdk.new_scope() as scope:
            for k, v in (tags or {}).items():
                scope.set_tag(k, v)
            for k, v in (extra or {}).items():
                scope.set_extra(k, v)
            if exc is not None:
                sentry_sdk.capture_exception(exc)
            elif message is not None:
                sentry_sdk.capture_message(message, level=level)
        sentry_sdk.flush(timeout=3)
    except Exception:  # noqa: BLE001
        pass


@router.post("/github")
async def github_pr_merge_webhook(request: Request):
    """
    Receive `pull_request` GitHub webhooks. On merge, advance any matching
    'pending' experiments to `state='shipped'` and stamp `shipped_at`.

    Returns:
      200 {updated_ids, skipped_smoke_passed, pr_number}
           — happy path / no-op / non-merge / state-transition rejection
      400  -- malformed JSON or missing required fields (bad payload)
      401  -- signature missing/mismatched (no Sentry capture; expected adversarial)
      503  -- DB persistence failure; GitHub will redeliver
    """
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    body = await request.body()
    sig_header = request.headers.get("x-hub-signature-256")
    delivery_id = request.headers.get("x-github-delivery", "")

    # Auth: HMAC must be valid. If secret is unset, refuse — explicit failure
    # is safer than silently accepting unauthenticated production webhooks.
    # 401s do NOT capture to Sentry (adversarial noise).
    if not secret:
        logger.warning("[webhook] GITHUB_WEBHOOK_SECRET not set; rejecting")
        return JSONResponse(status_code=401, content={"error": "secret_not_configured"})
    if not sig_header:
        return JSONResponse(status_code=401, content={"error": "missing_signature"})
    if not _verify_signature(body, sig_header, secret):
        return JSONResponse(status_code=401, content={"error": "invalid_signature"})

    # Idempotency: returning the cached response means we never hit the DB
    # twice for the same X-GitHub-Delivery.
    cached = _idempotency_get(delivery_id)
    if cached is not None:
        logger.info("[webhook] idempotent replay for delivery=%s", delivery_id)
        return cached

    # Only handle pull_request events.
    event = request.headers.get("x-github-event", "")
    if event != "pull_request":
        resp = {"updated_ids": [], "skipped_smoke_passed": [], "pr_number": None,
                "skipped": f"event={event}"}
        _idempotency_put(delivery_id, resp)
        return resp

    # Parse + validate payload shape. Anything missing → 400 + Sentry capture.
    try:
        payload = json.loads(body)
        action = payload["action"]
        pr = payload["pull_request"]
        merged = pr["merged"]
        pr_number = pr["number"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        # NOTE: do NOT use logger.exception() here — Sentry's LoggingIntegration
        # would auto-capture without our `webhook=github` / `test_run_id` tags.
        # (Hardened in #2645: LoggingIntegration is now disabled, but we keep
        # this discipline to be robust to future re-enablement.)
        logger.warning("[webhook] bad payload: %s", exc)
        test_run_id = request.headers.get("x-test-run-id")
        tags = {"webhook": "github"}
        if test_run_id:
            tags["test_run_id"] = test_run_id
        _capture_sentry(exc=exc, tags=tags)
        return JSONResponse(status_code=400, content={"error": "bad_payload"})

    # Filter: closed + merged only.
    if action != "closed" or not merged:
        resp = {"updated_ids": [], "skipped_smoke_passed": [], "pr_number": pr_number,
                "skipped": "not_merged"}
        _idempotency_put(delivery_id, resp)
        return resp

    # Finding 1: legal-state-only update.
    # The state-machine trigger (migration 007) only allows pending → shipped.
    # If we include 'smoke_passed' in the WHERE clause, the trigger raises on
    # the smoke_passed row and aborts the whole statement — blocking the legal
    # 'pending' rows. So: update only 'pending', then probe for 'smoke_passed'
    # rows separately and emit a Sentry warning (no state mutation).
    try:
        rows = await fetch(
            """
            UPDATE experiments
               SET state = 'shipped',
                   shipped_at = now()
             WHERE github_pr = $1
               AND state = 'pending'
            RETURNING id, state
            """,
            pr_number,
        )
        updated_ids = [str(r["id"]) for r in rows]

        # Probe for smoke_passed rows — same PR, illegal direct→shipped target.
        # We log + capture but do NOT mutate. Operator decides next state
        # (archived vs ready_for_retro) by policy.
        skipped_rows = await fetch(
            """
            SELECT id FROM experiments
             WHERE github_pr = $1
               AND state = 'smoke_passed'
            """,
            pr_number,
        )
        skipped_smoke_passed = [str(r["id"]) for r in skipped_rows]

        if skipped_smoke_passed:
            logger.warning(
                "[webhook] PR #%s — %d experiment(s) in smoke_passed left untouched "
                "(illegal direct transition to shipped); operator must promote to "
                "archived or ready_for_retro by policy",
                pr_number,
                len(skipped_smoke_passed),
            )
            _capture_sentry(
                message=(
                    f"github webhook: PR #{pr_number} matched "
                    f"{len(skipped_smoke_passed)} experiment(s) in smoke_passed; "
                    "left unchanged (illegal smoke_passed→shipped)."
                ),
                level="warning",
                tags={
                    "webhook": "github_smoke_passed_collision",
                    "severity": "medium",
                    "pr_number": str(pr_number),
                },
                extra={"experiment_ids": skipped_smoke_passed},
            )

        logger.info(
            "[webhook] PR #%s merged → advanced %d, skipped %d smoke_passed",
            pr_number,
            len(updated_ids),
            len(skipped_smoke_passed),
        )
        resp = {
            "updated_ids": updated_ids,
            "skipped_smoke_passed": skipped_smoke_passed,
            "pr_number": pr_number,
        }
        _idempotency_put(delivery_id, resp)
        return resp

    except Exception as exc:  # noqa: BLE001
        # Distinguish: state-machine trigger rejection (legitimate no-op, 200)
        # vs DB persistence failure (transient, 503 → GitHub will redeliver).
        err_class = type(exc).__name__
        err_msg = str(exc)
        is_state_rejection = (
            "state_transition" in err_msg.lower()
            or "invalid transition" in err_msg.lower()
            or err_class in ("RaiseError",)  # asyncpg surfaces trigger RAISE as RaiseError
        )

        if is_state_rejection:
            logger.warning(
                "[webhook] PR #%s — state-machine rejected transition: %s",
                pr_number, exc,
            )
            _capture_sentry(
                message=f"webhook state_transition_rejected pr={pr_number}: {exc}",
                level="warning",
                tags={"webhook": "github", "pr_number": str(pr_number),
                      "error_class": err_class},
            )
            resp = {
                "updated_ids": [],
                "skipped_smoke_passed": [],
                "pr_number": pr_number,
                "state_transition_rejected": [str(exc)],
            }
            _idempotency_put(delivery_id, resp)
            return resp

        # Real persistence failure → 503 so GitHub redelivers.
        logger.warning(
            "[webhook] DB update failed for PR #%s (%s); returning 503 for redelivery",
            pr_number, err_class,
        )
        _capture_sentry(
            exc=exc,
            tags={"webhook": "github", "pr_number": str(pr_number),
                  "error_class": err_class},
        )
        # Do NOT cache 503s in idempotency (caller should retry and succeed).
        return JSONResponse(
            status_code=503,
            content={"error": "db_update_failed", "retryable": True},
        )
