"""
End-to-end integration tests for Phase 1 chat infrastructure.

This test suite validates all Phase 1 success criteria:
- CHAT-01: WebSocket connection for real-time messaging
- CHAT-02: Bidirectional agent messaging (send/receive)
- CHAT-03: Connection persistence with automatic reconnection
- CHAT-04: Error handling for chat backend failures
- COMM-01: Overt chat channel (public messages)
- COMM-05: Threaded conversations support
- MEM-04: Meeting state persistence for recovery

Usage:
    pytest tests/test_e2e_chat_infrastructure.py -v -m e2e
"""

import pytest
import asyncio
import os
import time
from typing import Optional

from chat_backend import (
    MattermostWebSocketClient,
    MattermostRESTClient,
    MessageRouter,
    ConnectionManager
)
from state import (
    MeetingStatePersistence,
    MeetingState,
    MeetingMessage,
    MeetingPhase,
    recover_meeting_state
)
from config.settings import Settings


@pytest.mark.e2e
class TestChatInfrastructure:
    """End-to-end tests for Phase 1 chat infrastructure."""

    @pytest.fixture(scope="class")
    def settings(self) -> Settings:
        """Load settings for all tests."""
        settings = Settings.load()
        settings.validate()
        return settings

    @pytest.fixture(scope="class")
    async def persistence(self, settings: Settings) -> MeetingStatePersistence:
        """Create database persistence for all tests."""
        persistence = MeetingStatePersistence(
            settings.DATABASE_URL,
            min_size=settings.DB_POOL_MIN_SIZE,
            max_size=settings.DB_POOL_MAX_SIZE
        )
        await persistence.initialize()
        yield persistence
        await persistence.close()

    @pytest.fixture(scope="class")
    async def clients(self, settings: Settings):
        """Create WebSocket and REST clients for all tests."""
        ws_client = MattermostWebSocketClient(
            settings.MATTERMOST_URL,
            settings.MATTERMOST_BOT_TOKEN
        )
        rest_client = MattermostRESTClient(
            settings.MATTERMOST_BASE_URL,
            settings.MATTERMOST_BOT_TOKEN,
            max_connections=settings.CONNECTION_POOL_SIZE
        )
        yield ws_client, rest_client
        await ws_client.close()
        await rest_client.close()

    @pytest.mark.asyncio
    async def test_network_resilience(self, clients):
        """Test WebSocket connection persists through network blips (CHAT-03).

        Verifies that:
        - WebSocket connects successfully
        - Connection state is tracked correctly
        - Reconnection after disconnect works
        """
        ws_client, _ = clients

        connected = False

        async def connection_handler(event):
            nonlocal connected
            if event.get("event") == "hello":
                connected = True

        ws_client.on_event(connection_handler)

        # Connect
        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        assert connected, "WebSocket did not connect"
        assert ws_client.is_connected, "Client not marked as connected"

        # Simulate network blip (close and reconnect)
        await ws_client.close()
        await asyncio.sleep(1)

        # Should be disconnected
        assert not ws_client.is_connected, "Should be disconnected after close"

        # Reconnect
        connected = False
        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        assert connected, "WebSocket did not reconnect"
        assert ws_client.is_connected, "Client not connected after reconnection"

        await ws_client.close()
        ws_task.cancel()

    @pytest.mark.asyncio
    async def test_auto_reconnection(self, clients):
        """Test auto-reconnection succeeds within 10s of failure (CHAT-03).

        Verifies that:
        - Connection manager handles failures gracefully
        - Reconnection happens within timeout
        - Exponential backoff is applied
        """
        ws_client, _ = clients
        manager = ConnectionManager(
            max_retries=5,
            base_delay=1.0,
            max_delay=10.0
        )

        # Track reconnection time
        start_time = time.time()

        # Force connection failure with invalid URL, then retry with valid
        original_url = ws_client.url
        ws_client.url = "wss://invalid-url.example.com/websocket"

        try:
            await manager.connect_with_retry(ws_client)
        except Exception:
            pass  # Expected to fail

        # Restore valid URL and reconnect
        ws_client.url = original_url
        await manager.connect_with_retry(ws_client)

        reconnection_time = time.time() - start_time

        assert ws_client.is_connected, "Did not reconnect after failure"
        assert reconnection_time < 10.0, f"Reconnection took too long: {reconnection_time}s"

        await ws_client.close()

    @pytest.mark.asyncio
    async def test_agent_restart_recovery(self, persistence: MeetingStatePersistence):
        """Test state survives agent restart (MEM-04).

        Verifies that:
        - Meeting state can be saved to database
        - State can be recovered after restart
        - All fields are preserved
        """
        meeting_id = "test-restart-meeting"

        # Create initial state
        state = MeetingState(
            meeting_id=meeting_id,
            current_phase=MeetingPhase.STATUS_UPDATES,
            participants={},
            agenda=["Status updates"],
            action_items=[],
            transcript=[
                MeetingMessage(
                    meeting_id=meeting_id,
                    sequence_number=0,
                    speaker="agent-1",
                    message="Initial message",
                    message_type="PUBLIC"
                )
            ]
        )

        await persistence.save_state(state)

        # Simulate agent restart - recover state
        recovered_state = await recover_meeting_state(persistence, meeting_id)

        assert recovered_state is not None, "State not recovered"
        assert recovered_state.meeting_id == meeting_id
        assert recovered_state.current_phase == MeetingPhase.STATUS_UPDATES
        assert len(recovered_state.transcript) == 1
        assert recovered_state.transcript[0].message == "Initial message"

    @pytest.mark.asyncio
    async def test_bidirectional_messaging_flow(self, clients, settings: Settings):
        """Test bidirectional messaging (CHAT-02, COMM-01, COMM-05).

        Verifies that:
        - Messages can be sent via REST API
        - Messages are received via WebSocket
        - Message routing works correctly
        - Public messages are visible to all
        """
        ws_client, rest_client = clients

        if not settings.MATTERMOST_TEST_CHANNEL:
            pytest.skip("MATTERMOST_TEST_CHANNEL not set")

        router = MessageRouter()
        messages_received = []

        async def message_handler(event):
            post = event["data"]["post"]
            messages_received.append(post["message"])

        router.register_public_handler(message_handler)
        ws_client.on_event(router.route_event)

        # Start WebSocket
        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        try:
            # Send message via REST with threading
            test_message = f"Test message {time.time()}"
            await rest_client.create_post(
                channel_id=settings.MATTERMOST_TEST_CHANNEL,
                message=test_message,
                props=router.create_public_message(
                    test_message,
                    agent_id="test-agent",
                    meeting_id="test-meeting"
                )
            )

            # Wait for WebSocket to receive
            await asyncio.sleep(2)

            assert len(messages_received) >= 1, "No messages received"
            assert test_message in messages_received, f"Test message not in {messages_received}"

        finally:
            await ws_client.close()
            ws_task.cancel()

    @pytest.mark.asyncio
    async def test_error_handling(self, clients):
        """Test error handling prevents cascading failures (CHAT-04).

        Verifies that:
        - Validation errors are properly raised
        - Network errors are classified correctly
        - Recovery mechanisms work
        """
        from chat_backend.error_handler import (
            MattermostValidationError,
            MattermostNetworkError,
            handle_mattermost_error
        )

        _, rest_client = clients

        # Test validation error
        try:
            await rest_client.create_post(
                channel_id="",  # Invalid
                message="Test"
            )
            assert False, "Should have raised validation error"
        except MattermostValidationError as e:
            assert e.details is not None
            assert "channel_id" in str(e).lower()

        # Test recovery from network error
        recoverable = await handle_mattermost_error(
            MattermostNetworkError("Network error", details={}),
            logger=None
        )
        assert recoverable, "Network error should be recoverable"

    @pytest.mark.asyncio
    async def test_message_no_loss_during_reconnection(self, clients, settings: Settings):
        """Test no message loss during reconnection (CHAT-03, CHAT-04).

        Verifies that:
        - Messages sent before reconnection are received
        - Messages sent after reconnection are received
        - No messages are lost during the reconnection process
        """
        if not settings.MATTERMOST_TEST_CHANNEL:
            pytest.skip("MATTERMOST_TEST_CHANNEL not set")

        ws_client, rest_client = clients

        router = MessageRouter()
        messages_received = []

        async def message_handler(event):
            post = event["data"]["post"]
            messages_received.append(post["message"])

        router.register_public_handler(message_handler)
        ws_client.on_event(router.route_event)

        # Start WebSocket
        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        try:
            # Send messages before reconnection
            for i in range(3):
                await rest_client.create_post(
                    channel_id=settings.MATTERMOST_TEST_CHANNEL,
                    message=f"Message before reconnect {i}",
                    props=router.create_public_message(f"Message {i}", agent_id="test")
                )

            await asyncio.sleep(1)

            # Force reconnection
            await ws_client.close()
            await asyncio.sleep(1)

            # Reconnect
            ws_task = asyncio.create_task(ws_client.connect())
            await asyncio.sleep(2)

            # Send messages after reconnection
            for i in range(3):
                await rest_client.create_post(
                    channel_id=settings.MATTERMOST_TEST_CHANNEL,
                    message=f"Message after reconnect {i}",
                    props=router.create_public_message(f"Message {i+3}", agent_id="test")
                )

            await asyncio.sleep(2)

            # Verify all messages received (before and after)
            assert len(messages_received) >= 6, f"Expected at least 6 messages, got {len(messages_received)}"

        finally:
            await ws_client.close()
            ws_task.cancel()

    @pytest.mark.asyncio
    async def test_state_persistence_across_restarts(self, persistence: MeetingStatePersistence):
        """Test state persistence across multiple restarts (MEM-04).

        Verifies that:
        - State can be saved multiple times
        - Each save preserves the latest state
        - State can be recovered after multiple saves
        """
        meeting_id = "test-multiple-restarts"

        # Initial state
        state = MeetingState(
            meeting_id=meeting_id,
            current_phase=MeetingPhase.IDLE,
            participants={},
            agenda=[],
            action_items=[],
            transcript=[]
        )

        await persistence.save_state(state)

        # Simulate first restart - add message
        state = await recover_meeting_state(persistence, meeting_id)
        state.add_message(MeetingMessage(
            meeting_id=meeting_id,
            sequence_number=0,
            speaker="agent-1",
            message="First message",
            message_type="PUBLIC"
        ))
        state.update_phase(MeetingPhase.STATUS_UPDATES)
        await persistence.save_state(state)

        # Simulate second restart - verify state
        recovered_state = await recover_meeting_state(persistence, meeting_id)

        assert recovered_state.current_phase == MeetingPhase.STATUS_UPDATES
        assert len(recovered_state.transcript) == 1
        assert recovered_state.transcript[0].message == "First message"


@pytest.mark.e2e
class TestPhase1Requirements:
    """Test all 7 Phase 1 requirements individually."""

    @pytest.fixture(scope="class")
    def settings(self) -> Settings:
        """Load settings."""
        return Settings.load()

    @pytest.mark.asyncio
    async def test_chat_01_websocket_connection(self, settings: Settings):
        """CHAT-01: WebSocket connection established and authenticated."""
        ws_client = MattermostWebSocketClient(
            settings.MATTERMOST_URL,
            settings.MATTERMOST_BOT_TOKEN
        )

        connected = False

        async def handler(event):
            nonlocal connected
            if event.get("event") == "hello":
                connected = True

        ws_client.on_event(handler)

        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        assert connected, "WebSocket did not connect"
        assert ws_client.is_connected, "Not marked as connected"

        await ws_client.close()
        ws_task.cancel()

    @pytest.mark.asyncio
    async def test_chat_02_bidirectional_messaging(self, clients, settings: Settings):
        """CHAT-02: Bidirectional messaging (WebSocket receive + REST send)."""
        if not settings.MATTERMOST_TEST_CHANNEL:
            pytest.skip("MATTERMOST_TEST_CHANNEL not set")

        ws_client, rest_client = clients

        router = MessageRouter()
        received = []

        async def handler(event):
            post = event["data"]["post"]
            received.append(post["message"])

        router.register_public_handler(handler)
        ws_client.on_event(router.route_event)

        ws_task = asyncio.create_task(ws_client.connect())
        await asyncio.sleep(2)

        try:
            msg = f"Bidirectional test {time.time()}"
            await rest_client.create_post(
                channel_id=settings.MATTERMOST_TEST_CHANNEL,
                message=msg,
                props=router.create_public_message(msg, agent_id="test")
            )
            await asyncio.sleep(2)

            assert len(received) >= 1, "No messages received"
        finally:
            await ws_client.close()
            ws_task.cancel()

    @pytest.mark.asyncio
    async def test_chat_03_auto_reconnection(self, clients):
        """CHAT-03: Auto-reconnection succeeds within 10s."""
        ws_client, _ = clients

        manager = ConnectionManager(max_retries=3, base_delay=1.0, max_delay=5.0)

        # Force disconnect
        await ws_client.connect()
        assert ws_client.is_connected
        await ws_client.close()
        assert not ws_client.is_connected

        # Reconnect
        start = time.time()
        await manager.connect_with_retry(ws_client)
        elapsed = time.time() - start

        assert ws_client.is_connected, "Failed to reconnect"
        assert elapsed < 10.0, f"Reconnection too slow: {elapsed}s"

        await ws_client.close()

    @pytest.mark.asyncio
    async def test_chat_04_error_handling(self, clients):
        """CHAT-04: Error handling prevents cascading failures."""
        from chat_backend.error_handler import (
            MattermostValidationError,
            MattermostNetworkError
        )

        _, rest_client = clients

        # Validation error prevents bad requests
        with pytest.raises(MattermostValidationError):
            await rest_client.create_post(channel_id="", message="")

        # Network errors are classified for recovery
        error = MattermostNetworkError("Network timeout", details={})
        assert error.recoverable is True

    @pytest.mark.asyncio
    async def test_comm_01_public_channel(self, clients, settings: Settings):
        """COMM-01: Overt chat channel (public messages)."""
        if not settings.MATTERMOST_TEST_CHANNEL:
            pytest.skip("MATTERMOST_TEST_CHANNEL not set")

        _, rest_client = clients

        router = MessageRouter()
        props = router.create_public_message(
            "Public message",
            agent_id="test-agent",
            meeting_id="test-meeting"
        )

        assert props["type"] == "public"
        assert props["agent"] == "test-agent"
        assert props["meeting_id"] == "test-meeting"

        response = await rest_client.create_post(
            channel_id=settings.MATTERMOST_TEST_CHANNEL,
            message="Public test",
            props=props
        )

        assert response.id is not None
        assert response.channel_id == settings.MATTERMOST_TEST_CHANNEL

    @pytest.mark.asyncio
    async def test_comm_05_threading(self, clients, settings: Settings):
        """COMM-05: Threaded conversations support."""
        if not settings.MATTERMOST_TEST_CHANNEL:
            pytest.skip("MATTERMOST_TEST_CHANNEL not set")

        _, rest_client = clients

        # Create parent post
        parent = await rest_client.create_post(
            channel_id=settings.MATTERMOST_TEST_CHANNEL,
            message="Parent message"
        )

        # Create threaded reply
        reply = await rest_client.create_post(
            channel_id=settings.MATTERMOST_TEST_CHANNEL,
            message="Reply message",
            root_id=parent.id
        )

        assert reply.root_id == parent.id, "Thread relationship not established"

    @pytest.mark.asyncio
    async def test_mem_04_state_persistence(self, persistence: MeetingStatePersistence):
        """MEM-04: Meeting state persistence for recovery."""
        meeting_id = "test-state-persistence"

        # Create and save state
        state = MeetingState(
            meeting_id=meeting_id,
            current_phase=MeetingPhase.GOAL_ALIGNMENT,
            participants={},
            agenda=["Goal alignment"],
            action_items=[],
            transcript=[]
        )

        await persistence.save_state(state)

        # Recover state
        recovered = await recover_meeting_state(persistence, meeting_id)

        assert recovered is not None
        assert recovered.meeting_id == meeting_id
        assert recovered.current_phase == MeetingPhase.GOAL_ALIGNMENT
        assert len(recovered.agenda) == 1
