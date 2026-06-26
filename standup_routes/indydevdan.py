# standup_routes/indydevdan.py
"""IndyDevDan Insight Pipeline — #1448 Phase 3

Endpoints for creating insight entities from IndyDevDan video lessons,
fetching unanalyzed insights, recording Dan's analysis, and linking proposals.

Entity type: 'indydevdan_insight' in standup_issue_entities.
"""

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from standup_db import fetch, fetchrow, execute

logger = logging.getLogger("indydevdan")

router = APIRouter(prefix="/api/v1/indydevdan", tags=["IndyDevDan"])

_migrated = False


async def _ensure_indydevdan_schema():
    """Auto-migrate: add IndyDevDan columns + link table if missing."""
    global _migrated
    if _migrated:
        return
    await execute("""
        ALTER TABLE standup_issue_entities
        ADD COLUMN IF NOT EXISTS entity_type TEXT DEFAULT 'standard'
    """)
    await execute("""
        ALTER TABLE standup_issue_entities
        ADD COLUMN IF NOT EXISTS source_video_id VARCHAR(20)
    """)
    await execute("""
        ALTER TABLE standup_issue_entities
        ADD COLUMN IF NOT EXISTS analyzed BOOLEAN DEFAULT FALSE
    """)
    await execute("""
        ALTER TABLE standup_issue_entities
        ADD COLUMN IF NOT EXISTS dan_analysis TEXT
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_type ON standup_issue_entities(entity_type)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_analyzed ON standup_issue_entities(analyzed) WHERE entity_type = 'indydevdan_insight'"
    )
    await execute("""
        CREATE TABLE IF NOT EXISTS indydevdan_insight_links (
            id                  SERIAL PRIMARY KEY,
            insight_entity_id   UUID NOT NULL REFERENCES standup_issue_entities(entity_id),
            proposal_github_issue_number INT,
            proposal_entity_id  UUID REFERENCES standup_issue_entities(entity_id),
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_insight_links_entity ON indydevdan_insight_links(insight_entity_id)"
    )
    _migrated = True
    logger.info("[indydevdan] Schema migration complete")


# ── Request/Response Models ──────────────────────────────────────────────────


class LessonCreate(BaseModel):
    """Create an IndyDevDan insight entity from a video lesson."""
    video_id: str = Field(..., description="YouTube video ID or knowledge-base ID")
    video_title: str = Field("", description="Video title for context")
    lesson: str = Field(..., description="The key lesson/principle extracted")
    category: str = Field(
        "execution",
        description="Insight category: retention, strategy, execution, culture, architecture, tooling",
    )
    source_url: Optional[str] = Field(None, description="YouTube URL")
    source_timestamp: Optional[str] = Field(None, description="Timestamp in video")


class LessonResponse(BaseModel):
    entity_id: str
    title: str
    plain_english: str
    video_id: str
    category: str
    analyzed: bool
    dan_analysis: Optional[str]
    created_at: str


class AnalysisSubmit(BaseModel):
    """Submit Dan's analysis of an insight against StandupOS state."""
    analysis: str = Field(..., description="Dan's analysis text")
    proposals: list[str] = Field(
        default_factory=list,
        description="0-2 concrete proposal titles generated from this insight",
    )


class ProposalLink(BaseModel):
    """Link a GitHub issue (proposal) to an insight entity."""
    github_issue_number: int = Field(..., description="GitHub issue number for the proposal")
    proposal_entity_id: Optional[str] = Field(None, description="If the proposal also has a StandupOS entity")


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.post("/lessons", summary="Create insight entity from IndyDevDan lesson")
async def create_lesson(data: LessonCreate):
    """Create an IndyDevDan insight as a StandupOS entity.

    Upserts by video_id + lesson hash to avoid duplicates on re-runs.
    """
    await _ensure_indydevdan_schema()
    # Title: truncated lesson text
    title = data.lesson[:100] if len(data.lesson) > 100 else data.lesson
    plain_english = (
        f"[IndyDevDan | {data.category}] {data.lesson}"
        + (f"\n\nSource: {data.video_title}" if data.video_title else "")
        + (f" ({data.source_url})" if data.source_url else "")
    )

    entity_id = str(uuid.uuid4())

    # Check if we already have an insight from this video with very similar title
    existing = await fetchrow(
        """
        SELECT entity_id FROM standup_issue_entities
        WHERE entity_type = 'indydevdan_insight'
          AND source_video_id = $1
          AND title = $2
        """,
        data.video_id,
        title,
    )

    if existing:
        return {
            "entity_id": str(existing["entity_id"]),
            "status": "already_exists",
            "message": f"Insight already exists for video {data.video_id}: {title[:50]}...",
        }

    await execute(
        """
        INSERT INTO standup_issue_entities
            (entity_id, title, plain_english, status, owner_agent, priority,
             entity_type, source_video_id, analyzed)
        VALUES ($1, $2, $3, 'open', 'dan', 'medium',
                'indydevdan_insight', $4, FALSE)
        """,
        entity_id,
        title,
        plain_english,
        data.video_id,
    )

    logger.info(f"[indydevdan] Created insight entity {entity_id} from video {data.video_id}: {title[:60]}")

    return {
        "entity_id": entity_id,
        "status": "created",
        "title": title,
        "video_id": data.video_id,
        "category": data.category,
    }


@router.get("/lessons", summary="List IndyDevDan insight entities")
async def list_lessons(
    analyzed: Optional[bool] = Query(None, description="Filter by analyzed status"),
    category: Optional[str] = Query(None, description="Filter by category"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """List IndyDevDan insight entities with optional filters."""
    await _ensure_indydevdan_schema()
    conditions = ["entity_type = 'indydevdan_insight'"]
    args = []
    idx = 1

    if analyzed is not None:
        conditions.append(f"analyzed = ${idx}")
        args.append(analyzed)
        idx += 1
    if category:
        conditions.append(f"plain_english ILIKE ${idx}")
        args.append(f"%[IndyDevDan | {category}]%")
        idx += 1

    where = "WHERE " + " AND ".join(conditions)

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_issue_entities {where}",
        *args,
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"""
        SELECT entity_id, title, plain_english, source_video_id,
               analyzed, dan_analysis, created_at, updated_at
        FROM standup_issue_entities
        {where}
        ORDER BY created_at DESC
        LIMIT ${idx} OFFSET ${idx + 1}
        """,
        *args,
        limit,
        offset,
    )

    return {
        "items": [
            {
                "entity_id": str(r["entity_id"]),
                "title": r["title"],
                "plain_english": r["plain_english"],
                "video_id": r["source_video_id"],
                "analyzed": r["analyzed"],
                "dan_analysis": r["dan_analysis"],
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/lessons/{entity_id}", summary="Get single insight entity")
async def get_lesson(entity_id: str):
    """Get a single IndyDevDan insight entity by entity_id."""
    await _ensure_indydevdan_schema()
    row = await fetchrow(
        """
        SELECT entity_id, title, plain_english, source_video_id,
               analyzed, dan_analysis, created_at, updated_at
        FROM standup_issue_entities
        WHERE entity_id = $1 AND entity_type = 'indydevdan_insight'
        """,
        entity_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Insight entity not found")

    return {
        "entity_id": str(row["entity_id"]),
        "title": row["title"],
        "plain_english": row["plain_english"],
        "video_id": row["source_video_id"],
        "analyzed": row["analyzed"],
        "dan_analysis": row["dan_analysis"],
        "created_at": str(row["created_at"]),
    }


@router.post(
    "/lessons/{entity_id}/analysis",
    summary="Submit Dan's analysis of an insight",
)
async def submit_analysis(entity_id: str, data: AnalysisSubmit):
    """Record Dan's LLM analysis of an IndyDevDan insight against StandupOS state.

    Marks the insight as analyzed and stores the analysis text.
    """
    await _ensure_indydevdan_schema()
    row = await fetchrow(
        "SELECT entity_id FROM standup_issue_entities WHERE entity_id = $1 AND entity_type = 'indydevdan_insight'",
        entity_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Insight entity not found")

    await execute(
        """
        UPDATE standup_issue_entities
        SET analyzed = TRUE,
            dan_analysis = $2,
            updated_at = NOW()
        WHERE entity_id = $1
        """,
        entity_id,
        data.analysis,
    )

    logger.info(f"[indydevdan] Analysis submitted for {entity_id}, {len(data.proposals)} proposals")

    return {
        "entity_id": entity_id,
        "analyzed": True,
        "proposals_count": len(data.proposals),
        "proposals": data.proposals,
    }


@router.post(
    "/lessons/{entity_id}/proposals",
    summary="Link a proposal GitHub issue to an insight",
)
async def link_proposal(entity_id: str, data: ProposalLink):
    """Link a GitHub issue (proposal) back to the insight entity that generated it."""
    await _ensure_indydevdan_schema()
    row = await fetchrow(
        "SELECT entity_id FROM standup_issue_entities WHERE entity_id = $1 AND entity_type = 'indydevdan_insight'",
        entity_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Insight entity not found")

    await execute(
        """
        INSERT INTO indydevdan_insight_links
            (insight_entity_id, proposal_github_issue_number, proposal_entity_id)
        VALUES ($1, $2, $3)
        """,
        entity_id,
        data.github_issue_number,
        data.proposal_entity_id,
    )

    logger.info(
        f"[indydevdan] Linked proposal #{data.github_issue_number} to insight {entity_id}"
    )

    return {
        "insight_entity_id": entity_id,
        "proposal_github_issue_number": data.github_issue_number,
        "status": "linked",
    }
