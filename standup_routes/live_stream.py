# standup_routes/live_stream.py
"""StandupOS live SSE stream for real-time meeting updates.

Streams protocol entries, prep status, and sprint state as Server-Sent Events.
The FE connects via EventSource and receives incremental updates every 3 seconds.
"""

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Path, Request
from starlette.responses import StreamingResponse

from standup_db import fetch, fetchrow

logger = logging.getLogger("standup.live_stream")

router = APIRouter(prefix="", tags=["Live Stream"])


def _serialize_timestamp(val) -> Optional[str]:
    """Safely serialize a timestamp value to ISO string."""
    if val is None:
        return None
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


@router.get(
    "/api/v1/sprints/{sprint_id}/live",
    tags=["Live Stream"],
    summary="SSE live stream for a sprint meeting",
    description=(
        "Server-Sent Events endpoint that streams protocol entries, "
        "prep submission status, and sprint state in real-time. "
        "Connect with EventSource. Polls DB every 3 seconds."
    ),
)
async def live_sprint_stream(
    sprint_id: str = Path(..., description="Sprint ID to stream"),
    request: Request = None,
):
    """SSE endpoint -- streams protocol entries and prep status in real-time."""

    async def event_generator():
        last_protocol_id = 0

        while True:
            # Check if client disconnected
            if await request.is_disconnected():
                logger.info("SSE client disconnected for sprint %s", sprint_id)
                break

            try:
                # 1. New protocol entries since last_protocol_id
                try:
                    new_entries = await fetch(
                        """SELECT id, timestamp, speaker, entry_type, content,
                                  round_number, addressed_to, meeting_minute
                           FROM standup_meeting_protocol
                           WHERE sprint_id = $1 AND id > $2
                           ORDER BY id ASC LIMIT 50""",
                        sprint_id,
                        last_protocol_id,
                    )
                except Exception:
                    # Table may not exist yet (auto-created on first protocol write)
                    new_entries = []

                for entry in new_entries:
                    last_protocol_id = entry["id"]
                    data = json.dumps({
                        "type": "protocol",
                        "id": entry["id"],
                        "timestamp": _serialize_timestamp(entry.get("timestamp")),
                        "speaker": entry["speaker"],
                        "entry_type": entry["entry_type"],
                        "content": (entry["content"] or "")[:500],
                        "round_number": entry.get("round_number"),
                        "addressed_to": entry.get("addressed_to"),
                        "meeting_minute": entry.get("meeting_minute"),
                    })
                    yield f"data: {data}\n\n"

                # 2. Prep submission status
                try:
                    prep_sections = await fetch(
                        """SELECT agent, section, submitted_at
                           FROM standup_prep_sections
                           WHERE sprint_id = $1
                           ORDER BY submitted_at DESC""",
                        sprint_id,
                    )
                    if prep_sections:
                        data = json.dumps({
                            "type": "prep_status",
                            "sections": [
                                {
                                    "agent": r["agent"],
                                    "section": r["section"],
                                    "submitted_at": _serialize_timestamp(r.get("submitted_at")),
                                }
                                for r in prep_sections
                            ],
                        })
                        yield f"data: {data}\n\n"
                except Exception:
                    # standup_prep_sections table might not exist yet
                    pass

                # 3. Sprint state (completed? duration?)
                sprint = await fetchrow(
                    "SELECT * FROM standup_sprints WHERE sprint_id = $1",
                    sprint_id,
                )
                if sprint:
                    completed = sprint.get("completed_at") is not None
                    duration = None
                    if completed and sprint.get("completed_at") and sprint.get("started_at"):
                        delta = sprint["completed_at"] - sprint["started_at"]
                        duration = round(delta.total_seconds() / 60, 1)

                    data = json.dumps({
                        "type": "sprint_state",
                        "completed": completed,
                        "duration_minutes": duration,
                        "goal_theme": sprint.get("goal_theme", ""),
                        "facilitator": sprint.get("facilitator", ""),
                    })
                    yield f"data: {data}\n\n"

                    # If sprint is completed, send final state and stop streaming
                    if completed:
                        logger.info(
                            "Sprint %s completed, closing SSE stream", sprint_id
                        )
                        break

            except Exception as e:
                logger.error("SSE event_generator error for %s: %s", sprint_id, e)
                # Send error event but keep stream alive
                data = json.dumps({
                    "type": "error",
                    "message": "Temporary stream error, retrying...",
                })
                yield f"data: {data}\n\n"

            # Poll interval
            await asyncio.sleep(3)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
