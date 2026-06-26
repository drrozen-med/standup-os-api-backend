"""
Platform Abstraction Layer for Multi-Platform Chat Backend Support

This module provides platform-agnostic interfaces for the Morning Meeting Service
to communicate with different chat platforms (Mattermost, Rocket.Chat, Zulip).

Architecture:
    - PlatformMessage: Unified message format across all platforms
    - PlatformAdapter: Abstract base class defining platform interface
    - PlatformAdapterManager: Factory for creating platform-specific adapters

Usage:
    # Create adapter based on PLATFORM environment variable
    platform = os.getenv("PLATFORM", "mattermost")
    config = load_platform_config(platform)
    adapter = await PlatformAdapterManager.create_adapter(platform, config)
    await adapter.connect()
    await adapter.subscribe_to_channel(channel_id, callback)
"""

from abc import ABC, abstractmethod
from typing import Any, Callable, Optional
from pydantic import BaseModel, Field
import structlog

logger = structlog.get_logger(__name__)


class PlatformMessage(BaseModel):
    """
    Unified message format across all platforms.

    This model standardizes messages from different chat platforms into a
    consistent format for the Morning Meeting Service. Each message contains
    core fields that all platforms support, plus platform-specific metadata.

    Attributes:
        platform: Platform name (mattermost, rocketchat, zulip)
        channel_id: Channel/room/stream ID where message was sent
        sender_id: Unique user ID from platform
        sender_name: Display name of sender
        content: Message text content
        timestamp: Unix timestamp (seconds since epoch)
        message_id: Unique message ID from platform
        metadata: Platform-specific metadata (reactions, thread info, etc.)

    Example:
        msg = PlatformMessage(
            platform="mattermost",
            channel_id="channel-123",
            sender_id="user-456",
            sender_name="Shani Agent",
            content="Hello everyone",
            timestamp=1737772800.0,
            message_id="post-789"
        )
    """

    platform: str = Field(
        ...,
        description="Platform name: mattermost, rocketchat, zulip"
    )
    channel_id: str = Field(
        ...,
        description="Channel/room/stream ID where message was sent"
    )
    sender_id: str = Field(
        ...,
        description="Sender user ID from platform"
    )
    sender_name: str = Field(
        ...,
        description="Sender display name"
    )
    content: str = Field(
        ...,
        description="Message text content"
    )
    timestamp: float = Field(
        ...,
        description="Unix timestamp (seconds since epoch)"
    )
    message_id: str = Field(
        ...,
        description="Unique message ID from platform"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Platform-specific metadata (reactions, thread info, etc.)"
    )


class PlatformAdapter(ABC):
    """
    Abstract base class for platform adapters.

    All platform adapters (Mattermost, Rocket.Chat, Zulip) must implement
    this interface to ensure consistent behavior across platforms.

    Implementations must handle:
    - WebSocket connection and authentication
    - Message sending and receiving
    - Channel subscription management
    - Connection health monitoring
    - Graceful disconnection and cleanup

    Lifecycle:
        1. Create adapter instance with config
        2. Call connect() to establish connection
        3. Call subscribe_to_channel() for each channel
        4. Send/receive messages as needed
        5. Call disconnect() when done
    """

    @abstractmethod
    async def connect(self) -> None:
        """
        Establish WebSocket connection and authenticate.

        This method should:
        - Connect to platform's WebSocket endpoint
        - Perform authentication (token, API key, etc.)
        - Set up connection state (is_connected flag, etc.)
        - Raise MattermostAuthError or similar if authentication fails

        Raises:
            ConnectionError: If connection fails
            AuthError: If authentication fails
            TimeoutError: If connection times out
        """
        pass

    @abstractmethod
    async def send_message(self, channel_id: str, content: str) -> str:
        """
        Send message to channel.

        Args:
            channel_id: Target channel/room/stream ID
            content: Message text content

        Returns:
            Message ID from platform (for tracking)

        Raises:
            RuntimeError: If not connected
            ValueError: If channel_id or content invalid
            ConnectionError: If send fails
        """
        pass

    @abstractmethod
    async def subscribe_to_channel(
        self,
        channel_id: str,
        callback: Callable[[PlatformMessage], Any]
    ) -> None:
        """
        Subscribe to channel messages and invoke callback on each message.

        The callback receives a PlatformMessage object with unified format.
        Platform-specific message format should be converted to PlatformMessage
        before invoking callback.

        Args:
            channel_id: Channel/room/stream ID to subscribe to
            callback: Async function to call for each message

        Callback signature:
            async def callback(message: PlatformMessage):
                # Handle message
                pass

        Raises:
            RuntimeError: If not connected
            ValueError: If channel_id invalid
        """
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        """
        Close WebSocket connection and cleanup resources.

        This method should:
        - Close WebSocket connection gracefully
        - Clear connection state
        - Stop any background tasks (monitoring, polling, etc.)
        - Release resources

        Safe to call multiple times (idempotent).
        """
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """
        Check if connection is alive.

        Returns:
            True if connection is alive and healthy

        Note:
            This should be a lightweight check (ping/pong, state flag, etc.)
            not a full connection attempt.
        """
        pass


class PlatformAdapterManager:
    """
    Factory for creating platform adapters based on environment configuration.

    This manager centralizes adapter creation logic and provides a single
    entry point for platform adapter instantiation. It uses the PLATFORM
    environment variable to determine which adapter to create.

    Supported Platforms:
        - mattermost: Mattermost adapter (WebSocket)
        - rocketchat: Rocket.Chat adapter (DDP protocol)
        - zulip: Zulip adapter (event queue polling)

    Usage:
        # Load config from environment
        platform = os.getenv("PLATFORM", "mattermost")
        config = {
            "mattermost_url": os.getenv("MATTERMOST_URL"),
            "mattermost_token": os.getenv("MATTERMOST_TOKEN"),
            "mattermost_team": os.getenv("MATTERMOST_TEAM")
        }

        # Create adapter
        adapter = await PlatformAdapterManager.create_adapter(platform, config)

        # Use adapter
        await adapter.connect()
        await adapter.subscribe_to_channel(channel_id, callback)
    """

    SUPPORTED_PLATFORMS = ["mattermost", "rocketchat", "zulip"]

    @staticmethod
    async def create_adapter(platform: str, config: dict[str, Any]) -> PlatformAdapter:
        """
        Create platform adapter based on PLATFORM environment variable.

        This factory method instantiates the appropriate adapter class based
        on the platform name. It validates required config fields and raises
        helpful errors if configuration is missing.

        Args:
            platform: Platform name (mattermost, rocketchat, zulip)
            config: Configuration dict with platform-specific credentials

        Config Format:
            Mattermost:
                {
                    "mattermost_url": "https://mattermost.example.com",
                    "mattermost_token": "bot-token-here",
                    "mattermost_team": "team-name"
                }
            Rocket.Chat:
                {
                    "rocketchat_url": "wss://rocketchat.example.com/websocket",
                    "rocketchat_token": "auth-token-here",
                    "rocketchat_room": "room-id-here"
                }
            Zulip:
                {
                    "zulip_url": "https://zulip.example.com",
                    "zulip_api_key": "api-key-here",
                    "zulip_email": "bot@example.com"
                }

        Returns:
            PlatformAdapter instance

        Raises:
            ValueError: If platform is not supported or config missing required fields

        Example:
            config = {
                "mattermost_url": "https://mattermost.example.com",
                "mattermost_token": "abc123",
                "mattermost_team": "engineering"
            }
            adapter = await PlatformAdapterManager.create_adapter("mattermost", config)
        """
        platform = platform.lower()

        if platform == "mattermost":
            from communication.mattermost_adapter import MattermostAdapter

            # Validate required config
            required = ["mattermost_url", "mattermost_token", "mattermost_team"]
            missing = [k for k in required if k not in config]
            if missing:
                raise ValueError(
                    f"Missing required Mattermost config: {missing}. "
                    f"Required: {required}"
                )

            return MattermostAdapter(
                url=config["mattermost_url"],
                token=config["mattermost_token"],
                team_name=config["mattermost_team"]
            )

        elif platform == "rocketchat":
            # Placeholder for future implementation in Plan 08-02B
            from communication.rocketchat_adapter import RocketChatAdapter

            # Validate required config
            required = ["rocketchat_url", "rocketchat_token", "rocketchat_room"]
            missing = [k for k in required if k not in config]
            if missing:
                raise ValueError(
                    f"Missing required Rocket.Chat config: {missing}. "
                    f"Required: {required}"
                )

            return RocketChatAdapter(
                url=config["rocketchat_url"],
                token=config["rocketchat_token"],
                room_id=config["rocketchat_room"]
            )

        elif platform == "zulip":
            # Placeholder for future implementation in Plan 08-02B
            from communication.zulip_adapter import ZulipAdapter

            # Validate required config
            required = ["zulip_url", "zulip_api_key", "zulip_email"]
            missing = [k for k in required if k not in config]
            if missing:
                raise ValueError(
                    f"Missing required Zulip config: {missing}. "
                    f"Required: {required}"
                )

            return ZulipAdapter(
                realm_url=config["zulip_url"],
                api_key=config["zulip_api_key"],
                email=config["zulip_email"]
            )

        else:
            raise ValueError(
                f"Unsupported platform: {platform}. "
                f"Supported: {self.SUPPORTED_PLATFORMS}"
            )
