"""
Message Router Module for Multi-Platform Chat Backend Support

This module provides message routing and dispatch functionality for handling
different types of messages (public, private, background, system) across
multiple platforms via the platform abstraction layer.

DEPRECATED: Direct MattermostWebSocketClient usage has been replaced with
platform adapters. Use PlatformAdapterManager for platform-agnostic routing.

Migration:
    OLD: Direct MattermostWebSocketClient instantiation
    NEW: PlatformAdapterManager.create_adapter(platform, config)
"""

import asyncio
import os
from typing import Callable, Awaitable, Optional, Dict, List, Any
from enum import Enum
import structlog

logger = structlog.get_logger()

# Import platform abstraction for multi-platform support
try:
    from communication.platform_abstraction import PlatformAdapterManager, PlatformMessage
    PLATFORM_ABSTRACTION_AVAILABLE = True
except ImportError:
    # Fallback if communication module not available
    PLATFORM_ABSTRACTION_AVAILABLE = False
    logger.warning("Platform abstraction layer not available, using legacy mode")


class MessageType(Enum):
    """
    Message types for routing.

    Types:
        PUBLIC: Overt channel - all participants see (COMM-01)
        PRIVATE: Agent-to-agent direct message (COMM-03)
        BACKGROUND: Raise hand mechanism (COMM-02)
        SYSTEM: System notifications
    """
    PUBLIC = "public"
    PRIVATE = "private"
    BACKGROUND = "background"
    SYSTEM = "system"


class MessageRouter:
    """
    Route messages to appropriate handlers based on type.

    This router dispatches incoming WebSocket events to registered handlers
    based on the message type specified in the event props.

    Features:
    - Handler registration by message type
    - Event dispatching with error handling
    - Message props generation helpers
    - Agent-to-agent routing support

    Handler Types:
        - public_handlers: Messages everyone sees (COMM-01)
        - private_handlers: Direct agent messages (COMM-03)
        - background_handlers: Raise hand, priority signals (COMM-02)
        - system_handlers: System notifications

    Attributes:
        public_handlers: List of handlers for public messages
        private_handlers: List of handlers for private messages
        background_handlers: List of handlers for background signals
        system_handlers: List of handlers for system messages
    """

    def __init__(self, log: Optional[structlog.stdlib.BoundLogger] = None):
        """
        Initialize message router.

        Args:
            log: Optional logger instance
        """
        self.logger = log or logger.bind(component="MessageRouter")

        # Handler registry by message type
        self.public_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.private_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.background_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.system_handlers: List[Callable[[dict], Awaitable[None]]] = []

        self.logger.info("MessageRouter initialized")

    def register_public_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """
        Register handler for public channel messages (COMM-01).

        Public messages are visible to all participants in the meeting.
        These are the main messages sent during status updates and
        goal alignment discussions.

        Args:
            handler: Async function that takes event dictionary

        Example:
            async def handle_public(event):
                post = event["data"]["post"]
                print(f"Public: {post['message']}")

            router.register_public_handler(handle_public)
        """
        self.public_handlers.append(handler)
        self.logger.info(
            "Public handler registered",
            handler=str(handler),
            total_public_handlers=len(self.public_handlers)
        )

    def register_private_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """
        Register handler for private messages (COMM-03).

        Private messages are agent-to-agent direct messages. These are
        logged to memory for transparency but only visible to the
        intended recipient.

        Args:
            handler: Async function that takes event dictionary

        Example:
            async def handle_private(event):
                post = event["data"]["post"]
                print(f"Private from {post['props']['from_agent']}")
        """
        self.private_handlers.append(handler)
        self.logger.info(
            "Private handler registered",
            handler=str(handler),
            total_private_handlers=len(self.private_handlers)
        )

    def register_background_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """
        Register handler for background signals (COMM-02).

        Background signals include raise hand, priority alerts, and
        other non-verbal communication mechanisms.

        Args:
            handler: Async function that takes event dictionary

        Example:
            async def handle_background(event):
                signal = event["data"]["post"]["props"]["signal_type"]
                print(f"Background signal: {signal}")
        """
        self.background_handlers.append(handler)
        self.logger.info(
            "Background handler registered",
            handler=str(handler),
            total_background_handlers=len(self.background_handlers)
        )

    def register_system_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """
        Register handler for system notifications.

        System notifications include meeting state changes,
        errors, and other system-level messages.

        Args:
            handler: Async function that takes event dictionary
        """
        self.system_handlers.append(handler)
        self.logger.info(
            "System handler registered",
            handler=str(handler),
            total_system_handlers=len(self.system_handlers)
        )

    async def route_event(self, event: dict):
        """
        Route WebSocket event to appropriate handlers.

        Event structure from Mattermost:
        {
            "event": "posted",
            "data": {
                "post": {
                    "id": "...",
                    "channel_id": "...",
                    "message": "...",
                    "props": {
                        "type": "public|private|background",
                        "agent": "...",
                        ...
                    }
                }
            }
        }

        This method extracts the message type from props and dispatches
        the event to the appropriate handler list.

        Args:
            event: Mattermost WebSocket event dictionary

        Routing Logic:
            1. Check if event is "posted" (ignore other events)
            2. Extract props from post data
            3. Get message type from props (default: public)
            4. Route to appropriate handlers
        """
        event_type = event.get("event")

        # Ignore non-post events (typing, status, etc.)
        if event_type != "posted":
            self.logger.debug("Ignoring non-post event", event_type=event_type)
            return

        post_data = event.get("data", {}).get("post", {})
        props = post_data.get("props", {})

        # Determine message type from props or default to public
        message_type_str = props.get("type", MessageType.PUBLIC.value)

        try:
            message_type = MessageType(message_type_str)
        except ValueError:
            self.logger.warning(
                "Unknown message type, defaulting to public",
                message_type=message_type_str,
                post_id=post_data.get("id")
            )
            message_type = MessageType.PUBLIC

        # Route to appropriate handlers
        if message_type == MessageType.PUBLIC:
            self.logger.debug("Routing to public handlers", post_id=post_data.get("id"))
            await self._dispatch_to_handlers(self.public_handlers, event)

        elif message_type == MessageType.PRIVATE:
            # Check if this message is for us (agent-to-agent routing)
            target_agent = props.get("target_agent")
            if target_agent:
                self.logger.debug(
                    "Routing to private handlers",
                    post_id=post_data.get("id"),
                    target_agent=target_agent
                )
                await self._dispatch_to_handlers(self.private_handlers, event)
            else:
                self.logger.warning(
                    "Private message missing target_agent",
                    post_id=post_data.get("id")
                )

        elif message_type == MessageType.BACKGROUND:
            # Background signal (raise hand, etc.)
            signal_type = props.get("signal_type", "unknown")
            self.logger.debug(
                "Routing to background handlers",
                post_id=post_data.get("id"),
                signal_type=signal_type
            )
            await self._dispatch_to_handlers(self.background_handlers, event)

        else:
            # System notification
            self.logger.debug("Routing to system handlers", post_id=post_data.get("id"))
            await self._dispatch_to_handlers(self.system_handlers, event)

    async def _dispatch_to_handlers(
        self,
        handlers: List[Callable[[dict], Awaitable[None]]],
        event: dict
    ):
        """
        Dispatch event to all registered handlers.

        Each handler is called asynchronously. If a handler raises an
        exception, it is logged but does not prevent other handlers
        from running.

        Args:
            handlers: List of async handler functions
            event: Event dictionary to dispatch
        """
        if not handlers:
            self.logger.debug("No handlers registered for this event type")
            return

        for handler in handlers:
            try:
                await handler(event)
            except Exception as e:
                self.logger.error(
                    "Handler error",
                    handler=str(handler),
                    error=str(e),
                    error_type=type(e).__name__,
                    event_id=event.get("data", {}).get("post", {}).get("id", "unknown")
                )
                # Continue with other handlers

    def create_public_message(
        self,
        message: str,
        agent_id: Optional[str] = None,
        meeting_id: Optional[str] = None
    ) -> dict:
        """
        Create props for public message (COMM-01).

        Public messages are visible to all participants in the channel.
        These are used for status updates, goal discussions, etc.

        Args:
            message: Message content (for reference, not sent)
            agent_id: Agent identifier (e.g., "shani", "sergey")
            meeting_id: Meeting identifier

        Returns:
            Props dictionary for use with create_post()

        Example:
            props = router.create_public_message(
                message="Hello everyone",
                agent_id="shani",
                meeting_id="morning-meeting-2025-01-23"
            )
            await rest_client.create_post(
                channel_id="...",
                message="Hello everyone",
                props=props
            )
        """
        props = {"type": MessageType.PUBLIC.value}

        if agent_id:
            props["agent"] = agent_id
        if meeting_id:
            props["meeting_id"] = meeting_id

        return props

    def create_private_message(
        self,
        message: str,
        from_agent: str,
        to_agent: str,
        meeting_id: Optional[str] = None
    ) -> dict:
        """
        Create props for private message (COMM-03).

        Private messages are logged to memory for transparency but
        only the intended recipient should respond.

        Args:
            message: Message content (for reference, not sent)
            from_agent: Sender agent ID
            to_agent: Recipient agent ID
            meeting_id: Meeting identifier

        Returns:
            Props dictionary for use with create_post()

        Example:
            props = router.create_private_message(
                message="Check this out",
                from_agent="shani",
                to_agent="sergey"
            )
            await rest_client.create_post(
                channel_id="...",
                message="Check this out",
                props=props
            )
        """
        props = {
            "type": MessageType.PRIVATE.value,
            "from_agent": from_agent,
            "to_agent": to_agent
        }

        if meeting_id:
            props["meeting_id"] = meeting_id

        return props

    def create_background_signal(
        self,
        signal_type: str,
        agent_id: str,
        meeting_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> dict:
        """
        Create props for background signal (COMM-02).

        Background signals include raise hand, priority alerts, and
        other non-verbal communication mechanisms.

        Args:
            signal_type: Type of signal ("raise_hand", "priority", etc.)
            agent_id: Agent sending the signal
            meeting_id: Meeting identifier
            metadata: Optional additional metadata

        Returns:
            Props dictionary for use with create_post()

        Example:
            props = router.create_background_signal(
                signal_type="raise_hand",
                agent_id="shani",
                meeting_id="morning-meeting-2025-01-23"
            )
            await rest_client.create_post(
                channel_id="...",
                message="",
                props=props
            )
        """
        props = {
            "type": MessageType.BACKGROUND.value,
            "signal_type": signal_type,
            "agent_id": agent_id
        }

        if meeting_id:
            props["meeting_id"] = meeting_id

        if metadata:
            props.update(metadata)

        return props


class PlatformMessageRouter:
    """
    Platform-agnostic message router using abstraction layer.

    This router uses the PlatformAdapterManager to provide multi-platform
    support (Mattermost, Rocket.Chat, Zulip) through a unified interface.

    Features:
    - Environment-based platform selection (PLATFORM env var)
    - Platform adapter lifecycle management
    - Platform message to internal message format conversion
    - Handler registration by message type
    - Connection health monitoring

    DEPRECATED: Direct MattermostWebSocketClient usage has been replaced with
    platform adapters. Use PlatformMessageRouter for new code.

    Migration:
        OLD: Direct MattermostWebSocketClient instantiation
        NEW: PlatformMessageRouter() with PLATFORM env var

    Attributes:
        adapter: Platform adapter instance (MattermostAdapter, etc.)
        platform: Platform name (mattermost, rocketchat, zulip)
        public_handlers: List of handlers for public messages
        private_handlers: List of handlers for private messages
        background_handlers: List of handlers for background signals
        system_handlers: List of handlers for system messages

    Example:
        router = PlatformMessageRouter()
        await router.connect()

        async def handle_public(event):
            print(f"Public: {event['content']}")

        router.register_public_handler(handle_public)
        await router.subscribe_to_channel("channel-id")
    """

    def __init__(self, log: Optional[structlog.stdlib.BoundLogger] = None):
        """
        Initialize platform message router.

        Reads PLATFORM environment variable to determine which adapter to create.
        Defaults to "mattermost" if PLATFORM not set.

        Args:
            log: Optional logger instance
        """
        self.logger = log or logger.bind(component="PlatformMessageRouter")

        # Determine platform from environment
        self.platform = os.getenv("PLATFORM", "mattermost").lower()

        # Load platform-specific configuration
        self.config = self._load_platform_config(self.platform)

        # Create platform adapter (lazy initialization)
        self.adapter = None
        self.connected = False

        # Handler registry by message type
        self.public_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.private_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.background_handlers: List[Callable[[dict], Awaitable[None]]] = []
        self.system_handlers: List[Callable[[dict], Awaitable[None]]] = []

        self.logger.info(
            "PlatformMessageRouter initialized",
            platform=self.platform,
            abstraction_available=PLATFORM_ABSTRACTION_AVAILABLE
        )

    def _load_platform_config(self, platform: str) -> dict:
        """
        Load platform-specific configuration from environment.

        Each platform has different required environment variables:
        - Mattermost: MATTERMOST_URL, MATTERMOST_TOKEN, MATTERMOST_TEAM
        - Rocket.Chat: ROCKETCHAT_URL, ROCKETCHAT_TOKEN, ROCKETCHAT_ROOM
        - Zulip: ZULIP_URL, ZULIP_API_KEY, ZULIP_EMAIL

        Args:
            platform: Platform name (mattermost, rocketchat, zulip)

        Returns:
            Configuration dict with platform-specific credentials

        Raises:
            ValueError: If platform is unknown or required env vars missing
        """
        if platform == "mattermost":
            config = {
                "mattermost_url": os.getenv("MATTERMOST_URL"),
                "mattermost_token": os.getenv("MATTERMOST_TOKEN"),
                "mattermost_team": os.getenv("MATTERMOST_TEAM")
            }
            required = ["mattermost_url", "mattermost_token", "mattermost_team"]
            missing = [k for k in required if not config[k]]
            if missing:
                raise ValueError(
                    f"Missing required Mattermost environment variables: {missing}"
                )
            return config

        elif platform == "rocketchat":
            config = {
                "rocketchat_url": os.getenv("ROCKETCHAT_URL"),
                "rocketchat_token": os.getenv("ROCKETCHAT_TOKEN"),
                "rocketchat_room": os.getenv("ROCKETCHAT_ROOM")
            }
            required = ["rocketchat_url", "rocketchat_token", "rocketchat_room"]
            missing = [k for k in required if not config[k]]
            if missing:
                raise ValueError(
                    f"Missing required Rocket.Chat environment variables: {missing}"
                )
            return config

        elif platform == "zulip":
            config = {
                "zulip_url": os.getenv("ZULIP_URL"),
                "zulip_api_key": os.getenv("ZULIP_API_KEY"),
                "zulip_email": os.getenv("ZULIP_EMAIL")
            }
            required = ["zulip_url", "zulip_api_key", "zulip_email"]
            missing = [k for k in required if not config[k]]
            if missing:
                raise ValueError(
                    f"Missing required Zulip environment variables: {missing}"
                )
            return config

        else:
            raise ValueError(
                f"Unknown platform: {platform}. "
                f"Supported: mattermost, rocketchat, zulip"
            )

    async def connect(self):
        """
        Connect to platform via adapter.

        Creates adapter instance and establishes connection.

        Raises:
            ValueError: If platform abstraction layer not available
            Exception: If connection fails (propagated from adapter)
        """
        if not PLATFORM_ABSTRACTION_AVAILABLE:
            raise ValueError(
                "Platform abstraction layer not available. "
                "Ensure communication/platform_abstraction.py exists."
            )

        # Create adapter via factory
        self.adapter = await PlatformAdapterManager.create_adapter(
            self.platform,
            self.config
        )

        # Establish connection
        await self.adapter.connect()
        self.connected = True

        self.logger.info(
            "Connected to platform",
            platform=self.platform
        )

    async def send_message(
        self,
        channel: str,
        message: str,
        sender_id: str = "system"
    ) -> str:
        """
        Send message via adapter.

        Args:
            channel: Channel/room/stream ID
            message: Message content
            sender_id: Sender identifier (for logging)

        Returns:
            Message ID from platform

        Raises:
            RuntimeError: If not connected
            Exception: If send fails (propagated from adapter)
        """
        if not self.connected or not self.adapter:
            raise RuntimeError("Not connected to platform")

        return await self.adapter.send_message(
            channel_id=channel,
            content=message
        )

    async def subscribe_to_channel(self, channel: str, callback):
        """
        Subscribe to channel messages via adapter.

        Wraps the platform-specific callback to convert PlatformMessage
        to internal message format expected by handlers.

        Args:
            channel: Channel/room/stream ID
            callback: Async function to call for each message

        Callback signature:
            async def callback(event: dict):
                # event has: channel, sender_id, sender_name, content, timestamp, message_id
                pass
        """
        if not self.connected or not self.adapter:
            raise RuntimeError("Not connected to platform")

        async def unified_callback(platform_message: PlatformMessage):
            """Convert PlatformMessage to internal message format."""
            # Convert to internal format
            internal_message = {
                "channel": platform_message.channel_id,
                "sender_id": platform_message.sender_id,
                "sender_name": platform_message.sender_name,
                "content": platform_message.content,
                "timestamp": platform_message.timestamp,
                "message_id": platform_message.message_id,
                "platform": platform_message.platform,
                "metadata": platform_message.metadata
            }

            # Invoke user callback
            try:
                result = callback(internal_message)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                self.logger.error(
                    "Callback error",
                    callback=str(callback),
                    error=str(e),
                    error_type=type(e).__name__
                )

        await self.adapter.subscribe_to_channel(
            channel_id=channel,
            callback=unified_callback
        )

        self.logger.info(
            "Subscribed to channel",
            channel=channel,
            platform=self.platform
        )

    async def disconnect(self):
        """
        Disconnect from platform via adapter.

        Safe to call multiple times.
        """
        if self.adapter:
            await self.adapter.disconnect()
            self.connected = False
            self.logger.info(
                "Disconnected from platform",
                platform=self.platform
            )

    async def health_check(self) -> bool:
        """
        Check platform connection via adapter.

        Returns:
            True if connection is alive
        """
        if not self.adapter:
            return False
        return await self.adapter.health_check()

    def register_public_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """Register handler for public channel messages."""
        self.public_handlers.append(handler)
        self.logger.info(
            "Public handler registered",
            handler=str(handler),
            total_public_handlers=len(self.public_handlers)
        )

    def register_private_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """Register handler for private messages."""
        self.private_handlers.append(handler)
        self.logger.info(
            "Private handler registered",
            handler=str(handler),
            total_private_handlers=len(self.private_handlers)
        )

    def register_background_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """Register handler for background signals."""
        self.background_handlers.append(handler)
        self.logger.info(
            "Background handler registered",
            handler=str(handler),
            total_background_handlers=len(self.background_handlers)
        )

    def register_system_handler(self, handler: Callable[[dict], Awaitable[None]]):
        """Register handler for system notifications."""
        self.system_handlers.append(handler)
        self.logger.info(
            "System handler registered",
            handler=str(handler),
            total_system_handlers=len(self.system_handlers)
        )
