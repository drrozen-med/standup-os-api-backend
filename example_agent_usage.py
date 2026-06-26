#!/usr/bin/env python3
"""
Example: Any AI agent using the Morning Meeting Toolbelt

This demonstrates how ANY agent can instantly join Morning Meetings
with full communication capabilities just by importing the toolbelt.
"""

import asyncio
import os
from morning_meeting_toolbelt import (
    MorningMeetingToolbelt,
    send_public,
    invite_specialist,
    load_state,
)


class ExampleAgent:
    """
    Example agent that can participate in Morning Meetings.

    This agent demonstrates how ANY agent can use the toolbelt
    without understanding the underlying infrastructure.
    """

    def __init__(self, name: str):
        self.name = name
        self.toolbelt = MorningMeetingToolbelt(agent_id=name)

    async def participate_in_meeting(self, meeting_id: str):
        """Participate in a morning meeting."""
        print(f"🤖 {self.name} joining meeting {meeting_id}")

        try:
            # Initialize the toolbelt
            await self.toolbelt.initialize()

            # Send status update
            await self.toolbelt.send_public(
                message=f"Good morning! {self.name} here. Completed the database optimization task.",
                meeting_id=meeting_id,
            )

            # Update participant status
            await self.toolbelt.update_participant_status(
                meeting_id=meeting_id,
                status="active",
                metadata={"task_completed": "database_optimization", "confidence": 0.95},
            )

            # Check if we need expert advice
            if "complex_decision" in meeting_id:
                print(f"🧠 {self.name} inviting specialist consultant...")
                await self.toolbelt.invite_kahneman(meeting_id)

            # Raise hand to ask question
            await self.toolbelt.raise_hand(meeting_id)

            # Send private message to coordinator
            await self.toolbelt.send_private(
                message="I have concerns about the timeline - can we discuss after?",
                recipient_id="itamar",
                meeting_id=meeting_id,
            )

            # Load and inspect meeting state
            state = await self.toolbelt.load_state(meeting_id)
            if state:
                print(
                    f"📊 {self.name} sees {len(state.participants)} participants in phase: {state.current_state}"
                )

            print(f"✅ {self.name} completed participation")

        except Exception as e:
            print(f"❌ {self.name} encountered error: {e}")
        finally:
            await self.toolbelt.cleanup()


async def main():
    """Demonstrate multiple agents using the toolbelt."""

    # Create multiple agents
    agents = [ExampleAgent("alice"), ExampleAgent("bob"), ExampleAgent("charlie")]

    meeting_id = "daily-standup-demo"

    print("🚀 Starting Morning Meeting Demo with Toolbelt")
    print("=" * 50)

    # All agents participate concurrently
    await asyncio.gather(*[agent.participate_in_meeting(meeting_id) for agent in agents])

    print("\n" + "=" * 50)
    print("✅ Demo completed!")

    # Show configuration status
    toolbelt = MorningMeetingToolbelt()
    config_status = toolbelt.is_configured()
    print(f"\n📋 Configuration Status:")
    for component, status in config_status.items():
        print(f"  {component}: {'✅' if status else '❌'}")


if __name__ == "__main__":
    # Set environment variables for demo
    os.environ.setdefault("AGENT_ID", "demo-agent")
    os.environ.setdefault(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting"
    )
    os.environ.setdefault("MATTERMOST_URL", "https://chat.nursebridge.app")
    os.environ.setdefault("MATTERMOST_TOKEN", "demo-token")
    os.environ.setdefault("ANTHROPIC_API_KEY", "demo-key")

    # Run the demo
    asyncio.run(main())
