"""
Connection Manager Module for Mattermost WebSocket

This module provides connection health monitoring, automatic reconnection with
exponential backoff, and connection lifecycle management for WebSocket connections.
"""

import asyncio
import random
import time
from typing import Optional
import structlog

logger = structlog.get_logger()


class ConnectionMonitor:
    """
    Monitor WebSocket connection health and detect stale connections.

    This monitor runs in the background to track connection health by:
    - Tracking last message timestamp
    - Sending ping frames to detect stale connections
    - Triggering reconnection when connection is lost
    - Detecting idle connections (no messages for 2x check interval)

    Attributes:
        client: WebSocket client instance to monitor
        check_interval: Seconds between health checks (default: 30)
        last_message_time: Timestamp of last received message
        is_monitoring: Whether monitoring is active
    """

    def __init__(
        self,
        client,
        check_interval: int = 30,
        log: Optional[structlog.BoundLogger] = None
    ):
        """
        Initialize connection monitor.

        Args:
            client: WebSocket client instance with is_connected and websocket attributes
            check_interval: Seconds between health checks (default: 30)
            log: Optional logger instance
        """
        self.client = client
        self.check_interval = check_interval
        self.last_message_time = time.time()
        self.is_monitoring = False
        self.logger = log or logger.bind(component="ConnectionMonitor")
        self._monitor_task: Optional[asyncio.Task] = None

    def update_last_message(self):
        """
        Update last message timestamp.

        Call this method when a message is received to reset the idle timer.
        """
        self.last_message_time = time.time()
        self.logger.debug("Last message time updated", timestamp=self.last_message_time)

    async def start_monitoring(self):
        """Start background health check task."""
        if self.is_monitoring:
            self.logger.warning("Monitoring already active")
            return

        self.is_monitoring = True
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        self.logger.info(
            "Connection monitoring started",
            check_interval=f"{self.check_interval}s"
        )

    async def _monitor_loop(self):
        """
        Background health check loop.

        Runs continuously while monitoring is active:
        1. Sleep for check_interval seconds
        2. Check if connection is alive
        3. Check for stale connection (no messages for 2x interval)
        4. Send ping if stale
        5. Trigger reconnection if ping fails
        """
        try:
            while self.is_monitoring:
                await asyncio.sleep(self.check_interval)

                # Check if connection is alive
                if not self.client.is_connected:
                    self.logger.warning("Connection lost - attempting reconnect")
                    try:
                        await self.client.connect()
                        self.logger.info("Reconnection successful")
                    except Exception as e:
                        self.logger.error(
                            "Reconnection failed",
                            error=str(e),
                            error_type=type(e).__name__
                        )
                        # Will retry on next check
                    continue

                # Check for stale connection (no messages for 2x interval)
                idle_time = time.time() - self.last_message_time
                stale_threshold = self.check_interval * 2

                if idle_time > stale_threshold:
                    self.logger.warning(
                        f"Connection idle for {idle_time:.1f}s - sending ping",
                        idle_time=f"{idle_time:.1f}s",
                        threshold=f"{stale_threshold}s"
                    )
                    try:
                        # Send ping to check if connection is alive
                        if hasattr(self.client, 'websocket') and self.client.websocket:
                            await self.client.websocket.ping()
                            self.last_message_time = time.time()
                            self.logger.debug("Ping successful - connection alive")
                        else:
                            self.logger.warning("WebSocket not available - triggering reconnect")
                            await self.client.connect()
                    except Exception as e:
                        self.logger.error(
                            f"Ping failed: {e} - triggering reconnect",
                            error=str(e),
                            error_type=type(e).__name__
                        )
                        try:
                            await self.client.connect()
                        except Exception as reconnect_error:
                            self.logger.error(
                                "Reconnection after ping failure failed",
                                error=str(reconnect_error)
                            )

        except asyncio.CancelledError:
            self.logger.debug("Monitor loop cancelled")
            raise
        except Exception as e:
            self.logger.error(
                "Monitor loop error",
                error=str(e),
                error_type=type(e).__name__
            )
            raise

    async def stop_monitoring(self):
        """
        Stop monitoring task.

        Gracefully shuts down the monitor loop and waits for task completion.
        """
        if not self.is_monitoring:
            return

        self.logger.info("Stopping connection monitoring")
        self.is_monitoring = False

        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
                self.logger.debug("Monitor task stopped gracefully")
            except asyncio.CancelledError:
                self.logger.debug("Monitor task cancelled")
                pass


class ConnectionManager:
    """
    Manage WebSocket connection pooling and lifecycle.

    This manager handles connection establishment with retry logic,
    exponential backoff, and jitter to prevent thundering herd problems.

    Features:
    - Exponential backoff: delay doubles with each retry (1s, 2s, 4s, 8s, ...)
    - Jitter: Random variation to avoid synchronized retries
    - Max delay cap: Prevents exponential growth beyond max_delay
    - Configurable retries: Set max retry attempts

    Attributes:
        max_retries: Maximum connection retry attempts (default: 10)
        base_delay: Initial delay before first retry (default: 1.0s)
        max_delay: Maximum delay between retries (default: 30.0s)
        jitter_factor: Jitter as percentage of delay (default: 0.1 = 10%)
    """

    def __init__(
        self,
        max_retries: int = 10,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        jitter_factor: float = 0.1,
        log: Optional[structlog.BoundLogger] = None
    ):
        """
        Initialize connection manager.

        Args:
            max_retries: Maximum connection retry attempts (default: 10)
            base_delay: Initial delay before first retry in seconds (default: 1.0)
            max_delay: Maximum delay between retries in seconds (default: 30.0)
            jitter_factor: Jitter as percentage of delay (default: 0.1 = 10%)
            log: Optional logger instance
        """
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.jitter_factor = jitter_factor
        self.logger = log or logger.bind(component="ConnectionManager")

    async def connect_with_retry(self, client) -> bool:
        """
        Connect with exponential backoff and jitter.

        Implements intelligent retry logic:
        1. Attempt connection
        2. On failure, calculate delay with exponential backoff
        3. Add random jitter to prevent thundering herd
        4. Wait for delay + jitter
        5. Retry up to max_retries times

        Delay progression (with base_delay=1.0, max_delay=30.0):
        - Attempt 2: 1s + jitter (0-0.1s) = ~1.05s
        - Attempt 3: 2s + jitter (0-0.2s) = ~2.1s
        - Attempt 4: 4s + jitter (0-0.4s) = ~4.2s
        - Attempt 5: 8s + jitter (0-0.8s) = ~8.4s
        - Attempt 6+: 16s + jitter (0-1.6s) = ~16.8s
        - (capped at max_delay)

        Args:
            client: WebSocket client with connect() method

        Returns:
            True if connection successful

        Raises:
            ConnectionError: If all retry attempts fail
        """
        last_error = None

        for attempt in range(1, self.max_retries + 1):
            try:
                self.logger.info(
                    "Connection attempt",
                    attempt=attempt,
                    max_attempts=self.max_retries
                )

                await client.connect()

                self.logger.info(
                    "Connection successful",
                    attempt=attempt,
                    total_attempts=attempt
                )
                return True

            except (ConnectionError, OSError, Exception) as e:
                last_error = e

                # If this is the last attempt, give up
                if attempt == self.max_retries:
                    self.logger.error(
                        "All connection attempts failed",
                        total_attempts=self.max_retries,
                        last_error=str(last_error),
                        error_type=type(last_error).__name__
                    )
                    raise ConnectionError(
                        f"Failed to connect after {self.max_retries} attempts. "
                        f"Last error: {last_error}"
                    ) from last_error

                # Calculate delay with exponential backoff
                # delay = base_delay * 2^(attempt-1), capped at max_delay
                exponential_delay = self.base_delay * (2 ** (attempt - 1))
                delay = min(exponential_delay, self.max_delay)

                # Add jitter to avoid thundering herd
                # Jitter is random value in range [0, delay * jitter_factor]
                jitter = random.uniform(0, delay * self.jitter_factor)
                delay_with_jitter = delay + jitter

                self.logger.warning(
                    "Connection attempt failed - scheduling retry",
                    attempt=attempt,
                    max_attempts=self.max_retries,
                    delay=f"{delay:.1f}s",
                    jitter=f"{jitter:.1f}s",
                    total_delay=f"{delay_with_jitter:.1f}s",
                    error=str(e),
                    error_type=type(e).__name__
                )

                await asyncio.sleep(delay_with_jitter)

        # Should not reach here (exception raised above)
        return False

    def calculate_retry_delay(self, attempt: int) -> float:
        """
        Calculate retry delay for a given attempt number.

        Useful for logging or pre-calculating delays without sleeping.

        Args:
            attempt: Attempt number (1-indexed)

        Returns:
            Delay in seconds with jitter applied
        """
        # Exponential backoff
        exponential_delay = self.base_delay * (2 ** (attempt - 1))
        delay = min(exponential_delay, self.max_delay)

        # Add jitter
        jitter = random.uniform(0, delay * self.jitter_factor)

        return delay + jitter
