"""
Timekeeper for Meeting Round Time Management

This module provides time tracking and warning system for meeting rounds.
It handles time budgets, warning thresholds, extension requests, and
graceful completion when time expires.
"""

import asyncio
from typing import Optional, List, Callable, Awaitable
from datetime import datetime, timedelta
import structlog

logger = structlog.get_logger()


class Timekeeper:
    """
    Track time for meeting rounds with warnings and extension handling.

    The Timekeeper manages time allocation for meeting rounds, providing:
    - Real-time elapsed time tracking
    - Warning thresholds at configurable percentages (default: 75%, 90%)
    - Extension request workflow with binary approval
    - Graceful completion (don't cut off agent mid-sentence)

    Attributes:
        time_budget_seconds: Total time budget for the round
        warning_percentages: List of percentages for warnings (e.g., [75, 90])
        start_time: When the timekeeper was started
        _warning_sent: Track which warnings have been sent
        _warning_task: Background task for checking warnings
        _stop_event: Event to stop the warning task

    Example:
        tk = Timekeeper(600)  # 10 minutes
        await tk.start()
        # ... run round ...
        elapsed = await tk.get_elapsed_time()
        if await tk.is_time_expired():
            approved = await tk.request_extension()
    """

    def __init__(
        self,
        time_budget_seconds: int,
        warning_percentages: List[int] = [75, 90],
        warning_callback: Optional[Callable[[int, int], Awaitable[None]]] = None
    ):
        """
        Initialize Timekeeper.

        Args:
            time_budget_seconds: Total time budget in seconds
            warning_percentages: List of percentages for warnings (default: [75, 90])
            warning_callback: Optional async callback for warnings (percentage, remaining_seconds)

        Raises:
            ValueError: If time_budget_seconds is negative or warning percentages invalid
        """
        if time_budget_seconds < 0:
            raise ValueError(f"time_budget_seconds must be non-negative, got: {time_budget_seconds}")

        for wp in warning_percentages:
            if not 0 <= wp <= 100:
                raise ValueError(f"warning_percentage must be 0-100, got: {wp}")

        self.time_budget_seconds = time_budget_seconds
        self.warning_percentages = sorted(warning_percentages)
        self.warning_callback = warning_callback

        self.start_time: Optional[datetime] = None
        self._warning_sent: List[int] = []
        self._warning_monitor_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()

        self.logger = logger.bind(
            component="Timekeeper",
            time_budget_seconds=time_budget_seconds,
            warning_percentages=warning_percentages
        )
        self.logger.info("Timekeeper initialized")

    async def start(self) -> None:
        """
        Start the timekeeper.

        Records the start time and begins the background warning task.
        Should be called once at the beginning of a round.

        Example:
            tk = Timekeeper(600)
            await tk.start()
        """
        if self.start_time is not None:
            self.logger.warning("Timekeeper already started")
            return

        self.start_time = datetime.utcnow()
        self._warning_sent = []
        self._stop_event.clear()

        # Start background warning task
        self._warning_monitor_task = asyncio.create_task(self._warning_monitor())

        self.logger.info(
            "Timekeeper started",
            time_budget_seconds=self.time_budget_seconds,
            warning_thresholds=self.warning_percentages
        )

    async def get_elapsed_time(self) -> int:
        """
        Get elapsed time since start.

        Returns:
            Number of seconds elapsed since start_time.
            Returns 0 if timekeeper has not been started.

        Example:
            elapsed = await tk.get_elapsed_time()  # e.g., 45 seconds
        """
        if self.start_time is None:
            return 0

        elapsed = int((datetime.utcnow() - self.start_time).total_seconds())
        return elapsed

    async def get_remaining_time(self) -> int:
        """
        Get remaining time in budget.

        Returns:
            Number of seconds remaining in time budget.
            Returns 0 if time is expired.

        Example:
            remaining = await tk.get_remaining_time()  # e.g., 555 seconds
        """
        elapsed = await self.get_elapsed_time()
        remaining = self.time_budget_seconds - elapsed
        return max(0, remaining)

    async def is_time_expired(self) -> bool:
        """
        Check if time budget has expired.

        Returns:
            True if elapsed time >= time budget, False otherwise.

        Example:
            if await tk.is_time_expired():
                await tk.request_extension()
        """
        elapsed = await self.get_elapsed_time()
        return elapsed >= self.time_budget_seconds

    async def wait_for_agent(
        self,
        agent_response_future: Awaitable,
        timeout_seconds: Optional[int] = None
    ) -> bool:
        """
        Wait for agent response with timeout.

        Waits for an agent to respond, with optional timeout.
        If timeout occurs, logs it and returns False.

        Args:
            agent_response_future: Awaitable that resolves when agent responds
            timeout_seconds: Optional timeout (uses remaining time if None)

        Returns:
            True if response received, False if timeout

        Example:
            response = await agent.speak_async()
            success = await tk.wait_for_agent(response, timeout_seconds=60)
        """
        if timeout_seconds is None:
            timeout_seconds = await self.get_remaining_time()

        if timeout_seconds <= 0:
            self.logger.warning("No time remaining for agent response")
            return False

        try:
            await asyncio.wait_for(agent_response_future, timeout=timeout_seconds)
            self.logger.debug("Agent response received", timeout_seconds=timeout_seconds)
            return True
        except asyncio.TimeoutError:
            elapsed = await self.get_elapsed_time()
            self.logger.warning(
                "Agent response timeout",
                waited_seconds=timeout_seconds,
                total_elapsed=elapsed
            )
            return False

    async def request_extension(
        self,
        additional_seconds: int = 120,
        approval_callback: Optional[Callable[[], Awaitable[bool]]] = None
    ) -> bool:
        """
        Request time extension for the round.

        Requests binary approval (Yes/No/Abort) to extend the time budget.
        If approved, extends the time budget by additional_seconds.
        If rejected or aborted, returns False.

        Args:
            additional_seconds: Additional time to request (default: 120 seconds = 2 minutes)
            approval_callback: Optional async callback that returns approval decision

        Returns:
            True if extension approved, False otherwise

        Example:
            approved = await tk.request_extension(additional_seconds=120)
            if approved:
                print("Time extended by 2 minutes")
        """
        current_elapsed = await self.get_elapsed_time()
        self.logger.info(
            "Extension requested",
            additional_seconds=additional_seconds,
            current_elapsed=current_elapsed,
            original_budget=self.time_budget_seconds
        )

        # If no callback provided, auto-approve for now
        # In production, this would wait for conductor/human decision
        if approval_callback is None:
            self.logger.debug("No approval callback, auto-approving extension")
            approved = True
        else:
            try:
                approved = await approval_callback()
            except Exception as e:
                self.logger.error("Approval callback error", error=str(e))
                approved = False

        if approved:
            self.time_budget_seconds += additional_seconds
            self.logger.info(
                "Extension approved",
                new_budget=self.time_budget_seconds,
                added_seconds=additional_seconds
            )
            # Reset warnings so they trigger again for new budget
            self._warning_sent = []
            return True
        else:
            self.logger.info("Extension rejected or aborted")
            return False

    async def _warning_monitor(self) -> None:
        """
        Background task that monitors time and sends warnings.

        Checks elapsed time every 5 seconds and triggers warnings
        at configured percentage thresholds.

        Task runs until _stop_event is set or time expires.
        """
        check_interval = 5  # Check every 5 seconds

        while not self._stop_event.is_set():
            await asyncio.sleep(check_interval)

            elapsed = await self.get_elapsed_time()
            if elapsed <= 0:
                continue  # Not started yet

            # Check each warning threshold
            for percentage in self.warning_percentages:
                if percentage in self._warning_sent:
                    continue  # Already sent this warning

                # Calculate threshold time
                threshold_time = int(self.time_budget_seconds * percentage / 100)

                if elapsed >= threshold_time:
                    remaining = await self.get_remaining_time()

                    self.logger.warning(
                        "Time warning",
                        percentage=percentage,
                        elapsed_seconds=elapsed,
                        remaining_seconds=remaining
                    )

                    # Call custom callback if provided
                    if self.warning_callback:
                        try:
                            await self.warning_callback(percentage, remaining)
                        except Exception as e:
                            self.logger.error("Warning callback error", error=str(e))

                    # Mark warning as sent
                    self._warning_sent.append(percentage)

            # Stop if time expired
            if await self.is_time_expired():
                self.logger.info("Time expired, stopping warning task")
                break

    async def stop(self) -> None:
        """
        Stop the timekeeper and cleanup.

        Stops the background warning task and records final time.
        Should be called when the round completes.

        Example:
            await tk.stop()
            final_elapsed = await tk.get_elapsed_time()
        """
        self._stop_event.set()

        if self._warning_monitor_task and not self._warning_monitor_task.done():
            self._warning_monitor_task.cancel()
            try:
                await self._warning_monitor_task
            except asyncio.CancelledError:
                pass

        final_elapsed = await self.get_elapsed_time()
        self.logger.info(
            "Timekeeper stopped",
            final_elapsed_seconds=final_elapsed,
            budget_seconds=self.time_budget_seconds
        )

    def get_warning_message(self, percentage: int, remaining_seconds: int) -> str:
        """
        Get formatted warning message for a percentage threshold.

        Args:
            percentage: Warning percentage (e.g., 75, 90)
            remaining_seconds: Remaining time in seconds

        Returns:
            Formatted warning message

        Example:
            msg = tk.get_warning_message(75, 150)
            # "⚠️ 75% of round time used. 25% remaining (2m 30s)."
        """
        remaining_percent = 100 - percentage

        # Format remaining time as Xm Ys
        minutes = remaining_seconds // 60
        seconds = remaining_seconds % 60
        if minutes > 0:
            time_str = f"{minutes}m {seconds}s"
        else:
            time_str = f"{seconds}s"

        return f"⚠️ {percentage}% of round time used. {remaining_percent}% remaining ({time_str}). Please wrap up." if percentage >= 90 else f"⚠️ {percentage}% of round time used. {remaining_percent}% remaining ({time_str})."

    async def get_time_summary(self) -> dict:
        """
        Get a summary of time usage.

        Returns:
            Dictionary with time statistics

        Example:
            summary = await tk.get_time_summary()
            # {"elapsed": 45, "remaining": 555, "budget": 600, "expired": False}
        """
        elapsed = await self.get_elapsed_time()
        remaining = await self.get_remaining_time()
        expired = await self.is_time_expired()

        return {
            "elapsed_seconds": elapsed,
            "remaining_seconds": remaining,
            "budget_seconds": self.time_budget_seconds,
            "is_expired": expired,
            "warnings_sent": self._warning_sent.copy()
        }
