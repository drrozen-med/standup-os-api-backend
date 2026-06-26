#!/usr/bin/env python3
"""
Test script for OpenRouter free model management and fallback.

Usage:
    cd services/17-mcq-auditor-nursing
    source .venv/bin/activate
    cd ../..
    PYTHONPATH=. python shared/handlers/llm/test_free_models.py

Or just:
    cd services/17-mcq-auditor-nursing
    source .venv/bin/activate
    python -c "
import sys; sys.path.insert(0, '..');
from shared.handlers.llm.openrouter_models import get_free_model_manager
import asyncio
async def test():
    m = get_free_model_manager()
    models = await m.refresh_models()
    print(f'Found {len(models)} free models')
asyncio.run(test())
"
"""

import asyncio
import os
import sys
from pathlib import Path

# Setup path - detect project root
_script_dir = Path(__file__).resolve().parent
# If running from project root, use current dir
if _script_dir.name == "llm" and _script_dir.parent.name == "handlers":
    PROJECT_ROOT = _script_dir.parent.parent.parent
else:
    PROJECT_ROOT = Path.cwd()

sys.path.insert(0, str(PROJECT_ROOT))

# Set API key (for testing - in production use env file)
_test_key = os.environ.get("OPENROUTER_API_KEY", "REPLACE_WITH_KEY")
os.environ.setdefault("OPENROUTER_API_KEY", _test_key)

# Import after path setup
from shared.handlers.llm.openrouter_models import get_free_model_manager
from shared.handlers.llm.openrouter_provider import OpenRouterDirectProvider


async def test_model_discovery():
    """Test that we can discover free models from OpenRouter."""
    print("=" * 60)
    print("TEST: Model Discovery")
    print("=" * 60)

    manager = get_free_model_manager()
    models = await manager.refresh_models(force=True)

    print(f"Found {len(models)} free models")
    print("\nTop 10 by context length:")

    # Sort by context length
    model_infos = [(m, manager.get_model_info(m)) for m in models]
    model_infos.sort(key=lambda x: x[1].context_length if x[1] else 0, reverse=True)

    for model, info in model_infos[:10]:
        ctx = info.context_length if info else 0
        print(f"  {model}: {ctx:,} context")


async def test_provider_integration():
    """Test the provider with free model management."""
    print("\n" + "=" * 60)
    print("TEST: Provider Integration")
    print("=" * 60)

    # Create provider with free manager
    provider = OpenRouterDirectProvider(
        api_key=os.environ["OPENROUTER_API_KEY"], use_free_manager=True
    )

    print(f"Provider initialized: {provider.provider_name}")
    print(f"Model: {provider.model}")

    # Make a simple request
    prompt = 'What is 2+2? Respond in JSON: {"answer": number}'

    response = await provider.generate_async(
        prompt=prompt,
        max_tokens=100,
        temperature=0.3,
        response_mime_type="application/json",
    )

    print(f"\nResponse:")
    print(f"  Success: {response.success}")
    print(f"  Model: {response.model_used}")
    print(f"  Latency: {response.latency_ms}ms")
    print(f"  Cost: ${response.cost_usd:.6f}" if response.cost_usd else "  Cost: N/A")
    print(f"  Text: {response.text[:100]}...")


async def test_health_tracking():
    """Test health tracking and fallback."""
    print("\n" + "=" * 60)
    print("TEST: Health Tracking & Fallback")
    print("=" * 60)

    manager = get_free_model_manager()

    # Report some latencies
    test_models = [
        ("google/gemini-2.0-flash-exp:free", [500, 600, 450]),
        ("deepseek/deepseek-r1-0528:free", [1200, 1100, 1300]),  # Slower
        ("qwen/qwen3-coder:free", [400, 350, 380]),  # Faster
    ]

    for model, latencies in test_models:
        for lat in latencies:
            manager.report_latency(model, lat)

    # Report an error
    manager.report_error("google/gemini-2.0-flash-exp:free", "429 rate limit")
    manager.report_error("google/gemini-2.0-flash-exp:free", "429 rate limit")

    # Get stats
    stats = manager.get_stats()
    print(f"\nHealth Stats:")
    print(f"  Total models: {stats['total_models']}")
    print(f"  Healthy models: {stats['healthy_models']}")

    print("\n  Models by latency:")
    for m in stats["models_by_latency"][:5]:
        print(
            f"    {m['model']}: {m['avg_latency_ms']:.0f}ms, "
            f"health={m['health_score']:.2f}, healthy={m['healthy']}"
        )

    # Get best model
    best = await manager.get_best_free_model()
    print(f"\n  Best model (highest health): {best}")


async def test_error_fallback():
    """Test automatic fallback on errors."""
    print("\n" + "=" * 60)
    print("TEST: Error Fallback")
    print("=" * 60)

    manager = get_free_model_manager()

    # Simulate errors on current best model
    healthy = manager.get_healthy_models()
    if healthy:
        bad_model = healthy[0]

        print(f"Making {bad_model} unhealthy...")
        for i in range(5):
            manager.report_error(bad_model, "429 rate limit")

        # Check health
        info = manager.get_model_info(bad_model)
        print(f"  {bad_model} healthy: {info.is_healthy}")

        # Get new best
        new_best = await manager.get_best_free_model()
        print(f"  New best model: {new_best}")


async def main():
    print("OpenRouter Free Model Manager Test")
    print("=" * 60)

    await test_model_discovery()
    await test_provider_integration()
    await test_health_tracking()
    await test_error_fallback()

    print("\n" + "=" * 60)
    print("All tests complete!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
