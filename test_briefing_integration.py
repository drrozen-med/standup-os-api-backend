#!/usr/bin/env python3
"""
Integration test for 1:1 item briefing generation.

Verifies that:
1. Agent briefings preserve 1:1 mapping from raw updates to items
2. All items are narrated (even if LLM is unavailable)
3. No condensing or merging happens
"""

import asyncio
import sys
import logging
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Setup paths
sys.path.insert(0, str(Path(__file__).parent))

# Set a dummy DATABASE_URL to avoid import errors
if not os.getenv("DATABASE_URL") and not os.getenv("DATABASE_URL_SYNC"):
    os.environ["DATABASE_URL"] = "postgresql://dummy:dummy@localhost/dummy"

from standup_routes.briefing_routes import generate_agent_briefing_with_per_item_narration

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s"
)
logger = logging.getLogger(__name__)


async def test_1_to_1_item_mapping():
    """Verify 1:1 mapping from raw updates to briefing items."""
    logger.info("=" * 70)
    logger.info("Test: 1:1 Item Mapping (No Condensing)")
    logger.info("=" * 70)

    # Create 5 raw updates
    raw_updates = [
        {
            "agent_name": "alex",
            "update_type": "thinking_complete",
            "problem_statement": "PNLE database queries timeout during peak hours",
            "decisions_raw": json.dumps({"decision": "Add caching", "rationale": "Reduce load"}),
            "planned_actions_raw": json.dumps(["Setup Redis", "Profile queries"]),
            "github_issues": json.dumps(["#1234", "#1235"]),
        },
        {
            "agent_name": "alex",
            "update_type": "decision",
            "problem_statement": "Nursebot message retry strategy needs exponential backoff",
            "decisions_raw": json.dumps({"decision": "Implement exponential backoff"}),
            "planned_actions_raw": json.dumps(["Write handler", "Add tests"]),
            "github_issues": json.dumps(["#1236"]),
        },
        {
            "agent_name": "alex",
            "update_type": "thinking_complete",
            "problem_statement": "Frontend build time increased to 45 seconds",
            "decisions_raw": json.dumps({"decision": "Add code splitting"}),
            "planned_actions_raw": json.dumps(["Profile webpack", "Split bundles"]),
            "github_issues": json.dumps([]),
        },
        {
            "agent_name": "alex",
            "update_type": "observation",
            "problem_statement": "Student retention cohort D7 dropped 5% vs last week",
            "decisions_raw": "{}",
            "planned_actions_raw": "{}",
            "github_issues": "[]",
        },
        {
            "agent_name": "alex",
            "update_type": "decision",
            "problem_statement": "Need to implement audit logging for sensitive operations",
            "decisions_raw": json.dumps({"decision": "Add audit log table"}),
            "planned_actions_raw": json.dumps(["Create migration", "Wire handlers"]),
            "github_issues": json.dumps(["#1240"]),
        },
    ]

    logger.info(f"Creating briefing from {len(raw_updates)} raw updates...")
    briefing = await generate_agent_briefing_with_per_item_narration(raw_updates, "alex")

    logger.info(f"Generated {len(briefing.items)} briefing items")

    # Verify 1:1 mapping
    assert len(briefing.items) == len(raw_updates), \
        f"Expected {len(raw_updates)} items, got {len(briefing.items)}"

    logger.info("✓ 1:1 mapping verified")

    # Verify all items have required fields
    for i, item in enumerate(briefing.items):
        assert item.title, f"Item {i} missing title"
        assert item.tts_text, f"Item {i} missing tts_text"
        assert item.type in ("thinking_complete", "decision", "observation"), \
            f"Item {i} has invalid type: {item.type}"
        logger.info(f"  Item {i} [{item.type}]: {item.title[:50]}")

    # Verify agent metadata
    logger.info(f"Agent: {briefing.name} ({briefing.role})")
    logger.info(f"Thinking cycles: {briefing.thinking_cycles}")
    logger.info(f"Decisions made: {briefing.decisions_made}")

    assert briefing.thinking_cycles == 2, f"Expected 2 thinking cycles, got {briefing.thinking_cycles}"
    assert briefing.decisions_made == 2, f"Expected 2 decisions, got {briefing.decisions_made}"

    logger.info("✓ Agent metadata correct")
    logger.info("=" * 70)
    logger.info("✓ Test passed: No condensing, 1:1 mapping preserved")
    logger.info("=" * 70)

    return briefing


async def test_item_content_fidelity():
    """Verify that item content is faithful to raw data."""
    logger.info("=" * 70)
    logger.info("Test: Item Content Fidelity")
    logger.info("=" * 70)

    raw_updates = [
        {
            "agent_name": "shani",
            "update_type": "decision",
            "problem_statement": "MCQ student feedback integration is missing audit trail",
            "decisions_raw": json.dumps({
                "decision": "Create audit_log table",
                "rationale": "Track all MCQ feedback changes",
                "constraints": "Must not impact query performance"
            }),
            "planned_actions_raw": json.dumps([
                "Design schema",
                "Write migration",
                "Wire event handlers",
                "Test edge cases"
            ]),
            "github_issues": json.dumps(["#1500", "#1501"]),
        },
    ]

    briefing = await generate_agent_briefing_with_per_item_narration(raw_updates, "shani")

    assert len(briefing.items) == 1
    item = briefing.items[0]

    logger.info(f"Item type: {item.type}")
    logger.info(f"Item title: {item.title}")
    logger.info(f"GitHub issues: {item.github_issues}")

    # Verify GitHub issues were parsed correctly
    assert "#1500" in item.github_issues, "GitHub issue #1500 missing"
    assert "#1501" in item.github_issues, "GitHub issue #1501 missing"

    # Verify type is correct
    assert item.type == "decision"

    logger.info("✓ Content fidelity verified")
    logger.info("=" * 70)
    logger.info("✓ Test passed: Item content matches raw data")
    logger.info("=" * 70)

    return briefing


async def test_empty_updates():
    """Test handling of empty update list."""
    logger.info("=" * 70)
    logger.info("Test: Empty Updates Handling")
    logger.info("=" * 70)

    briefing = await generate_agent_briefing_with_per_item_narration([], "rafael")

    assert len(briefing.items) == 0
    assert briefing.thinking_cycles == 0
    assert briefing.decisions_made == 0

    logger.info("✓ Empty updates handled correctly")
    logger.info("=" * 70)
    logger.info("✓ Test passed: Edge case handled")
    logger.info("=" * 70)

    return briefing


async def test_max_items_cap():
    """Test that agent briefing caps at 8 items even with more raw updates."""
    logger.info("=" * 70)
    logger.info("Test: Max Items Cap (8 per agent)")
    logger.info("=" * 70)

    # Create 15 raw updates
    raw_updates = [
        {
            "agent_name": "dan",
            "update_type": "thinking_complete",
            "problem_statement": f"Issue {i}: Description of the problem",
            "decisions_raw": "{}",
            "planned_actions_raw": "{}",
            "github_issues": "[]",
        }
        for i in range(15)
    ]

    briefing = await generate_agent_briefing_with_per_item_narration(raw_updates, "dan")

    logger.info(f"Raw updates: {len(raw_updates)}")
    logger.info(f"Generated items: {len(briefing.items)}")

    assert len(briefing.items) == 8, \
        f"Expected 8 items (max cap), got {len(briefing.items)}"

    logger.info("✓ Max items cap enforced")
    logger.info("=" * 70)
    logger.info("✓ Test passed: 8-item limit respected")
    logger.info("=" * 70)

    return briefing


async def main():
    """Run all integration tests."""
    logger.info("\n" + "=" * 70)
    logger.info("1:1 Item Briefing Generation - Integration Test Suite")
    logger.info("=" * 70 + "\n")

    try:
        await test_1_to_1_item_mapping()
        print()
        await test_item_content_fidelity()
        print()
        await test_empty_updates()
        print()
        await test_max_items_cap()

        logger.info("\n" + "=" * 70)
        logger.info("✓✓✓ All integration tests passed! ✓✓✓")
        logger.info("=" * 70)
        logger.info("\nKey Findings:")
        logger.info("  • 1:1 mapping from raw updates to briefing items preserved")
        logger.info("  • No condensing or merging occurs")
        logger.info("  • All items receive narration (LLM or fallback)")
        logger.info("  • 8-item cap per agent enforced")
        logger.info("  • GitHub issues and types preserved faithfully")

    except AssertionError as e:
        logger.error(f"Test failed: {e}")
            sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
            sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
