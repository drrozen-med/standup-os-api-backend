"""
Opinion Quality Gate — validates agenda opinions using Gemini Flash.

Each opinion is checked for:
1. Relevance — does it address the actual agenda item?
2. Coherence — is reasoning clear and specific?
3. Evidence quality — does evidence actually support the claim?
4. Conditional completeness — if conditional, are conditions spelled out?

Returns approved or rejected with specific, actionable feedback.
"""

import logging
from typing import Optional

from shared.handlers.llm.gemini_provider import GeminiProvider

logger = logging.getLogger(__name__)

GEMINI_MODEL = "gemini-2.0-flash"
SYSTEM_PROMPT = """You are a strict VP-level quality auditor for a meeting preparation system.

You evaluate opinions on agenda items. Your job is to ensure every opinion is:
1. ON-TOPIC — directly addresses the agenda item
2. SPECIFIC — reasoning is concrete, not vague ("looks good" is not a reason)
3. EVIDENCE-BACKED — evidence actually supports the claim, not just listed
4. COMPLETE — if position is "conditional", the exact conditions are spelled out

Quality bar: founder-level thinking. No fluff. No vague praise. No hand-waving.

Respond ONLY with a JSON object matching this schema:
{
  "decision": "approved" | "rejected",
  "feedback": "specific reason for rejection, or empty string if approved"
}

Feedback must name the exact problem and how to fix it. Examples:
- "Reasoning is vague: 'looks good' is not a reason. State what specifically is good and why."
- "Off-topic: the agenda item is about auth regression on iOS, your opinion is about marketing copy."
- "Conditional position but no conditions spelled out. What would change your mind?"
- "Evidence #860 does not support the claim. #860 is about retention, not auth. Either find relevant evidence or drop it."

You must respond with valid JSON only. No markdown, no explanation outside the JSON."""


def build_validation_prompt(
    position: str,
    reasoning: str,
    evidence: list[str],
    conditions: Optional[str],
    suggestions: list[str],
    new_ideas: list[str],
    agenda_title: str,
    agenda_plain_english: str,
) -> str:
    evidence_str = "\n".join(f"- {e}" for e in evidence) if evidence else "(none)"
    suggestions_str = "\n".join(f"- {s}" for s in suggestions) if suggestions else "(none)"
    new_ideas_str = "\n".join(f"- {n}" for n in new_ideas) if new_ideas else "(none)"

    return f"""Evaluate this opinion for an upcoming meeting.

AGENDA ITEM: {agenda_title}
AGENDA DESCRIPTION: {agenda_plain_english}

OPINION TO EVALUATE:
- Position: {position}
- Reasoning: {reasoning}
- Evidence: {evidence_str}
- Conditions: {conditions or '(none — not conditional)'}
- Suggestions: {suggestions_str}
- New Ideas: {new_ideas_str}

Respond with your decision and feedback as JSON."""


async def validate_opinion(
    position: str,
    reasoning: str,
    evidence: list[str],
    conditions: Optional[str],
    suggestions: list[str],
    new_ideas: list[str],
    agenda_title: str,
    agenda_plain_english: str,
) -> tuple[str, str]:
    """
    Validate an opinion submission.

    Returns (decision: "approved" | "rejected", feedback: str)
    """
    provider = GeminiProvider(model=GEMINI_MODEL)

    prompt = build_validation_prompt(
        position=position,
        reasoning=reasoning,
        evidence=evidence,
        conditions=conditions,
        suggestions=suggestions,
        new_ideas=new_ideas,
        agenda_title=agenda_title,
        agenda_plain_english=agenda_plain_english,
    )

    response = await provider.generate_async(
        prompt,
        system_prompt=SYSTEM_PROMPT,
        max_tokens=256,
        temperature=0.1,
        response_mime_type="application/json",
        response_schema={
            "type": "object",
            "properties": {
                "decision": {"type": "string", "enum": ["approved", "rejected"]},
                "feedback": {"type": "string"},
            },
            "required": ["decision", "feedback"],
        },
        timeout_seconds=15.0,
    )

    if not response.success:
        logger.error(f"Quality gate LLM call failed: {response.error}")
        return "rejected", f"Quality gate unavailable: {response.error}"  # Fail closed

    parsed = response.parsed_json
    if not parsed:
        logger.warning(f"Quality gate returned non-JSON: {response.text}")
        return "rejected", "Quality gate returned malformed response"

    decision = parsed.get("decision", "approved")
    feedback = parsed.get("feedback", "")

    logger.info(f"Quality gate: {decision} | feedback: {feedback[:80] if feedback else '(none)'}")

    return decision, feedback
