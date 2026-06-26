#!/usr/bin/env python3
"""
Seed: bind the shani-validator agents row to its orchestrator module (#2656).

Plain English: the agents registry already has a row for `shani-validator`
(seeded by seed_v1_shanis.py with cadence=86400s and primitive whitelists).
That row's `orchestrator_module` was None — meaning nothing knew which file
to run. This script idempotently UPDATES that one column to point at
'validator-orchestrator.py'.

Idempotent: re-running is a no-op if the row already has the correct
orchestrator_module set.

Usage:
    # Dry run (default) — show what would change
    python3 scripts/seed_shani_validator_orchestrator.py

    # Apply
    python3 scripts/seed_shani_validator_orchestrator.py --apply
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

import requests

DEFAULT_API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"
SLUG = "shani-validator"
ORCHESTRATOR_MODULE = "validator-orchestrator.py"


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
        print(f"[seed-validator] ERROR: cannot fetch token: {e}", file=sys.stderr)
        sys.exit(2)


def _get(api_base: str, api_key: str, slug: str) -> dict:
    url = f"{api_base}/api/v1/registry/agents/{slug}"
    resp = requests.get(url, headers={"x-api-key": api_key}, timeout=15)
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()
    return resp.json()


def _upsert(api_base: str, api_key: str, payload: dict) -> dict:
    url = f"{api_base}/api/v1/registry/agents/upsert"
    resp = requests.post(url, json=payload, headers={"x-api-key": api_key}, timeout=15)
    if resp.status_code >= 400:
        raise SystemExit(
            f"[seed-validator] upsert failed: HTTP {resp.status_code} — {resp.text[:300]}"
        )
    return resp.json()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="Mutate the registry. Default is dry-run.")
    ap.add_argument("--api-base", default=DEFAULT_API_BASE)
    args = ap.parse_args()

    print(f"[seed-validator] target: {args.api_base}")
    print(f"[seed-validator] slug:   {SLUG}")
    print(f"[seed-validator] mode:   {'APPLY' if args.apply else 'DRY RUN'}")

    api_key = _get_api_key()
    current = _get(args.api_base, api_key, SLUG)
    if not current:
        print(f"[seed-validator] ERROR: row '{SLUG}' not found — run seed_v1_shanis.py first.", file=sys.stderr)
        return 2

    cur_module = current.get("orchestrator_module")
    print(f"[seed-validator] current.orchestrator_module = {cur_module!r}")
    if cur_module == ORCHESTRATOR_MODULE:
        print("[seed-validator] already up to date — no-op.")
        return 0

    payload = {
        "slug": current["slug"],
        "name": current.get("name", "Shani Validator"),
        "full_name": current.get("full_name", "Shani Validator — daily experiment shepherd"),
        "role": current.get("role", "Validator thinker — verifies pipeline + advances states"),
        "agent_class": current.get("agent_class", "thinker"),
        "is_active": bool(current.get("is_active", False)),
        "cadence_seconds": int(current.get("cadence_seconds") or 86400),
        "model_id": current.get("model_id"),
        "orchestrator_module": ORCHESTRATOR_MODULE,
        "read_primitives": current.get("read_primitives") or [],
        "write_primitives": current.get("write_primitives") or [],
    }
    if not args.apply:
        print(f"[seed-validator] DRY RUN — would set orchestrator_module = {ORCHESTRATOR_MODULE!r}")
        print("[seed-validator] re-run with --apply to mutate.")
        return 0

    result = _upsert(args.api_base, api_key, payload)
    print(f"[seed-validator] upsert result: {result.get('current', {})}")
    print("[seed-validator] done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
