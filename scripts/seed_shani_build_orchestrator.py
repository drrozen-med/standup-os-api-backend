#!/usr/bin/env python3
"""
Idempotently set agents.orchestrator_module='build-orchestrator.py' on the
shani-build registry row. Leaves is_active alone (default seed has it FALSE
until cron is approved by Dr. Rozen).

Usage:
    # Dry run (default) — print planned change
    python3 scripts/seed_shani_build_orchestrator.py

    # Apply
    python3 scripts/seed_shani_build_orchestrator.py --apply

Auth: STANDUP_API_KEY env, or falls back to gcloud
MORNING_MEETING_SERVICE_TOKEN.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

import requests

DEFAULT_API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"
SLUG = "shani-build"
ORCHESTRATOR_MODULE = "build-orchestrator.py"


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
        print(f"[seed-build] ERROR: cannot fetch token: {e}", file=sys.stderr)
        sys.exit(2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--api-base", default=DEFAULT_API_BASE)
    args = ap.parse_args()

    print(f"[seed-build] target: {args.api_base}")
    print(f"[seed-build] slug:   {SLUG}")
    print(f"[seed-build] orchestrator_module → {ORCHESTRATOR_MODULE}")
    print(f"[seed-build] mode:   {'APPLY' if args.apply else 'DRY RUN'}")

    if not args.apply:
        print("[seed-build] dry run — re-run with --apply to mutate.")
        return 0

    api_key = _get_api_key()

    # Read current row first so we don't blow away primitives etc.
    get = requests.get(
        f"{args.api_base}/api/v1/registry/agents/{SLUG}",
        headers={"x-api-key": api_key},
        timeout=15,
    )
    if get.status_code >= 400:
        print(f"[seed-build] ERROR: GET {SLUG} → {get.status_code}: {get.text[:300]}",
              file=sys.stderr)
        return 2
    current = get.json()

    # Build minimal upsert payload preserving everything except orchestrator_module.
    payload = {
        "slug": SLUG,
        "name": current.get("name", "Shani Build"),
        "full_name": current.get("full_name", "Shani Build — daily experiment proposer"),
        "role": current.get("role", "Build thinker — proposes experiments from bleeds"),
        "agent_class": current.get("agent_class", "thinker"),
        "is_active": current.get("is_active", False),
        "cadence_seconds": current.get("cadence_seconds", 86400),
        "model_id": current.get("model_id"),
        "orchestrator_module": ORCHESTRATOR_MODULE,
        "read_primitives": current.get("read_primitives") or [],
        "write_primitives": current.get("write_primitives") or [],
    }

    resp = requests.post(
        f"{args.api_base}/api/v1/registry/agents/upsert",
        json=payload,
        headers={"x-api-key": api_key},
        timeout=15,
    )
    if resp.status_code >= 400:
        print(f"[seed-build] upsert failed: HTTP {resp.status_code} — {resp.text[:300]}",
              file=sys.stderr)
        return 2

    print(f"[seed-build] upserted {SLUG}: orchestrator_module={ORCHESTRATOR_MODULE}, "
          f"is_active={payload['is_active']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
