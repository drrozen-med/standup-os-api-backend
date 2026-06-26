#!/usr/bin/env python3
"""
QW-10 (#2591): Backfill `experiments` rows from existing GitHub issues +
the pm_thinking history (stored as `pm_updates` where update_type='thinking_complete').

Two source paths:

1. **pm_updates → experiments**: For every pm_updates row of type
   'thinking_complete' that references one or more `#NNN` GH issue numbers
   (in current_focus / planned_actions / goals_snapshot text), create one
   `experiments` row per (pm_update_id, github_issue) pair. Each row is
   linked via `thinking_id = pm_update.id` and `github_issue = NNN`.

2. **gh issue list (label=thinker-fleet) → experiments**: Sweep open+closed
   thinker-fleet labelled issues. For any issue NOT already covered by path
   #1, create one experiments row with `thinking_id = NULL` and
   `github_issue = issue_number`.

State derivation (per parent task spec):
   - issue closed              → state = 'archived'
   - issue open + 'shipped' label → state = 'shipped'
   - else                      → state = 'pending'

Idempotency:
   - We tag each row with `[backfill_gh:<github_issue>]` in
     `outcome_summary` and check that field on re-run.
   - We also dedup against any existing experiments row with the same
     `github_issue`, regardless of `outcome_summary` marker.

Run:
   python backfill_experiments_from_gh.py                  # dry-run, default
   python backfill_experiments_from_gh.py --apply          # write to DB
   python backfill_experiments_from_gh.py --apply --skip-gh   # only pm_updates path

Env:
   DATABASE_URL_SYNC  (preferred)
   DATABASE_URL       (asyncpg URLs are normalized to psycopg2 form)

Requires the `gh` CLI on PATH (only when --skip-gh is NOT set).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable

log = logging.getLogger("backfill_experiments_from_gh")

SOURCE_MARKER = "backfill_gh_issues"
GH_REF_RE = re.compile(r"#(\d{2,6})")  # issue/PR refs like #1102, #2591

# We default `retro_metric_query` to a no-op JSONB so the NOT NULL constraint
# is satisfied. Real query population is a separate evolve step.
DEFAULT_RETRO_QUERY: dict = {"kind": "noop", "source": SOURCE_MARKER}


# ─────────────────────────────────────────────────────────────────────────────
# Pure helpers (unit-testable, no DB / no network)
# ─────────────────────────────────────────────────────────────────────────────


def normalize_db_url(url: str) -> str:
    """psycopg2 doesn't speak `postgresql+asyncpg://` — strip the driver."""
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://"):]
    return url


def source_tag(github_issue: int) -> str:
    """Marker embedded in outcome_summary for idempotent re-runs."""
    return f"[backfill_gh:{github_issue}]"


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


def extract_issue_refs(*texts: str) -> list[int]:
    """Pull unique GH issue refs (e.g. #1234) out of free-form text.

    Returns a sorted list of integers (deduped, in ascending order so the
    output is deterministic across runs).
    """
    found: set[int] = set()
    for t in texts:
        if not t:
            continue
        for m in GH_REF_RE.finditer(str(t)):
            try:
                found.add(int(m.group(1)))
            except ValueError:
                continue
    return sorted(found)


def derive_state(is_closed: bool, labels: Iterable[str]) -> str:
    """Map (closed?, labels) → experiments.state.

    - closed              → 'archived'
    - open + 'shipped'    → 'shipped'
    - else                → 'pending'
    """
    if is_closed:
        return "archived"
    if any((l or "").lower() == "shipped" for l in labels):
        return "shipped"
    return "pending"


@dataclass(frozen=True)
class ExperimentRow:
    domain: str
    authored_by: str
    thinking_id: int | None
    github_issue: int
    problem_statement: str
    hypothesis: str | None
    state: str
    outcome_summary: str  # carries the idempotency marker


def build_row_from_pm_update(
    pm_update: dict,
    github_issue: int,
    issue_meta: dict | None,
) -> ExperimentRow:
    """Compose an ExperimentRow given one pm_updates row + the GH issue's
    state/labels (issue_meta may be None when --skip-gh is set; we fall back
    to state='pending')."""
    goals = _safe_json(pm_update.get("goals_snapshot"))
    actions = _safe_json(pm_update.get("planned_actions"))
    problem = (
        goals.get("problem_statement")
        or pm_update.get("current_focus")
        or f"(no problem statement for pm_update #{pm_update['id']})"
    ).strip()
    hypothesis = (actions.get("reasoning") or "").strip() or None
    is_closed = bool(issue_meta and (issue_meta.get("state") or "").upper() == "CLOSED")
    labels = [l.get("name", "") for l in (issue_meta or {}).get("labels", []) if isinstance(l, dict)]
    state = derive_state(is_closed, labels) if issue_meta else "pending"
    return ExperimentRow(
        domain="pm",
        authored_by=pm_update.get("agent") or SOURCE_MARKER,
        thinking_id=pm_update["id"],
        github_issue=github_issue,
        problem_statement=problem,
        hypothesis=hypothesis,
        state=state,
        outcome_summary=f"source={SOURCE_MARKER} {source_tag(github_issue)}",
    )


def build_row_from_gh_issue(issue: dict) -> ExperimentRow:
    """Compose an ExperimentRow from a `gh issue` JSON record (no pm_update)."""
    number = issue["number"]
    labels = [l.get("name", "") for l in issue.get("labels", []) if isinstance(l, dict)]
    is_closed = (issue.get("state") or "").upper() == "CLOSED"
    state = derive_state(is_closed, labels)
    body = issue.get("body") or ""
    title = issue.get("title") or f"(no title) #{number}"
    problem = title.strip()
    # Trim hypothesis to the first 1000 chars of body for sanity.
    hypothesis = body.strip()[:1000] or None
    return ExperimentRow(
        domain="pm",
        authored_by=SOURCE_MARKER,
        thinking_id=None,
        github_issue=number,
        problem_statement=problem,
        hypothesis=hypothesis,
        state=state,
        outcome_summary=f"source={SOURCE_MARKER} {source_tag(number)}",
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


def fetch_pm_updates_with_gh_refs(conn) -> list[dict]:
    """Return every thinking_complete pm_updates row that mentions at least
    one `#NNN` reference."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, agent, current_focus, goals_snapshot, planned_actions
        FROM pm_updates
        WHERE update_type = 'thinking_complete'
          AND (
              current_focus            ~ '#[0-9]+'
              OR planned_actions::text  ~ '#[0-9]+'
              OR goals_snapshot::text   ~ '#[0-9]+'
          )
        ORDER BY id
        """
    )
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    cur.close()
    return rows


def existing_github_issue_set(conn) -> set[int]:
    cur = conn.cursor()
    cur.execute("SELECT github_issue FROM experiments WHERE github_issue IS NOT NULL")
    out = {int(r[0]) for r in cur.fetchall() if r[0] is not None}
    cur.close()
    return out


def insert_experiment(conn, row: ExperimentRow) -> str | None:
    """Insert one experiments row. Returns its id (uuid) or None on dedup.

    Dedup contract: skip insert if any row already exists with the same
    `github_issue` AND same `thinking_id`. This makes re-runs no-ops.
    """
    cur = conn.cursor()
    cur.execute(
        """
        SELECT 1 FROM experiments
        WHERE github_issue = %s
          AND thinking_id IS NOT DISTINCT FROM %s
        LIMIT 1
        """,
        (row.github_issue, row.thinking_id),
    )
    if cur.fetchone():
        cur.close()
        return None
    cur.execute(
        """
        INSERT INTO experiments
            (domain, authored_by, thinking_id, github_issue,
             problem_statement, hypothesis, retro_metric_query,
             state, outcome_summary)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
        RETURNING id
        """,
        (
            row.domain,
            row.authored_by,
            row.thinking_id,
            row.github_issue,
            row.problem_statement,
            row.hypothesis,
            json.dumps(DEFAULT_RETRO_QUERY),
            row.state,
            row.outcome_summary,
        ),
    )
    new_id = cur.fetchone()[0]
    cur.close()
    return str(new_id)


# ─────────────────────────────────────────────────────────────────────────────
# GH CLI layer
# ─────────────────────────────────────────────────────────────────────────────


def fetch_gh_issues(label: str = "thinker-fleet", limit: int = 500) -> list[dict]:
    """Run `gh issue list ...` and return parsed JSON."""
    cmd = [
        "gh", "issue", "list",
        "--label", label,
        "--state", "all",
        "--json", "number,title,body,labels,state,createdAt,closedAt",
        "--limit", str(limit),
    ]
    log.info("Running: %s", " ".join(cmd))
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    data = json.loads(proc.stdout or "[]")
    if not isinstance(data, list):
        return []
    return data


def fetch_gh_issue_meta(number: int) -> dict | None:
    """Fetch a single issue's state + labels (used to enrich pm_updates rows)."""
    cmd = [
        "gh", "issue", "view", str(number),
        "--json", "number,state,labels,title",
    ]
    try:
        proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        log.warning("gh issue view %s failed (likely 404 or PR): %s",
                    number, exc.stderr.strip()[:120])
        return None
    try:
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Driver
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class BackfillSummary:
    scanned_pm_updates: int = 0
    scanned_gh_issues: int = 0
    inserted_from_pm_updates: int = 0
    inserted_from_gh_only: int = 0
    skipped_dedup: int = 0
    applied: bool = False
    issues_skipped_meta_fetch: int = 0

    def to_dict(self) -> dict:
        return self.__dict__


def run_backfill(
    conn,
    apply: bool,
    skip_gh: bool = False,
    pm_updates_override: list[dict] | None = None,
    gh_issues_override: list[dict] | None = None,
    issue_meta_lookup=None,
) -> dict:
    """Main driver. `*_override` and `issue_meta_lookup` exist so tests can
    inject fixtures without hitting the network or shelling out to gh."""
    summary = BackfillSummary(applied=apply)

    pm_rows = (
        pm_updates_override
        if pm_updates_override is not None
        else fetch_pm_updates_with_gh_refs(conn)
    )
    summary.scanned_pm_updates = len(pm_rows)

    # GH issues sweep (optional). Test overrides always take precedence
    # over --skip-gh so unit tests can supply deterministic fixtures.
    if gh_issues_override is not None:
        gh_issues = gh_issues_override
    elif skip_gh:
        gh_issues: list[dict] = []
    else:
        gh_issues = fetch_gh_issues()
    summary.scanned_gh_issues = len(gh_issues)

    # Pre-fetch existing experiments to skip duplicate inserts up front.
    already = existing_github_issue_set(conn) if apply else set()

    # ── Path 1: pm_updates → experiments ────────────────────────────────────
    # Build (pm_update, issue_number) pairs first.
    pairs: list[tuple[dict, int]] = []
    for r in pm_rows:
        refs = extract_issue_refs(
            r.get("current_focus") or "",
            json.dumps(r.get("planned_actions") or {}, default=str),
            json.dumps(r.get("goals_snapshot") or {}, default=str),
        )
        for n in refs:
            pairs.append((r, n))

    # Resolve meta for each unique GH ref (cheap if --skip-gh)
    unique_refs = sorted({n for _, n in pairs})
    meta_cache: dict[int, dict | None] = {}
    if not skip_gh and unique_refs:
        for n in unique_refs:
            try:
                meta_cache[n] = (issue_meta_lookup or fetch_gh_issue_meta)(n)
            except Exception as exc:  # noqa: BLE001
                log.warning("meta lookup failed for #%s: %s", n, exc)
                meta_cache[n] = None
                summary.issues_skipped_meta_fetch += 1

    for pm_update, n in pairs:
        meta = meta_cache.get(n)
        row = build_row_from_pm_update(pm_update, n, meta)
        if not apply:
            summary.inserted_from_pm_updates += 1
            continue
        # Dedup against existing thinking_id+github_issue
        new_id = insert_experiment(conn, row)
        if new_id is not None:
            summary.inserted_from_pm_updates += 1
        else:
            summary.skipped_dedup += 1

    # ── Path 2: orphan thinker-fleet GH issues ──────────────────────────────
    # Insert one experiment row per issue not already covered.
    pm_covered = {n for _, n in pairs}
    for issue in gh_issues:
        n = issue.get("number")
        if not isinstance(n, int):
            continue
        if n in pm_covered:
            continue
        row = build_row_from_gh_issue(issue)
        if not apply:
            summary.inserted_from_gh_only += 1
            continue
        if n in already:
            summary.skipped_dedup += 1
            continue
        new_id = insert_experiment(conn, row)
        if new_id is not None:
            summary.inserted_from_gh_only += 1
            already.add(n)
        else:
            summary.skipped_dedup += 1

    return summary.to_dict()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true",
                   help="actually write rows (default: dry-run)")
    p.add_argument("--skip-gh", action="store_true",
                   help="skip the gh CLI sweep (only mine pm_updates)")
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
        summary = run_backfill(conn, apply=args.apply, skip_gh=args.skip_gh)
        if args.apply:
            conn.commit()
    finally:
        conn.close()
    print(json.dumps(summary, indent=2))
    return 0


def _init_sentry_for_script() -> bool:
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
    sentry_sdk.set_tag("script", "backfill_experiments_from_gh")
    sentry_sdk.set_tag("service", "morning-meeting-service")
    return True


if __name__ == "__main__":
    _sentry_ready = _init_sentry_for_script()
    try:
        if os.environ.get("FORCE_SENTRY_TEST") == "1":
            raise RuntimeError(
                "FORCE_SENTRY_TEST: synthetic failure for Sentry roundtrip"
            )
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:
        # See PR1 finding — logger.warning, not logger.exception.
        if _sentry_ready:
            try:
                import sentry_sdk
                log.warning("[backfill_experiments_from_gh] failed: %s", type(exc).__name__)
                sentry_sdk.capture_exception(exc)
                sentry_sdk.flush(5)
            except Exception:
                pass
        raise
