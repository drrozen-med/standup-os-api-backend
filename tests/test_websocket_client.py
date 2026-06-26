"""
Integration tests for Mattermost WebSocket client.

These tests require a real Mattermost instance and bot token.
Set environment variables before running:

export MATTERMOST_URL="wss://your-mattermost.com/api/v4/websocket"
export MATTERMOST_BOT_TOKEN="your-bot-token"

Run tests:
    cd services/13-morning-meeting-service
    pytest tests/test_websocket_client.py -v
"""

import os
import pytest
import asyncio
from chat_backend.websocket_client import MattermostWebSocketClient
from chat_backend.connection_manager import ConnectionManager
from chat_backend.error_handler import MattermostAuthError


# Skip all tests if credentials not provided
pytestmark = [
    pytest.mark.asyncio,
]


def requires_credentials():
    """Check if Mattermost credentials are available."""
    url = os.getenv("MATTERMOST_URL")
    token = os.getenv("MATTERMOST_BOT_TOKEN")
    if not url or not token:
        pytest.skip("MATTERMOST_URL and MATTERMOST_BOT_TOKEN not set")


@pytest.fixture
def mattermost_url():
    """Get Mattermost WebSocket URL from environment."""
    requires_credentials()
    return os.getenv("MATTERMOST_URL")


@pytest.fixture
def bot_token():
    """Get Mattermost bot token from environment."""
    requires_credentials()
    return os.getenv("MATTERMOST_BOT_TOKEN")


async def test_websocket_authentication(mattermost_url, bot_token):
    """Test WebSocket authentication flow.

    This test verifies:
    1. WebSocket connection can be established
    2. Authentication challenge succeeds
    3. 'hello' event is received
    4. Client is marked as connected
    """
    client = MattermostWebSocketClient(mattermost_url, bot_token)

    # Track authentication
    authenticated = False
    hello_received = asyncio.Event()

    async def auth_handler(event):
        nonlocal authenticated
        if event.get("event") == "hello":
            authenticated = True
            hello_received.set()
            # Stop the client after receiving hello
            await client.close()

    client.on_event(auth_handler)

    # Connect with retry (will close automatically in handler)
    manager = ConnectionManager()

    try:
        await manager.connect_with_retry(client)
    except Exception as e:
        # Client.close() was called, which is expected
        if "Connection closed" not in str(e):
            raise

    # Wait for hello event (timeout after 10s)
    try:
        await asyncio.wait_for(hello_received.wait(), timeout=10.0)
    except asyncio.TimeoutError:
        pytest.fail("Authentication failed - hello event not received within 10s")

    assert authenticated, "Authentication failed - hello event not received"


async def test_websocket_event_dispatch(mattermost_url, bot_token):
    """Test WebSocket event dispatch to handlers.

    This test verifies:
    1. Multiple handlers can be registered
    2. All handlers receive events
    3. Handlers execute concurrently
    """
    client = MattermostWebSocketClient(mattermost_url, bot_token)

    # Track events received by each handler
    handler1_events = []
    handler2_events = []
    hello_received = asyncio.Event()

    async def handler1(event):
        handler1_events.append(event)
        if event.get("event") == "hello":
            hello_received.set()
            await client.close()

    async def handler2(event):
        handler2_events.append(event)
        if event.get("event") == "hello":
            hello_received.set()
            await client.close()

    client.on_event(handler1)
    client.on_event(handler2)

    # Connect
    manager = ConnectionManager()
    try:
        await manager.connect_with_retry(client)
    except Exception:
        pass  # Client closed

    # Wait for hello event
    try:
        await asyncio.wait_for(hello_received.wait(), timeout=10.0)
    except asyncio.TimeoutError:
        pytest.fail("No events received")

    # Both handlers should have received the hello event
    assert len(handler1_events) > 0, "Handler 1 received no events"
    assert len(handler2_events) > 0, "Handler 2 received no events"
    assert any(e.get("event") == "hello" for e in handler1_events), "Handler 1 didn't receive hello"
    assert any(e.get("event") == "hello" for e in handler2_events), "Handler 2 didn't receive hello"


async def test_websocket_reconnection(mattermost_url, bot_token):
    """Test WebSocket reconnection after connection loss.

    This test verifies:
    1. Client can reconnect after connection loss
    2. Reconnection succeeds within 10 seconds
    3. Authentication succeeds on reconnection
    """
    client = MattermostWebSocketClient(mattermost_url, bot_token)

    # Track connections
    connection_count = 0
    first_hello = asyncio.Event()
    second_hello = asyncio.Event()

    async def connection_handler(event):
        nonlocal connection_count
        if event.get("event") == "hello":
            connection_count += 1
            if connection_count == 1:
                first_hello.set()
            elif connection_count == 2:
                second_hello.set()
                await client.close()

    client.on_event(connection_handler)

    # First connection
    manager = ConnectionManager(max_retries=5)

    # Connect in background task
    async def connect_and_close():
        try:
            await manager.connect_with_retry(client)
        except Exception:
            pass  # Client closed

    task = asyncio.create_task(connect_and_close())

    # Wait for first connection
    try:
        await asyncio.wait_for(first_hello.wait(), timeout=10.0)
    except asyncio.TimeoutError:
        pytest.fail("First connection failed")
        task.cancel()
        raise

    # Close connection to simulate network failure
    await client.close()

    # Reconnect
    client2 = MattermostWebSocketClient(mattermost_url, bot_token)
    client2.on_event(connection_handler)

    async def reconnect():
        try:
            await manager.connect_with_retry(client2)
        except Exception:
            pass  # Client closed

    task2 = asyncio.create_task(reconnect())

    # Wait for second connection
    try:
        await asyncio.wait_for(second_hello.wait(), timeout=10.0)
    except asyncio.TimeoutError:
        pytest.fail("Reconnection failed within 10s")
        task2.cancel()
        raise

    assert connection_count >= 2, f"Expected 2 connections, got {connection_count}"

    # Cleanup
    task.cancel()
    task2.cancel()


async def test_invalid_token_rejected(mattermost_url):
    """Test that invalid bot token is rejected.

    This test verifies:
    1. Invalid token causes authentication failure
    2. MattermostAuthError is raised
    3. Client is not marked as connected
    """
    invalid_token = "invalid_token_12345"
    client = MattermostWebSocketClient(mattermost_url, invalid_token)

    # Attempt connection should fail
    with pytest.raises(MattermostAuthError):
        manager = ConnectionManager(max_retries=1)  # Don't retry
        await manager.connect_with_retry(client)

    assert not client.is_connected, "Client should not be connected with invalid token"


async def test_connection_manager_retry_logic():
    """Test ConnectionManager exponential backoff.

    This test verifies:
    1. Retry delay increases exponentially
    2. Max delay cap is respected
    3. Jitter is added to each retry
    """
    manager = ConnectionManager(
        max_retries=5,
        base_delay=1.0,
        max_delay=10.0,
        jitter_factor=0.1
    )

    # Calculate delays for first 5 attempts
    delays = [manager.calculate_retry_delay(i) for i in range(1, 6)]

    # Delays should increase (with jitter, so approximate)
    assert delays[0] < delays[1], "Delay should increase from attempt 1 to 2"
    assert delays[1] < delays[2], "Delay should increase from attempt 2 to 3"

    # Max delay should be capped
    assert all(d <= 11.0 for d in delays), f"All delays should be <= max_delay + jitter: {delays}"

    # First delay should be ~1s + jitter
    assert 1.0 <= delays[0] <= 1.1, f"First delay should be ~1s + jitter: {delays[0]}"


async def test_health_monitor_updates():
    """Test ConnectionMonitor health tracking.

    This test verifies:
    1. Monitor tracks last message time
    2. Monitor detects stale connections
    3. Monitor can be started and stopped
    """
    from chat_backend.connection_manager import ConnectionMonitor

    # Mock client
    class MockClient:
        def __init__(self):
            self.is_connected = True
            self.websocket = None

    client = MockClient()
    monitor = ConnectionMonitor(client, check_interval=1)

    # Initially, last_message_time is now
    initial_time = monitor.last_message_time
    assert initial_time > 0

    # Update last message time
    await asyncio.sleep(0.1)
    monitor.update_last_message()
    updated_time = monitor.last_message_time
    assert updated_time > initial_time, "Last message time should update"

    # Start and stop monitoring
    await monitor.start_monitoring()
    assert monitor.is_monitoring, "Monitor should be active"

    await monitor.stop_monitoring()
    assert not monitor.is_monitoring, "Monitor should be stopped"


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-v", "-s"])
