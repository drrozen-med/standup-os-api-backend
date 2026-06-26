"""Robust JSON extraction utilities for LLM responses.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from .pydantic_compat import model_to_dict, model_validate

logger = logging.getLogger(__name__)


class RobustJSONValidator:
    """Attempt to recover JSON objects from LLM responses using several strategies.
    """

    def __init__(self) -> None:
        self.extraction_strategies = [
            self._extract_from_markdown_json,
            self._extract_from_generic_code_block,
            self._extract_from_plain_text,
            self._extract_with_regex,
            self._extract_with_brace_matching,
        ]

    def extract_and_validate_json(
        self,
        response_text: str,
        schema_model: type[BaseModel] | None = None,
    ) -> tuple[bool, dict[str, Any], list[str]]:
        response_text = response_text.strip()
        errors: list[str] = []

        for idx, strategy in enumerate(self.extraction_strategies, start=1):
            try:
                logger.debug("Trying extraction strategy %s: %s", idx, strategy.__name__)
                candidate = strategy(response_text)
                if not candidate:
                    errors.append(f"Strategy {idx} found no JSON content")
                    continue

                try:
                    parsed = json.loads(candidate)
                except json.JSONDecodeError as exc:
                    errors.append(f"Strategy {idx} JSON parsing failed: {exc}")
                    continue

                if schema_model:
                    try:
                        validated = model_validate(schema_model, parsed)
                        return True, model_to_dict(validated), errors
                    except ValidationError as exc:
                        errors.append(f"Schema validation failed: {exc}")
                        return True, parsed, errors

                return True, parsed, errors

            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"Strategy {idx} failed: {exc}")

        return False, {}, errors + ["All extraction strategies failed"]

    def _extract_from_markdown_json(self, text: str) -> str | None:
        pattern = r"```json\s*\n(.*?)\n```"
        matches = re.findall(pattern, text, re.DOTALL | re.IGNORECASE)
        if matches:
            return matches[0].strip()
        return None

    def _extract_from_generic_code_block(self, text: str) -> str | None:
        pattern = r"```\s*\n?(.*?)\n?```"
        matches = re.findall(pattern, text, re.DOTALL)
        for match in matches:
            candidate = match.strip()
            if candidate.startswith("{") and candidate.endswith("}"):
                return candidate
        return None

    def _extract_from_plain_text(self, text: str) -> str | None:
        text = text.strip()
        if text.startswith("{") and text.endswith("}"):
            return text
        return None

    def _extract_with_regex(self, text: str) -> str | None:
        pattern = r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
        matches = re.findall(pattern, text, re.DOTALL)
        if matches:
            return max(matches, key=len)
        return None

    def _extract_with_brace_matching(self, text: str) -> str | None:
        text = text.strip()
        if "{" not in text:
            return None
        brace_count = 0
        start_idx = -1
        for idx, char in enumerate(text):
            if char == "{":
                if start_idx == -1:
                    start_idx = idx
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0 and start_idx != -1:
                    return text[start_idx : idx + 1]
        return None


__all__ = ["RobustJSONValidator"]

