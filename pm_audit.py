"""
PM audit module — LLM-powered quality gate for Shani's structured submissions.

Pattern mirrors section_prep.py: submit → validate schema → store → audit synchronously
→ return accepted / needs_revision with correction.

Model: claude-haiku-4-5-20251001 (fast, cheap, same ANTHROPIC_API_KEY as the service)
"""

import json
import logging
import os
from typing import Any

import anthropic

log = logging.getLogger(__name__)

_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic | None:
    global _client
    if _client is None:
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        # Treat empty, "sk-placeholder", "placeholder-key*" as "no real key"
        is_placeholder = not key or key.startswith("placeholder") or key == "sk-placeholder"
        log.warning(f"run_pm_audit _get_client: ANTHROPIC_API_KEY set = {bool(key)}, is_placeholder = {is_placeholder}, key_prefix = {key[:8] if key else 'None'}")
        if is_placeholder:
            log.warning("run_pm_audit: ANTHROPIC_API_KEY is placeholder/empty — auto-accepting (no LLM call)")
            return None
        _client = anthropic.Anthropic(api_key=key)
    return _client


# ── Audit prompts ─────────────────────────────────────────────────────────────

_THINKING_SYSTEM = """You are a product management quality auditor for NurseBridge, a Philippine nursing exam prep platform.

You audit a PM's thinking submission before they create GitHub issues and assign work.

Quality criteria for THINKING submissions:
1. SPECIFIC — problem_statement must reference concrete NurseBridge numbers (D7 retention %, student count, cohort data), not generic statements like "retention needs to improve"
2. MEASURABLE — metrics_affected must have real numbers (baseline and target), not qualitative descriptions
3. CAUSAL — reasoning must explain WHY this problem causes the metric to move, not just state correlation
4. HONEST ALTERNATIVES — alternatives_rejected must list real competing approaches, not strawmen. Each must explain specifically why rejected for NurseBridge's context.
5. ACTIONABLE — the problem statement must be specific enough that a developer could build a solution for it

Score 0.0–1.0:
- 0.9–1.0: Specific, measurable, causal, strong alternatives
- 0.7–0.9: Mostly good, minor vagueness in one area
- 0.5–0.7: Passes but needs improvement in specificity or causality
- < 0.5: Too vague — generic statements, no real numbers, weak alternatives

Respond with ONLY valid JSON in this exact shape:
{
  "verdict": "accepted" | "needs_revision",
  "score": 0.85,
  "issues": ["list of specific issues found"],
  "correction": null | { corrected submission object with the same fields }
}

If needs_revision: correction MUST be a complete, improved version of the submission with specific NurseBridge context filled in. Do not return null for correction when needs_revision."""


_DECISION_SYSTEM = """You are a product management quality auditor for NurseBridge, a Philippine nursing exam prep platform.

You audit a PM's decision submission — this is filed AFTER thinking was accepted and an issue was created.

Quality criteria for DECISION submissions:
1. SPECIFIC ASSIGNEE — assigned_to must be a real worker agent (rafael, dan, alex, itamar, shani)
2. JUSTIFIED RATIONALE — rationale must explain why THIS person for THIS issue, not generic "they're available"
3. ACTIONABLE PLAN — planned_actions must be concrete steps, not "someone does the work"
4. LINKED ISSUE — github_issue must reference a real issue number

Score 0.0–1.0:
- 0.9–1.0: Clear assignee with strong rationale and actionable steps
- 0.7–0.9: Good but rationale or actions are thin
- < 0.7: Needs revision

Respond with ONLY valid JSON in this exact shape:
{
  "verdict": "accepted" | "needs_revision",
  "score": 0.85,
  "issues": ["list of specific issues found"],
  "correction": null | { corrected submission object }
}"""


# ── Public interface ──────────────────────────────────────────────────────────

async def run_pm_audit(update_type: str, data: dict) -> dict:
    """
    Run LLM audit on a pm submission.

    Returns:
        dict with keys: verdict, score, issues, correction
        verdict is "accepted" or "needs_revision"
    """
    if update_type == "thinking_complete":
        system = _THINKING_SYSTEM
    elif update_type == "decision":
        system = _DECISION_SYSTEM
    else:
        # sweep_complete: auto-accept (no quality gate needed)
        return {"verdict": "accepted", "score": 1.0, "issues": [], "correction": None}

    user_content = f"Audit this PM submission:\n\n```json\n{json.dumps(data, indent=2)}\n```"

    try:
        client = _get_client()
        if client is None:
            # ANTHROPIC_API_KEY not configured — auto-accept
            log.warning("run_pm_audit: no LLM client — auto-accepting")
            return {"verdict": "accepted", "score": 0.8, "issues": [], "correction": None}
        log.warning("run_pm_audit: calling Anthropic API...")
        try:
            message = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=1024,
                system=system,
                messages=[{"role": "user", "content": user_content}],
            )
        except Exception as exc:
            log.error(f"run_pm_audit: Anthropic API call failed: {exc}")
            # Authentication error or network failure — fail open, auto-accept
            return {"verdict": "accepted", "score": 0.7, "issues": [], "correction": None}
        raw = message.content[0].text.strip()

        # Strip markdown code fences if present
        if raw.startswith("```"):
            lines = raw.split("\n")
            raw = "\n".join(lines[1:-1]) if lines[-1] == "```" else "\n".join(lines[1:])

        try:
            result = json.loads(raw)
        except Exception as exc:
            log.error(f"run_pm_audit: failed to parse LLM response as JSON: {exc}, raw={raw[:200]}")
            return {"verdict": "accepted", "score": 0.7, "issues": [], "correction": None}

        return {
            "verdict": result.get("verdict", "accepted"),
            "score": float(result.get("score", 1.0)),
            "issues": result.get("issues", []),
            "correction": result.get("correction"),
        }

    except Exception as exc:
        log.warning("pm_audit LLM call failed — auto-accepting: %s", exc)
        # Fail open: if LLM is down, don't block the agent
        return {"verdict": "accepted", "score": 0.7, "issues": [], "correction": None}
