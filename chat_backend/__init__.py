"""
Chat Backend Integration for Mattermost

This module provides WebSocket client for receiving events, REST client for
sending messages, and message router for dispatching events to appropriate
handlers. It enables bidirectional messaging with Mattermost for the Morning
Meeting service.

Usage:
    from chat_backend import MattermostWebSocketClient, MattermostRESTClient, MessageRouter

    # Create clients
    ws_client = MattermostWebSocketClient(url, bot_token)
    rest_client = MattermostRESTClient(base_url, bot_token)
    router = MessageRouter()

    # Register router as WebSocket event handler
    ws_client.on_event(router.route_event)

    # Register message handlers
    router.register_public_handler(handle_public_message)

    # Connect
    await ws_client.connect()

    # Send message
    await rest_client.create_post(
        channel_id="...",
        message="Hello!",
        props=router.create_public_message("Hello!", agent_id="shani")
    )
"""

from .websocket_client import MattermostWebSocketClient
from .rest_client import MattermostRESTClient
from .message_router import MessageRouter, MessageType
from .connection_manager import ConnectionManager, ConnectionMonitor
from .error_handler import (
    MattermostError,
    MattermostAuthError,
    MattermostRateLimitError,
    MattermostNetworkError,
    MattermostValidationError,
    MattermostConnectionClosedError,
    handle_mattermost_error,
)

__all__ = [
    # Clients
    "MattermostWebSocketClient",
    "MattermostRESTClient",

    # Routing
    "MessageRouter",
    "MessageType",

    # Connection management
    "ConnectionManager",
    "ConnectionMonitor",

    # Errors
    "MattermostError",
    "MattermostAuthError",
    "MattermostRateLimitError",
    "MattermostNetworkError",
    "MattermostValidationError",
    "MattermostConnectionClosedError",
    "handle_mattermost_error",
]
