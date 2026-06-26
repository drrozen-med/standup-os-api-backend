"""
OpenRouter provider using REST API via httpx.

Two implementations:
- OpenRouterDirectProvider (NEW): Direct httpx calls with real cost extraction.
  Use this for new code.
- OpenRouterProvider (LEGACY): LangChain wrapper for backward compatibility.
  Kept so existing services don't break.
"""

import json
import logging
import os
import time
from typing import Optional, Dict, Any

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)

from .base import LLMProvider, LLMResponse
from .json_repair import safe_parse_json

logger = logging.getLogger(__name__)


class OpenRouterDirectProvider(LLMProvider):
    """
    OpenRouter provider using direct REST API (httpx).

    Features:
    - Direct httpx calls (no LangChain dependency)
    - Real cost extraction from OpenRouter response
    - Real token usage from OpenRouter response
    - Automatic retries with exponential backoff
    - JSON repair for common LLM output issues
    """

    API_URL = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """
        Initialize OpenRouter direct provider.

        Args:
            api_key: OpenRouter API key. If None, reads from OPENROUTER_API_KEY env var.
            model: Model name (e.g., "google/gemini-2.0-flash-exp:free").
        """
        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY", "").strip()
        if not self.api_key:
            raise ValueError("OPENROUTER_API_KEY is required")

        self.model = model or os.getenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-exp:free")

        logger.info(f"Initialized OpenRouterDirectProvider (model={self.model})")

    @property
    def provider_name(self) -> str:
        return "openrouter"

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((
            httpx.TimeoutException,
            httpx.ConnectError,
        )),
    )
    async def generate_async(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        response_mime_type: str = "application/json",
        request_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
    ) -> LLMResponse:
        """
        Generate a response from OpenRouter.

        Args:
            prompt: The user prompt text
            system_prompt: Optional system prompt (sent as separate role for better instruction following)
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature
            response_mime_type: If "application/json", adds JSON instruction
            request_id: Optional request ID for logging
            timeout_seconds: Request timeout

        Returns:
            LLMResponse with real cost_usd from OpenRouter API.
        """
        start_time = time.monotonic()

        logger.info(
            f"Calling OpenRouter (req={request_id}, model={self.model}, prompt_len={len(prompt)})",
            extra={
                "client_request_id": request_id,
                "stage": "llm_openrouter_before_call",
                "provider": "openrouter",
                "model": self.model,
            },
        )

        # Build messages array with proper role separation
        messages: list[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        request_body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        # Request JSON output if needed
        if response_mime_type == "application/json":
            request_body["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://nursebridge.app",
            "X-Title": "NurseBridge MCQ Auditor",
        }

        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                http_response = await client.post(
                    self.API_URL, json=request_body, headers=headers
                )

                if http_response.status_code == 429:
                    logger.warning(f"OpenRouter rate limited (req={request_id})")
                    # Let tenacity retry on 429 by raising
                    http_response.raise_for_status()

                if http_response.status_code >= 400:
                    error_body = http_response.text[:500]
                    logger.error(
                        f"OpenRouter API error (req={request_id}): {http_response.status_code} - {error_body}"
                    )
                    if http_response.status_code >= 500:
                        http_response.raise_for_status()  # Let tenacity retry
                    latency_ms = int((time.monotonic() - start_time) * 1000)
                    return LLMResponse(
                        success=False,
                        model_used=self.model,
                        latency_ms=latency_ms,
                        error=f"HTTP {http_response.status_code}: {error_body}",
                        request_id=request_id,
                    )

                result = http_response.json()

            latency_ms = int((time.monotonic() - start_time) * 1000)

            # Extract response text
            choices = result.get("choices", [])
            response_text = ""
            if choices:
                response_text = (choices[0].get("message", {}).get("content", "")).strip()

            # Extract REAL token usage from OpenRouter
            token_usage = {}
            usage = result.get("usage", {})
            if usage:
                token_usage = {
                    "input_tokens": usage.get("prompt_tokens", 0),
                    "output_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                }

            # Extract REAL cost from OpenRouter (returned in the usage object)
            cost_usd = None
            if usage.get("total_cost") is not None:
                cost_usd = float(usage["total_cost"])
            elif usage.get("cost") is not None:
                cost_usd = float(usage["cost"])

            # Parse JSON
            parsed_json = None
            if response_mime_type == "application/json" and response_text:
                try:
                    logger_context = {"client_request_id": request_id} if request_id else {}
                    parsed_json = safe_parse_json(response_text, logger_context)
                except ValueError as e:
                    logger.error(f"OpenRouter JSON parse failed (req={request_id}): {e}")
                    return LLMResponse(
                        success=False,
                        text=response_text,
                        model_used=result.get("model", self.model),
                        latency_ms=latency_ms,
                        token_usage=token_usage,
                        cost_usd=cost_usd,
                        error=f"JSON parse failed: {e}",
                        request_id=request_id,
                    )

            actual_model = result.get("model", self.model)
            tokens_info = f"in:{token_usage.get('input_tokens', 0)} out:{token_usage.get('output_tokens', 0)}"
            cost_info = f"${cost_usd:.6f}" if cost_usd is not None else "unknown"
            logger.info(
                f"LLM_SUMMARY | {'✅' if response_text else '⚠️'} | {actual_model} | {latency_ms}ms | {tokens_info} | cost:{cost_info} | req:{request_id}",
                extra={
                    "client_request_id": request_id,
                    "stage": "llm_openrouter_success",
                    "latency_ms": latency_ms,
                    "provider": "openrouter",
                    "model": actual_model,
                    "cost_usd": cost_usd,
                },
            )

            return LLMResponse(
                success=True,
                text=response_text,
                parsed_json=parsed_json,
                model_used=actual_model,
                latency_ms=latency_ms,
                token_usage=token_usage,
                cost_usd=cost_usd,
                request_id=request_id,
            )

        except httpx.TimeoutException:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(f"OpenRouter timeout after {timeout_seconds}s (req={request_id})")
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=f"Request timed out after {timeout_seconds}s", request_id=request_id,
            )

        except httpx.HTTPStatusError as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            if e.response.status_code >= 500 or e.response.status_code == 429:
                raise  # Let tenacity retry
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=f"HTTP {e.response.status_code}: {e.response.text[:200]}", request_id=request_id,
            )

        except Exception as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(f"OpenRouter unexpected error (req={request_id}): {e}", exc_info=True)
            return LLMResponse(
                success=False, model_used=self.model, latency_ms=latency_ms,
                error=f"Unexpected error: {e}", request_id=request_id,
            )


# =============================================================================
# Legacy wrapper (backward compatibility for services using LangChain-based one)
# =============================================================================

class OpenRouterProvider(LLMProvider):
    """
    Legacy OpenRouter provider using LangChain.

    Kept for backward compatibility. New code should use OpenRouterDirectProvider.
    """

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        from .llm_service import LLMProcessor
        self.processor = LLMProcessor(model=model)
        self._model = model or self.processor.model
        logger.info(f"Initialized OpenRouterProvider/legacy (model={self._model})")

    @property
    def provider_name(self) -> str:
        return "openrouter"

    @property
    def model(self) -> str:
        return self._model

    async def generate_async(
        self, prompt: str, *, max_tokens: int = 1024, temperature: float = 0.3,
        response_mime_type: str = "application/json", request_id: Optional[str] = None,
    ) -> LLMResponse:
        import asyncio
        start_time = time.monotonic()
        try:
            result = await asyncio.to_thread(
                self.processor.generate, prompt=prompt, model=self._model,
                temperature=temperature, max_tokens=max_tokens, max_retries=2,
            )
            latency_ms = int((time.monotonic() - start_time) * 1000)
            if result.success:
                parsed_json = None
                if response_mime_type == "application/json" and result.raw_text:
                    try:
                        parsed_json = json.loads(result.raw_text)
                    except json.JSONDecodeError:
                        pass
                return LLMResponse(
                    success=True, text=result.raw_text or "", parsed_json=parsed_json,
                    model_used=result.model_used or self._model, latency_ms=latency_ms,
                    token_usage=None, request_id=request_id,
                )
            return LLMResponse(
                success=False, model_used=result.model_used or self._model,
                latency_ms=latency_ms, error=result.error or "Unknown error", request_id=request_id,
            )
        except Exception as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            return LLMResponse(
                success=False, model_used=self._model, latency_ms=latency_ms,
                error=f"Unexpected error: {e}", request_id=request_id,
            )
