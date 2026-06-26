#!/usr/bin/env python3
"""
agent_meeting_prep.py — 5-Phase Meeting Prep Protocol

Implements the full protocol from docs/SSOTs/MEETING_PREP_PROTOCOL_SSOT.md.
Any agent runs this before any meeting. Phases 1-4 are identical regardless
of meeting type. Phase 5 diverges: deck (founder 1:1) vs sprint (team meeting).

Usage:
  python3 agent_meeting_prep.py --agent shani
  python3 agent_meeting_prep.py --agent rafael --mode deck --title "Retention Sprint 2026-04-17"
  python3 agent_meeting_prep.py --agent itamar --mode sprint --sprint-id exec-deck-v1-20260414
  python3 agent_meeting_prep.py --agent dan --initiative <initiative_id>  # single SI
  python3 agent_meeting_prep.py --agent shani --dry-run                   # no writes

Requirements:
  pip install requests
  gcloud auth configured (for token fetch)
  gh CLI installed (for issue body fetch)
  claude CLI installed (for LLM generation)

Exit codes:
  0  — prep complete, all opinions accepted
  1  — fatal: API unreachable or token missing
  2  — partial: some opinions rejected after max retries (check stderr)
"""

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Optional

# ─── Constants ──────────────────────────────────────────────────────────────
API_URL = "https://morning-meeting-service-eox3kfdsvq-uc.a.run.app"
REPO = "drrozen-med/${STANDUP_OS_ROOT}"
OPINION_MAX_RETRIES = 3

# DRI assignments per MEETING_PREP_PROTOCOL_SSOT.md
AGENT_DRI: dict[str, list[str]] = {
    "shani":  ["NurseBot Reliability", "Build Quality", "Monetization"],
    "rafael": ["Retention & Engagement", "Study Planner", "NightyGains", "Top-N", "FRA Revenue"],
    "itamar": ["Analytics", "Measurement Trust", "User Feedback", "PMI Wallet"],
    "alex":   ["PNLE Content"],
    "dan":    ["Agent Fleet", "Agent Observability", "Pulse", "Infrastructure"],
}

# Section choices for entity references
SECTION_FOR_STATUS = {
    "recommend_approval": "done",
    "on_track":           "done",
    "needs_discussion":   "working_on",
    "blocked":            "working_on",
    "escalate":           "working_on",
}


# ─── Token ──────────────────────────────────────────────────────────────────
def get_api_token() -> str:
    """Fetch Morning Meeting Service token from GCP Secret Manager."""
    result = subprocess.run(
        ["gcloud", "secrets", "versions", "access", "latest",
         "--secret=MORNING_MEETING_SERVICE_TOKEN", "--project=nursebridge-prep"],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        fatal(f"Could not fetch API token: {result.stderr.strip()}")
    token = result.stdout.strip()
    if not token:
        fatal("API token is empty — check GCP Secret Manager.")
    return token


# ─── HTTP helpers ────────────────────────────────────────────────────────────
def api_get(path: str, token: str, params: dict = None) -> dict:
    import requests
    url = f"{API_URL}/{path.lstrip('/')}"
    r = requests.get(url, headers={"X-Admin-Service-Token": token}, params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def api_post(path: str, token: str, body: dict, expected_status: int = 201, dry_run: bool = False) -> dict:
    import requests
    if dry_run:
        log(f"  [DRY] POST {path}: {json.dumps(body)[:120]}...")
        return {"dry_run": True}
    url = f"{API_URL}/{path.lstrip('/')}"
    r = requests.post(url, headers={"X-Admin-Service-Token": token, "Content-Type": "application/json"},
                      json=body, timeout=20)
    if r.status_code not in (expected_status, 200):
        return {"_error": r.status_code, "_body": r.text[:300]}
    return r.json()


def api_patch(path: str, token: str, body: dict, dry_run: bool = False) -> dict:
    import requests
    if dry_run:
        log(f"  [DRY] PATCH {path}: {json.dumps(body)[:120]}...")
        return {"dry_run": True}
    url = f"{API_URL}/{path.lstrip('/')}"
    r = requests.patch(url, headers={"X-Admin-Service-Token": token, "Content-Type": "application/json"},
                       json=body, timeout=15)
    r.raise_for_status()
    return r.json()


# ─── GH helpers ─────────────────────────────────────────────────────────────
def gh_get_issue(number: int) -> dict:
    """Fetch GH issue title + body via gh CLI."""
    try:
        result = subprocess.run(
            ["gh", "issue", "view", str(number), "--json", "title,body,labels,state,assignees",
             "--repo", REPO],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
    except Exception:
        pass
    return {"title": f"Issue #{number}", "body": "", "labels": [], "state": "open"}


# ─── LLM helpers ─────────────────────────────────────────────────────────────
# Set to True via --no-llm flag to skip LLM generation
_NO_LLM = False


def llm_generate(prompt: str, max_tokens_hint: str = "150 words") -> str:
    """Call claude -p for LLM text generation (non-interactive)."""
    if _NO_LLM:
        return ""
    full_prompt = f"{prompt}\n\nIMPORTANT: Respond with ONLY the requested text. No preamble, no markdown headers. Max {max_tokens_hint}."
    try:
        result = subprocess.run(
            ["claude", "-p", full_prompt],
            capture_output=True, text=True, timeout=90,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
        if result.returncode != 0:
            warn(f"LLM returned exit {result.returncode}: {result.stderr.strip()[:80]}")
    except Exception as e:
        warn(f"LLM generation failed: {e}")
    return ""


def generate_plain_english(issue_title: str, issue_body: str, agent: str) -> str:
    """Generate a 2-3 sentence CEO-readable plain_english for this issue."""
    body_excerpt = issue_body[:600] if issue_body else "(no description)"
    prompt = f"""You are {agent}, an AI agent at NurseBridge, a nursing exam prep startup.
Write a plain_english explanation for this GitHub issue to be read by the CEO/founder on their phone.

RULES (mandatory):
- 2-3 sentences maximum
- Sentence 1: What is this — no jargon, no commit hashes, no file paths
- Sentence 2: Why it matters right now (business or student impact, include a concrete number if available)
- Sentence 3: What's the ask, if any
- FORBIDDEN: TypeScript errors, stack traces, file paths, variable names, PR diffs
- REQUIRED: At least one concrete number or outcome if available

ISSUE TITLE: {issue_title}
ISSUE BODY (excerpt): {body_excerpt}

Write the plain_english now:"""
    return llm_generate(prompt, "3 sentences")


def generate_position_and_reasoning(issue_title: str, issue_body: str, plain_english: str, agent: str) -> dict:
    """Generate agent position + reasoning for the opinion quality gate."""
    body_excerpt = issue_body[:600] if issue_body else "(no description)"
    positions = ["recommend_approval", "needs_discussion", "blocked", "on_track", "escalate"]

    prompt = f"""You are {agent}, an AI engineering agent at NurseBridge.
Review this GitHub issue and decide your position + reasoning for the morning meeting.

ISSUE TITLE: {issue_title}
ISSUE BODY: {body_excerpt}
PLAIN_ENGLISH SUMMARY: {plain_english}

Choose ONE position:
- recommend_approval: ready to ship, just needs founder go-ahead
- needs_discussion: multiple valid options, founder should choose
- blocked: something is in the way, agent needs unblocking
- on_track: no decision needed, just surfacing status
- escalate: urgent, time-sensitive, can't wait

Respond with VALID JSON only — no markdown fences, no commentary:
{{
  "position": "<one of the 5 options>",
  "reasoning": "<3-5 sentences: take a position, name tradeoffs, back with evidence>",
  "suggestions": ["<actionable suggestion 1>", "<actionable suggestion 2>"],
  "why_now": "<one sentence: what happens if this waits another week?>"
}}"""

    raw = llm_generate(prompt, "200 words")

    # Strip markdown fences if present
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else parts[0]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    try:
        data = json.loads(raw)
        pos = data.get("position", "on_track")
        if pos not in positions:
            pos = "on_track"
        return {
            "position": pos,
            "reasoning": data.get("reasoning", f"Issue reviewed: {plain_english}"),
            "suggestions": data.get("suggestions", []),
            "why_now": data.get("why_now", ""),
        }
    except json.JSONDecodeError:
        warn(f"Could not parse LLM position JSON, using defaults. Raw: {raw[:100]}")
        return {
            "position": "on_track",
            "reasoning": plain_english,
            "suggestions": [],
            "why_now": "",
        }


# ─── Logging ─────────────────────────────────────────────────────────────────
def log(msg: str):  print(f"  {msg}")
def section(msg: str): print(f"\n{'─'*60}\n  {msg}\n{'─'*60}")
def ok(msg: str):   print(f"  ✅ {msg}")
def warn(msg: str): print(f"  ⚠️  {msg}", file=sys.stderr)
def fatal(msg: str):
    print(f"  ❌ FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# ─── Stage 4 brake — founder alert on gate failures ──────────────────────────
def _alert_founder_gate_failure(
    token: str,
    agent: str,
    issue_number: str | int,
    title: str,
    attempts: list[str],
) -> None:
    """
    Post a loud Mattermost alert to @dr.rozen when the quality gate rejects an
    agent's opinion N times in a row (N = OPINION_MAX_RETRIES).

    Posts via the orchestrator inbox endpoint (non-blocking; sprint continues).
    """
    attempts_str = "\n".join(f"  • {a}" for a in attempts[:OPINION_MAX_RETRIES])
    message = (
        f"⚠ @dr.rozen — **{agent}** failed quality gate {OPINION_MAX_RETRIES}x "
        f"on issue #{issue_number} ({title[:80]}).\n\n"
        f"Attempts:\n{attempts_str}\n\n"
        f"Proceeding without their opinion on this item."
    )
    try:
        api_post(
            "/api/v1/orchestrator/inbox",
            token,
            {
                "from_user": f"orchestrator:{agent}",
                "message": message,
                "priority": "urgent",
            },
            expected_status=201,
            dry_run=False,
        )
    except Exception as e:
        warn(f"Could not post gate-failure alert to orchestrator inbox: {e}")


# ─── Phase 1 — READ ──────────────────────────────────────────────────────────
def phase1_read(token: str, agent: str, initiative_filter: Optional[str]) -> dict:
    section("PHASE 1 — READ (understand current state)")

    # Load active SIs
    log("Loading active strategic initiatives...")
    si_resp = api_get("/api/v1/initiatives", token, {"status": "active", "limit": 20})
    all_sis = si_resp.get("items", si_resp.get("initiatives", []))
    log(f"Found {len(all_sis)} active SIs total")

    # Filter to agent's DRI SIs
    agent_keywords = AGENT_DRI.get(agent, [])
    if initiative_filter:
        my_sis = [s for s in all_sis if s["initiative_id"] == initiative_filter]
        if not my_sis:
            # Try partial title match
            my_sis = [s for s in all_sis if initiative_filter.lower() in s["title"].lower()]
    else:
        my_sis = [s for s in all_sis if any(kw.lower() in s["title"].lower() for kw in agent_keywords)]

    if not my_sis:
        warn(f"No SIs found for agent '{agent}' (keywords: {agent_keywords}). Will use all SIs.")
        my_sis = all_sis[:5]  # Fallback: top 5

    log(f"Agent '{agent}' owns {len(my_sis)} SIs:")
    for s in my_sis:
        log(f"  [{s['priority']}] {s['title']} — metric: {str(s.get('current_metric','?'))[:60]}")

    # Get full detail (linked issues) for each owned SI
    si_details = []
    for s in my_sis:
        detail = api_get(f"/api/v1/initiatives/{s['initiative_id']}", token)
        links = detail.get("standup_initiative_links", detail.get("links", []))
        issue_numbers = []
        for link in links:
            raw = str(link.get("github_issue", "")).lstrip("#")
            if raw.isdigit():
                issue_numbers.append(int(raw))
        si_details.append({**s, "linked_issues": issue_numbers})
        log(f"  {s['title']}: {len(issue_numbers)} linked issues → {issue_numbers[:8]}")

    # Load pending topics
    log("\nLoading pending topics...")
    topics_resp = api_get("/api/v1/topics/pending", token)
    pending_topics = topics_resp.get("topics", topics_resp.get("items", []))
    log(f"Found {len(pending_topics)} pending topics")
    for t in pending_topics[:3]:
        log(f"  [{t.get('priority','?')}] {t.get('title','?')[:60]}")

    # Check for drift (SIs with no signal in 24h+)
    log("\nChecking for drifting SIs...")
    try:
        drift_resp = api_get("/api/v1/initiatives/signal-status/drift", token)
        # Endpoint returns a list directly
        drifting = drift_resp if isinstance(drift_resp, list) else drift_resp.get("items", drift_resp.get("drifting", []))
        if drifting:
            warn(f"{len(drifting)} SIs drifting (no signal 24h+): {[d.get('title','?')[:30] for d in drifting[:3]]}")
        else:
            ok("No drifting SIs")
    except Exception as e:
        warn(f"Drift check failed (non-fatal): {e}")
        drifting = []

    # Load open entities already tracked
    log("\nLoading open entities...")
    entities_resp = api_get("/api/v1/entities", token, {"status": "open", "limit": 50})
    open_entities = entities_resp.get("items", entities_resp.get("entities", []))
    log(f"Found {len(open_entities)} open entities already in system")

    return {
        "my_sis": si_details,
        "pending_topics": pending_topics,
        "drifting": drifting,
        "open_entities": open_entities,
    }


# ─── Phase 2 — ASSESS ────────────────────────────────────────────────────────
def phase2_assess(token: str, agent: str, phase1: dict) -> list[dict]:
    section("PHASE 2 — ASSESS (form positions on each GH issue)")

    items = []
    open_entity_issues = set()
    for e in phase1["open_entities"]:
        for gi in (e.get("github_issues") or []):
            raw = str(gi).lstrip("#")
            if raw.isdigit():
                open_entity_issues.add(int(raw))

    for si in phase1["my_sis"]:
        log(f"\n→ SI: {si['title']}")
        for issue_num in si["linked_issues"]:
            log(f"  Assessing #{issue_num}...")

            # Check if entity already exists
            entity_check = api_get(f"/api/v1/entities/by-github/{issue_num}", token)
            existing_entity_id = entity_check.get("entity_id") if entity_check.get("entity_id") else None
            if existing_entity_id:
                log(f"    Entity exists: {existing_entity_id[:8]}... — will update")

            # Read GH issue
            gh = gh_get_issue(issue_num)
            if gh.get("state") == "CLOSED":
                log(f"    #{issue_num} is CLOSED — skipping")
                continue

            labels = [l["name"] for l in gh.get("labels", [])]
            title = gh.get("title", f"Issue #{issue_num}")
            body = gh.get("body", "")

            log(f"    [{', '.join(labels[:3])}] {title[:60]}")

            # Generate plain_english via LLM
            log(f"    Generating plain_english...")
            plain_english = generate_plain_english(title, body, agent)
            if not plain_english:
                # Structured fallback: extract first sentence of body as context
                body_first = body.split("\n")[0].strip()[:150] if body else ""
                plain_english = (
                    f"{title[:100]}. "
                    + (f"{body_first} " if body_first and body_first != title else "")
                    + "Needs review this sprint."
                )
            log(f"    → {plain_english[:100]}...")

            # Generate position + reasoning
            log(f"    Generating position + reasoning...")
            assessment = generate_position_and_reasoning(title, body, plain_english, agent)
            log(f"    → position: {assessment['position']}")

            items.append({
                "github_issue": issue_num,
                "initiative": si["title"],
                "initiative_id": si["initiative_id"],
                "title": title,
                "body": body,
                "labels": labels,
                "plain_english": plain_english,
                "position": assessment["position"],
                "reasoning": assessment["reasoning"],
                "suggestions": assessment["suggestions"],
                "why_now": assessment["why_now"],
                "needs_founder": "needs:founder" in labels,
                "existing_entity_id": existing_entity_id,
                "priority": "high" if "p0" in labels or "p1" in labels else "medium",
            })

    log(f"\n→ Assessed {len(items)} open issues across {len(phase1['my_sis'])} SIs")
    return items


# ─── Phase 3 — WRITE ─────────────────────────────────────────────────────────
def phase3_write(token: str, agent: str, phase1: dict, items: list[dict],
                 sprint_id: str, dry_run: bool) -> list[dict]:
    section("PHASE 3 — WRITE (update the system)")

    written_items = []

    # 3a: Update SI metrics
    log("3a. Updating SI metrics...")
    for si in phase1["my_sis"]:
        si_issues = [i for i in items if i["initiative_id"] == si["initiative_id"]]
        if not si_issues:
            continue
        statuses = [i["position"] for i in si_issues]
        metric_update = f"Agent {agent} assessed {len(si_issues)} issues: " + \
                        ", ".join(f"#{i['github_issue']} ({i['position']})" for i in si_issues[:4])
        result = api_patch(f"/api/v1/initiatives/{si['initiative_id']}", token,
                           {"current_metric": metric_update[:200]}, dry_run=dry_run)
        if not dry_run:
            ok(f"Updated SI metric: {si['title'][:40]}")

    # 3b–3d: Create/update entity, file reference, file opinion
    log("\n3b–3d. Creating entities + filing opinions...")
    for item in items:
        gh_num = item["github_issue"]
        log(f"\n  → #{gh_num}: {item['title'][:50]}")

        # 3b: Create or confirm entity
        if item["existing_entity_id"]:
            entity_id = item["existing_entity_id"]
            result = api_patch(f"/api/v1/entities/{entity_id}", token, {
                "plain_english": item["plain_english"],
                "priority": item["priority"],
            }, dry_run=dry_run)
            log(f"    Updated existing entity {entity_id[:8]}...")
        else:
            result = api_post("/api/v1/entities", token, {
                "title": item["title"],
                "plain_english": item["plain_english"],
                "github_issues": [f"#{gh_num}"],
                "owner_agent": agent,
                "priority": item["priority"],
                "status": "open",
            }, expected_status=201, dry_run=dry_run)
            if dry_run:
                entity_id = f"dry-run-{gh_num}"
            elif "_error" in result:
                warn(f"    Entity creation failed: {result['_body'][:80]}")
                entity_id = None
            else:
                entity_id = result.get("entity_id")
                ok(f"    Created entity {str(entity_id)[:8]}...")

        if not entity_id:
            warn(f"    Skipping #{gh_num} — no entity_id")
            continue

        item["entity_id"] = entity_id

        # 3c: File agent reference
        section_name = SECTION_FOR_STATUS.get(item["position"], "working_on")
        ref_result = api_post(f"/api/v1/entities/{entity_id}/references", token, {
            "agent": agent,
            "sprint_id": sprint_id,
            "section": section_name,
            "perspective": item["reasoning"][:300],
        }, expected_status=201, dry_run=dry_run)
        if not dry_run and "_error" not in ref_result:
            ok(f"    Reference filed (section: {section_name})")

        # 3d: File structured opinion (quality-gated, retry on 422)
        log(f"    Filing opinion (position: {item['position']})...")
        opinion_body = {
            "agent": agent,
            "position": item["position"],
            "reasoning": item["reasoning"],
            "evidence": [f"#{gh_num}"],
            "suggestions": item["suggestions"],
            "new_ideas": [],
        }

        accepted = False
        feedback = None
        # Stage 4 brake — track every failed attempt for the DR.ROZEN alert
        # if the agent fails the gate 3x. attempts[i] = "attempt N: <feedback>"
        gate_attempts: list[str] = []
        for attempt in range(1, OPINION_MAX_RETRIES + 1):
            if feedback:
                # Revise reasoning based on quality gate feedback
                log(f"    Revising opinion (attempt {attempt}) based on feedback: {feedback[:60]}...")
                revised = llm_generate(
                    f"""Revise this opinion reasoning to fix the quality gate feedback.
FEEDBACK: {feedback}
ORIGINAL REASONING: {item['reasoning']}
ISSUE: {item['title']}
PLAIN_ENGLISH: {item['plain_english']}
Write ONLY the revised reasoning (3-5 sentences, direct, name tradeoffs and evidence):""",
                    "5 sentences",
                )
                if revised:
                    opinion_body["reasoning"] = revised

            result = api_post(f"/api/v1/agenda-items/{entity_id}/opinions", token,
                               opinion_body, expected_status=201, dry_run=dry_run)

            if dry_run:
                accepted = True
                break
            elif "_error" in result:
                if result["_error"] == 422:
                    body_text = result.get("_body", "")
                    # New Stage 4 shape: detail + gate_decision + retry_allowed at top level
                    # Legacy shape: detail = {feedback, message, ...}
                    try:
                        err_data = json.loads(body_text)
                        detail = err_data.get("detail", {})
                        if isinstance(detail, dict):
                            feedback = (
                                detail.get("detail")
                                or detail.get("feedback")
                                or detail.get("message")
                                or body_text[:80]
                            )
                            retry_allowed = detail.get("retry_allowed", True)
                        else:
                            feedback = str(detail)[:200]
                            retry_allowed = True
                    except Exception:
                        feedback = body_text[:80]
                        retry_allowed = True
                    gate_attempts.append(f"attempt {attempt}: {feedback[:120]}")
                    warn(f"    Opinion rejected (attempt {attempt}/{OPINION_MAX_RETRIES}): {feedback[:60]}")
                    if not retry_allowed:
                        warn(f"    Gate signalled retry_allowed=False — stopping retries")
                        break
                    time.sleep(1)
                else:
                    warn(f"    Opinion error {result['_error']}: {result.get('_body','')[:60]}")
                    break
            else:
                state = result.get("state", "?")
                ok(f"    Opinion accepted (state={state}, id={str(result.get('opinion_id','?'))[:8]}...)")
                accepted = True
                break

        if not accepted:
            warn(f"    ⚠️  #{gh_num} opinion NOT accepted after {OPINION_MAX_RETRIES} attempts")
            item["opinion_accepted"] = False
            # Stage 4 brake — mark gate_failed so run-meeting.ts summary can surface it
            item["gate_failed"] = True
            item["gate_attempts"] = gate_attempts
            # Loud Mattermost alert to @dr.rozen via channel post
            if not dry_run and len(gate_attempts) >= OPINION_MAX_RETRIES:
                try:
                    _alert_founder_gate_failure(
                        token=token,
                        agent=agent,
                        issue_number=gh_num,
                        title=item.get("title", "?"),
                        attempts=gate_attempts,
                    )
                except Exception as e:
                    warn(f"    Founder alert failed: {e}")
        else:
            item["opinion_accepted"] = True
            item["gate_failed"] = False

        written_items.append(item)

    # 3e: Inject topics that need founder attention
    escalated = [i for i in written_items if i["position"] == "escalate"]
    blocked = [i for i in written_items if i["position"] == "blocked"]
    if escalated or blocked:
        log(f"\n3e. Injecting topics for founder attention...")
        if escalated:
            related = [f"#{i['github_issue']}" for i in escalated[:5]]
            topic_result = api_post("/api/v1/topics", token, {
                "title": f"{agent.capitalize()} escalations — {len(escalated)} urgent issues",
                "plain_english": f"{agent} has flagged {len(escalated)} issues as urgent: " +
                                  ", ".join(f"#{i['github_issue']}" for i in escalated[:3]),
                "source": "agent",
                "source_agent": agent,
                "priority": "critical",
                "related_github_issues": related,
            }, expected_status=201, dry_run=dry_run)
            if not dry_run and "_error" not in topic_result:
                ok(f"Injected escalation topic ({len(escalated)} issues)")

    return written_items


# ─── Phase 4 — ORDER ─────────────────────────────────────────────────────────
def phase4_order(items: list[dict]) -> list[dict]:
    section("PHASE 4 — ORDER (set the agenda)")

    POSITION_WEIGHT = {
        "escalate": 0, "blocked": 1, "needs_discussion": 2,
        "recommend_approval": 3, "on_track": 4,
    }
    PRIORITY_WEIGHT = {"high": 0, "medium": 1, "low": 2}

    ordered = sorted(items, key=lambda i: (
        0 if i.get("needs_founder") else 1,
        PRIORITY_WEIGHT.get(i.get("priority", "medium"), 1),
        POSITION_WEIGHT.get(i.get("position", "on_track"), 4),
    ))

    log(f"Ordered {len(ordered)} items:")
    for idx, item in enumerate(ordered, 1):
        nf = "⭐" if item.get("needs_founder") else "  "
        log(f"  {idx}. {nf} [{item['priority']}/{item['position']}] #{item['github_issue']} — {item['title'][:45]}")

    return ordered


# ─── Phase 5A — RENDER: Meeting Deck ─────────────────────────────────────────
def phase5a_deck(token: str, agent: str, items: list[dict], title: str, dry_run: bool) -> dict:
    section("PHASE 5A — RENDER: Meeting Deck (founder 1:1)")

    # Create meeting session
    log(f"Creating meeting session: '{title}'...")
    meeting_result = api_post("/api/v1/meetings", token, {
        "title": title,
        "sprint_id": None,
    }, expected_status=201, dry_run=dry_run)

    if dry_run:
        meeting_id = "dry-run-meeting"
    elif "_error" in meeting_result:
        fatal(f"Failed to create meeting: {meeting_result.get('_body','')[:80]}")
    else:
        meeting_id = meeting_result.get("meeting_id")
    ok(f"Meeting created: {meeting_id}")

    # File items in priority order
    log(f"\nFiling {len(items)} items into meeting deck...")
    filed = 0
    for item in items:
        if not item.get("opinion_accepted", False) and not dry_run:
            warn(f"  Skipping #{item['github_issue']} — opinion not accepted")
            continue

        options = []
        if item["position"] in ("recommend_approval", "needs_discussion"):
            options = [
                {"label": "Approve and ship", "effort": "immediate", "risk": "low", "recommended": True},
                {"label": "Defer to next sprint", "effort": "0", "risk": "slips deadline", "recommended": False},
            ]

        result = api_post(f"/api/v1/meetings/{meeting_id}/items", token, {
            "github_issue": item["github_issue"],
            "initiative": item["initiative"],
            "plain_english": item["plain_english"],
            "agent_position": item["position"],
            "why_now": item.get("why_now", ""),
            "options": options,
            "needs_founder": item.get("needs_founder", False),
            "blocked_issues": [],
        }, expected_status=201, dry_run=dry_run)

        if not dry_run and "_error" not in result:
            filed += 1
            log(f"  ✅ Filed #{item['github_issue']}: {item['title'][:40]}")

    ok(f"Filed {filed}/{len(items)} items")

    # Generate slides
    log("\nGenerating slide specs (LLM)...")
    slides_result = api_post(f"/api/v1/meetings/{meeting_id}/generate-slides", token, {},
                              expected_status=200, dry_run=dry_run)
    if not dry_run:
        generated = slides_result.get("slides_generated", 0)
        ok(f"Generated {generated} slides")
        log(f"\n🎯 Meeting deck ready: {API_URL.replace('a.run.app', 'a.run.app')}")
        log(f"   Meeting ID: {meeting_id}")

    return {"meeting_id": meeting_id, "items_filed": filed}


# ─── Phase 5B — RENDER: Sprint Prep ──────────────────────────────────────────
def phase5b_sprint(token: str, agent: str, items: list[dict], sprint_id: str, dry_run: bool):
    section("PHASE 5B — RENDER: Sprint Prep (team meeting)")

    done_items = [i for i in items if i["position"] in ("recommend_approval", "on_track")]
    working_items = [i for i in items if i["position"] in ("needs_discussion", "blocked", "escalate")]

    # Submit done section
    if done_items:
        log(f"Submitting 'done' section ({len(done_items)} items)...")
        result = api_post(f"/api/v1/sprints/{sprint_id}/prep/done", token, {
            "agent": agent,
            "items": [{
                "github_issue": f"#{i['github_issue']}",
                "plain_english": i["plain_english"],
            } for i in done_items],
        }, expected_status=201, dry_run=dry_run)
        if not dry_run and "_error" not in result:
            ok(f"'done' section submitted ({len(done_items)} items)")

    # Submit working_on section
    if working_items:
        log(f"Submitting 'working_on' section ({len(working_items)} items)...")
        result = api_post(f"/api/v1/sprints/{sprint_id}/prep/working-on", token, {
            "agent": agent,
            "items": [{
                "github_issue": f"#{i['github_issue']}",
                "plain_english": i["plain_english"],
            } for i in working_items],
        }, expected_status=201, dry_run=dry_run)
        if not dry_run and "_error" not in result:
            ok(f"'working_on' section submitted ({len(working_items)} items)")

    # Submit messages section — surfacing blockers and escalations
    blocked = [i for i in items if i["position"] in ("blocked", "escalate")]
    if blocked:
        messages = [
            {
                "to": "founder",
                "message": f"#{i['github_issue']}: {i['plain_english']} WHY NOW: {i.get('why_now','')}"
            }
            for i in blocked[:3]
        ]
        result = api_post(f"/api/v1/sprints/{sprint_id}/prep/messages", token, {
            "agent": agent,
            "messages": messages,
        }, expected_status=201, dry_run=dry_run)
        if not dry_run and "_error" not in result:
            ok(f"'messages' section submitted ({len(messages)} messages)")


# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="5-Phase Meeting Prep Protocol — run before any meeting",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Full deck prep for shani
  python3 agent_meeting_prep.py --agent shani --mode deck --title "Reliability Review 2026-04-17"

  # Sprint prep for rafael
  python3 agent_meeting_prep.py --agent rafael --mode sprint --sprint-id exec-deck-v1-20260414

  # Single initiative (Step 2 of TDD)
  python3 agent_meeting_prep.py --agent rafael --initiative "Retention & Engagement"

  # Dry run (no writes)
  python3 agent_meeting_prep.py --agent dan --dry-run
        """,
    )
    parser.add_argument("--agent", required=True,
                        choices=["shani", "rafael", "itamar", "alex", "dan"],
                        help="Which agent is running prep (determines DRI SI filter)")
    parser.add_argument("--mode", default="deck", choices=["deck", "sprint"],
                        help="Meeting type: 'deck' (founder 1:1) or 'sprint' (team meeting)")
    parser.add_argument("--title", default=None,
                        help="Meeting deck title (deck mode). Defaults to '<Agent> Prep — <date>'")
    parser.add_argument("--sprint-id", default=None,
                        help="Sprint ID for sprint mode (e.g. exec-deck-v1-20260414)")
    parser.add_argument("--initiative", default=None,
                        help="Filter to one initiative by ID or partial title (for Step 2 TDD)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Run all phases but make no write API calls")
    parser.add_argument("--no-llm", action="store_true",
                        help="Skip LLM generation, use structured fallbacks (fast smoke-test)")
    args = parser.parse_args()

    if args.mode == "sprint" and not args.sprint_id and not args.dry_run:
        fatal("--sprint-id is required for --mode sprint")

    if args.title is None:
        from datetime import date
        args.title = f"{args.agent.capitalize()} Prep — {date.today().isoformat()}"

    sprint_id = args.sprint_id or "exec-deck-v1-20260414"

    if args.no_llm:
        global _NO_LLM
        _NO_LLM = True
        print("\n🟡 NO-LLM MODE — using structured fallbacks (smoke-test only)\n")

    if args.dry_run:
        print("\n🔴 DRY RUN MODE — no write calls will be made\n")

    print(f"\n{'='*60}")
    print(f"  Agent Meeting Prep Protocol")
    print(f"  Agent: {args.agent}  |  Mode: {args.mode}  |  {'DRY RUN' if args.dry_run else 'LIVE'}")
    print(f"{'='*60}")

    # Get token
    log("Fetching API token...")
    token = get_api_token()
    ok("Token acquired")

    # Phase 1 — Read
    phase1 = phase1_read(token, args.agent, args.initiative)

    # Phase 2 — Assess
    items = phase2_assess(token, args.agent, phase1)

    if not items:
        warn("No open issues found to prep. Nothing to write. Exiting.")
        sys.exit(0)

    # Phase 3 — Write
    written_items = phase3_write(token, args.agent, phase1, items, sprint_id, args.dry_run)

    # Phase 4 — Order
    ordered_items = phase4_order(written_items)

    # Phase 5 — Render
    if args.mode == "deck":
        phase5a_deck(token, args.agent, ordered_items, args.title, args.dry_run)
    else:
        phase5b_sprint(token, args.agent, ordered_items, sprint_id, args.dry_run)

    # Summary
    section("PREP COMPLETE")
    accepted = sum(1 for i in written_items if i.get("opinion_accepted", False))
    rejected = len(written_items) - accepted
    ok(f"{accepted} issues prepped and opinions accepted")
    if rejected > 0:
        warn(f"{rejected} opinions could not be accepted after {OPINION_MAX_RETRIES} retries")

    if rejected > 0:
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
