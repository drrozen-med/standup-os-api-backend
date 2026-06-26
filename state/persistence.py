"""
State persistence layer for meeting state recovery (MEM-04).

PostgreSQL-backed meeting state persistence using asyncpg for async/await
operations. Provides save/load functionality for meeting state and transcript.
"""
import asyncio
import json
from typing import Optional
import asyncpg
from datetime import datetime
import structlog

from .models import MeetingState, MeetingMessage, MeetingPhase, Participant


class MeetingStatePersistence:
    """PostgreSQL-backed meeting state persistence."""

    def __init__(self, db_url: str, min_size: int = 2, max_size: int = 10):
        self.db_url = db_url
        self.min_size = min_size
        self.max_size = max_size
        self.pool: Optional[asyncpg.Pool] = None
        self.logger = structlog.get_logger()

    async def initialize(self):
        """Initialize database connection pool."""
        self.pool = await asyncpg.create_pool(
            self.db_url,
            min_size=self.min_size,
            max_size=self.max_size
        )
        self.logger.info("Database pool created", min_size=self.min_size, max_size=self.max_size)

    async def close(self):
        """Close database connection pool."""
        if self.pool:
            await self.pool.close()
            self.logger.info("Database pool closed")

    async def save_state(self, state: MeetingState):
        """Save or update meeting state.

        Uses UPSERT pattern to handle both new and existing states.
        """
        if not self.pool:
            raise RuntimeError("Persistence not initialized - call initialize() first")

        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO meeting_states
                (meeting_id, current_phase, participants, agenda, action_items, transcript, metadata, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
                ON CONFLICT (meeting_id)
                DO UPDATE SET
                    current_phase = EXCLUDED.current_phase,
                    participants = EXCLUDED.participants,
                    agenda = EXCLUDED.agenda,
                    action_items = EXCLUDED.action_items,
                    transcript = EXCLUDED.transcript,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
            """,
                state.meeting_id,
                state.current_phase.value,
                json.dumps([p.dict() for p in state.participants.values()]),
                json.dumps(state.agenda),
                json.dumps(state.action_items),
                json.dumps([m.dict() for m in state.transcript]),
                json.dumps(state.metadata),
                state.created_at
            )

            self.logger.debug(
                "State saved",
                meeting_id=state.meeting_id,
                phase=state.current_phase.value
            )

    async def load_state(self, meeting_id: str) -> Optional[MeetingState]:
        """Load meeting state for recovery.

        Returns None if meeting_id not found (new meeting).
        """
        if not self.pool:
            raise RuntimeError("Persistence not initialized - call initialize() first")

        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM meeting_states WHERE meeting_id = $1",
                meeting_id
            )

            if not row:
                self.logger.info("No existing state found", meeting_id=meeting_id)
                return None

            # Parse JSONB columns
            participants_data = json.loads(row["participants"]) if row["participants"] else []
            participants = {
                p["agent_id"]: Participant(**p)
                for p in participants_data
            }

            transcript_data = json.loads(row["transcript"]) if row["transcript"] else []
            transcript = [MeetingMessage(**m) for m in transcript_data]

            state = MeetingState(
                meeting_id=row["meeting_id"],
                current_phase=MeetingPhase(row["current_phase"]),
                participants=participants,
                agenda=json.loads(row["agenda"]) if row["agenda"] else [],
                action_items=json.loads(row["action_items"]) if row["action_items"] else [],
                transcript=transcript,
                metadata=json.loads(row["metadata"]) if row["metadata"] else {},
                created_at=row["created_at"],
                updated_at=row["updated_at"]
            )

            self.logger.info(
                "State loaded",
                meeting_id=meeting_id,
                phase=state.current_phase.value,
                transcript_length=len(state.transcript)
            )

            return state

    async def log_message(self, message: MeetingMessage):
        """Log a message to the transcript table.

        This provides message-by-message persistence for granular recovery.
        """
        if not self.pool:
            raise RuntimeError("Persistence not initialized - call initialize() first")

        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO meeting_messages
                (meeting_id, sequence_number, speaker, message, message_type, timestamp, metadata)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
                message.meeting_id,
                message.sequence_number,
                message.speaker,
                message.message,
                message.message_type,
                message.timestamp,
                json.dumps(message.metadata) if message.metadata else None
            )

            self.logger.debug(
                "Message logged",
                meeting_id=message.meeting_id,
                sequence=message.sequence_number,
                speaker=message.speaker
            )

    async def load_messages(self, meeting_id: str, since: Optional[datetime] = None) -> list[MeetingMessage]:
        """Load messages from transcript.

        Args:
            meeting_id: Meeting identifier
            since: Optional timestamp to filter messages after

        Returns:
            List of MeetingMessage objects
        """
        if not self.pool:
            raise RuntimeError("Persistence not initialized - call initialize() first")

        async with self.pool.acquire() as conn:
            if since:
                rows = await conn.fetch(
                    "SELECT * FROM meeting_messages WHERE meeting_id = $1 AND timestamp >= $2 ORDER BY sequence_number",
                    meeting_id,
                    since
                )
            else:
                rows = await conn.fetch(
                    "SELECT * FROM meeting_messages WHERE meeting_id = $1 ORDER BY sequence_number",
                    meeting_id
                )

            messages = [
                MeetingMessage(
                    id=str(row["id"]),
                    meeting_id=row["meeting_id"],
                    sequence_number=row["sequence_number"],
                    speaker=row["speaker"],
                    message=row["message"],
                    message_type=row["message_type"],
                    timestamp=row["timestamp"],
                    metadata=json.loads(row["metadata"]) if row["metadata"] else None
                )
                for row in rows
            ]

            self.logger.info(
                "Messages loaded",
                meeting_id=meeting_id,
                count=len(messages)
            )

            return messages
