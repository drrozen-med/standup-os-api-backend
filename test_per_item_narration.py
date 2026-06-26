#!/usr/bin/env python3
"""
Test script for per-item narration refactor.

Verifies that:
1. narrate_single_item() can be called independently
2. Per-item calls work in parallel with asyncio.gather()
3. Fallback to simple text extraction works when OpenRouter unavailable
"""

import asyncio
import sys
import logging
from pathlib import Path

# Setup paths
sys.path.insert(0, str(Path(__file__).parent))

from standup_routes.briefing_llm import narrate_single_item

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s"
)
logger = logging.getLogger(__name__)


async def test_single_narration():
    """Test narrating a single item."""
    logger.info("=" * 60)
    logger.info("Test 1: Single item narration")
    logger.info("=" * 60)

    item_data = {
        "problem_statement": "PNLE database queries are timing out during peak hours",
        "decisions_raw": '{"decision": "Implement query caching layer", "rationale": "Reduce DB load"}',
        "planned_actions_raw": '["Set up Redis cache", "Profile queries", "Deploy to staging"]',
        "update_type": "decision",
    }

    result = await narrate_single_item(item_data)
    logger.info("Result: %s", result)

    assert "title" in result
    assert "plain_english" in result
    assert "tts_text" in result
    assert "extended_tts_text" in result

    logger.info("✓ Single narration passed")
    return result


async def test_parallel_narration():
    """Test narrating multiple items in parallel."""
    logger.info("=" * 60)
    logger.info("Test 2: Parallel item narration (3 items)")
    logger.info("=" * 60)

    items = [
        {
            "problem_statement": "Frontend build time increased to 45 seconds",
            "decisions_raw": '{"decision": "Implement code splitting"}',
            "planned_actions_raw": '["Profile webpack", "Split bundles"]',
            "update_type": "thinking_complete",
        },
        {
            "problem_statement": "Nursebot Messenger integration needs retry logic",
            "decisions_raw": '{"decision": "Add exponential backoff"}',
            "planned_actions_raw": '["Write retry handler", "Test edge cases"]',
            "update_type": "decision",
        },
        {
            "problem_statement": "Student retention cohort D7 dropped 5%",
            "decisions_raw": "{}",
            "planned_actions_raw": "{}",
            "update_type": "observation",
        },
    ]

    # Run all narrations in parallel
    tasks = [narrate_single_item(item) for item in items]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    for i, result in enumerate(results):
        if isinstance(result, Exception):
            logger.error(f"Item {i} failed: {result}")
        else:
            logger.info(f"Item {i}: {result.get('title', 'NO TITLE')}")
            assert isinstance(result, dict)
            assert all(k in result for k in ["title", "plain_english", "tts_text", "extended_tts_text"])

    logger.info(f"✓ Parallel narration passed ({len(results)} items)")
    return results


async def test_fallback_when_no_api_key():
    """Test fallback behavior when OPENROUTER_API_KEY is missing."""
    logger.info("=" * 60)
    logger.info("Test 3: Fallback to simple text when API unavailable")
    logger.info("=" * 60)

    # Temporarily clear API key
    import os
    orig_key = os.environ.get("OPENROUTER_API_KEY")
    if "OPENROUTER_API_KEY" in os.environ:
        del os.environ["OPENROUTER_API_KEY"]

    try:
        item_data = {
            "problem_statement": "Test fallback scenario",
            "decisions_raw": "{}",
            "planned_actions_raw": "{}",
            "update_type": "observation",
        }

        result = await narrate_single_item(item_data)
        logger.info("Fallback result: %s", result)

        # Fallback should still return all required fields
        assert "title" in result
        assert result["title"]  # Should not be empty
        assert "plain_english" in result

        logger.info("✓ Fallback passed")
        return result

    finally:
        # Restore API key
        if orig_key:
            os.environ["OPENROUTER_API_KEY"] = orig_key


async def main():
    """Run all tests."""
    logger.info("\n" + "=" * 60)
    logger.info("Per-Item Narration Test Suite")
    logger.info("=" * 60 + "\n")

    try:
        await test_single_narration()
        print()
        await test_parallel_narration()
        print()
        await test_fallback_when_no_api_key()

        logger.info("\n" + "=" * 60)
        logger.info("✓ All tests passed!")
        logger.info("=" * 60)

    except AssertionError as e:
        logger.error(f"Test failed: {e}")
            sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
            sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
