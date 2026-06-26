"""
Error Handler Module for Mattermost WebSocket Integration

This module provides structured error handling for Mattermost WebSocket operations,
including exception classification, recovery logic, and structured logging.
"""

import asyncio
import logging
from typing import Optional
import structlog

logger = structlog.get_logger()


class MattermostError(Exception):
    """
    Base Mattermost error with structured details.

    Attributes:
        message: Human-readable error message
        details: Dictionary containing additional error context
    """

    def __init__(self, message: str, details: Optional[dict] = None):
        self.message = message
        self.details = details or {}
        super().__init__(self.message)

    def to_dict(self) -> dict:
        """Convert error to dictionary for structured logging."""
        return {
            "error_type": self.__class__.__name__,
            "message": self.message,
            "details": self.details
        }

    def __str__(self) -> str:
        """String representation including details."""
        if self.details:
            return f"{self.message} - Details: {self.details}"
        return self.message


class MattermostAuthError(MattermostError):
    """
    Authentication failed - check bot token.

    This error occurs when:
    - Bot token is invalid or expired
    - Bot account does not have permission to connect
    - Authentication challenge response is not 'hello' event
    """

    pass


class MattermostRateLimitError(MattermostError):
    """
    Rate limit exceeded - wait before retry.

    This error occurs when:
    - Too many WebSocket connections in short time
    - API rate limits are exceeded

    Details should include 'retry_after' key with seconds to wait.
    """

    pass


class MattermostNetworkError(MattermostError):
    """
    Network connectivity error - recoverable with reconnection.

    This error occurs when:
    - Network connection is lost
    - DNS resolution fails
    - TCP connection fails
    - Temporary network blips (<5s)
    """

    pass


class MattermostValidationError(MattermostError):
    """
    Invalid input data - check request payload.

    This error occurs when:
    - Message format is invalid
    - Required fields are missing
    - Data types are incorrect
    - Business logic validation fails

    This is typically a fatal error indicating a bug in code.
    """

    pass


class MattermostConnectionClosedError(MattermostError):
    """
    WebSocket connection closed unexpectedly.

    This error occurs when:
    - Server closes connection without proper close frame
    - Connection timeout occurs
    - WebSocket protocol violation

    Recoverable with reconnection using exponential backoff.
    """

    pass


class MattermostTimeoutError(MattermostError):
    """
    Operation timed out.

    This error occurs when:
    - WebSocket ping/pong times out
    - Message acknowledgment timeout
    - Authentication challenge timeout

    Recoverable with reconnection.
    """

    pass


async def handle_mattermost_error(error: Exception, log: Optional[structlog.BoundLogger] = None) -> bool:
    """
    Handle Mattermost errors with appropriate recovery strategy.

    This function classifies errors and determines whether they are recoverable.
    It implements appropriate recovery actions such as waiting for rate limits
    or logging fatal errors.

    Args:
        error: The exception that occurred
        log: Optional logger instance (uses module logger if not provided)

    Returns:
        True if error is recoverable (should retry/reconnect)
        False if error is fatal (should abort operation)

    Recovery Strategies:
        - AuthError: Fatal - log critical, abort (check bot token)
        - RateLimitError: Recoverable - wait retry_after seconds
        - NetworkError: Recoverable - log warning, will reconnect
        - ConnectionClosedError: Recoverable - log warning, will reconnect
        - ValidationError: Fatal - log error (bug in code)
        - TimeoutError: Recoverable - log warning, will reconnect
        - Unknown: Recoverable - log error, attempt recovery
    """
    if log is None:
        log = logger

    if isinstance(error, MattermostAuthError):
        # Fatal: Authentication failed - check bot token
        log.critical(
            "Authentication failed - check bot token",
            error=error.to_dict()
        )
        return False  # Fatal - do not retry

    elif isinstance(error, MattermostRateLimitError):
        # Recoverable: Rate limited - wait before retry
        retry_after = error.details.get("retry_after", 10)
        log.warning(
            f"Rate limited - waiting {retry_after}s before retry",
            error=error.to_dict(),
            retry_after=retry_after
        )
        await asyncio.sleep(retry_after)
        return True  # Recoverable

    elif isinstance(error, MattermostNetworkError):
        # Recoverable: Network error - will reconnect
        log.warning(
            "Network error - will attempt reconnection",
            error=error.to_dict()
        )
        return True  # Recoverable

    elif isinstance(error, MattermostConnectionClosedError):
        # Recoverable: Connection closed - will reconnect
        log.warning(
            "Connection closed unexpectedly - will attempt reconnection",
            error=error.to_dict()
        )
        return True  # Recoverable

    elif isinstance(error, MattermostValidationError):
        # Fatal: Validation error - bug in code
        log.error(
            f"Validation error: {error.message}",
            error=error.to_dict()
        )
        return False  # Fatal - do not retry (bug in code)

    elif isinstance(error, MattermostTimeoutError):
        # Recoverable: Timeout - will reconnect
        log.warning(
            "Operation timed out - will attempt reconnection",
            error=error.to_dict()
        )
        return True  # Recoverable

    else:
        # Unknown error - log and attempt recovery
        log.error(
            f"Unexpected error: {type(error).__name__}",
            error_type=type(error).__name__,
            error_message=str(error),
            error_details=error.to_dict() if isinstance(error, MattermostError) else None
        )
        # Try to recover from unknown errors
        return True  # Recoverable (attempt reconnection)


def classify_error(error: Exception) -> MattermostError:
    """
    Classify a generic exception into appropriate MattermostError type.

    This function wraps standard Python exceptions (ConnectionError, OSError, etc.)
    into appropriate MattermostError types for consistent error handling.

    Args:
        error: The exception to classify

    Returns:
        Appropriate MattermostError subclass instance
    """
    if isinstance(error, MattermostError):
        # Already classified
        return error

    elif isinstance(error, (ConnectionRefusedError, ConnectionResetError, OSError)):
        # Network-level errors
        return MattermostNetworkError(
            f"Network error: {str(error)}",
            details={"original_error": type(error).__name__}
        )

    elif isinstance(error, asyncio.TimeoutError):
        # Timeout errors
        return MattermostTimeoutError(
            f"Operation timed out: {str(error)}",
            details={"original_error": type(error).__name__}
        )

    else:
        # Unknown errors - wrap in base class
        return MattermostError(
            f"Unexpected error: {str(error)}",
            details={
                "original_error": type(error).__name__,
                "original_message": str(error)
            }
        )
