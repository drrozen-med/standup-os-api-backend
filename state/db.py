"""
PostgreSQL state persistence for meeting state machine.

This module provides the StateStore class for persisting meeting state and
transitions to PostgreSQL using asyncpg with connection pooling and retry logic.
"""

import asyncio
import os
from typing import Optional, List, Any
from datetime import datetime
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from shared.models import MeetingState, StateTransition, Participant
from shared.exceptions import StateStoreError


class StateStore:
    """
    PostgreSQL-based state persistence store for meeting state machine.

    Provides async methods for saving/loading meeting state and tracking
    state transitions with connection pooling and retry logic.

    Attributes:
        pool: asyncpg connection pool
        retry_attempts: Number of retry attempts for failed operations
        retry_delay_base: Base delay for exponential backoff (seconds)

    Configuration:
        DATABASE_URL: PostgreSQL connection string (environment variable)
        Default: postgresql://postgres:postgres@localhost:5432/morning_meeting
    """

    # Default configuration
    DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/morning_meeting"
    RETRY_ATTEMPTS = 3
    RETRY_DELAY_BASE = 0.5  # seconds

    def __init__(self, connection_string: Optional[str] = None):
        """
        Initialize StateStore with database connection string.

        Args:
            connection_string: PostgreSQL connection URL (optional, uses DATABASE_URL env var or default)
        """
        self.connection_string = connection_string or os.getenv(
            "DATABASE_URL", self.DEFAULT_DATABASE_URL
        )
        self.pool: Optional[asyncpg.Pool] = None
        self.retry_attempts = self.RETRY_ATTEMPTS
        self.retry_delay_base = self.RETRY_DELAY_BASE

    async def initialize(self) -> None:
        """
        Initialize connection pool with retry.

        Creates asyncpg connection pool for database operations.
        Retries up to retry_attempts times with exponential backoff to handle
        Cloud SQL Auth Proxy cold-start delays on deployment.

        Raises:
            StateStoreError: If connection pool creation fails after all retries
        """
        last_error = None
        for attempt in range(self.retry_attempts):
            try:
                self.pool = await asyncio.wait_for(
                    asyncpg.create_pool(
                        self.connection_string,
                        min_size=2,
                        max_size=10,
                        command_timeout=30,
                    ),
                    timeout=15.0,
                )
                if attempt > 0:
                    import logging
                    logging.getLogger(__name__).warning(
                        f"DB pool created on retry attempt {attempt + 1}"
                    )
                return
            except Exception as e:
                last_error = e
                if attempt < self.retry_attempts - 1:
                    delay = self.retry_delay_base * (2 ** attempt)
                    import logging
                    logging.getLogger(__name__).warning(
                        f"DB pool init attempt {attempt + 1} failed: {e}. "
                        f"Retrying in {delay}s..."
                    )
                    await asyncio.sleep(delay)
        raise StateStoreError(
            f"Failed to create connection pool after {self.retry_attempts} attempts",
            last_error,
        ) from last_error

    async def close(self) -> None:
        """Close connection pool gracefully."""
        if self.pool:
            await self.pool.close()
            self.pool = None

    async def _execute_with_retry(
        self,
        operation: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """
        Execute database operation with exponential backoff retry.

        Args:
            operation: SQL operation to execute (INSERT, UPDATE, SELECT, etc.)
            *args: Positional arguments for the operation
            **kwargs: Keyword arguments for the operation

        Returns:
            Query result

        Raises:
            StateStoreError: If all retry attempts fail
        """
        last_error = None

        for attempt in range(self.retry_attempts):
            try:
                if self.pool is None:
                    await self.initialize()
                    if self.pool is None:
                        raise RuntimeError("Failed to initialize connection pool")

                async with self.pool.acquire() as connection:
                    return await connection.execute(operation, *args, **kwargs)
            except (asyncpg.PostgresConnectionError, asyncpg.InterfaceError) as e:
                last_error = e
                # Exponential backoff: 0.5s, 1s, 2s
                delay = self.retry_delay_base * (2**attempt)
                await asyncio.sleep(delay)
            except Exception as e:
                # Non-retryable errors (syntax, constraint violations, etc.)
                raise StateStoreError(f"Database operation failed: {operation}", e) from e

        if last_error:
            raise StateStoreError(
                f"Operation failed after {self.retry_attempts} attempts: {operation}", last_error
            ) from last_error
        else:
            raise StateStoreError(
                f"Operation failed after {self.retry_attempts} attempts: {operation}"
            )

    async def _fetch_with_retry(
        self,
        query: str,
        *args: Any,
        fetch_one: bool = False,
        **kwargs: Any,
    ) -> Any:
        """
        Execute SELECT query with retry logic.

        Args:
            query: SQL SELECT query
            *args: Positional arguments for the query
            fetch_one: If True, return first row; if False, return all rows
            **kwargs: Keyword arguments for the query

        Returns:
            Fetch result (record or list of records)

        Raises:
            StateStoreError: If all retry attempts fail
        """
        last_error = None

        for attempt in range(self.retry_attempts):
            try:
                if self.pool is None:
                    await self.initialize()
                    if self.pool is None:
                        raise RuntimeError("Failed to initialize connection pool")

                async with self.pool.acquire() as connection:
                    if fetch_one:
                        return await connection.fetchrow(query, *args)
                    else:
                        return await connection.fetch(query, *args)
            except (asyncpg.PostgresConnectionError, asyncpg.InterfaceError) as e:
                last_error = e
                delay = self.retry_delay_base * (2**attempt)
                await asyncio.sleep(delay)
            except Exception as e:
                raise StateStoreError(f"Query failed: {query}", e) from e

        if last_error:
            raise StateStoreError(
                f"Query failed after {self.retry_attempts} attempts: {query}", last_error
            ) from last_error
        else:
            raise StateStoreError(f"Query failed after {self.retry_attempts} attempts: {query}")

    async def save_state(self, meeting_id: UUID, state: MeetingState) -> bool:
        """
        Save or update meeting state in database.

        Upserts meeting_states table with current meeting state.

        Args:
            meeting_id: Unique meeting identifier
            state: MeetingState object to persist

        Returns:
            True if save succeeded, False otherwise

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            # Serialize state to JSON-compatible dict
            state_dict = state.model_dump(mode="json")
            participants_json = {
                agent_id: p.model_dump(mode="json") for agent_id, p in state.participants.items()
            }

            # Upsert meeting state
            query = """
                INSERT INTO meeting_states (
                    meeting_id, current_phase, participants,
                    agenda, action_items, transcript, metadata,
                    created_at, updated_at
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
                ON CONFLICT (meeting_id) DO UPDATE SET
                    current_phase = EXCLUDED.current_phase,
                    participants = EXCLUDED.participants,
                    agenda = EXCLUDED.agenda,
                    action_items = EXCLUDED.action_items,
                    transcript = EXCLUDED.transcript,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
            """

            await self._execute_with_retry(
                query,
                str(meeting_id),
                state.current_state,
                participants_json,
                state.metadata.get("agenda", []),
                state.metadata.get("action_items", []),
                [],  # transcript stored separately in meeting_messages table
                state.metadata,
            )

            return True

        except Exception as e:
            raise StateStoreError(f"Failed to save state for meeting {meeting_id}", e) from e

    async def load_state(self, meeting_id: UUID) -> Optional[MeetingState]:
        """
        Load meeting state from database.

        Queries meeting_states table by meeting_id and reconstructs MeetingState.

        Args:
            meeting_id: Unique meeting identifier

        Returns:
            MeetingState if found, None otherwise

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            query = """
                SELECT
                    meeting_id,
                    current_phase,
                    participants,
                    agenda,
                    action_items,
                    transcript,
                    metadata,
                    created_at,
                    updated_at
                FROM meeting_states
                WHERE meeting_id = $1
            """

            row = await self._fetch_with_retry(query, str(meeting_id), fetch_one=True)

            if not row:
                return None

            # Reconstruct participants from JSON
            participants = {}
            participants_json = row["participants"] or {}
            for agent_id, p_data in participants_json.items():
                participants[agent_id] = Participant(**p_data)

            # Create MeetingState from database row
            state = MeetingState(
                meeting_id=UUID(row["meeting_id"]),
                current_state=row["current_phase"],
                participants=participants,
                current_round=row["metadata"].get("current_round") if row["metadata"] else None,
                round_config=row["metadata"].get("round_config") if row["metadata"] else {},
                metadata=row["metadata"] or {},
            )
            # Override timestamps from database
            state.started_at = row["created_at"]
            state.updated_at = row["updated_at"]

            return state

        except Exception as e:
            raise StateStoreError(f"Failed to load state for meeting {meeting_id}", e) from e

    async def save_transition(self, meeting_id: UUID, transition: StateTransition) -> bool:
        """
        Save state transition record to database.

        Inserts transition record into state_transitions table for checkpointing.

        Args:
            meeting_id: Unique meeting identifier
            transition: StateTransition object to persist

        Returns:
            True if save succeeded, False otherwise

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            query = """
                INSERT INTO state_transitions (
                    meeting_id, from_state, to_state, timestamp,
                    trigger, success, error_msg, checkpoint_data
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """

            await self._execute_with_retry(
                query,
                str(meeting_id),
                transition.from_state,
                transition.to_state,
                transition.timestamp,
                transition.trigger,
                transition.success,
                transition.error,
                transition.checkpoint_data,
            )

            return True

        except Exception as e:
            raise StateStoreError(f"Failed to save transition for meeting {meeting_id}", e) from e

    async def get_transitions(self, meeting_id: UUID) -> List[StateTransition]:
        """
        Get all state transitions for a meeting.

        Queries state_transitions table for all transitions associated with meeting.

        Args:
            meeting_id: Unique meeting identifier

        Returns:
            List of StateTransition objects, ordered by timestamp (newest first)

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            query = """
                SELECT
                    id, meeting_id, from_state, to_state,
                    timestamp, trigger, success, error_msg, checkpoint_data
                FROM state_transitions
                WHERE meeting_id = $1
                ORDER BY timestamp DESC
            """

            rows = await self._fetch_with_retry(query, str(meeting_id), fetch_one=False)

            transitions = []
            for row in rows:
                transition = StateTransition(
                    id=row["id"],
                    meeting_id=UUID(row["meeting_id"]),
                    from_state=row["from_state"],
                    to_state=row["to_state"],
                    timestamp=row["timestamp"],
                    trigger=row["trigger"],
                    success=row["success"],
                    error=row["error_msg"],
                    checkpoint_data=row["checkpoint_data"],
                )
                transitions.append(transition)

            return transitions

        except Exception as e:
            raise StateStoreError(f"Failed to get transitions for meeting {meeting_id}", e) from e

    async def get_checkpoint(
        self, meeting_id: UUID, checkpoint_id: int
    ) -> Optional[StateTransition]:
        """
        Get specific checkpoint by ID.

        Args:
            meeting_id: Unique meeting identifier
            checkpoint_id: Transition record ID (checkpoint identifier)

        Returns:
            StateTransition if found, None otherwise

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            query = """
                SELECT
                    id, meeting_id, from_state, to_state,
                    timestamp, trigger, success, error_msg, checkpoint_data
                FROM state_transitions
                WHERE id = $1 AND meeting_id = $2
            """

            row = await self._fetch_with_retry(
                query, checkpoint_id, str(meeting_id), fetch_one=True
            )

            if not row:
                return None

            return StateTransition(
                id=row["id"],
                meeting_id=UUID(row["meeting_id"]),
                from_state=row["from_state"],
                to_state=row["to_state"],
                timestamp=row["timestamp"],
                trigger=row["trigger"],
                success=row["success"],
                error=row["error_msg"],
                checkpoint_data=row["checkpoint_data"],
            )

        except Exception as e:
            raise StateStoreError(f"Failed to get checkpoint {checkpoint_id}", e) from e

    async def delete_meeting(self, meeting_id: UUID) -> bool:
        """
        Delete meeting state and all related records.

        Deletes meeting_states, meeting_messages, and state_transitions for meeting.

        Args:
            meeting_id: Unique meeting identifier

        Returns:
            True if deletion succeeded, False otherwise

        Raises:
            StateStoreError: If database operation fails
        """
        try:
            # Delete in correct order due to foreign key constraints
            await self._execute_with_retry(
                "DELETE FROM state_transitions WHERE meeting_id = $1", str(meeting_id)
            )
            await self._execute_with_retry(
                "DELETE FROM meeting_messages WHERE meeting_id = $1", str(meeting_id)
            )
            await self._execute_with_retry(
                "DELETE FROM meeting_states WHERE meeting_id = $1", str(meeting_id)
            )

            return True

        except Exception as e:
            raise StateStoreError(f"Failed to delete meeting {meeting_id}", e) from e


# Context manager for automatic resource cleanup
class StateStoreContext:
    """Context manager for StateStore with automatic initialization and cleanup."""

    def __init__(self, connection_string: Optional[str] = None):
        """
        Initialize context manager.

        Args:
            connection_string: PostgreSQL connection URL (optional)
        """
        self.connection_string = connection_string
        self.store: Optional[StateStore] = None

    async def __aenter__(self) -> StateStore:
        """Initialize and return StateStore."""
        self.store = StateStore(self.connection_string)
        await self.store.initialize()
        return self.store

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Close StateStore connection pool."""
        if self.store:
            await self.store.close()
