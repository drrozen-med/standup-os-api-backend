"""
Morning Meeting Agent Toolbelt - Python Implementation
Universal communication toolkit for agents participating in Morning Meeting service.

Usage:
    from morning_meeting_toolbelt import MorningMeetingToolbelt

    toolbelt = MorningMeetingToolbelt()
    await toolbelt.send_public("My status update")
    await toolbelt.invite_specialist("kahneman")
"""

import os
import asyncio
import structlog
from typing import Optional, Dict, Any, List
from datetime import datetime

# Import existing morning meeting components
from chat_backend.websocket_client import MattermostWebSocketClient
from chat_backend.rest_client import MattermostRESTClient
from chat_backend.message_router import MessageRouter
from state.db import StateStore
from autonomous.scheduler import MeetingScheduler
from agents.specialists.specialist_inviter import SpecialistInviter

# Configure logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ]
)

logger = structlog.get_logger(__name__)


class MorningMeetingToolbelt:
    """
    Universal communication toolkit for Morning Meeting agents.

    Provides standardized access to:
    - State management (save/load meeting state)
    - Message routing (public/private/background messages)
    - Specialist consultants (Kahneman, Ariely)
    - Autonomous scheduling (cron-based meetings)
    - Mattermost integration (human-facing chat)

    Example:
        toolbelt = MorningMeetingToolbelt()
        await toolbelt.send_public("Status update completed")
        await toolbelt.invite_specialist("kahneman")
    """

    def __init__(self, agent_id: Optional[str] = None):
        """
        Initialize the toolbelt with all communication clients.

        Args:
            agent_id: Optional agent identifier (defaults to environment or "unknown")
        """
        self.agent_id = agent_id or os.getenv("AGENT_ID", "unknown-agent")
        self._initialized = False
        self._clients = {}

        # Environment configuration
        self.mattermost_url = os.getenv("MATTERMOST_URL", "")
        self.mattermost_token = os.getenv("MATTERMOST_TOKEN", "")
        self.mattermost_channel_id = os.getenv("MATTERMOST_CHANNEL_ID", "")
        self.database_url = os.getenv(
            "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting"
        )
        self.anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "")

        logger.info("Morning Meeting Toolbelt initialized", agent_id=self.agent_id)

    async def initialize(self):
        """Initialize all communication clients."""
        if self._initialized:
            return

        try:
            # Initialize state store
            self.state_store = StateStore(self.database_url)
            await self.state_store.initialize()
            self._clients["state_store"] = self.state_store

            # Initialize Mattermost clients if configured
            if self.mattermost_url and self.mattermost_token:
                self.websocket_client = MattermostWebSocketClient(
                    url=self.mattermost_url,
                    bot_token=self.mattermost_token,
                    channel_id=self.mattermost_channel_id,
                )
                self.rest_client = MattermostRESTClient(
                    base_url=self.mattermost_url, token=self.mattermost_token
                )
                self._clients["websocket"] = self.websocket_client
                self._clients["rest"] = self.rest_client

                # Initialize message router
                self.message_router = MessageRouter()
                self._clients["message_router"] = self.message_router

                # Connect WebSocket
                await self.websocket_client.connect()
                logger.info("Mattermost clients initialized")
            else:
                logger.warning("Mattermost not configured - chat features disabled")
                self.message_router = MessageRouter()
                self._clients["message_router"] = self.message_router

            # Initialize scheduler
            self.scheduler = MeetingScheduler(self.state_store)
            await self.scheduler.start()
            self._clients["scheduler"] = self.scheduler

            # Initialize specialist inviter if Claude API available
            if self.anthropic_api_key:
                self.specialist_inviter = SpecialistInviter(
                    meeting_conductor=None  # Will be set when needed
                )
                self._clients["specialist_inviter"] = self.specialist_inviter
                logger.info("Specialist consultant integration available")
            else:
                logger.warning("Claude API not configured - specialist consultants disabled")

            self._initialized = True
            logger.info("Morning Meeting Toolbelt fully initialized")

        except Exception as e:
            logger.error("Failed to initialize toolbelt", error=str(e))
            await self.cleanup()
            raise

    async def cleanup(self):
        """Clean up all clients and connections."""
        for name, client in self._clients.items():
            try:
                if hasattr(client, "close"):
                    await client.close()
                elif hasattr(client, "disconnect"):
                    await client.disconnect()
                elif hasattr(client, "stop"):
                    await client.stop()
            except Exception as e:
                logger.warning(f"Error cleaning up {name}", error=str(e))

        self._initialized = False
        logger.info("Morning Meeting Toolbelt cleaned up")

    # === Message Communication Methods ===

    async def send_public(self, message: str, meeting_id: str, **kwargs) -> Dict[str, Any]:
        """
        Send a public message visible to all meeting participants.

        Args:
            message: The message content
            meeting_id: Target meeting identifier
            **kwargs: Additional message properties

        Returns:
            Message response data
        """
        if not self._initialized:
            await self.initialize()

        try:
            result = await self.message_router.send_public(
                message=message, agent_id=self.agent_id, meeting_id=meeting_id, **kwargs
            )
            logger.debug("Public message sent", message=message, meeting_id=meeting_id)
            return result

        except Exception as e:
            logger.error("Failed to send public message", error=str(e))
            raise

    async def send_private(
        self, message: str, recipient_id: str, meeting_id: str, **kwargs
    ) -> Dict[str, Any]:
        """
        Send a private message to a specific agent.

        Args:
            message: The message content
            recipient_id: Target agent identifier
            meeting_id: Target meeting identifier
            **kwargs: Additional message properties

        Returns:
            Message response data
        """
        if not self._initialized:
            await self.initialize()

        try:
            result = await self.message_router.send_private(
                message=message,
                sender_id=self.agent_id,
                recipient_id=recipient_id,
                meeting_id=meeting_id,
                **kwargs,
            )
            logger.debug("Private message sent", recipient=recipient_id, meeting_id=meeting_id)
            return result

        except Exception as e:
            logger.error("Failed to send private message", error=str(e))
            raise

    async def send_background(self, message: str, meeting_id: str, **kwargs) -> Dict[str, Any]:
        """
        Send a background signal (non-intrusive).

        Args:
            message: The signal/message content
            meeting_id: Target meeting identifier
            **kwargs: Additional signal properties

        Returns:
            Signal response data
        """
        if not self._initialized:
            await self.initialize()

        try:
            result = await self.message_router.send_background(
                message=message, agent_id=self.agent_id, meeting_id=meeting_id, **kwargs
            )
            logger.debug("Background signal sent", message=message, meeting_id=meeting_id)
            return result

        except Exception as e:
            logger.error("Failed to send background signal", error=str(e))
            raise

    async def raise_hand(self, meeting_id: str) -> Dict[str, Any]:
        """
        Raise hand to indicate desire to speak.

        Args:
            meeting_id: Target meeting identifier

        Returns:
            Hand raise response data
        """
        return await self.send_background(
            message="🖐️ Raised hand to speak", meeting_id=meeting_id, signal_type="hand_raise"
        )

    # === State Management Methods ===

    async def load_state(self, meeting_id: str):
        """
        Load meeting state for recovery or inspection.

        Args:
            meeting_id: Meeting identifier

        Returns:
            MeetingState object or None if not found
        """
        if not self._initialized:
            await self.initialize()

        try:
            state = await self.state_store.load_state(meeting_id)
            logger.debug("Meeting state loaded", meeting_id=meeting_id)
            return state

        except Exception as e:
            logger.error("Failed to load meeting state", error=str(e))
            raise

    async def save_state(self, state):
        """
        Save meeting state for persistence.

        Args:
            state: MeetingState object to save

        Returns:
            Success status
        """
        if not self._initialized:
            await self.initialize()

        try:
            result = await self.state_store.save_state(state)
            logger.debug("Meeting state saved", meeting_id=state.meeting_id)
            return result

        except Exception as e:
            logger.error("Failed to save meeting state", error=str(e))
            raise

    async def update_participant_status(
        self, meeting_id: str, status: str, metadata: Optional[Dict] = None
    ):
        """
        Update this agent's participant status in a meeting.

        Args:
            meeting_id: Target meeting identifier
            status: New status (e.g., "active", "speaking", "inactive")
            metadata: Optional additional metadata

        Returns:
            Updated meeting state
        """
        state = await self.load_state(meeting_id)
        if not state:
            raise ValueError(f"Meeting {meeting_id} not found")

        if self.agent_id in state.participants:
            state.participants[self.agent_id].state = status
            if metadata:
                state.participants[self.agent_id].metadata.update(metadata)
            state.participants[self.agent_id].last_spoke = datetime.utcnow()

            await self.save_state(state)
            logger.info("Participant status updated", agent_id=self.agent_id, status=status)
            return state
        else:
            logger.warning("Agent not found in meeting participants", agent_id=self.agent_id)
            return state

    # === Specialist Consultant Methods ===

    async def invite_specialist(self, meeting_id: str, specialist_id: str) -> Dict[str, Any]:
        """
        Invite a specialist consultant to the meeting.

        Args:
            meeting_id: Target meeting identifier
            specialist_id: Specialist to invite ("kahneman", "arielly", etc.)

        Returns:
            Invitation response data
        """
        if not self._initialized:
            await self.initialize()

        if not hasattr(self, "specialist_inviter"):
            raise RuntimeError("Specialist consultants not configured")

        try:
            # Create a mock meeting conductor for specialist invitation
            # In real implementation, this would use the actual orchestrator
            result = await self.specialist_inviter.invite_specialist(
                meeting_id=meeting_id, specialist_id=specialist_id
            )
            logger.info("Specialist invited", specialist_id=specialist_id, meeting_id=meeting_id)
            return result

        except Exception as e:
            logger.error("Failed to invite specialist", error=str(e))
            raise

    async def invite_kahneman(self, meeting_id: str) -> Dict[str, Any]:
        """Invite Daniel Kahneman (behavioral economics expert)."""
        return await self.invite_specialist(meeting_id, "kahneman")

    async def invite_arielly(self, meeting_id: str) -> Dict[str, Any]:
        """Invite Dan Ariely (behavioral psychology expert)."""
        return await self.invite_specialist(meeting_id, "arielly")

    # === Scheduling Methods ===

    async def schedule_recurring_meeting(
        self, meeting_id: str, cron_expression: str, participants: List[str], **kwargs
    ) -> Dict[str, Any]:
        """
        Schedule a recurring meeting.

        Args:
            meeting_id: Unique meeting identifier
            cron_expression: Cron expression for scheduling
            participants: List of participant agent IDs
            **kwargs: Additional meeting configuration

        Returns:
            Scheduling response data
        """
        if not self._initialized:
            await self.initialize()

        try:
            result = await self.scheduler.schedule_meeting(
                meeting_id=meeting_id,
                cron_expression=cron_expression,
                participants=participants,
                **kwargs,
            )
            logger.info("Recurring meeting scheduled", meeting_id=meeting_id, cron=cron_expression)
            return result

        except Exception as e:
            logger.error("Failed to schedule meeting", error=str(e))
            raise

    async def schedule_daily_standup(
        self,
        meeting_id: str = "daily-standup",
        participants: Optional[List[str]] = None,
        time: str = "09:00",
    ) -> Dict[str, Any]:
        """
        Schedule daily standup meeting at 9 AM on weekdays.

        Args:
            meeting_id: Meeting identifier (default: "daily-standup")
            participants: List of participants (default: common team)
            time: Time in HH:MM format (default: "09:00")

        Returns:
            Scheduling response data
        """
        hour, minute = time.split(":")
        cron = f"{minute} {hour} * * 1-5"  # Weekdays at specified time
        participants = participants or ["alice", "bob", "charlie"]  # Default team

        return await self.schedule_recurring_meeting(
            meeting_id=meeting_id,
            cron_expression=cron,
            participants=participants,
            meeting_config={"duration_minutes": 15, "rounds": 2},
        )

    # === Utility Methods ===

    def is_configured(self) -> Dict[str, bool]:
        """
        Check which components are properly configured.

        Returns:
            Configuration status for each component
        """
        return {
            "state_store": bool(self.database_url),
            "mattermost": bool(self.mattermost_url and self.mattermost_token),
            "specialists": bool(self.anthropic_api_key),
            "initialized": self._initialized,
        }

    async def health_check(self) -> Dict[str, Any]:
        """
        Perform health check on all components.

        Returns:
            Health status of all components
        """
        health = {"agent_id": self.agent_id, "initialized": self._initialized, "components": {}}

        if self._initialized:
            # Check state store
            try:
                await self.state_store._fetch_with_retry("SELECT 1", fetch_one=True)
                health["components"]["state_store"] = "healthy"
            except Exception as e:
                health["components"]["state_store"] = f"unhealthy: {e}"

            # Check Mattermost if configured
            if hasattr(self, "websocket_client"):
                try:
                    connected = self.websocket_client.is_connected()
                    health["components"]["mattermost"] = (
                        "connected" if connected else "disconnected"
                    )
                except Exception as e:
                    health["components"]["mattermost"] = f"error: {e}"

            # Check scheduler
            try:
                jobs = await self.scheduler.get_scheduled_jobs()
                health["components"]["scheduler"] = f"running ({len(jobs)} jobs)"
            except Exception as e:
                health["components"]["scheduler"] = f"error: {e}"

        return health


# Convenience instance for direct import
toolbelt = MorningMeetingToolbelt()


# Export key functions for easy access
async def send_public(message: str, meeting_id: str, **kwargs) -> Dict[str, Any]:
    """Send public message using global toolbelt instance."""
    return await toolbelt.send_public(message, meeting_id, **kwargs)


async def send_private(
    message: str, recipient_id: str, meeting_id: str, **kwargs
) -> Dict[str, Any]:
    """Send private message using global toolbelt instance."""
    return await toolbelt.send_private(message, recipient_id, meeting_id, **kwargs)


async def invite_specialist(meeting_id: str, specialist_id: str) -> Dict[str, Any]:
    """Invite specialist using global toolbelt instance."""
    return await toolbelt.invite_specialist(meeting_id, specialist_id)


async def load_state(meeting_id: str):
    """Load meeting state using global toolbelt instance."""
    return await toolbelt.load_state(meeting_id)


async def save_state(state):
    """Save meeting state using global toolbelt instance."""
    return await toolbelt.save_state(state)
