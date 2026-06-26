"""
Pydantic models for Shani 24/7 PM submissions.

Two submission types:
- thinking_complete: POST /api/v1/pm/thinking
  Shani documents her problem analysis before any GitHub action.
- decision: POST /api/v1/pm/decision
  Shani documents what she decided and who she assigned it to.
"""

from typing import Any
from pydantic import BaseModel, Field


class PMMetric(BaseModel):
    """
    Use Any for baseline/target so Pydantic doesn't reject non-numeric values.
    Our validate_metrics_list() enforces the number requirement explicitly.
    """
    name: str
    baseline: Any  # validated in route via validate_metrics_list
    target: Any    # validated in route via validate_metrics_list
    timeframe: str


class PMAlternative(BaseModel):
    option: str
    rejected_because: str


class PMThinkingSubmit(BaseModel):
    """
    Shani's structured problem analysis — submitted BEFORE any GitHub action.

    Gate: agent must get accepted on this before creating an issue.
    github_issue is optional but recommended: linking to a GitHub issue ensures
    the thinking maps to tracked work.
    """
    agent: str
    update_type: str = Field(default="thinking_complete")
    problem_statement: str = Field(..., description="Specific, measurable problem statement")
    metrics_affected: list[PMMetric] = Field(..., description="Metrics that move if this problem is solved")
    reasoning: str = Field(..., description="Why this problem, why now, causal chain")
    alternatives_rejected: list[PMAlternative] = Field(
        ..., description="At least 2 alternatives considered and rejected with reasons"
    )
    github_issue: str | None = Field(
        default=None,
        description="GitHub issue this thinking relates to, e.g. '#1947'"
    )


class PMDecisionSubmit(BaseModel):
    """
    Shani's decision: what she decided and who gets the work.

    The github_issue here is the one she created AFTER thinking was accepted.
    """
    agent: str
    update_type: str = Field(default="decision")
    github_issue: str = Field(..., description="GitHub issue reference, e.g. '#1105'")
    assigned_to: str = Field(..., description="Worker agent who owns this issue")
    rationale: str = Field(..., description="Why this assignee, why this scope")
    planned_actions: list[str] = Field(
        default_factory=list,
        description="Concrete actions expected to resolve the issue"
    )


# ── GET response models ─────────────────────────────────────────────────────────

class PMThinkingEntry(BaseModel):
    id: str
    agent: str
    problem_statement: str
    metrics_affected: list[PMMetric]
    reasoning: str
    alternatives_rejected: list[PMAlternative]
    created_at: str
    github_issue: str | None = None


class PMThinkingListResponse(BaseModel):
    submissions: list[PMThinkingEntry]


class PMDecisionEntry(BaseModel):
    id: str
    agent: str
    github_issue: str
    assigned_to: str
    rationale: str
    planned_actions: list[str]
    created_at: str


class PMDecisionListResponse(BaseModel):
    decisions: list[PMDecisionEntry]


# ── Sprint Objective models ─────────────────────────────────────────────────────

class PMSprintObjectiveUpdate(BaseModel):
    """PATCH body for updating a sprint objective's progress and/or status."""
    current_value: float | None = Field(
        default=None,
        description="Updated progress value (must be 0 if not started, target if achieved)"
    )
    status: str | None = Field(
        default=None,
        description="New status: 'active', 'achieved', 'missed', or 'dropped'"
    )
    note: str | None = Field(
        default=None,
        description="Optional context note (e.g. 'deployed to prod 2026-04-19')"
    )
