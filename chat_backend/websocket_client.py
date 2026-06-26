"""
WebSocket Client Module for Mattermost Integration

This module provides a WebSocket client for real-time event reception from
Mattermost, including authentication, event dispatch, and connection management.
"""

import asyncio
import json
from typing import Callable, Awaitable, Optional
import websockets
import structlog

from .connection_manager import ConnectionManager, ConnectionMonitor
from .error_handler import (
    MattermostError,
    MattermostAuthError,
    MattermostConnectionClosedError,
    classify_error,
    handle_mattermost_error
)

logger = structlog.get_logger()


class MattermostWebSocketClient:
    """
    WebSocket client for Mattermost real-time events.

    This client connects to Mattermost via WebSocket, authenticates using
    bot token, receives events in real-time, and dispatches them to
    registered event handlers.

    Features:
    - Async/await pattern for non-blocking operation
    - Automatic authentication with bot token
    - Event dispatch to registered handlers
    - Connection health monitoring
    - Automatic reconnection with exponential backoff

    Attributes:
        url: WebSocket URL (wss://mattermost.com/api/v4/websocket)
        bot_token: Bot authentication token
        is_connected: Whether connection is active
        websocket: Underlying websockets.WebSocketClientProtocol instance
    """

    def __init__(
        self,
        url: str,
        bot_token: str,
        log: Optional[structlog.stdlib.BoundLogger] = None
    ):
        """
        Initialize WebSocket client.

        Args:
            url: WebSocket URL (wss://mattermost.com/api/v4/websocket)
            bot_token: Bot authentication token
            log: Optional logger instance
        """
        self.url = url
        self.bot_token = bot_token
        self.websocket: Optional[websockets.WebSocketClientProtocol] = None
        self.message_handlers: list[Callable[[dict], Awaitable[None]]] = []
        self.is_connected = False
        self.logger = log or logger.bind(component="MattermostWebSocketClient")
        self.connection_manager = ConnectionManager(log=self.logger)
        self.monitor: Optional[ConnectionMonitor] = None

    async def connect(self):
        """
        Establish WebSocket connection with authentication.

        This method:
        1. Establishes WebSocket connection
        2. Sends authentication challenge with bot token
        3. Waits for hello event confirmation
        4. Starts health monitoring
        5. Starts event loop

        Raises:
            MattermostAuthError: Authentication fails
            MattermostConnectionClosedError: Connection closed
            MattermostError: Other errors
        """
        try:
            self.logger.info("Connecting to Mattermost WebSocket", url=self.url)
            
            # Establish WebSocket connection
            self.websocket = await websockets.connect(
                self.url,
                ping_interval=20,  # Send ping every 20s
                ping_timeout=20,   # Wait 20s for pong response
                close_timeout=10   # Wait 10s for close handshake
            )

            # Authenticate
            await self._authenticate()

            # Start health monitoring
            self.monitor = ConnectionMonitor(self, check_interval=30, log=self.logger)
            await self.monitor.start_monitoring()

            # Mark as connected
            self.is_connected = True
            self.logger.info("WebSocket connection established")

            # Start event loop (this blocks until connection closes)
            await self._event_loop()

        except websockets.exceptions.ConnectionClosed as e:
            self.is_connected = False
            error = MattermostConnectionClosedError(
                f"Connection closed: {e}",
                details={"code": e.code, "reason": e.reason}
            )
            self.logger.error("WebSocket connection closed", error=error.to_dict())
            raise error

        except Exception as e:
            self.is_connected = False
            classified_error = classify_error(e)
            self.logger.error(
                "Connection failed",
                error=str(e),
                error_type=type(e).__name__,
                classified=classified_error.to_dict()
            )
            raise classified_error

    async def _authenticate(self):
        """
        Send authentication challenge and wait for hello event.

        Authentication flow:
        1. Send authentication_challenge action with bot token
        2. Wait for response event
        3. Verify event is 'hello' (authentication successful)
        4. Raise error if authentication fails

        Raises:
            MattermostAuthError: Authentication fails (invalid token, etc.)
        """
        auth_message = {
            "seq": 1,
            "action": "authentication_challenge",
            "data": {"token": self.bot_token}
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

    async def _event_loop(self):
        """
        Main event loop for receiving WebSocket messages.

        This loop:
        1. Receives messages from WebSocket
        2. Updates monitor timestamp
        3. Parses JSON event
        4. Dispatches to registered handlers

        Runs until connection is closed or error occurs.

        Raises:
            MattermostConnectionClosedError: Connection closes
            MattermostError: Other errors during event processing
        """
        try:
            async for message in self.websocket:
                # Update monitor - message received
                if self.monitor:
                    self.monitor.update_last_message()

                # Parse event
                try:
                    event = json.loads(message)
                    self.logger.debug(
                        "Event received",
                        event_type=event.get("event"),
                        seq=event.get("seq")
                    )
                except json.JSONDecodeError as e:
                    self.logger.error(
                        "Failed to parse event JSON",
                        error=str(e),
                        message_preview=message[:200]
                    )
                    continue  # Skip invalid events

                # Dispatch to handlers
                await self._dispatch_event(event)

        except websockets.exceptions.ConnectionClosed as e:
            self.logger.error("WebSocket connection closed in event loop")
            self.is_connected = False
            raise MattermostConnectionClosedError(
                f"Connection closed: {e}",
                details={"code": e.code, "reason": e.reason}
            )

        except Exception as e:
            self.logger.error(
                "Event loop error",
                error=str(e),
                error_type=type(e).__name__
            )
            raise

    async def _dispatch_event(self, event: dict):
        """
        Dispatch event to all registered handlers.

        Each handler is called asynchronously. If a handler raises an
        exception, it is logged but does not prevent other handlers
        from running.

        Args:
            event: Mattermost event dictionary with 'event' type and 'data'
        """
        event_type = event.get("event", "unknown")

        for handler in self.message_handlers:
            try:
                await handler(event)
            except Exception as e:
                self.logger.error(
                    "Handler error",
                    handler=str(handler),
                    error=str(e),
                    error_type=type(e).__name__,
                    event_type=event_type
                )
                # Continue with other handlers

    def on_event(self, handler: Callable[[dict], Awaitable[None]]):
        """
        Register an event handler.

        The handler will be called for each received event.

        Args:
            handler: Async function that takes event dictionary

        Example:
            async def my_handler(event):
                if event.get("event") == "posted":
                    print(f"New post: {event['data']['post']['message']}")

            client.on_event(my_handler)
        """
        self.message_handlers.append(handler)
        self.logger.debug(
            "Event handler registered",
            handler=str(handler),
            total_handlers=len(self.message_handlers)
        )

    async def close(self):
        """
        Close WebSocket connection and cleanup resources.

        This method:
        1. Stops health monitoring
        2. Closes WebSocket connection
        3. Clears connection state

        Safe to call multiple times.
        """
        if not self.is_connected and not self.websocket:
            self.logger.debug("Already closed")
            return

        self.logger.info("Closing WebSocket connection")
        self.is_connected = False

        # Stop monitoring
        if self.monitor:
            await self.monitor.stop_monitoring()
            self.monitor = None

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
