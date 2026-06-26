"""
Ollama provider using local REST API via httpx.

This provider calls a locally running Ollama instance for LLM inference.
Cost is always $0.00 (local GPU). Interface matches GeminiProvider and
OpenRouterProvider for plug-and-play switching.

Ollama API docs: https://github.com/ollama/ollama/blob/main/docs/api.md
"""

import json
import logging
import os
import time
from typing import Optional, Dict, Any

import httpx

from .base import LLMProvider, LLMResponse
from .json_repair import safe_parse_json

logger = logging.getLogger(__name__)


class OllamaProvider(LLMProvider):
    """
    Ollama provider using local REST API.

    Features:
    - Calls local Ollama instance (no API key needed)
    - Zero cost (local inference)
    - JSON mode via format parameter
    - Compatible with all models Ollama supports (llama3, mistral, phi3, etc.)
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """
        Initialize Ollama provider.

        Args:
            base_url: Ollama server URL. Default: http://localhost:11434
            model: Model name (e.g., "llama3", "mistral", "phi3").
                   Default reads from OLLAMA_MODEL env var, falls back to "llama3".
        """
        self.base_url = (
            base_url
            or os.getenv("OLLAMA_BASE_URL", "").strip()
            or "http://localhost:11434"
        )
        self.model = (
            model
            or os.getenv("OLLAMA_MODEL", "").strip()
            or "llama3"
        )
        self.api_url = f"{self.base_url}/api/generate"

        logger.info(f"Initialized OllamaProvider (model={self.model}, url={self.base_url})")

    @property
    def provider_name(self) -> str:
        return "ollama"

    async def generate_async(
        self,
        prompt: str,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        response_mime_type: str = "application/json",
        request_id: Optional[str] = None,
        timeout_seconds: float = 120.0,
    ) -> LLMResponse:
        """
        Generate a response from local Ollama instance.

        Args:
            prompt: The prompt text
            max_tokens: Maximum tokens in response (maps to num_predict)
            temperature: Sampling temperature (0.0 to 1.0)
            response_mime_type: If "application/json", enables Ollama JSON mode
            request_id: Optional request ID for logging correlation
            timeout_seconds: Request timeout (Ollama can be slow on CPU)

        Returns:
            LLMResponse with success status, text, parsed JSON, and metadata.
            cost_usd is always 0.0 (local inference).
        """
        start_time = time.monotonic()

        logger.info(
            f"Calling Ollama (req={request_id}, model={self.model}, prompt_len={len(prompt)})",
            extra={
                "client_request_id": request_id,
                "stage": "llm_ollama_before_call",
                "prompt_length": len(prompt),
                "provider": "ollama",
                "model": self.model,
            },
        )

        request_body: Dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }

        # Enable JSON mode if requested
        if response_mime_type == "application/json":
            request_body["format"] = "json"

        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                http_response = await client.post(self.api_url, json=request_body)
                http_response.raise_for_status()
                result = http_response.json()

            latency_ms = int((time.monotonic() - start_time) * 1000)

            response_text = result.get("response", "").strip()

            # Extract token usage from Ollama response
            token_usage = {}
            if "prompt_eval_count" in result or "eval_count" in result:
                input_tokens = result.get("prompt_eval_count", 0)
                output_tokens = result.get("eval_count", 0)
                token_usage = {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                }

            # Parse JSON if requested
            parsed_json = None
            if response_mime_type == "application/json" and response_text:
                try:
                    logger_context = {"client_request_id": request_id} if request_id else {}
                    parsed_json = safe_parse_json(response_text, logger_context)
                except ValueError as e:
                    logger.error(f"Ollama JSON parse failed (req={request_id}): {e}")
                    return LLMResponse(
                        success=False,
                        text=response_text,
                        model_used=result.get("model", self.model),
                        latency_ms=latency_ms,
                        token_usage=token_usage,
                        cost_usd=0.0,
                        error=f"JSON parse failed: {e}",
                        request_id=request_id,
                    )

            tokens_info = f"in:{token_usage.get('input_tokens', 0)} out:{token_usage.get('output_tokens', 0)}"
            logger.info(
                f"LLM_SUMMARY | {'✅' if response_text else '⚠️'} | {self.model} | {latency_ms}ms | {tokens_info} | req:{request_id}",
                extra={
                    "client_request_id": request_id,
                    "stage": "llm_ollama_success",
                    "latency_ms": latency_ms,
                    "token_usage": json.dumps(token_usage),
                    "provider": "ollama",
                    "model": self.model,
                },
            )

            return LLMResponse(
                success=True,
                text=response_text,
                parsed_json=parsed_json,
                model_used=result.get("model", self.model),
                latency_ms=latency_ms,
                token_usage=token_usage,
                cost_usd=0.0,  # Local inference = free
                request_id=request_id,
            )

        except httpx.ConnectError as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(
                f"Ollama connection failed (req={request_id}): {e}. Is Ollama running at {self.base_url}?",
                extra={
                    "client_request_id": request_id,
                    "stage": "llm_ollama_connect_error",
                },
            )
            return LLMResponse(
                success=False,
                model_used=self.model,
                latency_ms=latency_ms,
                cost_usd=0.0,
                error=f"Cannot connect to Ollama at {self.base_url}. Is it running?",
                request_id=request_id,
            )

        except httpx.TimeoutException:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(f"Ollama timeout after {timeout_seconds}s (req={request_id})")
            return LLMResponse(
                success=False,
                model_used=self.model,
                latency_ms=latency_ms,
                cost_usd=0.0,
                error=f"Request timed out after {timeout_seconds}s",
                request_id=request_id,
            )

        except Exception as e:
            latency_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(f"Ollama unexpected error (req={request_id}): {e}", exc_info=True)
            return LLMResponse(
                success=False,
                model_used=self.model,
                latency_ms=latency_ms,
                cost_usd=0.0,
                error=f"Unexpected error: {e}",
                request_id=request_id,
            )
