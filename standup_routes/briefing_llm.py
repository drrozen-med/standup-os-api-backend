# standup_routes/briefing_llm.py
"""
LLM-powered overnight briefing generator — SINGLE CALL architecture.

Instead of 15+ individual LLM calls, sends ONE call with:
  1. System prompt from prompts/briefing_system_prompt.md
  2. All raw data formatted as readable context
  3. A JSON mold to fill
  4. A golden example showing the expected quality
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional
import httpx
import asyncio

logger = logging.getLogger("standup.briefing_llm")

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load_system_prompt() -> str:
    path = _PROMPTS_DIR / "briefing_system_prompt.md"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "You write morning briefings for a startup founder. Plain English only."


def _load_golden_example() -> str:
    path = _PROMPTS_DIR / "briefing_golden_example.json"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "{}"


def get_gemini_provider():
    try:
        from shared.handlers.llm.gemini_provider import GeminiProvider
        api_key = os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip()
        if not api_key:
            return None
        return GeminiProvider(api_key=api_key, model="gemini-2.0-flash")
    except ImportError:
        return None


JSON_MOLD = """{
  "north_star": {
    "tts_summary": "<1-3 spoken sentences covering ALL metrics with actual numbers>"
  },
  "agents": [
    {
      "name": "<lowercase first name>",
      "role": "<role>",
      "thinking_cycles": 0,
      "decisions_made": 0,
      "tts_intro": "<1-2 spoken sentences: what this agent focused on>",
      "items": [
        {
          "title": "<3-5 word title>",
          "plain_english": "<10-14 word newspaper subtitle on business impact>",
          "tts_text": "<2-3 spoken sentences: what, why it matters, what next>",
          "extended_tts_text": "<5-8 spoken sentences: deeper context, root causes, related issues, consequences of inaction>",
          "github_issues": ["#1234"],
          "type": "thinking"
        }
      ]
    }
  ],
  "founder_inbox": [
    {
      "id": 0,
      "github_issue": "#0",
      "title": "<title>",
      "plain_english": "<1 sentence: what needs deciding>",
      "options": ["A. <specific choice>", "B. <alternative>", "C. <optional third>"],
      "priority": "normal",
      "category": "decision",
      "blocked_agents": ["name"],
      "days_waiting": 0
    }
  ],
  "agent_health": {
    "total_incidents": 0,
    "tts_summary": "<1-2 spoken sentences>"
  }
}"""


def _safe_json_to_text(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, dict):
        return "; ".join(f"{k}: {_safe_json_to_text(v)}" for k, v in raw.items())
    if isinstance(raw, list):
        return "; ".join(_safe_json_to_text(v) for v in raw)
    if isinstance(raw, str):
        s = raw.strip()
        if s and s[0] in ('{', '['):
            try:
                return _safe_json_to_text(json.loads(s))
            except Exception:
                pass
        return raw
    return str(raw)


def format_raw_data_for_llm(
    goals: list[dict],
    updates_by_agent: dict[str, list[dict]],
    queue_items: list[dict],
    incidents: list[dict],
) -> str:
    sections = []

    sections.append("## NORTH STAR METRICS")
    for g in (goals or []):
        cur = float(g.get("current_value", 0) or 0)
        tgt = float(g.get("target_value", 1) or 1)
        unit = g.get("unit", "")
        name = g.get("goal_name") or g.get("metric_name", "Unknown")
        if unit == "%" and abs(cur) <= 1.5 and abs(tgt) <= 1.5:
            cur, tgt = cur * 100, tgt * 100
        sections.append(f"- {name}: {cur:.1f} {unit} (target: {tgt:.1f} {unit})")

    role_map = {
        "shani": "Product Manager", "itamar": "VP R&D",
        "rafael": "Business Development", "alex": "Engineering", "dan": "Architecture",
    }
    for agent in sorted(updates_by_agent):
        updates = updates_by_agent[agent]
        tc = sum(1 for u in updates if u.get("update_type") == "thinking_complete")
        dc = sum(1 for u in updates if u.get("update_type") == "decision")
        sections.append(f"\n## AGENT: {agent.upper()} ({role_map.get(agent, 'Agent')})")
        sections.append(f"Thinking cycles: {tc}, Decisions: {dc}")
        for i, u in enumerate(updates[:8]):
            sections.append(f"\n### Item {i+1} ({u.get('update_type', '?')})")
            sections.append(f"Focus: {(u.get('problem_statement') or 'N/A')[:200]}")
            for fld, lbl in [("decisions_raw", "Reasoning"), ("planned_actions_raw", "Planned")]:
                v = u.get(fld)
                if v:
                    sections.append(f"{lbl}: {_safe_json_to_text(v)[:400]}")
            gh = u.get("github_issues")
            if gh:
                if isinstance(gh, str):
                    try: gh = json.loads(gh)
                    except Exception: pass
                sections.append(f"GitHub: {gh}")

    sections.append("\n## FOUNDER DECISION QUEUE")
    for item in (queue_items or [])[:10]:
        pe = item.get("plain_english", "") or ""
        first_line = next(
            (ln.strip().lstrip("#- ") for ln in pe.splitlines()
             if ln.strip() and not ln.strip().startswith("#") and len(ln.strip()) > 5),
            pe[:150],
        )
        sections.append(
            f"- [ID:{item.get('id')}] [{item.get('priority','normal').upper()}] "
            f"{item.get('title','?')} ({item.get('github_issue','')}) — "
            f"cat: {item.get('category','decision')}, "
            f"blocking: {item.get('blocked_agents') or []}, "
            f"waiting {float(item.get('days_waiting',0) or 0):.1f}d\n"
            f"  Context: {first_line[:150]}"
        )
    if not queue_items:
        sections.append("- None")

    sections.append("\n## AGENT HEALTH")
    if incidents:
        by_a = {}
        for inc in incidents:
            a = inc.get("agent_name", "?")
            by_a[a] = by_a.get(a, 0) + 1
        for a, c in sorted(by_a.items()):
            sections.append(f"- {a}: {c} incident(s)")
    else:
        sections.append("- Zero incidents")

    return "\n".join(sections)


async def generate_full_briefing_via_llm(
    goals: list[dict],
    updates_by_agent: dict[str, list[dict]],
    queue_items: list[dict],
    incidents: list[dict],
) -> Optional[dict]:
    """ONE LLM call -> complete briefing JSON."""
    provider = get_gemini_provider()
    if not provider:
        return None

    system_prompt = _load_system_prompt()
    golden_example = _load_golden_example()
    raw_data = format_raw_data_for_llm(goals, updates_by_agent, queue_items, incidents)

    user_prompt = f"""Convert overnight data into a bicycle briefing JSON.

--- RAW DATA ---
{raw_data}
--- END ---

Fill the mold below. Replace placeholders with real content.

RULES:
- tts_summary, tts_intro, tts_text, plain_english = SPOKEN ENGLISH. Never JSON or status codes.
- founder_inbox.options = array of "A. ...", "B. ..." strings. Specific choices with numbers.
- Omit agents with zero activity. Omit queue items that are just monitoring stubs.
- Match the golden example's tone and quality.

--- MOLD ---
{JSON_MOLD}

--- GOLDEN EXAMPLE ---
{golden_example}

Output ONLY the JSON. No fences. No commentary."""

    try:
        response = await provider.generate_async(
            prompt=user_prompt,
            system_prompt=system_prompt,
            max_tokens=4000,
            temperature=0.4,
            timeout_seconds=30.0,
        )
        if not response.success:
            logger.warning("LLM failed: %s", response.error)
            return None

        raw = response.text.strip()
        if raw.startswith("```"):
            raw = "\n".join(ln for ln in raw.splitlines() if not ln.strip().startswith("```")).strip()
        return json.loads(raw)

    except json.JSONDecodeError as e:
        logger.error("Bad JSON from LLM: %s", e)
        return None
    except Exception as e:
        logger.error("LLM error: %s", e, exc_info=True)
        return None


# ── Fallbacks (when LLM unavailable) ───────────────────────────────────────

async def enhance_metric_summary(m: dict) -> str:
    _S = {"on_track": "on track", "at_risk": "falling behind", "off_track": "far below target"}
    return f"{m.get('name','?')} is at {m.get('current',0):.0f} {m.get('unit','')} — {_S.get(m.get('status',''),'unknown')}."

async def enhance_agent_intro(name: str, cycles: int, decisions: int) -> str:
    s = f"{name.capitalize()} ran {cycles} cycle{'s' if cycles!=1 else ''}"
    return (s + f", {decisions} decision{'s' if decisions!=1 else ''}." if decisions else s + ".")

async def enhance_item_narration(d: dict) -> tuple[str, str, str]:
    t = (d.get('title') or 'Issue')[:100]
    return t + ".", t + ".", t + "."

async def enhance_health_summary(d: dict) -> str:
    return "All clean." if d.get("total", 0) == 0 else f"{d['total']} incident(s)."

async def enhance_founder_inbox_item(d: dict) -> str:
    return ""


# ── Per-item narration via Z.AI (primary) then OpenRouter (fallback) ──────────

async def call_zai(prompt: str, max_tokens: int = 500) -> str:
    """Call Z.AI (Zhipu GLM) API — cheaper, primary provider for per-item narration."""
    api_key = os.getenv("Z_AI_CICYCLE_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Z_AI_CICYCLE_API_KEY not set in environment")

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": "glm-4-flash",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0.3,
            },
        )
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            raise Exception(f"Z.AI API error: {data['error']}")
        return data["choices"][0]["message"]["content"]


async def call_openrouter(prompt: str, max_tokens: int = 500) -> str:
    """
    Call OpenRouter API with Gemini 2.0 Flash for fast, cheap per-item narration.

    Args:
        prompt: User prompt for narration
        max_tokens: Max tokens in response

    Returns:
        Raw response text from model

    Raises:
        Exception: If API call fails or times out
    """
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise ValueError("OPENROUTER_API_KEY not set in environment")

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://nursebridge.app",
                "X-Title": "NurseBridge StandupOS",
            },
            json={
                "model": "google/gemini-2.0-flash-001",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0.3,
            },
        )
        response.raise_for_status()
        data = response.json()

        if "error" in data:
            raise Exception(f"OpenRouter API error: {data['error']}")

        return data["choices"][0]["message"]["content"]


async def narrate_single_item(item_data: dict) -> dict:
    """
    Narrate a single PM update into structured briefing item.

    Takes raw pm_update data and returns narration:
    - title: 3-5 word issue title
    - plain_english: 10-14 word subtitle with business impact
    - tts_text: 2-3 spoken sentences (what + why matters + next)
    - extended_tts_text: 5-8 spoken sentences (deeper context, root causes, consequences)

    Falls back to simple extraction if LLM fails.

    Args:
        item_data: Dict with 'problem_statement', 'decisions_raw', 'planned_actions_raw', 'update_type'

    Returns:
        Dict with 'title', 'plain_english', 'tts_text', 'extended_tts_text' keys
    """
    problem = (item_data.get("problem_statement") or "Issue")[:100]
    decisions = _safe_json_to_text(item_data.get("decisions_raw") or "")[:300]
    planned = _safe_json_to_text(item_data.get("planned_actions_raw") or "")[:300]
    update_type = item_data.get("update_type", "observation")

    prompt = f"""You are writing a spoken briefing for a startup founder on a bicycle.
Convert this agent work item into spoken English. Output ONLY 4 lines of plain text.

Raw data:
Focus: {problem}
Type: {update_type}
Reasoning: {decisions}
Planned: {planned}

Output exactly 4 lines (no numbering, no markdown):
Line 1: title (3-5 words)
Line 2: plain_english (10-14 words, newspaper subtitle on business impact)
Line 3: tts_text (2-3 spoken sentences: what, why it matters, what next)
Line 4: extended_tts_text (5-8 spoken sentences with root causes and consequences)"""

    # Try Z.AI first (cheaper), fall back to OpenRouter
    response = None
    for call_fn in (call_zai, call_openrouter):
        try:
            response = await call_fn(prompt, max_tokens=500)
            break
        except Exception as e:
            logger.debug("%s failed for item narration: %s", call_fn.__name__, e)

    try:
        lines = [ln.strip() for ln in (response or "").strip().split('\n') if ln.strip()]

        if len(lines) >= 4:
            return {
                "title": lines[0][:100],
                "plain_english": lines[1][:120],
                "tts_text": lines[2],
                "extended_tts_text": lines[3],
            }
        elif len(lines) >= 2:
            # Partial response — use what we have
            return {
                "title": lines[0][:100] if len(lines) > 0 else problem,
                "plain_english": lines[1][:120] if len(lines) > 1 else problem,
                "tts_text": lines[2] if len(lines) > 2 else lines[1] if len(lines) > 1 else problem,
                "extended_tts_text": lines[3] if len(lines) > 3 else (lines[2] if len(lines) > 2 else lines[1] if len(lines) > 1 else problem),
            }
    except Exception as e:
        logger.debug("OpenRouter call failed for item narration: %s", e)

    # Fallback: return simple extraction from raw data
    return {
        "title": problem[:50],
        "plain_english": problem[:120],
        "tts_text": problem,
        "extended_tts_text": problem,
    }
