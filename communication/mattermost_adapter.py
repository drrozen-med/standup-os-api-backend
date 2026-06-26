"""
Mattermost Platform Adapter

This module implements the PlatformAdapter interface for Mattermost chat platform.
It extracts and refactors existing WebSocket code from websocket_client.py into
the unified platform abstraction layer.

Key Features:
- WebSocket connection with bot token authentication
- Real-time message reception via WebSocket events
- Message sending via WebSocket (not REST API)
- Message subscription with callback dispatch
- Platform-specific event to PlatformMessage conversion
- Connection health monitoring

Architecture:
    - Inherits from PlatformAdapter ABC
    - Uses websockets library for WebSocket connection
    - Converts Mattermost events to unified PlatformMessage format
    - Maintains compatibility with existing error handling

Usage:
    adapter = MattermostAdapter(
        url="https://mattermost.example.com",
        token="bot-token-here",
        team_name="engineering"
    )
    await adapter.connect()
    await adapter.subscribe_to_channel("channel-id", callback)
    await adapter.send_message("channel-id", "Hello world")
    await adapter.disconnect()
"""

import asyncio
import json
import time
import websockets
from typing import Any, Callable, Optional
import structlog

from .platform_abstraction import PlatformAdapter, PlatformMessage
from chat_backend.error_handler import (
    MattermostError,
    MattermostAuthError,
    MattermostConnectionClosedError,
    classify_error
)

logger = structlog.get_logger(__name__)


class MattermostAdapter(PlatformAdapter):
    """
    Mattermost platform adapter using WebSocket.

    This adapter implements the PlatformAdapter interface for Mattermost
    chat platform. It extracts existing WebSocket logic from websocket_client.py
    and refactors it to use the unified platform abstraction layer.

    Features:
    - WebSocket connection with bot token authentication
    - Real-time message reception and dispatch
    - Message sending via WebSocket
    - Message subscription with callback pattern
    - Mattermost event to PlatformMessage conversion
    - Connection health monitoring

    Attributes:
        url: Mattermost server URL (https://mattermost.example.com)
        token: Bot authentication token
        team_name: Mattermost team name
        websocket: WebSocket connection instance
        connected: Connection status flag
        message_callbacks: List of message callbacks for dispatch

    Example:
        adapter = MattermostAdapter(
            url="https://mattermost.example.com",
            token="abc123token",
            team_name="engineering"
        )
        await adapter.connect()

        async def handle_message(msg: PlatformMessage):
            print(f"Received: {msg.content}")

        await adapter.subscribe_to_channel("channel-id", handle_message)
        await adapter.send_message("channel-id", "Hello world")
        await adapter.disconnect()
    """

    def __init__(self, url: str, token: str, team_name: str):
        """
        Initialize Mattermost adapter.

        Args:
            url: Mattermost server URL (https://mattermost.example.com)
            token: Bot authentication token
            team_name: Mattermost team name (for channel context)
        """
        self.url = url
        self.token = token
        self.team_name = team_name
        self.websocket: Optional[websockets.WebSocketClientProtocol] = None
        self.connected = False
        self.message_callbacks: list[Callable[[PlatformMessage], Any]] = []
        self._listener_task: Optional[asyncio.Task] = None
        self.logger = logger.bind(component="MattermostAdapter", team_name=team_name)

    async def connect(self) -> None:
        """
        Establish WebSocket connection and authenticate.

        Connection process:
        1. Build WebSocket URL from server URL
        2. Connect with authentication token in header
        3. Send authentication challenge message
        4. Wait for hello event (authentication confirmation)

        WebSocket URL Format:
            https://mattermost.example.com -> wss://mattermost.example.com/api/v4/websocket
            http://mattermost.example.com -> ws://mattermost.example.com/api/v4/websocket

        Raises:
            MattermostAuthError: Authentication fails
            MattermostConnectionClosedError: Connection closes
            MattermostError: Other connection errors
        """
        try:
            # Build WebSocket URL
            ws_url = self._build_websocket_url()
            self.logger.info("Connecting to Mattermost WebSocket", url=ws_url)

            # Connect with authentication header
            headers = {"Authorization": f"Bearer {self.token}"}
            self.websocket = await websockets.connect(
                ws_url,
                extra_headers=headers,
                ping_interval=20,  # Send ping every 20s
                ping_timeout=20,   # Wait 20s for pong response
                close_timeout=10   # Wait 10s for close handshake
            )

            # Authenticate
            await self._authenticate()

            # Mark as connected
            self.connected = True
            self.logger.info("Mattermost WebSocket connection established")

        except websockets.exceptions.ConnectionClosed as e:
            self.connected = False
            error = MattermostConnectionClosedError(
                f"Connection closed: {e}",
                details={"code": e.code, "reason": e.reason}
            )
            self.logger.error("WebSocket connection closed", error=error.to_dict())
            raise error

        except Exception as e:
            self.connected = False
            classified_error = classify_error(e)
            self.logger.error(
                "Connection failed",
                error=str(e),
                error_type=type(e).__name__,
                classified=classified_error.to_dict()
            )
            raise classified_error

    def _build_websocket_url(self) -> str:
        """
        Build WebSocket URL from server URL.

        Converts:
            https://mattermost.example.com -> wss://mattermost.example.com/api/v4/websocket
            http://mattermost.example.com -> ws://mattermost.example.com/api/v4/websocket

        Returns:
            WebSocket URL
        """
        return f"{self.url.replace('https://', 'wss://').replace('http://', 'ws://')}/api/v4/websocket"

    async def _authenticate(self):
        """
        Send authentication challenge and wait for hello event.

        Authentication flow:
        1. Send authentication_challenge action with bot token
        2. Wait for response event
        3. Verify event is 'hello' (authentication successful)
        4. Raise error if authentication fails

        Raises:
            MattermostAuthError: Authentication fails
        """
        auth_message = {
            "seq": 1,
            "action": "authentication_challenge",
            "data": {"token": self.token}
        }

        try:
            await self.websocket.send(json.dumps(auth_message))
            self.logger.debug("Authentication challenge sent")

            # Wait for hello event
            response = await self.websocket.recv()
            data = json.loads(response)

            event_type = data.get("event")

            if event_type != "hello":
                raise MattermostAuthError(
                    f"Authentication failed: expected 'hello' event, got '{event_type}'",
                    details={"response": data}
                )

            self.logger.info(
                "WebSocket authenticated successfully",
                server_version=data.get("data", {}).get("server_version", "unknown")
            )

        except MattermostAuthError:
            raise
        except Exception as e:
            raise MattermostAuthError(
                f"Authentication error: {str(e)}",
                details={"original_error": type(e).__name__}
            )

    async def send_message(self, channel_id: str, content: str) -> str:
        """
        Send message to Mattermost channel via WebSocket.

        Note: Mattermost WebSocket doesn't return message IDs directly.
        This method generates a proxy ID using timestamp for tracking.

        Args:
            channel_id: Target channel ID
            content: Message text content

        Returns:
            Message ID (proxy: mattermost-{timestamp_ms})

        Raises:
            RuntimeError: If not connected
            MattermostError: If send fails
        """
        if not self.connected:
            raise RuntimeError("Not connected to Mattermost")

        message = {
            "seq": 2,
            "action": "post_action",
            "data": {
                "channel_id": channel_id,
                "message": content
            }
        }

        try:
            await self.websocket.send(json.dumps(message))

            # Generate proxy message ID (Mattermost doesn't return IDs via WebSocket)
            message_id = f"mattermost-{int(time.time() * 1000)}"

            self.logger.debug(
                "Sent message to Mattermost",
                channel_id=channel_id,
                message_id=message_id
            )
            return message_id

        except Exception as e:
            self.logger.error(
                "Failed to send message",
                channel_id=channel_id,
                error=str(e),
                error_type=type(e).__name__
            )
            raise MattermostError(f"Failed to send message: {e}") from e

    async def subscribe_to_channel(
        self,
        channel_id: str,
        callback: Callable[[PlatformMessage], Any]
    ) -> None:
        """
        Subscribe to Mattermost channel messages.

        This method stores the callback and starts a background listener task
        that receives WebSocket events, converts them to PlatformMessage format,
        and dispatches them to the callback.

        Args:
            channel_id: Channel ID to subscribe to
            callback: Async function to call for each message

        Callback signature:
            async def callback(message: PlatformMessage):
                # Handle message
                pass

        Note:
            This starts a background task that runs until disconnect() is called.
            Multiple calls to subscribe_to_channel will add multiple callbacks.
        """
        # Store callback for message processing
        self.message_callbacks.append(callback)

        # Start message listener if not already running
        if self._listener_task is None or self._listener_task.done():
            self._listener_task = asyncio.create_task(self._message_listener(channel_id))
            self.logger.info(
                "Started message listener",
                channel_id=channel_id,
                callbacks=len(self.message_callbacks)
            )

    async def _message_listener(self, channel_id: str):
        """
        Listen for messages and invoke callbacks.

        This background task:
        1. Receives WebSocket messages
        2. Parses JSON events
        3. Filters for 'posted' events (new messages)
        4. Converts to PlatformMessage format
        5. Invokes all registered callbacks

        Runs until connection closes or error occurs.

        Args:
            channel_id: Channel ID to listen to
        """
        while self.connected:
            try:
                message_raw = await self.websocket.recv()
                message_data = json.loads(message_raw)

                # Filter for posted events (new messages)
                if message_data.get("event") != "posted":
                    continue

                # Extract post data
                post_data = message_data.get("data", {}).get("post")
                if not post_data:
                    continue

                # Parse post (may be string or dict)
                post = json.loads(post_data) if isinstance(post_data, str) else post_data

                # Convert to PlatformMessage format
                unified = PlatformMessage(
                    platform="mattermost",
                    channel_id=post.get("channel_id", channel_id),
                    sender_id=post.get("user_id", ""),
                    sender_name="",  # Would need user profile API for display name
                    content=post.get("message", ""),
                    timestamp=post.get("create_at", 0) / 1000,  # Convert ms to s
                    message_id=post.get("id", ""),
                    metadata={
                        "channel_id": channel_id,
                        "team_name": self.team_name,
                        "type": post.get("type", ""),
                        "props": post.get("props", {})
                    }
                )

                # Invoke all callbacks
                for cb in self.message_callbacks:
                    try:
                        result = cb(unified)
                        if asyncio.iscoroutine(result):
                            await result
                    except Exception as e:
                        self.logger.error(
                            "Callback error",
                            callback=str(cb),
                            error=str(e),
                            error_type=type(e).__name__
                        )

            except websockets.exceptions.ConnectionClosed:
                self.logger.warning("Mattermost WebSocket connection closed")
                break
            except Exception as e:
                self.logger.error(
                    "Error in Mattermost message listener",
                    error=str(e),
                    error_type=type(e).__name__
                )

    async def disconnect(self) -> None:
        """
        Close WebSocket connection and cleanup resources.

        This method:
        1. Stops message listener task
        2. Closes WebSocket connection
        3. Clears connection state
        4. Clears callbacks

        Safe to call multiple times (idempotent).
        """
        if not self.connected and not self.websocket:
            self.logger.debug("Already disconnected")
            return

        self.logger.info("Disconnecting from Mattermost")
        self.connected = False

        # Stop listener task
        if self._listener_task and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None

        # Close WebSocket
        if self.websocket:
            try:
                await self.websocket.close()
                self.logger.info("WebSocket connection closed")
            except Exception as e:
                self.logger.error(
                    "Error closing WebSocket",
                    error=str(e),
                    error_type=type(e).__name__
                )
            finally:
                self.websocket = None

        # Clear callbacks
        self.message_callbacks.clear()

    async def health_check(self) -> bool:
        """
        Check if WebSocket connection is alive.

        Returns:
            True if connection is alive (connected and WebSocket not closed)
        """
        return self.connected and self.websocket and not self.websocket.closed
