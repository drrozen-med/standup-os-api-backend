#!/usr/bin/env python3
"""
QW-3 (#2584): Backfill `bleeding_points` and `hypotheses` from existing
`pm_thinking` rows (stored as `pm_updates` where update_type='thinking_complete').

Source row shape (pm_updates):
  - id            : int
  - agent         : 'shani' (etc.)
  - update_type   : 'thinking_complete'
  - current_focus : free text
  - goals_snapshot: jsonb {problem_statement, metrics_affected:[{name, baseline, target, timeframe}]}
  - planned_actions: jsonb {reasoning, alternatives_rejected:[{option, rejected_because}]}
  - created_at    : timestamptz

Mapping:
  - one bleeding_point per (pm_update_id, metric_name) — dedup primitive is the
    existing partial unique index on (domain, metric_name) where status='open'.
    We tag each row with source marker `[pm_update:<id>]` in the description so
    rerunning is idempotent (ON CONFLICT DO NOTHING).
  - one hypothesis per pm_update — derived from reasoning + problem_statement.
    Idempotency via existence check using `[pm_update:<id>]` marker in evidence.

Defaults:
  - domain          = 'pm'
  - detected_by     = 'backfill_pm_thinking'
  - severity        = 'high' if relative gap >=50% else 'medium' else 'low'

Run:
  python backfill_pm_thinking.py --dry-run         # default
  python backfill_pm_thinking.py --apply           # write to DB
  python backfill_pm_thinking.py --apply --days 30 # last 30 days

Env:
  DATABASE_URL_SYNC  (preferred)
  DATABASE_URL       (psycopg2-compatible fallback; asyncpg URLs are normalized)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from typing import Any, Iterable

log = logging.getLogger("backfill_pm_thinking")


# ─────────────────────────────────────────────────────────────────────────────
# Pure helpers (unit-testable without DB)
# ─────────────────────────────────────────────────────────────────────────────

SOURCE_MARKER = "backfill_pm_thinking"


def source_tag(pm_update_id: int) -> str:
    """Marker we embed in description/evidence for idempotent re-runs."""
    return f"[pm_update:{pm_update_id}]"


def normalize_db_url(url: str) -> str:
    """psycopg2 doesn't speak `postgresql+asyncpg://` — strip the driver."""
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    return url


def classify_severity(baseline: Any, target: Any) -> str:
    """Heuristic: how far is current state from target.

    We don't have current_value in pm_thinking — baseline IS the current.
    severity follows |target - baseline| / max(|target|, 1).
      >= 0.5 → high, >= 0.2 → medium, else low.
    Returns 'medium' on missing/non-numeric inputs (safe default).
    """
    try:
        b = float(baseline)
        t = float(target)
    except (TypeError, ValueError):
        return "medium"
    denom = max(abs(t), 1e-9)
    rel = abs(t - b) / denom
    if rel >= 0.5:
        return "high"
    if rel >= 0.2:
        return "medium"
    return "low"


def _safe_json(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            d = json.loads(value)
            return d if isinstance(d, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


@dataclass(frozen=True)
class BleedingRow:
    domain: str
    detected_by: str
    metric_name: str
    metric_baseline: float | None
    metric_current: float | None  # we only have target → leave None
    severity: str
    description: str


@dataclass(frozen=True)
class HypothesisRow:
    domain: str
    generated_by: str
    hypothesis: str
    evidence: str


def extract_bleeding_points(pm_update_row: dict) -> list[BleedingRow]:
    """Pure: extract zero-or-more bleeding points from one pm_updates row."""
    update_id = pm_update_row["id"]
    goals = _safe_json(pm_update_row.get("goals_snapshot"))
    problem = (goals.get("problem_statement") or pm_update_row.get("current_focus") or "").strip()
    metrics = goals.get("metrics_affected") or []
    if not isinstance(metrics, list):
        return []

    out: list[BleedingRow] = []
    tag = source_tag(update_id)
    for m in metrics:
        if not isinstance(m, dict):
            continue
        name = (m.get("name") or "").strip()
        if not name:
            continue
        baseline = m.get("baseline")
        target = m.get("target")
        try:
            baseline_f = float(baseline) if baseline is not None else None
        except (TypeError, ValueError):
            baseline_f = None
        sev = classify_severity(baseline, target)
        # description is required NOT NULL — guarantee non-empty
        desc_core = problem if problem else f"metric '{name}' off-target"
        description = f"{desc_core} {tag}"
        out.append(
            BleedingRow(
                domain="pm",
                detected_by=SOURCE_MARKER,
                metric_name=name,
                metric_baseline=baseline_f,
                metric_current=None,
                severity=sev,
                description=description,
            )
        )
    return out


def extract_hypothesis(pm_update_row: dict) -> HypothesisRow | None:
    """Pure: zero-or-one hypothesis row from a pm_updates row."""
    update_id = pm_update_row["id"]
    actions = _safe_json(pm_update_row.get("planned_actions"))
    reasoning = (actions.get("reasoning") or "").strip()
    if not reasoning:
        return None
    goals = _safe_json(pm_update_row.get("goals_snapshot"))
    problem = (goals.get("problem_statement") or "").strip()
    tag = source_tag(update_id)

    # hypothesis text = reasoning, kept under the column's text type (no length limit but stay tidy)
    hypothesis_text = reasoning
    evidence_parts = []
    if problem:
        evidence_parts.append(f"problem: {problem}")
    alts = actions.get("alternatives_rejected") or []
    if isinstance(alts, list) and alts:
        opts = [a.get("option", "") for a in alts if isinstance(a, dict)]
        opts = [o for o in opts if o]
        if opts:
            evidence_parts.append("alternatives_rejected: " + " | ".join(opts))
    evidence_parts.append(tag)
    evidence = " ".join(evidence_parts)
    return HypothesisRow(
        domain="pm",
        generated_by=SOURCE_MARKER,
        hypothesis=hypothesis_text,
        evidence=evidence,
    )


# ─────────────────────────────────────────────────────────────────────────────
# DB layer (psycopg2)
# ─────────────────────────────────────────────────────────────────────────────


def _get_db_url() -> str:
    raw = os.environ.get("DATABASE_URL_SYNC") or os.environ.get("DATABASE_URL")
    if not raw:
        raise SystemExit(
            "DATABASE_URL_SYNC or DATABASE_URL must be set "
            "(see credentials/env_files/.env.13-morning-meeting-service)"
        )
    return normalize_db_url(raw)


def fetch_pm_thinking_rows(conn, days: int) -> list[dict]:
    """Read pm_updates rows of type thinking_complete from last `days` days."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, agent, update_type, current_focus, goals_snapshot, planned_actions, created_at
        FROM pm_updates
        WHERE update_type = 'thinking_complete'
          AND created_at >= NOW() - (%s || ' days')::interval
        ORDER BY created_at DESC
        """,
        (days,),
    )
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    cur.close()
    return rows


def insert_bleeding_point(conn, row: BleedingRow) -> int | None:
    """Idempotent insert. Relies on the existing partial unique index
    `idx_bleeding_unique_open` ON (domain, metric_name) WHERE status='open'.
    Returns the row id if inserted, else None.
    """
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO bleeding_points
            (domain, detected_by, metric_name, metric_baseline, metric_current,
             severity, description, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'open')
        ON CONFLICT (domain, metric_name) WHERE (status = 'open')
        DO NOTHING
        RETURNING id
        """,
        (
            row.domain,
            row.detected_by,
            row.metric_name,
            row.metric_baseline,
            row.metric_current,
            row.severity,
            row.description,
        ),
    )
    res = cur.fetchone()
    cur.close()
    return res[0] if res else None


def hypothesis_already_present(conn, marker: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM hypotheses WHERE evidence LIKE %s AND generated_by = %s LIMIT 1",
        (f"%{marker}%", SOURCE_MARKER),
    )
    found = cur.fetchone() is not None
    cur.close()
    return found


def insert_hypothesis(conn, row: HypothesisRow, marker: str) -> int | None:
    if hypothesis_already_present(conn, marker):
        return None
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO hypotheses
            (domain, generated_by, hypothesis, evidence, status)
        VALUES (%s, %s, %s, %s, 'proposed')
        RETURNING id
        """,
        (row.domain, row.generated_by, row.hypothesis, row.evidence),
    )
    new_id = cur.fetchone()[0]
    cur.close()
    return new_id


# ─────────────────────────────────────────────────────────────────────────────
# Driver
# ─────────────────────────────────────────────────────────────────────────────


def run_backfill(conn, days: int, apply: bool) -> dict:
    """Returns counters: {scanned, bleeding_inserted, hypotheses_inserted}."""
    rows = fetch_pm_thinking_rows(conn, days=days)
    bleeding_count = 0
    hyp_count = 0
    for r in rows:
        bps = extract_bleeding_points(r)
        for bp in bps:
            if apply:
                if insert_bleeding_point(conn, bp) is not None:
                    bleeding_count += 1
            else:
                bleeding_count += 1
        hyp = extract_hypothesis(r)
        if hyp is not None:
            marker = source_tag(r["id"])
            if apply:
                if insert_hypothesis(conn, hyp, marker) is not None:
                    hyp_count += 1
            else:
                hyp_count += 1
    # NOTE: caller commits — keeps tests' SAVEPOINT semantics intact.
    return {
        "scanned_pm_thinking_rows": len(rows),
        "bleeding_inserted": bleeding_count,
        "hypotheses_inserted": hyp_count,
        "applied": apply,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true",
                   help="actually write rows (default: dry-run)")
    p.add_argument("--days", type=int, default=30,
                   help="lookback window in days (default 30)")
    p.add_argument("--verbose", "-v", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    import psycopg2  # imported here so unit tests don't need it installed

    url = _get_db_url()
    conn = psycopg2.connect(url)
    try:
        summary = run_backfill(conn, days=args.days, apply=args.apply)
        if args.apply:
            conn.commit()
    finally:
        conn.close()
    print(json.dumps(summary, indent=2))
    return 0


def _init_sentry_for_script() -> bool:
    """Init Sentry if SENTRY_DSN is set; tag script name. Idempotent."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
    except Exception:
        return False
    if getattr(sentry_sdk.Hub.current, "client", None) is None:
        sentry_sdk.init(
            dsn=dsn,
            release=os.environ.get("RELEASE_SHA", "dev"),
            environment="production" if os.environ.get("K_SERVICE") else "dev",
            traces_sample_rate=0,
            send_default_pii=False,
            include_local_variables=False,
        )
    sentry_sdk.set_tag("script", "backfill_pm_thinking")
    sentry_sdk.set_tag("service", "morning-meeting-service")
    return True


if __name__ == "__main__":
    _sentry_ready = _init_sentry_for_script()
    # Test affordance: FORCE_SENTRY_TEST=1 raises a synthetic error so the
    # roundtrip test can verify the wrapper actually captures.
    try:
        if os.environ.get("FORCE_SENTRY_TEST") == "1":
            raise RuntimeError("FORCE_SENTRY_TEST: synthetic failure for Sentry roundtrip")
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:
        # NOTE: see PR1 finding — use logger.warning, not logger.exception, so
        # LoggingIntegration doesn't pre-capture and DedupeIntegration drop us.
        if _sentry_ready:
            try:
                import sentry_sdk
                log.warning("[backfill_pm_thinking] failed: %s", type(exc).__name__)
                sentry_sdk.capture_exception(exc)
                sentry_sdk.flush(5)
            except Exception:
                pass
        raise
