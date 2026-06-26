"""
JSON repair utilities for handling LLM output that may contain invalid JSON.

LLMs sometimes generate JSON with:
- Invalid escape sequences (e.g., \' which is not valid in JSON)
- Trailing commas
- Markdown code fences
- Unicode quote characters
"""
import json
import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def strip_markdown_fences(text: str) -> str:
    """Remove common markdown code fences (``` / ```json) around JSON."""
    t = (text or "").strip()
    if t.startswith("```json"):
        t = t[7:]
    if t.startswith("```"):
        t = t[3:]
    if t.endswith("```"):
        t = t[:-3]
    return t.strip()


def extract_json_object(text: str) -> str:
    """
    Best-effort extraction of the first top-level JSON object from an LLM response.
    This is intentionally simple (no full parser) but handles common LLM output patterns.
    """
    t = strip_markdown_fences(text)
    first = t.find("{")
    if first < 0:
        return t
    
    # Find matching closing brace (simple balanced brace counter)
    depth = 0
    for i in range(first, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                return t[first:i+1]
    
    # If we didn't find a match, return from first brace to end
    return t[first:]


def repair_json(text: str) -> str:
    """
    Repair common JSON issues in LLM output.
    
    Handles:
    - Invalid escape sequences (\' -> ')
    - Unicode quote characters ("smart quotes" -> regular quotes)
    - Trailing commas before closing braces/brackets
    """
    # Extract JSON object first
    candidate = extract_json_object(text)
    
    # Normalize Unicode quote issues
    candidate = candidate.replace(""", '"').replace(""", '"').replace("'", "'")
    
    # Gemini sometimes emits invalid JSON escape sequences for apostrophes: \'
    # JSON does NOT allow \' (only \", \\, \/, \b, \f, \n, \r, \t, \uXXXX).
    candidate = candidate.replace("\\'", "'")
    
    # Remove trailing commas (common LLM bug)
    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
    
    return candidate


def safe_parse_json(response_text: str, logger_context: Optional[dict] = None) -> dict:
    """
    Parse LLM output into JSON with basic repair/extraction for production robustness.
    
    Args:
        response_text: Raw text response from LLM
        logger_context: Optional dict with logging context (e.g., request_id)
        
    Returns:
        Parsed JSON as dict
        
    Raises:
        ValueError: If JSON cannot be parsed after repair attempts
    """
    raw = response_text or ""
    candidate = repair_json(raw)
    
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as e:
        # Log the failure with context
        logger.error(
            f"Failed to parse LLM JSON "
            f"(req={logger_context.get('client_request_id') if logger_context else 'unknown'}, "
            f"raw_preview={raw[:300]!r}, candidate_preview={candidate[:300]!r})",
            extra={
                **(logger_context or {}),
                "stage": "llm_json_parse_failed",
                "error": str(e),
                "error_type": type(e).__name__,
            },
        )
        raise ValueError(f"Invalid JSON from LLM: {e}")

