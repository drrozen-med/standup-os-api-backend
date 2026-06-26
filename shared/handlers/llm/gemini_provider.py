"""
Gemini AI Studio provider using REST API via httpx.

This provider uses the Generative Language REST API directly (not the SDK)
because the SDK can hang in Cloud Run environments. We use httpx for reliable
async HTTP calls with proper timeout handling.

Supports all Gemini models including thinking models (2.5 Flash, 2.5 Pro).
For thinking models, set thinking_budget to control thinking token usage
and prevent maxOutputTokens from being consumed by thinking.
"""
import os
import json
import logging
import time
import httpx
from typing import Optional, Dict, Any

from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)

from .base import LLMProvider, LLMResponse
from .json_repair import safe_parse_json

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model registry — SSOT for pricing, thinking capability, and routing.
# All consumers should import from here rather than maintaining their own copies.
# ---------------------------------------------------------------------------

# Google AI Studio pricing per 1M tokens (as of 2026-03-08).
# Thinking tokens are billed at the output rate.
GEMINI_PRICING: Dict[str, tuple[float, float]] = {
    "gemini-2.0-flash":          (0.10,  0.40),
    "gemini-2.0-flash-lite":     (0.075, 0.30),
    "gemini-2.5-flash":          (0.15,  0.60),
    "gemini-2.5-pro":            (1.25, 10.00),
    "gemini-3.0-flash":          (0.50,  3.00),
    "gemini-3.1-flash-lite":     (0.25,  1.50),
    "gemini-3.1-pro":            (2.00, 12.00),
}

# Models that use thinking — need thinkingConfig and higher timeout.
GEMINI_THINKING_MODELS = {"gemini-2.5-flash", "gemini-2.5-pro", "gemini-3.0-flash", "gemini-3.1-pro"}


def _base_model(model: str) -> str:
    """Strip '-preview*' suffix to get the base model name for registry lookups.
    e.g. 'gemini-3.1-pro-preview' → 'gemini-3.1-pro'
         'gemini-2.5-flash-preview-05-20' → 'gemini-2.5-flash'
    """
    import re
    return re.sub(r"-preview.*$", "", model)


def get_gemini_pricing(model: str) -> tuple[float, float]:
    """Get (input, output) pricing per 1M tokens for a model, handling -preview suffixes."""
    return GEMINI_PRICING.get(model) or GEMINI_PRICING.get(_base_model(model), (0.10, 0.40))


def is_thinking_model(model: str) -> bool:
    """Check if a model uses thinking — handles -preview suffixes."""
    return model in GEMINI_THINKING_MODELS or _base_model(model) in GEMINI_THINKING_MODELS


def is_gemini_model(model: str) -> bool:
    """Check if a model string refers to a Gemini model (with or without 'google/' prefix)."""
    return model.startswith("gemini-") or model.startswith("google/gemini-")


def normalize_gemini_model(model: str) -> str:
    """Strip 'google/' prefix — AI Studio API expects 'gemini-2.5-pro' not 'google/gemini-2.5-pro'."""
    return model.removeprefix("google/")


class GeminiProvider(LLMProvider):
    """
    Gemini AI Studio provider using REST API.

    Features:
    - Direct REST API calls via httpx (avoids SDK hangs in Cloud Run)
    - Automatic retries with exponential backoff via tenacity
    - System prompt via Gemini's systemInstruction field
    - Thinking budget control for 2.5+ models
    - Accurate cost tracking including thinking tokens
    - JSON repair for common LLM output issues
    """

    API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gemini-2.0-flash",
    ):
        self.api_key = api_key or os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip()
        if not self.api_key:
            raise ValueError("GOOGLE_AI_STUDIO_API_KEY is required")

        self.model = model or os.getenv("GEMINI_AI_STUDIO_MODEL", "gemini-2.0-flash")
        self.api_url = f"{self.API_BASE_URL}/{self.model}:generateContent?key={self.api_key}"

        logger.info("Initialized GeminiProvider (model=%s)", self.model)

    @property
    def provider_name(self) -> str:
        return "gemini"

    def _calculate_cost(self, input_tokens: int, output_tokens: int, thinking_tokens: int) -> float:
        price_in, price_out = get_gemini_pricing(self.model)
        return input_tokens * price_in / 1e6 + (output_tokens + thinking_tokens) * price_out / 1e6

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.HTTPStatusError,
        )),
    )
    async def generate_async(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        thinking_budget: Optional[int] = None,
        response_mime_type: str = "application/json",
        response_schema: Optional[Dict[str, Any]] = None,
        request_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        """
        Generate a response from Gemini AI Studio.

        Args:
            prompt: The user prompt text
            system_prompt: Optional system instruction (sent via Gemini's systemInstruction field)
            max_tokens: Maximum output tokens (visible output, not thinking)
            temperature: Sampling temperature (0.0 to 1.0)
            thinking_budget: Max thinking tokens for 2.5+ models. None = model default.
                             Set to 0 to disable thinking. Recommended: 500-2000.
            response_mime_type: Expected response format (default: "application/json")
            response_schema: Optional JSON schema for structured output
            request_id: Optional request ID for logging correlation
            timeout_seconds: Request timeout in seconds
        """
        start_time = time.monotonic()
        is_thinking = is_thinking_model(self.model)

        # Auto-increase timeout for thinking models
        if is_thinking and timeout_seconds < 60:
            timeout_seconds = 60.0

        logger.info(
            "Calling Gemini REST (req=%s, model=%s, prompt_len=%d, think=%s)",
            request_id, self.model, len(prompt),
            thinking_budget if thinking_budget is not None else "default",
        )

        # Gemini's maxOutputTokens is SHARED between thinking and visible output.
        # We inflate it so the caller's max_tokens is reserved for visible output.
        effective_max_tokens = max_tokens
        effective_thinking_budget = thinking_budget
        if is_thinking and thinking_budget is not None and thinking_budget > 0:
            effective_max_tokens = max_tokens + thinking_budget

        request_body: Dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": effective_max_tokens,
                "responseMimeType": response_mime_type,
            },
        }

        # System instruction — Gemini's native way (not concatenated into prompt)
        if system_prompt:
            request_body["systemInstruction"] = {
                "parts": [{"text": system_prompt}]
            }

        # Thinking budget for 2.5+ models
        if is_thinking and effective_thinking_budget is not None:
            request_body["generationConfig"]["thinkingConfig"] = {
                "thinkingBudget": effective_thinking_budget,
            }

        if response_schema is not None:
            request_body["generationConfig"]["responseSchema"] = response_schema

        try:
            call_start = time.monotonic()
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                http_response = await client.post(self.api_url, json=request_body)

                if http_response.status_code >= 400:
                    logger.error(
                        "Gemini API error (req=%s): %d - %s",
                        request_id, http_response.status_code, http_response.text[:500],
                    )

                http_response.raise_for_status()
                result = http_response.json()
            call_duration = time.monotonic() - call_start

            # Extract response text
            response_text = (
                (result.get("candidates") or [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
            ).strip()

            # Extract token usage including thinking tokens
            usage = result.get("usageMetadata") or {}
            input_tokens = usage.get("promptTokenCount", 0)
            output_tokens = usage.get("candidatesTokenCount", 0)
            thinking_tokens = usage.get("thoughtsTokenCount", 0)
            total_tokens = usage.get("totalTokenCount", 0)

            token_usage = {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "thinking_tokens": thinking_tokens,
                "total_tokens": total_tokens,
            }

            cost = self._calculate_cost(input_tokens, output_tokens, thinking_tokens)

            # Parse JSON
            parsed_json = None
            if response_mime_type == "application/json" and response_text:
                try:
                    logger_context = {"client_request_id": request_id} if request_id else {}
                    parsed_json = safe_parse_json(response_text, logger_context)
                except ValueError:
                    logger.warning(
                        "Gemini JSON parse deferred to caller (req=%s)", request_id,
                    )

            latency_ms = int((time.monotonic() - start_time) * 1000)

            status_icon = "✅" if response_text else "⚠️"
            think_info = f" think:{thinking_tokens}" if thinking_tokens else ""
            logger.info(
                "LLM_SUMMARY | %s | %s | %dms | in:%d out:%d%s | cost:$%.6f | req:%s",
                status_icon, self.model, latency_ms,
                input_tokens, output_tokens, think_info, cost, request_id,
            )

            return LLMResponse(
                success=True,
                text=response_text,
                parsed_json=parsed_json,
                model_used=self.model,
                latency_ms=latency_ms,
                token_usage=token_usage,
                cost_usd=cost,
                request_id=request_id,
            )

        except httpx.TimeoutException:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            error_msg = (
                f"GEMINI TIMEOUT: model={self.model} timed out after {timeout_seconds}s. "
                f"prompt_len={len(prompt)} chars, max_tokens={effective_max_tokens}. "
                f"If this is a thinking model, increase timeout_seconds or reduce thinking_budget."
            )
            logger.error("LLM_SUMMARY | TIMEOUT | %s | %dms | %s", self.model, latency_ms, error_msg)
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=error_msg, request_id=request_id,
            )

        except httpx.HTTPStatusError as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            status_code = e.response.status_code
            body = e.response.text[:300]
            error_msg = (
                f"GEMINI HTTP {status_code}: model={self.model}. "
                f"{'Retryable (5xx server error)' if status_code >= 500 else 'Non-retryable (client error)'}. "
                f"Body: {body}"
            )
            logger.error("LLM_SUMMARY | HTTP_%d | %s | %dms | %s", status_code, self.model, latency_ms, error_msg)
            if status_code >= 500:
                raise  # Let tenacity retry
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=error_msg, request_id=request_id,
            )

        except Exception as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            error_msg = (
                f"GEMINI UNEXPECTED ERROR: model={self.model}, type={type(e).__name__}, "
                f"detail={e}"
            )
            logger.error("LLM_SUMMARY | UNEXPECTED | %s | %dms | %s", self.model, latency_ms, error_msg, exc_info=True)
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=error_msg, request_id=request_id,
            )
