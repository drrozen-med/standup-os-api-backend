"""
Bidirectional Messaging Integration Tests

Tests for full bidirectional messaging flow (WebSocket receive + REST send).
These tests require real Mattermost instance with bot token.
"""

import pytest
import asyncio
import os
from chat_backend import (
    MattermostWebSocketClient,
    MattermostRESTClient,
    MessageRouter
)


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_bidirectional_messaging():
    """Test full bidirectional messaging flow (WebSocket receive + REST send)."""
    # Get environment variables
    url = os.getenv("MATTERMOST_URL", "wss://test.mattermost.com/api/v4/websocket")
    base_url = os.getenv("MATTERMOST_BASE_URL", "https://test.mattermost.com")
    token = os.getenv("MATTERMOST_BOT_TOKEN")
    channel_id = os.getenv("MATTERMOST_TEST_CHANNEL")

    if not all([token, channel_id]):
        pytest.skip("MATTERMOST_BOT_TOKEN or MATTERMOST_TEST_CHANNEL not set")

    # Create clients
    ws_client = MattermostWebSocketClient(url, token)
    rest_client = MattermostRESTClient(base_url, token)
    router = MessageRouter()

    # Track messages
    messages_received = []

    async def public_handler(event):
        """Handle public messages."""
        post = event.get("data", {}).get("post", {})
        message = post.get("message", "")
        messages_received.append(message)

    # Register handlers
    router.register_public_handler(public_handler)
    ws_client.on_event(router.route_event)

    # Start WebSocket listener
    ws_task = asyncio.create_task(ws_client.connect())

    # Wait for connection
    await asyncio.sleep(2)

    try:
        # Send message via REST
        test_message = f"Test message at {asyncio.get_event_loop().time()}"
        await rest_client.create_post(
            channel_id=channel_id,
            message=test_message,
            props=router.create_public_message(test_message, agent_id="test-agent")
        )

        # Wait for WebSocket to receive
        await asyncio.sleep(2)

        # Verify
        assert len(messages_received) >= 1, "No messages received"
        assert test_message in messages_received, f"Test message not found in {messages_received}"

    finally:
        # Cleanup
        await ws_client.close()
        ws_task.cancel()
        try:
            await ws_task
        except asyncio.CancelledError:
            pass
        await rest_client.close()


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_threaded_messaging():
    """Test threaded replies (root_id parameter)."""
    # Get environment variables
    base_url = os.getenv("MATTERMOST_BASE_URL", "https://test.mattermost.com")
    token = os.getenv("MATTERMOST_BOT_TOKEN")
    channel_id = os.getenv("MATTERMOST_TEST_CHANNEL")

    if not all([token, channel_id]):
        pytest.skip("MATTERMOST_BOT_TOKEN or MATTERMOST_TEST_CHANNEL not set")

    rest_client = MattermostRESTClient(base_url, token)

    try:
        # Create parent post
        parent = await rest_client.create_post(
            channel_id=channel_id,
            message="Parent post"
        )

        # Create threaded reply
        reply = await rest_client.create_post(
            channel_id=channel_id,
            message="Reply post",
            root_id=parent.id
        )

        # Verify threading
        assert reply.root_id == parent.id, "Reply should have root_id set"
        assert reply.id != parent.id, "Reply should have different ID"

        # Get channel posts and verify thread
        posts = await rest_client.get_channel_posts(channel_id, limit=10)
        assert len(posts) >= 2, "Should have at least 2 posts"

    finally:
        await rest_client.close()


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_message_router_dispatch():
    """Test message router dispatches events correctly."""
    router = MessageRouter()

    # Track handler calls
    public_called = []
    private_called = []

    async def public_handler(event):
        public_called.append(event)

    async def private_handler(event):
        private_called.append(event)

    # Register handlers
    router.register_public_handler(public_handler)
    router.register_private_handler(private_handler)

    # Test public message
    public_event = {
        "event": "posted",
        "data": {
            "post": {
                "id": "post123",
                "message": "Public message",
                "props": {"type": "public"}
            }
        }
    }

    await router.route_event(public_event)
    assert len(public_called) == 1, "Public handler should be called"
    assert len(private_called) == 0, "Private handler should not be called"

    # Test private message
    private_event = {
        "event": "posted",
        "data": {
            "post": {
                "id": "post456",
                "message": "Private message",
                "props": {
                    "type": "private",
                    "target_agent": "test-agent"
                }
            }
        }
    }

    await router.route_event(private_event)
    assert len(public_called) == 1, "Public handler count should not change"
    assert len(private_called) == 1, "Private handler should be called"


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_message_props_generation():
    """Test message props generation helpers."""
    router = MessageRouter()

    # Test public message props
    public_props = router.create_public_message(
        message="Hello",
        agent_id="shani",
        meeting_id="meeting-123"
    )

    assert public_props["type"] == "public"
    assert public_props["agent"] == "shani"
    assert public_props["meeting_id"] == "meeting-123"

    # Test private message props
    private_props = router.create_private_message(
        message="Secret",
        from_agent="shani",
        to_agent="sergey"
    )

    assert private_props["type"] == "private"
    assert private_props["from_agent"] == "shani"
    assert private_props["to_agent"] == "sergey"

    # Test background signal props
    background_props = router.create_background_signal(
        signal_type="raise_hand",
        agent_id="shani"
    )

    assert background_props["type"] == "background"
    assert background_props["signal_type"] == "raise_hand"
    assert background_props["agent_id"] == "shani"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_rest_client_validation():
    """Test REST client input validation."""
    from chat_backend.error_handler import MattermostValidationError

    rest_client = MattermostRESTClient("https://test.mattermost.com", "dummy-token")

    try:
        # Test missing channel_id
        with pytest.raises(MattermostValidationError) as exc_info:
            await rest_client.create_post(
                channel_id="",
                message="Test"
            )
        assert "channel_id" in str(exc_info.value.details)

        # Test missing message
        with pytest.raises(MattermostValidationError) as exc_info:
            await rest_client.create_post(
                channel_id="channel123",
                message=""
            )
        assert "message" in str(exc_info.value.details)

    finally:
        await rest_client.close()
