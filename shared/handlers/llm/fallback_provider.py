"""
Fallback LLM provider chain.

Tries providers in order, falling back on quota/rate-limit errors.
Supports multiple API keys for the same provider (key rotation).

Usage:
    from shared.handlers.llm.fallback_provider import FallbackProvider
    from shared.handlers.llm.gemini_provider import GeminiProvider
    from shared.handlers.llm.openrouter_provider import OpenRouterDirectProvider

    provider = FallbackProvider([
        GeminiProvider(api_key="key1", model="gemini-2.0-flash"),
        OpenRouterDirectProvider(api_key="or_key1", model="google/gemini-2.0-flash-exp:free"),
        OpenRouterDirectProvider(api_key="or_key2", model="google/gemini-2.0-flash-exp:free"),
    ])
    response = await provider.generate_async(prompt="...")
"""

import logging
from typing import Optional, Dict, Any, List

from .base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)

# Error substrings that indicate quota/rate-limit (should trigger fallback)
QUOTA_ERROR_SIGNALS = [
    "429",
    "rate limit",
    "rate_limit",
    "quota",
    "resource_exhausted",
    "too many requests",
    "capacity",
    "overloaded",
]


def _is_quota_error(response: LLMResponse) -> bool:
    """Check if the LLM response indicates a quota/rate-limit error."""
    if response.success:
        return False
    error = (response.error or "").lower()
    return any(signal in error for signal in QUOTA_ERROR_SIGNALS)


class FallbackProvider(LLMProvider):
    """
    Tries providers in order, falling back on quota/rate-limit errors.

    Non-quota errors (bad JSON, invalid response, etc.) are NOT retried
    with a different provider — those are prompt problems, not infra problems.
    """

    def __init__(self, providers: List[LLMProvider]):
        """
        Args:
            providers: Ordered list of providers to try. First = primary.
        """
        if not providers:
            raise ValueError("At least one provider is required")
        self._providers = providers
        self._primary = providers[0]

        names = [f"{p.provider_name}" for p in providers]
        logger.info(f"Initialized FallbackProvider chain: {' → '.join(names)}")

    @property
    def provider_name(self) -> str:
        return f"fallback({self._primary.provider_name})"

    async def generate_async(
        self,
        prompt: str,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        response_mime_type: str = "application/json",
        request_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
        **kwargs,
    ) -> LLMResponse:
        """
        Try each provider in order. Fall back on quota/rate-limit errors only.

        Returns the first successful response, or the last error if all fail.
        """
        last_response = None

        for i, provider in enumerate(self._providers):
            try:
                response = await provider.generate_async(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_mime_type=response_mime_type,
                    request_id=f"{request_id}-fb{i}" if request_id else None,
                    timeout_seconds=timeout_seconds,
                    **kwargs,
                )

                if response.success:
                    if i > 0:
                        logger.info(
                            f"Fallback succeeded on provider #{i+1} ({provider.provider_name})"
                        )
                    return response

                # Check if this is a quota error → try next provider
                if _is_quota_error(response):
                    logger.warning(
                        f"Quota/rate-limit on {provider.provider_name}, "
                        f"falling back to next provider ({i+1}/{len(self._providers)}): {response.error}"
                    )
                    last_response = response
                    continue

                # Non-quota error → return it (don't try other providers)
                return response

            except Exception as e:
                logger.error(
                    f"Provider {provider.provider_name} raised exception: {e}",
                    exc_info=True,
                )
                last_response = LLMResponse(
                    success=False,
                    model_used=getattr(provider, "model", "unknown"),
                    error=f"Provider exception: {e}",
                    request_id=request_id,
                )
                continue

        # All providers exhausted
        logger.error(
            f"All {len(self._providers)} providers exhausted for req={request_id}"
        )
        return last_response or LLMResponse(
            success=False, error="All providers exhausted", request_id=request_id
        )
