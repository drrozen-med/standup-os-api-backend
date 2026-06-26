"""
Shared response envelope for agent API endpoints.

Pattern: agent POSTs structured JSON → API validates → returns
accepted / rejected (with specific errors) / needs_revision (with correction).

Used by: pm_updates (Shani 24/7 PM)
Source of pattern: services/13-morning-meeting-service/standup_routes/section_prep.py
NOTE: The existing prep routes are NOT refactored to import from here — they remain
self-contained. Only new endpoints built after this primitive was extracted use it.
"""

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class SubmissionStatus(str, Enum):
    accepted = "accepted"
    rejected = "rejected"        # Schema/validation failure — agent must fix and resubmit
    needs_revision = "needs_revision"  # Passed schema, failed quality audit — correction provided


class AgentSubmissionResponse(BaseModel):
    """
    Standard response envelope for any agent structured submission.

    - accepted:       stored, passed audit. Agent may proceed.
    - rejected:       failed schema validation. errors[] tells agent exactly what to fix.
    - needs_revision: passed schema, failed quality audit. correction contains the
                      LLM-produced corrected payload — agent can accept it directly
                      or revise and resubmit.
    """

    submission_id: str = Field(..., description="Unique ID of this submission (UUID)")
    agent: str
    submission_type: str = Field(..., description="e.g. 'pm_thinking', 'pm_decision'")
    status: SubmissionStatus
    errors: list[str] = Field(
        default_factory=list,
        description="Schema/validation errors — each maps to a specific field"
    )
    score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Quality score 0.0–1.0 from audit"
    )
    issues: list[str] = Field(
        default_factory=list,
        description="Qualitative issues found by auditor"
    )
    correction: Optional[Any] = Field(
        default=None,
        description="Auditor-produced corrected payload — agent may POST this to /accept"
    )
