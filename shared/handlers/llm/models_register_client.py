"""
LLM Models Register Client.

Fetches dynamic model recommendations from Service 28 (LLM Models Register).
This enables services to use the fastest/reliable models based on real-time speed tests.

Usage:
    from shared.handlers.llm.models_register_client import get_recommended_model

    # Get fastest free model
    model = await get_recommended_model(provider="openrouter")

    # Get any recommended model
    model = await get_recommended_model()
"""

import os
from typing import Optional
import httpx


SERVICE_28_URL = os.environ.get(
    "SERVICE_28_URL", "https://llm-models-register-972463294798.us-central1.run.app"
)


class RecommendedModel:
    """Recommended model from Service 28."""

    def __init__(
        self,
        model_id: str,
        provider: str,
        openrouter_id: str,
        display_name: str,
        last_speed_ms: Optional[int],
        recent_avg_latency: Optional[int],
        recent_test_count: int,
        last_speed_at: Optional[str],
    ):
        self.model_id = model_id
        self.provider = provider
        self.openrouter_id = openrouter_id
        self.display_name = display_name
        self.last_speed_ms = last_speed_ms
        self.recent_avg_latency = recent_avg_latency
        self.recent_test_count = recent_test_count
        self.last_speed_at = last_speed_at

    @classmethod
    def from_dict(cls, data: dict) -> "RecommendedModel":
        return cls(
            model_id=data["model_id"],
            provider=data["provider"],
            openrouter_id=data["openrouter_id"],
            display_name=data["display_name"],
            last_speed_ms=data.get("last_speed_ms"),
            recent_avg_latency=data.get("recent_avg_latency"),
            recent_test_count=data.get("recent_test_count", 0),
            last_speed_at=data.get("last_speed_at"),
        )

    def __repr__(self) -> str:
        return f"<RecommendedModel {self.provider}:{self.openrouter_id} ({self.last_speed_ms}ms)>"


async def get_recommended_models(
    provider: Optional[str] = None,
    limit: int = 5,
) -> list[RecommendedModel]:
    """
    Fetch recommended models from Service 28.

    Args:
        provider: Filter by provider (openrouter, minimax, zen)
        limit: Maximum number of models to return

    Returns:
        List of recommended models sorted by health score

    Raises:
        httpx.HTTPError: If the request fails
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        params = {"limit": limit}
        if provider:
            params["provider"] = provider

        response = await client.get(
            f"{SERVICE_28_URL}/api/v1/models/recommended",
            params=params,
        )
        response.raise_for_status()

        data = response.json()
        return [RecommendedModel.from_dict(m) for m in data]


async def get_recommended_model(
    provider: Optional[str] = None,
    fallback_model: Optional[str] = None,
) -> Optional[str]:
    """
    Get the single best recommended model ID.

    This is a convenience function that returns just the openrouter_id
    of the top recommended model.

    Args:
        provider: Filter by provider (openrouter, minimax, zen)
        fallback_model: Model to return if Service 28 is unavailable

    Returns:
        Model ID string (e.g., 'deepseek/deepseek-chat') or fallback

    Example:
        >>> model_id = await get_recommended_model(provider="openrouter")
        >>> # Returns 'deepseek/deepseek-chat' or similar
    """
    try:
        models = await get_recommended_models(provider=provider, limit=1)
        if models:
            return models[0].openrouter_id
    except Exception as e:
        print(f"Warning: Failed to fetch recommended model from Service 28: {e}")

    return fallback_model


async def get_health_scores(
    provider: Optional[str] = None,
    window_hours: int = 1,
) -> list[dict]:
    """
    Fetch health scores for all models.

    Args:
        provider: Filter by provider
        window_hours: Time window for health calculation

    Returns:
        List of model health scores
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        params = {"window_hours": window_hours}
        if provider:
            params["provider"] = provider

        response = await client.get(
            f"{SERVICE_28_URL}/api/v1/models/health-scores",
            params=params,
        )
        response.raise_for_status()

        return response.json()


async def refresh_recommendations(
    provider: Optional[str] = None,
    top_n: int = 5,
) -> dict:
    """
    Trigger a refresh of model recommendations.

    Args:
        provider: Filter by provider
        top_n: Number of top models to recommend

    Returns:
        Refresh result
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        params = {"top_n": top_n}
        if provider:
            params["provider"] = provider

        response = await client.post(
            f"{SERVICE_28_URL}/api/v1/models/recommendations/refresh",
            params=params,
        )
        response.raise_for_status()

        return response.json()
