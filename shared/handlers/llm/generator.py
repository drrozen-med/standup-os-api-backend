"""HTTP-based OpenRouter generator that enforces JSON schemas via Pydantic.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from .json_validator import RobustJSONValidator
from .pydantic_compat import model_to_dict, model_validate

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class GenerationResult:
    """Result of an LLM generation attempt."""
    success: bool
    response: dict[str, Any] | None
    raw_text: str | None
    model_used: str
    cost_cents: int
    duration_ms: int
    error: str | None = None
    metadata: dict[str, Any] | None = None  # Additional metadata (attempts, retries, etc.)


class LangChainOpenRouterGenerator:
    """Generate structured JSON payloads by calling the OpenRouter chat completions API.
    """

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://openrouter.ai/api/v1",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.json_validator = RobustJSONValidator()

    def generate(
        self,
        prompt: str,
        *,
        model: str,
        schema_model: type[BaseModel],
        temperature: float = 0.2,
        max_tokens: int = 2500,  # Reduced to fit OpenRouter credit limits (leaves room for prompt)
        max_retries: int = 5,
        initial_delay: float = 10.0,
        system_prompt: str | None = None,
    ) -> GenerationResult:
        if not self.api_key:
            raise ValueError(
                "OPENROUTER_API_KEY not configured. "
                "Set OPENROUTER_API_KEY environment variable or pass api_key to constructor."
            )

        if hasattr(schema_model, "model_json_schema"):
            schema_source = schema_model.model_json_schema()  # type: ignore[attr-defined]
        else:
            schema_source = schema_model.schema()
        schema_description = json.dumps(schema_source, indent=2)

        # Use provided system prompt or default
        if system_prompt is None:
            # Check if prompt already contains phase-specific instructions (from rozett_llm_handler)
            # If so, don't add a conflicting system prompt
            if "You are a Senior Software Architect" in prompt or "You are a Senior Technical Reviewer" in prompt:
                # Prompt has phase-specific system prompt, use a minimal one
                system_prompt = (
                    "Return ONLY valid JSON matching the requested schema. "
                    "No markdown code blocks, no explanations."
                )
            else:
                # Default system prompt for backwards compatibility
                system_prompt = (
                    "You are an expert exam content developer. "
                    "Always return valid JSON that satisfies the requested schema. "
                    "Never include markdown fences or extra commentary."
                )

        user_prompt = (
            f"{prompt}\n\n"
            "Return a single JSON object that conforms to the following JSON schema:\n"
            f"{schema_description}\n"
            "Ensure every required field is present."
        )

        request_payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "include_reasoning": True,  # Capture reasoning tokens if available
            # Request usage statistics (including cost) from OpenRouter
            "usage": {"include": True}, 
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        start = time.time()
        raw_text: str | None = None
        last_error: Exception | None = None

        # Retry logic with exponential backoff for rate limiting
        for attempt in range(max_retries):
            try:
                with httpx.Client(timeout=float(os.getenv("CONTENT_GEN_HTTP_TIMEOUT", "300"))) as client:  # type: ignore[arg-type]
                    response = client.post(
                        f"{self.base_url.rstrip('/')}/chat/completions",
                        headers=headers,
                        json=request_payload,
                    )
                duration_ms = int((time.time() - start) * 1000)
                response.raise_for_status()
                payload = response.json()
                choices = payload.get("choices") or []
                if not choices:
                    raise ValueError(
                        f"No choices returned from OpenRouter (status: {response.status_code})"
                    )
                raw_text = choices[0].get("message", {}).get("content", "")
                
                # Extract cost if available (OpenRouter specific)
                # Response format: "usage": { ..., "total_cost": 0.00123 }
                usage_data = payload.get("usage", {})
                # OpenRouter returns total_cost in dollars, we convert to cents for consistency
                cost_usd = usage_data.get("total_cost", 0)
                # Handle potential string or float types safely
                try:
                    cost_cents = int(float(cost_usd) * 100)
                except (ValueError, TypeError):
                    cost_cents = 0
                    
                break  # Success - exit retry loop
            except httpx.HTTPStatusError as exc:
                last_error = exc
                # Handle rate limiting (429) with retry
                if exc.response.status_code == 429:
                    if attempt < max_retries - 1:
                        delay = initial_delay * (2 ** attempt)  # Exponential backoff
                        logger.warning(
                            f"Rate limited (429) on attempt {attempt + 1}/{max_retries}. "
                            f"Retrying in {delay:.1f}s..."
                        )
                        time.sleep(delay)
                        continue
                    else:
                        logger.error(f"Rate limit exceeded after {max_retries} attempts")
                        duration_ms = int((time.time() - start) * 1000)
                        raise ValueError(
                            f"OpenRouter rate limit exceeded after {max_retries} retries"
                        ) from exc
                else:
                    # Non-429 errors: fail immediately
                    model_hint = f" [model: {request_payload.get('model', 'unknown')}]"
                    if exc.response.status_code == 404:
                        model_hint += " — model likely deprecated or invalid on OpenRouter. Update model in config."
                    logger.exception("OpenRouter request failed")
                    duration_ms = int((time.time() - start) * 1000)
                    raise ValueError(
                        f"OpenRouter HTTP {exc.response.status_code}{model_hint}: {str(exc)}"
                    ) from exc
            except httpx.HTTPError as exc:
                logger.exception("OpenRouter request failed")
                duration_ms = int((time.time() - start) * 1000)
                raise ValueError(
                    f"OpenRouter HTTP request failed: {str(exc)}"
                ) from exc

        if not raw_text:
            raise ValueError("OpenRouter returned an empty response")

        parsed_payload: dict[str, Any] | None = None
        error_message: str | None = None

        try:
            candidate = json.loads(raw_text)
            parsed = model_validate(schema_model, candidate)
            parsed_payload = model_to_dict(parsed)
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning("Primary parsing failed: %s", exc)
            ok, recovered, errors = self.json_validator.extract_and_validate_json(
                raw_text, schema_model
            )
            if ok:
                parsed_payload = recovered
                if errors:
                    error_message = "; ".join(errors)
            else:
                error_message = "; ".join(errors)
                raise ValueError(
                    f"Failed to parse and validate JSON response: {error_message}"
                ) from exc

        success = parsed_payload is not None
        if not success:
            raise ValueError(
                f"Failed to parse response: {error_message or 'Unknown parsing error'}"
            )

        # Extract cost from OpenRouter response if available
        # OpenRouter returns cost in the usage object if requested
        # We already extracted cost_cents in the try block above, but need to pass it here
        # or rely on the local variable from the try block scope if it leaked (Python 3 loop variable scoping)
        # To be safe and clean, we'll remove the redundant extraction here since we did it inside the loop
        
        # If raw_text came from the loop, cost_cents should also be available from the loop scope in Python
        # But to be robust against "variable possibly unbound" static analysis:
        if 'cost_cents' not in locals():
            cost_cents = 0

        return GenerationResult(
            success=success,
            response=parsed_payload,
            raw_text=raw_text,
            model_used=model,
            cost_cents=cost_cents,
            duration_ms=duration_ms,
            error=error_message,
            metadata=None,  # Initialize metadata as None (will be set by MasterLLMProcessor)
        )


__all__ = ["LangChainOpenRouterGenerator", "GenerationResult"]

