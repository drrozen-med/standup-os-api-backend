#!/usr/bin/env python3
"""
Seed / update the shani-retro agent registry row to point at retro-orchestrator.py.

Idempotent: PATCHes (or upserts) the existing shani-retro row with
orchestrator_module='retro-orchestrator.py' and is_active=True. Read/write
primitive matrices come from seed_v1_shanis.py (canonical SSOT) — this script
only touches orchestrator_module and is_active.

Usage:
    python3 scripts/seed_shani_retro_orchestrator.py            # dry run
    python3 scripts/seed_shani_retro_orchestrator.py --apply    # mutate

Auth:
    STANDUP_API_KEY env var, OR gcloud Secret Manager
    (MORNING_MEETING_SERVICE_TOKEN, project nursebridge-prep).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

import requests

DEFAULT_API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"

PATCH = {
    "slug": "shani-retro",
    "name": "Shani Retro",
    "full_name": "Shani Retro - weekly outcome synthesizer",
    "role": "Retro thinker - closes experiments + writes belief updates",
    "agent_class": "thinker",
    "is_active": True,
    "cadence_seconds": 604800,  # 7 days
    "orchestrator_module": "retro-orchestrator.py",
}


def _get_api_key() -> str:
    key = os.environ.get("STANDUP_API_KEY")
    if key:
        return key
    try:
        return subprocess.check_output(
            [
                "gcloud", "secrets", "versions", "access", "latest",
                "--secret=MORNING_MEETING_SERVICE_TOKEN",
                "--project=nursebridge-prep",
            ],
            text=True,
        ).strip()
    except Exception as e:
        print(f"[seed] ERROR: cannot fetch token: {e}", file=sys.stderr)
        sys.exit(2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--api-base", default=DEFAULT_API_BASE)
    args = ap.parse_args()

    print(f"[seed] target: {args.api_base}")
    print(f"[seed] mode:   {'APPLY' if args.apply else 'DRY RUN'}")
    print(f"[seed] payload: {PATCH}")

    if not args.apply:
        print("[seed] dry-run — re-run with --apply.")
        return 0

    api_key = _get_api_key()
    url = f"{args.api_base}/api/v1/registry/agents/upsert"
    resp = requests.post(url, json=PATCH, headers={"x-api-key": api_key}, timeout=15)
    if resp.status_code >= 400:
        print(f"[seed] FAIL: HTTP {resp.status_code} — {resp.text[:300]}", file=sys.stderr)
        return 1
    print(f"[seed] upserted: {resp.json()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
