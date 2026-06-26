"""
OpenRouter Free Model Manager.

Fetches available free models from OpenRouter API, monitors API health,
and provides smart fallback/rotation logic.

Usage:
    from shared.handlers.llm.openrouter_models import FreeModelManager, get_free_model_manager

    # Get manager (singleton)
    manager = get_free_model_manager()

    # Get best available free model
    model = await manager.get_best_free_model()

    # Check health and get a healthy model
    model = await manager.get_healthy_model()

    # Report API health for a model
    manager.report_latency("google/gemini-2.0-flash-exp:free", 500)  # 500ms
    manager.report_error("google/gemini-2.0-flash-exp:free", "429")
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Set

import httpx

logger = logging.getLogger(__name__)


# Default free models (hardcoded fallback if API fails)
DEFAULT_FREE_MODELS = [
    "google/gemini-2.0-flash-exp:free",
    "deepseek/deepseek-r1-0528:free",
    "qwen/qwen3-coder:free",
    "nvidia/nemotron-3-nano-30b-a3b:free",
    "meta-llama/llama-3.2-3b-instruct:free",
    "openrouter/free",
]


@dataclass
class ModelHealth:
    """Health metrics for a single model."""

    model_id: str
    is_free: bool = False
    context_length: int = 0
    capabilities: List[str] = field(default_factory=list)

    # Latency tracking
    avg_latency_ms: float = 0.0
    latency_samples: List[float] = field(default_factory=list)
    max_latency_samples: int = 10

    # Consecutive slow tracking
    consecutive_slow_count: int = 0
    consecutive_slow_threshold: int = 3  # Mark unhealthy after 3 slow requests

    # Error tracking
    error_count: int = 0
    total_requests: int = 0
    last_error: Optional[str] = None
    last_error_time: Optional[datetime] = None

    # Availability
    is_healthy: bool = True
    consecutive_failures: int = 0
    max_consecutive_failures: int = 3

    # Timestamps
    first_seen: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_used: Optional[datetime] = None

    def report_latency(self, latency_ms: float):
        """Record a successful request latency."""
        self.total_requests += 1
        self.last_used = datetime.now(timezone.utc)

        # Check if this request was slow
        is_slow = latency_ms > FreeModelManager.LATENCY_SLOW_MS
        is_very_slow = latency_ms > FreeModelManager.LATENCY_VERY_SLOW_MS

        if is_very_slow:
            self.consecutive_slow_count += 2  # Penalize more for very slow
            logger.warning(
                f"Very slow response from {self.model_id}: {latency_ms}ms "
                f"(consecutive slow: {self.consecutive_slow_count})"
            )
        elif is_slow:
            self.consecutive_slow_count += 1
            logger.warning(
                f"Slow response from {self.model_id}: {latency_ms}ms "
                f"(consecutive slow: {self.consecutive_slow_count})"
            )
        else:
            # Reset slow count on normal response
            self.consecutive_slow_count = 0

        # Mark unhealthy after consecutive slow requests
        if self.consecutive_slow_count >= self.consecutive_slow_threshold:
            self.is_healthy = False
            logger.warning(
                f"Model {self.model_id} marked unhealthy after {self.consecutive_slow_count} "
                f"consecutive slow requests (avg: {self.avg_latency_ms:.0f}ms)"
            )

        # Track latency samples
        self.latency_samples.append(latency_ms)
        if len(self.latency_samples) > self.max_latency_samples:
            self.latency_samples = self.latency_samples[-self.max_latency_samples :]

        # Calculate average
        self.avg_latency_ms = sum(self.latency_samples) / len(self.latency_samples)

        # Reset failure count on success
        if self.consecutive_failures > 0:
            logger.info(
                f"Model {self.model_id} recovered after {self.consecutive_failures} failures"
            )
        self.consecutive_failures = 0
        self.is_healthy = True

    def report_error(self, error: str):
        """Record an error for this model."""
        self.error_count += 1
        self.consecutive_failures += 1
        self.last_error = error
        self.last_error_time = datetime.now(timezone.utc)

        # Mark unhealthy after consecutive failures
        if self.consecutive_failures >= self.max_consecutive_failures:
            self.is_healthy = False
            logger.warning(
                f"Model {self.model_id} marked unhealthy after {self.consecutive_failures} "
                f"consecutive failures (last error: {error})"
            )

    def should_skip(self) -> bool:
        """Check if this model should be skipped due to errors or slowness."""
        if not self.is_healthy:
            return True

        # Skip if had recent error (last 30 seconds)
        if self.last_error_time:
            seconds_since_error = (
                datetime.now(timezone.utc) - self.last_error_time
            ).total_seconds()
            if seconds_since_error < 30:
                return True

        # Skip if too many consecutive slow requests
        if self.consecutive_slow_count >= self.consecutive_slow_threshold:
            logger.info(
                f"Skipping {self.model_id} due to {self.consecutive_slow_count} consecutive slow requests"
            )
            return True

        return False

    @property
    def health_score(self) -> float:
        """Calculate health score (0-1, higher is better)."""
        if not self.is_healthy:
            return 0.0

        # Base score from success rate
        if self.total_requests == 0:
            return 0.5  # Unknown

        success_rate = 1.0 - (self.error_count / max(self.total_requests, 1))

        # Penalty for high latency (penalize if > 10 seconds)
        latency_penalty = min(self.avg_latency_ms / 10000, 1.0)

        # Combine: 70% success rate, 30% latency
        return (success_rate * 0.7) + ((1 - latency_penalty) * 0.3)


class FreeModelManager:
    """
    Manages OpenRouter free models with health monitoring and smart fallback.

    Features:
    - Fetches model list from OpenRouter API
    - Filters for free models only
    - Tracks per-model health (latency, errors)
    - Provides healthy model selection
    - Automatic rotation on errors
    """

    API_URL = "https://openrouter.ai/api/v1/models"
    CACHE_TTL_SECONDS = 3600  # 1 hour

    # Latency thresholds for health判断
    LATENCY_SLOW_MS = 15000  # 15 seconds - considered slow
    LATENCY_VERY_SLOW_MS = 30000  # 30 seconds - consider failing

    # Models known to support JSON mode
    JSON_CAPABLE_MODELS = {
        "google/gemini-2.0-flash-exp:free",
        "deepseek/deepseek-r1-0528:free",
        "deepseek/deepseek-chat",
        "qwen/qwen3-coder:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
        "meta-llama/llama-3.2-3b-instruct:free",
        "nvidia/nemotron-3-nano-30b-a3b:free",
    }

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY", "").strip()
        if not self.api_key:
            raise ValueError("OPENROUTER_API_KEY is required")

        self._models: Dict[str, ModelHealth] = {}
        self._free_model_ids: Set[str] = set()
        self._last_fetch: Optional[datetime] = None
        self._fetch_lock = asyncio.Lock()

        # Initialize with defaults
        for model_id in DEFAULT_FREE_MODELS:
            self._models[model_id] = ModelHealth(model_id=model_id, is_free=True)
        self._free_model_ids = set(DEFAULT_FREE_MODELS)

        logger.info(f"FreeModelManager initialized with {len(DEFAULT_FREE_MODELS)} default models")

    async def refresh_models(self, force: bool = False) -> List[str]:
        """
        Fetch latest model list from OpenRouter API.

        Args:
            force: Force refresh even if cache is fresh

        Returns:
            List of free model IDs
        """
        now = datetime.now(timezone.utc)

        # Check cache
        if not force and self._last_fetch:
            age = (now - self._last_fetch).total_seconds()
            if age < self.CACHE_TTL_SECONDS:
                logger.debug(f"Using cached model list (age: {age:.0f}s)")
                return list(self._free_model_ids)

        async with self._fetch_lock:
            # Double-check after acquiring lock
            if not force and self._last_fetch:
                age = (now - self._last_fetch).total_seconds()
                if age < self.CACHE_TTL_SECONDS:
                    return list(self._free_model_ids)

            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    headers = {
                        "Authorization": f"Bearer {self.api_key}",
                        "HTTP-Referer": "https://nursebridge.app",
                        "X-Title": "NurseBridge MCQ Auditor",
                    }

                    response = await client.get(self.API_URL, headers=headers)
                    response.raise_for_status()

                    data = response.json()
                    models = data.get("data", [])

                    # Clear and rebuild
                    self._models.clear()
                    self._free_model_ids.clear()

                    free_count = 0
                    for model in models:
                        model_id = model.get("id", "")
                        pricing = model.get("pricing", {})

                        # Check if model is free (all prices are 0)
                        is_free = all(float(v or 0) == 0 for v in pricing.values())

                        if is_free:
                            free_count += 1
                            self._free_model_ids.add(model_id)

                            # Get context length
                            context_length = model.get("context_length", 0) or 0

                            # Get capabilities
                            capabilities = model.get("capabilities", []) or []

                            self._models[model_id] = ModelHealth(
                                model_id=model_id,
                                is_free=True,
                                context_length=context_length,
                                capabilities=capabilities,
                            )

                    self._last_fetch = now
                    logger.info(
                        f"Fetched {len(models)} models from OpenRouter, "
                        f"{free_count} are free (cached for {self.CACHE_TTL_SECONDS}s)"
                    )

                    return list(self._free_model_ids)

            except Exception as e:
                logger.error(f"Failed to fetch models from OpenRouter: {e}")

                # Use defaults on failure
                if not self._models:
                    for model_id in DEFAULT_FREE_MODELS:
                        self._models[model_id] = ModelHealth(model_id=model_id, is_free=True)
                    self._free_model_ids = set(DEFAULT_FREE_MODELS)

                return list(self._free_model_ids)

    def get_free_models(self) -> List[str]:
        """Get list of known free model IDs."""
        return list(self._free_model_ids)

    def report_latency(self, model_id: str, latency_ms: float):
        """Report successful request latency for a model."""
        if model_id not in self._models:
            self._models[model_id] = ModelHealth(model_id=model_id, is_free=True)

        self._models[model_id].report_latency(latency_ms)

        # Log slow responses
        if latency_ms > self.LATENCY_SLOW_MS:
            logger.warning(
                f"Slow response from {model_id}: {latency_ms}ms "
                f"(avg: {self._models[model_id].avg_latency_ms:.0f}ms)"
            )

    def report_error(self, model_id: str, error: str):
        """Report an error for a model."""
        if model_id not in self._models:
            self._models[model_id] = ModelHealth(model_id=model_id, is_free=True)

        self._models[model_id].report_error(error)

        # Log rate limiting specifically
        if "429" in error or "rate limit" in error.lower():
            logger.warning(f"Rate limit detected for {model_id}: {error}")

    def get_healthy_models(self, require_json: bool = False) -> List[str]:
        """
        Get list of models that are currently healthy.

        Args:
            require_json: If True, only return models known to support JSON mode
        """
        healthy = []
        for model_id in self._free_model_ids:
            health = self._models.get(model_id)
            if health and not health.should_skip():
                # Skip if JSON is required but model doesn't support it
                if require_json and model_id not in self.JSON_CAPABLE_MODELS:
                    continue
                healthy.append(model_id)

        # Sort by health score (best first)
        healthy.sort(key=lambda m: self._models[m].health_score, reverse=True)

        return healthy

    async def get_best_free_model(self, require_json: bool = False) -> str:
        """
        Get the best available free model.

        Args:
            require_json: If True, only return models known to support JSON mode

        Returns:
            The model with highest health score that's not in an error state.
            Falls back to defaults if no models are healthy.
        """
        # Ensure we have latest models
        await self.refresh_models()

        healthy = self.get_healthy_models(require_json=require_json)

        if healthy:
            best = healthy[0]
            logger.debug(
                f"Selected best free model: {best} "
                f"(health: {self._models[best].health_score:.2f}, json={require_json})"
            )
            return best

        # All models unhealthy - return first default anyway
        logger.warning("All free models unhealthy, using default")
        return DEFAULT_FREE_MODELS[0]

    async def get_healthy_model(self, preferred: Optional[List[str]] = None) -> str:
        """
        Get a healthy model, preferring from a specific list.

        Args:
            preferred: List of preferred model IDs (in order of preference)

        Returns:
            The best available healthy model
        """
        await self.refresh_models()

        # Try preferred models first
        if preferred:
            for model_id in preferred:
                if model_id in self._free_model_ids:
                    health = self._models.get(model_id)
                    if health and not health.should_skip():
                        return model_id

        # Fall back to any healthy model
        healthy = self.get_healthy_models()
        if healthy:
            return healthy[0]

        # Last resort: return first preferred or first default
        if preferred:
            return preferred[0]
        return DEFAULT_FREE_MODELS[0]

    def get_model_info(self, model_id: str) -> Optional[ModelHealth]:
        """Get health info for a specific model."""
        return self._models.get(model_id)

    def get_stats(self) -> Dict:
        """Get overall manager stats."""
        healthy_count = len(self.get_healthy_models())

        latency_by_model = []
        for model_id, health in self._models.items():
            if health.total_requests > 0:
                latency_by_model.append(
                    {
                        "model": model_id,
                        "avg_latency_ms": health.avg_latency_ms,
                        "requests": health.total_requests,
                        "errors": health.error_count,
                        "healthy": health.is_healthy,
                        "health_score": health.health_score,
                    }
                )

        # Sort by latency
        latency_by_model.sort(key=lambda x: x["avg_latency_ms"])

        return {
            "total_models": len(self._models),
            "healthy_models": healthy_count,
            "cache_age_seconds": (
                (datetime.now(timezone.utc) - self._last_fetch).total_seconds()
                if self._last_fetch
                else None
            ),
            "models_by_latency": latency_by_model[:10],  # Top 10 fastest
        }


# Singleton instance
_manager: Optional[FreeModelManager] = None


def get_free_model_manager(api_key: Optional[str] = None) -> FreeModelManager:
    """Get or create the FreeModelManager singleton."""
    global _manager
    if _manager is None:
        _manager = FreeModelManager(api_key=api_key)
    return _manager


def reset_free_model_manager():
    """Reset the singleton (useful for testing)."""
    global _manager
    _manager = None
