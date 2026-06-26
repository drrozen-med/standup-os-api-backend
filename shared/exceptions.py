"""
Shared exceptions for the Morning Meeting service.

This module provides common exceptions used across the service to avoid
circular import dependencies between modules.
"""

from typing import Optional


class StateStoreError(Exception):
    """
    Exception raised when state persistence operations fail.

    This error is raised when database operations (save/load state) fail,
    typically due to connection issues or data integrity problems.
    """

    def __init__(self, message: str, original_error: Exception | None = None):
        """
        Initialize state store error.

        Args:
            message: Error message
            original_error: Original exception that caused this error
        """
        self.original_error = original_error
        if original_error:
            full_message = f"{message}: {str(original_error)}"
        else:
            full_message = message
        super().__init__(full_message)


class InvalidTransitionError(Exception):
    """
    Exception raised when an invalid state transition is attempted.

    This error is raised when trying to transition between states that don't
    have a defined valid transition path (e.g., IDLE -> COMPLETED).
    """

    def __init__(self, from_state: str, to_state: str, valid_transitions: list[str]):
        """
        Initialize invalid transition error.

        Args:
            from_state: Source state
            to_state: Invalid destination state
            valid_transitions: List of valid destination states from source
        """
        self.from_state = from_state
        self.to_state = to_state
        self.valid_transitions = valid_transitions
        message = (
            f"Invalid state transition: {from_state} -> {to_state}. "
            f"Valid transitions from {from_state}: {', '.join(valid_transitions)}"
        )
        super().__init__(message)
