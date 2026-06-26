#!/usr/bin/env python3
"""Backfill launcher SSOT columns on the `agents` table.

Reads each known canonical agent and populates `cadence_seconds`,
`orchestrator_module`, `personality_prompt_path`, and `mm_channel_id` only
when the column is NULL. Idempotent — safe to run multiple times.

Usage:
    python3 backfill-launcher-columns.py [--api-base URL]      # DRY-RUN by default
    python3 backfill-launcher-columns.py --apply               # Actually mutate

Env:
    STANDUP_API_KEY   required (x-api-key header)
    STANDUP_API_BASE  optional (defaults to deployed Service 13)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_API_BASE = "https://morning-meeting-service-972463294798.us-central1.run.app"

# Canonical 11 agents per architecture consensus 2026-04-27.
# Slugs verified against the live fleet registry on the same date.
#
# Thinkers run on cron with an orchestrator module.
# Companions and the housekeeper are interactive / no-cron — cadence_seconds
# and orchestrator_module are NULL.
#
# personality_prompt_path values were each verified to exist with `[ -f ]`
# at authoring time. If a profile file is missing for an agent, set NULL with
# a TODO comment rather than pointing to a non-existent file.
MAPPINGS: dict[str, dict[str, object]] = {
    # ── Thinkers (cron + orchestrator) ───────────────────────────────────────
    "dan-architect": {
        "cadence_seconds": 5400,
        "orchestrator_module": "dan-architect-orchestrator.py",
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Dan_AgenticArchitect/DAN_ARCHITECT_PROFILE.md",
        "mm_channel_id": None,
    },
    "itamar-vp-rnd": {
        "cadence_seconds": 5400,
        "orchestrator_module": "vp-rnd-orchestrator.py",
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Itamar_MeetingOrchestrator/ITAMAR_PROFILE.md",
        "mm_channel_id": None,
    },
    "shani-pm": {
        "cadence_seconds": 3600,
        "orchestrator_module": "pm-orchestrator.py",
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Shani_ProductManager/SHANI_PROFILE.md",
        "mm_channel_id": None,
    },
    "rafael-funnel": {
        "cadence_seconds": 3600,
        "orchestrator_module": "rafael-orchestrator.py",
        "personality_prompt_path": ".claude/skills/team_members/rafael.md",
        "mm_channel_id": None,
    },
    "diego-thinker": {
        "cadence_seconds": 3600,
        "orchestrator_module": "diego-orchestrator.py",
        "personality_prompt_path": ".claude/skills/team_members/diego.md",
        "mm_channel_id": None,
    },
    # ── Companions (interactive — no cron, no orchestrator) ──────────────────
    "alex-companion": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/AlexGeneralist/ALEX_PROFILE.md",
        "mm_channel_id": None,
    },
    "dan-companion": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Dan_AgenticArchitect/DAN_PROFILE.md",
        "mm_channel_id": None,
    },
    "rafael-companion": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": ".claude/skills/team_members/rafael.md",
        "mm_channel_id": None,
    },
    "shani-companion": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Shani_ProductManager/SHANI_PROFILE.md",
        "mm_channel_id": None,
    },
    "itamar-companion": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Itamar_MeetingOrchestrator/ITAMAR_PROFILE.md",
        "mm_channel_id": None,
    },
    # ── Housekeeper (no cron, no orchestrator) ───────────────────────────────
    "gad-housekeeper": {
        "cadence_seconds": None,
        "orchestrator_module": None,
        "personality_prompt_path": "docs/external-toolkit/agents/AI_TEAM_MEMBERS/Gad_ScrumLead/GAD_PROFILE.md",
        "mm_channel_id": None,
    },
}


def http(method: str, url: str, api_key: str, body: dict | None = None) -> tuple[int, dict | None]:
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("x-api-key", api_key)
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = r.read().decode() or "{}"
            return r.status, json.loads(payload) if payload.strip().startswith(("{", "[")) else None
    except urllib.error.HTTPError as e:
        return e.code, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-base", default=os.getenv("STANDUP_API_BASE", DEFAULT_API_BASE))
    ap.add_argument(
        "--apply",
        action="store_true",
        help="Actually mutate the registry. Without this flag, the script runs in dry-run mode only.",
    )
    args = ap.parse_args()

    if args.apply:
        print("=== APPLYING CHANGES TO LIVE REGISTRY ===")
    else:
        print("=== DRY RUN === (no mutations — pass --apply to commit)")

    api_key = os.getenv("STANDUP_API_KEY", "")
    if not api_key:
        print("ERROR: STANDUP_API_KEY env var not set", file=sys.stderr)
        return 1

    print(f"Backfill launcher columns — api_base={args.api_base}")
    updated, skipped, missing = 0, 0, 0

    for slug, target in MAPPINGS.items():
        status, agent = http("GET", f"{args.api_base}/api/v1/registry/agents/{slug}", api_key)
        if status != 200 or not agent:
            print(f"  [SKIP] {slug}: not in registry (HTTP {status})")
            missing += 1
            continue

        patch: dict[str, object] = {}
        for col, want in target.items():
            have = agent.get(col)
            if have is None and want is not None:
                patch[col] = want

        before = {k: agent.get(k) for k in target}
        after = {**before, **patch}
        print(f"  [{slug}] before={before}")
        print(f"  [{slug}] after ={after}  patch={patch or '∅ (already set)'}")

        if not patch:
            skipped += 1
            continue

        if not args.apply:
            print(f"  [{slug}] [dry-run] would PATCH {len(patch)} fields")
            continue

        st, _ = http("PATCH", f"{args.api_base}/api/v1/registry/agents/{slug}", api_key, patch)
        if st in (200, 204):
            print(f"  [{slug}] PATCH ok ({st})")
            updated += 1
        else:
            print(f"  [{slug}] PATCH FAILED ({st})")

    print(f"\nSummary: updated={updated} skipped={skipped} missing={missing} total={len(MAPPINGS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
