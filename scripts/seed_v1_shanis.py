#!/usr/bin/env python3
"""
Seed v1 Shani thinker rows into the agents registry.

Encodes the per-agent primitive ownership matrix from
docs/SSOTs/standupOS/revised_thinker_team/03_PRIMITIVES.md.
This data populates the `read_primitives` + `write_primitives` JSONB
columns that Guard 3 (00_HARD_GUARDS.md) enforces at runtime.

Idempotent: re-running upserts cleanly with no duplicates.

Usage:
    # Dry run (default) — print planned upserts
    python3 scripts/seed_v1_shanis.py

    # Actually mutate the registry
    python3 scripts/seed_v1_shanis.py --apply

    # Override target service
    python3 scripts/seed_v1_shanis.py --apply \\
        --api-base https://morning-meeting-service-972463294798.us-central1.run.app

Auth: reads MORNING_MEETING_SERVICE_TOKEN from gcloud Secret Manager
unless STANDUP_API_KEY is set in the environment.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

import requests

DEFAULT_API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"

# ── Primitive ownership matrix (verbatim from 03_PRIMITIVES.md) ──────────────

SHANI_PULSE_READ = [
    "fetch_funnel_snapshot",
    "fetch_retention_cohorts",
]
SHANI_PULSE_WRITE = [
    "post_thinking",
    "post_alert",
    "upsert_bleeding_point",
    "notify_rozen_plain_english",
]

SHANI_BUILD_READ = [
    "fetch_funnel_snapshot",
    "fetch_retention_cohorts",
    "fetch_strategy_log",
    "fetch_company_priorities",
    "fetch_recent_thinking",
    "fetch_in_flight_experiments",
    "fetch_recent_alerts",
    "fetch_open_bleeding_points",
    "fetch_open_issues",
]
SHANI_BUILD_WRITE = [
    "post_thinking",
    "create_experiment",
    "notify_rozen_plain_english",
    "classify_experiment_kind",
    "score_priority",
]

SHANI_VALIDATOR_READ = [
    "fetch_in_flight_experiments",
    "fetch_recent_state_transitions",
    "fetch_posthog_event_volume",
    "fetch_open_issues",
    "fetch_recent_commits",
    "fetch_pr_state",
]
SHANI_VALIDATOR_WRITE = [
    "post_thinking",
    "post_alert",
    "advance_experiment_state",
    "notify_rozen_plain_english",
    "verify_event_pipeline",
    "verify_variant_distribution",
]

SHANI_RETRO_READ = [
    "fetch_funnel_snapshot",
    "fetch_retention_cohorts",
    "fetch_strategy_log",
    "fetch_company_priorities",
    "fetch_recent_thinking",
    "fetch_in_flight_experiments",
    "fetch_recent_state_transitions",
    "fetch_posthog_event_volume",
    "fetch_posthog_metric",
    "fetch_recent_commits",
]
SHANI_RETRO_WRITE = [
    "post_thinking",
    "advance_experiment_state",
    "update_experiment_outcome",
    "notify_rozen_plain_english",
    "post_strategy_log_entry",
    "compare_pre_post",
    "verify_variant_distribution",
    "synthesize_outcome",
]

# ── Row specifications ───────────────────────────────────────────────────────

ROWS: list[dict[str, Any]] = [
    {
        "slug": "shani-pulse",
        "name": "Shani Pulse",
        "full_name": "Shani Pulse — 90-min funnel watcher",
        "role": "Pulse thinker — detects funnel/retention bleeds",
        "agent_class": "thinker",
        "is_active": True,
        "cadence_seconds": 5400,
        "model_id": "claude-sonnet-4-6",
        "orchestrator_module": "pm-orchestrator.py",
        "read_primitives": SHANI_PULSE_READ,
        "write_primitives": SHANI_PULSE_WRITE,
    },
    {
        "slug": "shani-build",
        "name": "Shani Build",
        "full_name": "Shani Build — daily experiment proposer",
        "role": "Build thinker — proposes experiments from bleeds",
        "agent_class": "thinker",
        "is_active": False,
        "cadence_seconds": 86400,
        "orchestrator_module": None,
        "read_primitives": SHANI_BUILD_READ,
        "write_primitives": SHANI_BUILD_WRITE,
    },
    {
        "slug": "shani-validator",
        "name": "Shani Validator",
        "full_name": "Shani Validator — daily experiment shepherd",
        "role": "Validator thinker — verifies pipeline + advances states",
        "agent_class": "thinker",
        "is_active": False,
        "cadence_seconds": 86400,
        "orchestrator_module": None,
        "read_primitives": SHANI_VALIDATOR_READ,
        "write_primitives": SHANI_VALIDATOR_WRITE,
    },
    {
        "slug": "shani-retro",
        "name": "Shani Retro",
        "full_name": "Shani Retro — weekly outcome synthesizer",
        "role": "Retro thinker — closes experiments + writes belief updates",
        "agent_class": "thinker",
        "is_active": False,
        "cadence_seconds": 604800,
        "orchestrator_module": None,
        "read_primitives": SHANI_RETRO_READ,
        "write_primitives": SHANI_RETRO_WRITE,
    },
]


def _get_api_key() -> str:
    key = os.environ.get("STANDUP_API_KEY")
    if key:
        return key
    try:
        out = subprocess.check_output(
            [
                "gcloud", "secrets", "versions", "access", "latest",
                "--secret=MORNING_MEETING_SERVICE_TOKEN",
                "--project=nursebridge-prep",
            ],
            text=True,
        ).strip()
        return out
    except Exception as e:
        print(f"[seed] ERROR: cannot fetch token: {e}", file=sys.stderr)
        sys.exit(2)


def _print_planned(row: dict[str, Any]) -> None:
    print(f"  • {row['slug']:18s}  active={row['is_active']!s:5s}  "
          f"cadence={row['cadence_seconds']:>7d}  "
          f"reads={len(row['read_primitives'])}  writes={len(row['write_primitives'])}")


def _upsert(api_base: str, api_key: str, row: dict[str, Any]) -> dict[str, Any]:
    url = f"{api_base}/api/v1/registry/agents/upsert"
    resp = requests.post(url, json=row, headers={"x-api-key": api_key}, timeout=15)
    if resp.status_code >= 400:
        raise SystemExit(
            f"[seed] upsert failed for {row['slug']}: "
            f"HTTP {resp.status_code} — {resp.text[:300]}"
        )
    return resp.json()


def _verify(api_base: str, api_key: str, slug: str) -> dict[str, Any]:
    url = f"{api_base}/api/v1/registry/agents/{slug}"
    resp = requests.get(url, headers={"x-api-key": api_key}, timeout=15)
    resp.raise_for_status()
    return resp.json()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="Mutate the registry. Default is dry-run.")
    ap.add_argument("--api-base", default=DEFAULT_API_BASE)
    ap.add_argument("--verify", action="store_true",
                    help="After --apply, GET each row and print primitive counts.")
    args = ap.parse_args()

    print(f"[seed] target: {args.api_base}")
    print(f"[seed] mode:   {'APPLY' if args.apply else 'DRY RUN'}")
    print(f"[seed] rows:   {len(ROWS)}")
    print()

    print("[seed] planned upserts:")
    for row in ROWS:
        _print_planned(row)
    print()

    if not args.apply:
        print("[seed] dry-run — no changes made. Re-run with --apply to mutate.")
        return 0

    api_key = _get_api_key()
    for row in ROWS:
        result = _upsert(args.api_base, api_key, row)
        print(f"[seed] upserted {row['slug']}: {result.get('current', {})}")

    if args.verify:
        print()
        print("[seed] verification:")
        for row in ROWS:
            got = _verify(args.api_base, api_key, row["slug"])
            rp = got.get("read_primitives")
            wp = got.get("write_primitives")
            # API returns jsonb as already-decoded list OR JSON-string depending on driver
            if isinstance(rp, str):
                rp = json.loads(rp)
            if isinstance(wp, str):
                wp = json.loads(wp)
            ok = (rp == row["read_primitives"] and wp == row["write_primitives"])
            print(f"  • {row['slug']:18s}  reads={len(rp or [])} writes={len(wp or [])}  "
                  f"is_active={got.get('is_active')}  match={ok}")

    print()
    print("[seed] done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
