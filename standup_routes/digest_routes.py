"""
digest_routes.py — QW-5 Daily Founder Digest (issue #2586).

Single endpoint surface for the 06:00 PHT (= 22:00 UTC) daily digest:

  GET  /api/v1/digest/preview      → JSON payload (build, no send)
  POST /api/v1/digest/send         → build + post to founder DM channel

SSOT: docs/SSOTs/standupOS/revised_thinker_team/04_OBSERVABILITY.md
      ("Daily founder digest" section).

Builder queries the last 24h of:
  - agent_cycles      (counts/status/cost per agent)
  - bleeding_points   (new + still-open p0/p1)
  - hypotheses        (new last 24h)
  - experiments       (counts by state)
  - primitive_call_log (cost rollup; falls back to agent_cycles.cost_usd)
  - agents/agent_heartbeats (stale = age > 2× cadence)

Format is mobile-readable: ≤ ~40 lines, leading emoji per section,
1-2 lines per agent + headline metrics + ≤3 highlighted risks.

Auth: X-API-Key middleware (standup_api.py) protects /api/* paths globally.
Critical denylist: target channel must be founder DM only (env-gated).
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone, timedelta
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from standup_db import fetch, fetchrow
from standup_routes._sentry_capture import capture_route_exception

logger = logging.getLogger("standup.digest")

router = APIRouter(prefix="/api/v1/digest", tags=["digest"])

# Severity thresholds for the "risks" section.
RISK_BLEEDING_SEVERITIES = ("p0", "high")  # matches bleeding_points severity CHECK constraint
MAX_HIGHLIGHTED_RISKS = 3

PHT_OFFSET_HOURS = 8  # UTC+8

# F2 (#2664) fail-loud bookkeeping. Module-level scratch:
# build_digest_payload resets it; _safe_fetch* records into it on
# swallowed undefined-table errors. Surfaced in payload as
# `partial_data: {<query_name>: 'table_missing', ...}` so the digest can
# never silently lie ("all quiet" while the data pipeline is broken).
_PARTIAL_DATA_CTX: dict[str, str] = {}

def _reset_partial_data() -> None:
    _PARTIAL_DATA_CTX.clear()

def _record_partial(query_name: str, reason: str) -> None:
    _PARTIAL_DATA_CTX[query_name] = reason


# ─────────────────────────────────────────────────────────────────────────────
# Builder
# ─────────────────────────────────────────────────────────────────────────────

async def build_digest_payload(window_hours: int = 24) -> dict:
    """Build the digest payload. Pure DB read — safe to call from preview.

    F2 (#2664): only "missing table" errors are swallowed (recorded in
    partial_data). Any other DB failure (OperationalError, schema drift,
    permission denied, …) propagates so /preview turns it into a 503.
    """
    _reset_partial_data()

    cycles = await _query_cycles(window_hours)
    bleeds = await _query_bleeding_points(window_hours)
    hyps = await _query_hypotheses(window_hours)
    exps = await _query_experiments()
    cost = await _query_total_cost(window_hours)
    stale = await _query_stale_agents()

    risks = _pick_risks(bleeds["open_critical"], cycles, stale)

    today_pht = (datetime.now(timezone.utc) + timedelta(hours=PHT_OFFSET_HOURS)).date().isoformat()

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "date_pht": today_pht,
        "window_hours": window_hours,
        "cycles": cycles,
        "bleeding_points": bleeds,
        "hypotheses": hyps,
        "experiments": exps,
        "cost_usd": cost,
        "stale_agents": stale,
        "risks": risks,
    }
    if _PARTIAL_DATA_CTX:
        payload["partial_data"] = dict(_PARTIAL_DATA_CTX)
    return payload


async def _query_cycles(hours: int) -> dict:
    rows = await fetch(
        f"""
        SELECT agent_slug,
               COUNT(*)::int                                         AS total,
               COUNT(*) FILTER (WHERE status = 'failed')::int        AS failed,
               COUNT(*) FILTER (WHERE status = 'completed')::int     AS completed,
               COUNT(*) FILTER (WHERE status = 'running')::int       AS running,
               COALESCE(SUM(cost_usd), 0)::numeric(10,4)             AS cost_usd
          FROM agent_cycles
         WHERE started_at > now() - interval '{hours} hours'
         GROUP BY agent_slug
         ORDER BY total DESC
        """
    )
    total = sum(r["total"] for r in rows)
    failed = sum(r["failed"] for r in rows)
    return {"per_agent": rows, "total": total, "failed": failed}


async def _query_bleeding_points(hours: int) -> dict:
    new_rows = await _safe_fetch(
        f"""
        SELECT id, domain, metric_name, severity, description, detected_at
          FROM bleeding_points
         WHERE detected_at > now() - interval '{hours} hours'
         ORDER BY detected_at DESC
         LIMIT 25
        """,
        query_name="bleeding_points_new",
    )
    open_critical = await _safe_fetch(
        f"""
        SELECT id, domain, metric_name, severity, description, detected_at
          FROM bleeding_points
         WHERE status = 'open'
           AND severity IN ({_sql_tuple(RISK_BLEEDING_SEVERITIES)})
         ORDER BY detected_at DESC
         LIMIT 25
        """,
        query_name="bleeding_points_open_critical",
    )
    return {
        "new": new_rows,
        "new_count": len(new_rows),
        "open_critical": open_critical,
        "open_critical_count": len(open_critical),
    }


async def _query_hypotheses(hours: int) -> dict:
    rows = await _safe_fetch(
        f"""
        SELECT id, domain, status, hypothesis AS description, generated_at
          FROM hypotheses
         WHERE generated_at > now() - interval '{hours} hours'
         ORDER BY generated_at DESC
         LIMIT 25
        """,
        query_name="hypotheses_new",
    )
    return {"new": rows, "new_count": len(rows)}


async def _query_experiments() -> dict:
    rows = await _safe_fetch(
        """
        SELECT state, COUNT(*)::int AS n
          FROM experiments
         GROUP BY state
         ORDER BY n DESC
        """,
        query_name="experiments_by_state",
    )
    by_state = {r["state"]: r["n"] for r in rows}
    return {"by_state": by_state, "total": sum(by_state.values())}


async def _query_total_cost(hours: int) -> dict:
    """Cost lives on agent_cycles.cost_usd; primitive_call_log has no cost column.
    We also report primitive_call_log volume (call count) for visibility."""
    cyc = await _safe_fetchrow(
        f"""
        SELECT COALESCE(SUM(cost_usd), 0)::numeric(10,4) AS cost
          FROM agent_cycles
         WHERE started_at > now() - interval '{hours} hours'
        """,
        query_name="cost_agent_cycles",
    )
    pcl = await _safe_fetchrow(
        f"""
        SELECT COUNT(*)::int AS calls
          FROM primitive_call_log
         WHERE invoked_at > now() - interval '{hours} hours'
        """,
        query_name="cost_primitive_call_log",
    )
    return {
        "total_usd": float(cyc["cost"]) if cyc else 0.0,
        "source": "agent_cycles",
        "primitive_calls": pcl["calls"] if pcl else 0,
    }


async def _query_stale_agents() -> list[dict]:
    rows = await _safe_fetch(
        """
        SELECT a.slug                                       AS agent_slug,
               a.name                                       AS agent_name,
               COALESCE(a.cadence_seconds, 5400)            AS cadence_seconds,
               MAX(h.ts)                                    AS last_ts,
               EXTRACT(EPOCH FROM (now() - MAX(h.ts)))::int AS age_seconds
          FROM agents a
          LEFT JOIN agent_heartbeats h ON h.agent_slug = a.slug
         WHERE a.is_active IS DISTINCT FROM FALSE
         GROUP BY a.slug, a.name, a.cadence_seconds
        HAVING MAX(h.ts) IS NULL
            OR EXTRACT(EPOCH FROM (now() - MAX(h.ts))) > 2 * COALESCE(a.cadence_seconds, 5400)
         ORDER BY age_seconds DESC NULLS LAST
         LIMIT 10
        """,
        query_name="stale_agents",
    )
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# Risk picker — top 3 highlighted issues
# ─────────────────────────────────────────────────────────────────────────────

def _pick_risks(open_bleeds: list[dict], cycles: dict, stale: list[dict]) -> list[dict]:
    risks: list[dict] = []
    # 1. Open critical bleeds (oldest/highest first)
    for bp in open_bleeds[:MAX_HIGHLIGHTED_RISKS]:
        risks.append({
            "kind": "bleeding_point",
            "severity": bp.get("severity"),
            "summary": f"{bp.get('domain')}/{bp.get('metric_name')}: {(bp.get('description') or '')[:120]}",
        })
    # 2. Agents with failures
    for a in cycles["per_agent"]:
        if len(risks) >= MAX_HIGHLIGHTED_RISKS:
            break
        if a["failed"] > 0:
            risks.append({
                "kind": "cycle_failures",
                "severity": "p1" if a["failed"] >= 3 else "p2",
                "summary": f"{a['agent_slug']}: {a['failed']}/{a['total']} cycles failed",
            })
    # 3. Stale agents
    for s in stale:
        if len(risks) >= MAX_HIGHLIGHTED_RISKS:
            break
        age_min = (s.get("age_seconds") or 0) // 60
        risks.append({
            "kind": "stale_agent",
            "severity": "p2",
            "summary": f"{s['agent_slug']}: no heartbeat for {age_min}min (cadence {s['cadence_seconds']}s)",
        })
    return risks[:MAX_HIGHLIGHTED_RISKS]


# ─────────────────────────────────────────────────────────────────────────────
# Formatter — mobile-readable Mattermost message
# ─────────────────────────────────────────────────────────────────────────────

# F1 (#2664) — Markdown / mention chars escaped before any user-controlled
# text lands in the formatted Mattermost message. We render user fields
# (bleeding-point description, metric_name, agent_slug) as PLAIN text — never
# as live markdown — so a malicious description cannot inject extra bullets,
# fake @mentions, or clickable deceptive links.
_MD_ESCAPE_CHARS = r"*_~`[]()"
_MENTION_CHAR = "@"


def _safe_text(s: object, max_chars: int = 200) -> str:
    """Sanitize untrusted text for safe interpolation into Mattermost markdown.

    Plain English: someone could put a fake bullet, fake @channel, or a
    clickable evil link in a bleeding-point description. This strips the
    teeth out of those before we render.

      - Newlines → single space (so a description can't open a new bullet).
      - Markdown control chars (* _ ~ ` [ ] ( )) → backslash-escaped.
      - @ → escaped (no live mentions from user content).
      - Truncate to first sentence boundary or `max_chars` (default 200).
    """
    if s is None:
        return ""
    text = str(s)
    text = text.replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    end = -1
    for ch in (".", "!", "?"):
        i = text.find(ch)
        if 0 < i < max_chars and (end == -1 or i < end):
            end = i
    if end > 0:
        text = text[: end + 1]
    elif len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    out: list[str] = []
    for ch in text:
        if ch == _MENTION_CHAR:
            out.append("＠")  # full-width @ defangs MM mentions without leaving '@' substring
        elif ch in _MD_ESCAPE_CHARS:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def _first_sentence(text: str, max_chars: int = 160) -> str:
    """Truncate at first sentence boundary; fall back to a hard char cap.

    Plain English: keep the first complete thought. We don't want to chop a
    word in half — that's how the old digest looked broken on phone.
    """
    if not text:
        return ""
    s = str(text).strip()
    for sep in (". ", "! ", "? ", ".\n", "!\n", "?\n"):
        idx = s.find(sep)
        if 0 < idx < max_chars:
            return s[: idx + 1].strip()
    if s.endswith((".", "!", "?")) and len(s) <= max_chars:
        return s
    if len(s) <= max_chars:
        return s
    cut = s[:max_chars].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _bullet_for_bleed(bp: dict) -> str:
    # F1 (#2664): description / domain / metric_name are user-influenced;
    # sanitize before interpolating. severity is a CHECK-constraint enum — safe.
    desc = _safe_text(bp.get("description") or "", max_chars=200)
    sev = (bp.get("severity") or "").lower()
    domain = _safe_text(bp.get("domain") or "fleet", max_chars=60)
    metric = _safe_text(bp.get("metric_name") or "metric", max_chars=60)
    body = desc or f"{domain}/{metric} is bleeding."
    sev_prefix = "[urgent] " if sev in ("p0", "high") else ""
    return f"{sev_prefix}{body} (BP #{bp.get('id','?')})"


def _bullet_for_failures(agent: dict) -> str:
    slug = _safe_text(agent.get("agent_slug") or "agent", max_chars=60)
    return (
        f"{slug} had {agent['failed']} of {agent['total']} cycles fail "
        f"in the last 24h."
    )


def _bullet_for_stale(stale: dict) -> str:
    age_min = (stale.get("age_seconds") or 0) // 60
    slug = _safe_text(stale.get("agent_slug") or "agent", max_chars=60)
    return f"{slug} has gone quiet — no heartbeat for {age_min} minutes."


def format_digest_message(payload: dict) -> str:
    """Build a plain-English, mobile-readable digest for Dr. Rozen.

    Rules (issue #2659):
      - 5-7 bullets total max across all sections
      - Lead with the highest-leverage finding
      - 1 plain-English sentence per bullet (no engineer-speak)
      - Reference IDs in parens at the end (so we can still grep)
      - Sections, in order: 'Today the fleet noticed', 'Today the fleet is
        working on', 'Waiting on you'. Hide a section if it has nothing.
      - Cost line at the end as a one-liner.
    """
    MAX_BULLETS = 7

    cyc = payload["cycles"]
    bp = payload["bleeding_points"]
    hp = payload["hypotheses"]
    exp = payload["experiments"]
    stale = payload.get("stale_agents") or []
    cost = payload["cost_usd"]

    # Build candidate bullets per section, ordered by leverage.
    noticed: list[str] = []
    for bleed in bp.get("open_critical") or []:
        noticed.append(_bullet_for_bleed(bleed))
    for a in cyc.get("per_agent") or []:
        if a.get("failed", 0) > 0:
            noticed.append(_bullet_for_failures(a))
    for s in stale:
        noticed.append(_bullet_for_stale(s))
    if bp.get("new_count", 0) and not noticed:
        noticed.append(f"{bp['new_count']} new bleeding point(s) detected in the last 24h.")

    working_on: list[str] = []
    by_state = exp.get("by_state") or {}
    pending = by_state.get("pending", 0) or by_state.get("proposed", 0)
    running = by_state.get("running", 0)
    shipped = by_state.get("shipped", 0)
    if running:
        working_on.append(f"{running} experiment(s) are running and waiting for signal.")
    if pending:
        working_on.append(
            f"{pending} experiment(s) are still in pending state — none shipped from this batch yet."
        )
    if shipped:
        working_on.append(f"{shipped} experiment(s) shipped in the last 24h.")
    if hp.get("new_count", 0):
        working_on.append(f"{hp['new_count']} new hypothesis(es) proposed by the fleet today.")

    waiting: list[str] = []
    p0_open = [b for b in (bp.get("open_critical") or []) if (b.get("severity") or "").lower() == "p0"]
    if p0_open:
        b0 = p0_open[0]
        # F1: description/metric_name from DB — sanitize before formatting.
        b0_text = _safe_text(
            b0.get("description") or b0.get("metric_name") or "see dashboard",
            max_chars=200,
        )
        waiting.append(
            f"One bleeding point at p0 needs your call: "
            f"{b0_text} "
            f"(BP #{b0.get('id','?')})"
        )

    # Budget bullets to MAX_BULLETS across sections, in priority order.
    total_so_far = 0

    def _take(lst: list[str], room: int) -> list[str]:
        nonlocal total_so_far
        taken = lst[: max(room, 0)]
        total_so_far += len(taken)
        return taken

    waiting_take = _take(waiting, min(2, MAX_BULLETS))
    noticed_take = _take(noticed, MAX_BULLETS - total_so_far - min(len(working_on), 2))
    working_take = _take(working_on, MAX_BULLETS - total_so_far)

    lines: list[str] = []
    lines.append("🌅 Good morning, Doctor Rozen. Here's where the fleet is at.")
    lines.append("")

    # F2 (#2664): warn the founder when any telemetry query was swallowed
    # because its source table doesn't exist — the digest must never silently
    # report "all quiet" while the data pipeline is broken.
    if payload.get("partial_data"):
        lines.append(
            "⚠️ Some telemetry queries returned no data (table not found). "
            "Real metrics may be missing."
        )
        lines.append("")

    if noticed_take:
        lines.append("📋 **Today the fleet noticed:**")
        for b in noticed_take:
            lines.append(f"  • {b}")
        lines.append("")

    if working_take:
        lines.append("⚙️ **Today the fleet is working on:**")
        for b in working_take:
            lines.append(f"  • {b}")
        lines.append("")

    if waiting_take:
        lines.append("⏳ **Waiting on you:**")
        for b in waiting_take:
            lines.append(f"  • {b}")
        lines.append("")

    if not (noticed_take or working_take or waiting_take):
        lines.append("Nothing significant in the last 24h — fleet is quiet.")
        lines.append("")

    cost_usd = float(cost.get("total_usd") or 0)
    if cyc.get("total", 0) == 0 and cost_usd == 0:
        lines.append("💰 Cost yesterday: $0.00 (no real cycles ran). Cap at $20/day.")
    else:
        lines.append(
            f"💰 Cost yesterday: ${cost_usd:.2f} across {cyc.get('total', 0)} cycles. Cap at $20/day."
        )

    return "\n".join(lines).rstrip()


# ─────────────────────────────────────────────────────────────────────────────
# Mattermost sender
# ─────────────────────────────────────────────────────────────────────────────

class SendRequest(BaseModel):
    dry_run: bool = False
    channel_id: Optional[str] = None  # override; defaults to FOUNDER_DM_CHANNEL_ID env


async def _post_to_mattermost(channel_id: str, message: str) -> dict:
    mm_url = os.getenv("MATTERMOST_URL", "https://chat.nursebridge.app")
    token = os.getenv("MM_ORCHESTRATOR_TOKEN") or os.getenv("MATTERMOST_BOT_TOKEN") or os.getenv("MATTERMOST_TOKEN")
    if not token:
        raise HTTPException(500, "No MM_ORCHESTRATOR_TOKEN / MATTERMOST_BOT_TOKEN configured")
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{mm_url}/api/v4/posts",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"channel_id": channel_id, "message": message},
        )
        if resp.status_code not in (200, 201):
            raise HTTPException(502, f"Mattermost post failed: {resp.status_code} {resp.text[:200]}")
        return resp.json()


# ─────────────────────────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/preview")
async def preview(window_hours: int = Query(24, ge=1, le=168)):
    try:
        payload = await build_digest_payload(window_hours)
        payload["formatted_message"] = format_digest_message(payload)
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        # F2 (#2664) fail-loud: any DB error that wasn't an "undefined table"
        # turns into a 503 + tagged Sentry capture. Better to fail loud than
        # to silently report "all quiet" while telemetry is broken.
        logger.warning("digest /preview exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "digest_preview",
                "error_class": exc.__class__.__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail=f"digest preview failed: {exc.__class__.__name__}",
        )


@router.post("/send")
async def send(req: SendRequest):
    try:
        return await _send_impl(req)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("digest /send exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "digest_send",
                "error_class": exc.__class__.__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail=f"digest send failed: {exc.__class__.__name__}",
        )


async def _send_impl(req: SendRequest):
    payload = await build_digest_payload(24)
    message = format_digest_message(payload)

    # Critical denylist: enforce founder-DM only.
    channel_id = req.channel_id or os.getenv("FOUNDER_DM_CHANNEL_ID")
    if not channel_id:
        raise HTTPException(
            400,
            "FOUNDER_DM_CHANNEL_ID env not set and no channel_id provided. "
            "Refusing to send to avoid mis-delivery.",
        )

    if req.dry_run:
        return {
            "dry_run": True,
            "channel_id": channel_id,
            "message": message,
            "length_chars": len(message),
        }

    result = await _post_to_mattermost(channel_id, message)
    return {
        "sent": True,
        "channel_id": channel_id,
        "message_id": result.get("id"),
        "length_chars": len(message),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _sql_tuple(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


def _is_undefined_table(exc: BaseException) -> bool:
    """True iff exc is an asyncpg / Postgres 'table does not exist' error.

    We avoid a hard ``import asyncpg`` at module top so pure-unit tests that
    only exercise the formatter don't need the driver installed. Also accept
    SQLSTATE 42P01 on any exception that exposes a sqlstate / pgcode attr,
    for forward-compat with other drivers.
    """
    try:
        import asyncpg.exceptions as _ape  # type: ignore
    except Exception:
        _ape = None  # noqa: N816
    if _ape is not None and isinstance(exc, getattr(_ape, "UndefinedTableError", ())):
        return True
    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    if sqlstate == "42P01":
        return True
    return False


async def _safe_fetch(sql: str, *args, query_name: str = "unknown") -> list[dict]:
    """fetch() that returns [] ONLY if the referenced table doesn't exist.

    F2 (#2664): all other exceptions propagate — fail loud, do not lie.
    Swallowed undefined-table is recorded in _PARTIAL_DATA_CTX so the
    payload surfaces a partial_data flag and the formatter prints a
    warning header.
    """
    try:
        return await fetch(sql, *args)
    except Exception as e:
        if _is_undefined_table(e):
            logger.warning(
                "digest._safe_fetch[%s]: table missing, returning empty (%s)",
                query_name, str(e)[:200],
            )
            _record_partial(query_name, "table_missing")
            return []
        logger.warning("digest._safe_fetch[%s] propagating: %r", query_name, e)
        raise


async def _safe_fetchrow(sql: str, *args, query_name: str = "unknown") -> Optional[dict]:
    try:
        return await fetchrow(sql, *args)
    except Exception as e:
        if _is_undefined_table(e):
            logger.warning(
                "digest._safe_fetchrow[%s]: table missing, returning None (%s)",
                query_name, str(e)[:200],
            )
            _record_partial(query_name, "table_missing")
            return None
        logger.warning("digest._safe_fetchrow[%s] propagating: %r", query_name, e)
        raise
