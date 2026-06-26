"""
Memory module for transcript persistence.

This module provides integration with the MemoryService for persisting
meeting transcripts and related data.
"""

from memory.transcript_writer import (
    TranscriptWriter,
    TranscriptEntry,
    TranscriptWriterError,
    create_transcript_writer
)

__all__ = [
    "TranscriptWriter",
    "TranscriptEntry",
    "TranscriptWriterError",
    "create_transcript_writer"
]
