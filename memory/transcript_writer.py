"""
Transcript persistence to MemoryService.

This module provides the TranscriptWriter class for persisting meeting transcripts
to the MemoryService. All messages, metadata, and events are logged to support
meeting playback, auditing, and analysis.

Message Types:
- PUBLIC: Public messages visible to all participants
- PRIVATE: Private messages (not visible to other participants)
- BACKGROUND: Background/system messages
- SYSTEM: System-level events and notifications
"""

import asyncio
from typing import Optional, List, Dict, Any
from datetime import datetime
from uuid import UUID, uuid4
import httpx
import structlog
from pydantic import BaseModel, Field
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

logger = structlog.get_logger()


class TranscriptEntry(BaseModel):
    """
    A single entry in a meeting transcript.

    Represents one message or event in the meeting transcript with full
    metadata for playback and analysis.

    Attributes:
        id: Unique identifier for this entry
        meeting_id: Meeting this entry belongs to
        agent_id: Agent or user who sent this message
        message: The message content
        message_type: Type of message (PUBLIC, PRIVATE, BACKGROUND, SYSTEM)
        timestamp: When the message was sent
        metadata: Additional metadata (round, turn, etc.)
    """
    id: UUID = Field(default_factory=uuid4)
    meeting_id: UUID = Field(description="Meeting this entry belongs to")
    agent_id: str = Field(description="Agent or user who sent this message")
    message: str = Field(description="The message content")
    message_type: str = Field(
        default="PUBLIC",
        description="Type of message (PUBLIC, PRIVATE, BACKGROUND, SYSTEM)"
    )
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="When the message was sent")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional metadata")

    class Config:
        json_encoders = {
            UUID: str,
            datetime: lambda v: v.isoformat()
        }


class TranscriptWriterError(Exception):
    """
    Exception raised when transcript writer operations fail.

    This error is raised when MemoryService API calls fail or
    when data validation issues occur.
    """

    def __init__(self, message: str, original_error: Optional[Exception] = None):
        """
        Initialize transcript writer error.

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


class TranscriptWriter:
    """
    Persist meeting transcripts to MemoryService.

    The TranscriptWriter handles all transcript persistence operations,
    writing messages and events to the MemoryService API with retry logic
    and error handling.

    Attributes:
        memory_service_url: Base URL for MemoryService API
        client: httpx.AsyncClient for HTTP requests
        timeout: Request timeout in seconds
        max_retries: Maximum retry attempts for failed writes
        logger: Structlog logger instance

    Example:
        writer = TranscriptWriter("http://localhost:8000")
        await writer.write_message(
            meeting_id=uuid.uuid4(),
            agent_id="itamar",
            message="Meeting started",
            message_type="SYSTEM"
        )
    """

    def __init__(
        self,
        memory_service_url: str = "http://localhost:8000",
        timeout: float = 30.0,
        max_retries: int = 3
    ):
        """
        Initialize TranscriptWriter.

        Args:
            memory_service_url: Base URL for MemoryService API
            timeout: Request timeout in seconds
            max_retries: Maximum retry attempts for failed writes
        """
        self.memory_service_url = memory_service_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.client: Optional[httpx.AsyncClient] = None
        self.logger = logger.bind(
            component="TranscriptWriter",
            memory_service_url=memory_service_url
        )

    async def __aenter__(self):
        """Async context manager entry - initialize HTTP client."""
        self.client = httpx.AsyncClient(timeout=self.timeout)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit - close HTTP client."""
        if self.client:
            await self.client.aclose()

    def _get_client(self) -> httpx.AsyncClient:
        """
        Get or create HTTP client.

        Returns:
            httpx.AsyncClient instance

        Raises:
            TranscriptWriterError: If client not initialized (use async context manager)
        """
        if self.client is None:
            raise TranscriptWriterError(
                "HTTP client not initialized. Use 'async with TranscriptWriter(...)' "
                "or call initialize() method."
            )
        return self.client

    async def initialize(self) -> None:
        """
        Initialize HTTP client explicitly.

        Alternative to using async context manager.
        """
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=self.timeout)

    async def close(self) -> None:
        """Close HTTP client."""
        if self.client:
            await self.client.aclose()
            self.client = None

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.RequestError))
    )
    async def write_message(
        self,
        meeting_id: UUID,
        agent_id: str,
        message: str,
        message_type: str = "PUBLIC",
        metadata: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Write a single message to the transcript via MemoryService.

        Creates a journal entry in MemoryService with the message content.
        Implements retry logic with exponential backoff for transient failures.

        Args:
            meeting_id: Meeting this message belongs to
            agent_id: Agent or user who sent this message
            message: The message content
            message_type: Type of message (PUBLIC, PRIVATE, BACKGROUND, SYSTEM)
            metadata: Optional additional metadata (round, turn, etc.)

        Returns:
            True if write succeeded, False otherwise

        Raises:
            TranscriptWriterError: If all retry attempts fail

        Example:
            success = await writer.write_message(
                meeting_id=uuid.uuid4(),
                agent_id="itamar",
                message="Meeting started",
                message_type="SYSTEM",
                metadata={"phase": "STARTING"}
            )
        """
        client = self._get_client()

        # Create journal entry payload
        run_id = f"transcript-{meeting_id}-{uuid4().hex[:8]}"
        entry = {
            "agent_id": agent_id,
            "entry_type": "TRANSCRIPT",
            "summary": message[:100] + "..." if len(message) > 100 else message,
            "details": message,
            "tags": ["meeting", "transcript", str(meeting_id), message_type],
            "refs": {
                "meeting_id": str(meeting_id),
                "message_type": message_type,
                **(metadata or {})
            },
            "importance": 3,  # Medium importance for transcript entries
            "run_id": run_id
        }

        try:
            response = await client.post(
                f"{self.memory_service_url}/v1/journal/entry",
                json=entry
            )
            response.raise_for_status()

            self.logger.debug(
                "Message written to transcript",
                meeting_id=str(meeting_id),
                agent_id=agent_id,
                message_type=message_type,
                message_preview=message[:50]
            )

            return True

        except httpx.HTTPStatusError as e:
            self.logger.error(
                "HTTP error writing message",
                meeting_id=str(meeting_id),
                agent_id=agent_id,
                status_code=e.response.status_code,
                error=str(e)
            )
            raise

        except httpx.RequestError as e:
            self.logger.error(
                "Network error writing message",
                meeting_id=str(meeting_id),
                agent_id=agent_id,
                error=str(e)
            )
            raise

    async def write_transcript(
        self,
        meeting_id: UUID,
        transcript: List[TranscriptEntry]
    ) -> bool:
        """
        Batch write multiple transcript entries.

        Writes all entries in the transcript list to MemoryService.
        Returns True if all writes succeed, False if any fail.

        Args:
            meeting_id: Meeting this transcript belongs to
            transcript: List of transcript entries to write

        Returns:
            True if all writes succeeded, False if any failed

        Example:
            entries = [
                TranscriptEntry(meeting_id=id, agent_id="itamar", message="Starting..."),
                TranscriptEntry(meeting_id=id, agent_id="shani", message="Hello!")
            ]
            success = await writer.write_transcript(meeting_id, entries)
        """
        if not transcript:
            self.logger.debug("Empty transcript, nothing to write", meeting_id=str(meeting_id))
            return True

        self.logger.info(
            "Writing transcript batch",
            meeting_id=str(meeting_id),
            entry_count=len(transcript)
        )

        all_success = True
        for entry in transcript:
            try:
                success = await self.write_message(
                    meeting_id=entry.meeting_id,
                    agent_id=entry.agent_id,
                    message=entry.message,
                    message_type=entry.message_type,
                    metadata=entry.metadata
                )
                if not success:
                    all_success = False

            except Exception as e:
                self.logger.error(
                    "Failed to write transcript entry",
                    meeting_id=str(meeting_id),
                    entry_id=str(entry.id),
                    error=str(e)
                )
                all_success = False

        return all_success

    async def get_transcript(
        self,
        meeting_id: UUID,
        limit: int = 100
    ) -> List[TranscriptEntry]:
        """
        Get all transcript entries for a meeting.

        Queries MemoryService for all journal entries tagged with the meeting ID.

        Args:
            meeting_id: Meeting to get transcript for
            limit: Maximum number of entries to return

        Returns:
            List of TranscriptEntry objects, ordered oldest first

        Raises:
            TranscriptWriterError: If query fails

        Example:
            transcript = await writer.get_transcript(meeting_id)
            for entry in transcript:
                print(f"{entry.agent_id}: {entry.message}")
        """
        client = self._get_client()

        try:
            # We need to query for each agent since MemoryService doesn't support
            # querying by tags across all agents. For now, return empty list.
            # This will be enhanced when we add a meeting-specific endpoint.
            self.logger.warning(
                "get_transcript not fully implemented - requires MemoryService meeting-specific endpoint",
                meeting_id=str(meeting_id)
            )

            return []

        except Exception as e:
            self.logger.error(
                "Failed to get transcript",
                meeting_id=str(meeting_id),
                error=str(e)
            )
            raise TranscriptWriterError("Failed to get transcript", e)

    async def search_transcript(
        self,
        meeting_id: UUID,
        query: str
    ) -> List[TranscriptEntry]:
        """
        Search transcript for keyword.

        Searches all transcript entries for the given keyword.

        Args:
            meeting_id: Meeting to search
            query: Keyword to search for

        Returns:
            List of matching TranscriptEntry objects

        Note:
            This requires MemoryService search functionality.
            Currently returns empty list (to be implemented).

        Example:
            results = await writer.search_transcript(meeting_id, "deadline")
        """
        self.logger.warning(
            "search_transcript not yet implemented - requires MemoryService search endpoint",
            meeting_id=str(meeting_id),
            query=query
        )
        return []

    async def write_system_event(
        self,
        meeting_id: UUID,
        event: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Write a system event to the transcript.

        Convenience method for logging system-level events like
        state transitions, errors, etc.

        Args:
            meeting_id: Meeting this event belongs to
            event: Event description
            metadata: Optional event metadata

        Returns:
            True if write succeeded, False otherwise

        Example:
            await writer.write_system_event(
                meeting_id,
                "State transition: IDLE -> STARTING",
                metadata={"from_state": "IDLE", "to_state": "STARTING"}
            )
        """
        return await self.write_message(
            meeting_id=meeting_id,
            agent_id="SYSTEM",
            message=event,
            message_type="SYSTEM",
            metadata=metadata
        )


def create_transcript_writer(
    memory_service_url: str = "http://localhost:8000",
    timeout: float = 30.0,
    max_retries: int = 3
) -> TranscriptWriter:
    """
    Create a TranscriptWriter instance.

    Args:
        memory_service_url: Base URL for MemoryService API
        timeout: Request timeout in seconds
        max_retries: Maximum retry attempts

    Returns:
        Configured TranscriptWriter
    """
    return TranscriptWriter(
        memory_service_url=memory_service_url,
        timeout=timeout,
        max_retries=max_retries
    )
