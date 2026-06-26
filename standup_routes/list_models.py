"""
list_models.py — Pydantic models for QW-1 3 Lists infrastructure (issue #2582).

Models for the four v1 thinker-team tables:
  - bleeding_points (Spotter output)
  - hypotheses     (Analyzer output)
  - experiments    (central ledger, state-machine driven)
  - metric_alerts  (Pulse anomaly stream)

retro_metric_query is validated against the Guard-4 schema
(00_HARD_GUARDS.md): structured JSON, never free-form SQL.
"""

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ─────────────────────────────────────────────────────────────────────────────
# Allowlists (mirror SQL CHECK constraints)
# ─────────────────────────────────────────────────────────────────────────────

DOMAINS = ("pm", "funnel", "architect", "rnd", "acquisition")
SEVERITIES = ("low", "medium", "high", "p0")
EXPERIMENT_STATES = (
    "pending", "shipped", "smoke_passed", "signal_watching",
    "ready_for_retro", "analyzed", "archived", "broken", "killed",
    "insufficient_signal",
)
BLEEDING_STATUSES = ("open", "addressed", "wont-fix", "duplicate")
HYPOTHESIS_STATUSES = ("proposed", "approved", "rejected", "duplicate")
EXPERIMENT_TYPES = ("feature", "funnel", "copy")

# Guard 4 — allowlist of tables / metric_fns / sources
GUARD4_SOURCES = ("posthog", "psql.events", "psql.experiments")
GUARD4_TABLES = (
    "events", "experiments", "pm_thinking", "agent_cycles",
    "funnel_stages_view", "retention_cohorts_view",
)
GUARD4_METRIC_FNS = ("count_distinct", "sum", "avg", "conversion_rate")


# ─────────────────────────────────────────────────────────────────────────────
# Guard 4: structured retro_metric_query
# ─────────────────────────────────────────────────────────────────────────────

class RetroMetricFilter(BaseModel):
    event: Optional[str] = None
    since_offset_hours: Optional[int] = None
    until_offset_hours: Optional[int] = None

    model_config = {"extra": "allow"}  # filters can carry custom keys


class RetroMetricQuery(BaseModel):
    """Structured spec — never free-form SQL. See Guard 4."""
    source: Literal[GUARD4_SOURCES] = Field(...)  # type: ignore[valid-type]
    table: str
    metric_fn: Literal[GUARD4_METRIC_FNS] = Field(...)  # type: ignore[valid-type]
    group_by: list[str] = Field(default_factory=list)
    filter: RetroMetricFilter = Field(default_factory=RetroMetricFilter)
    min_sample_per_arm: int = Field(default=200, ge=1)

    @field_validator("table")
    @classmethod
    def _table_allowlisted(cls, v: str) -> str:
        if v not in GUARD4_TABLES:
            raise ValueError(
                f"table '{v}' not in Guard-4 allowlist {GUARD4_TABLES}"
            )
        return v


# ─────────────────────────────────────────────────────────────────────────────
# bleeding_points
# ─────────────────────────────────────────────────────────────────────────────

class BleedingPointSubmit(BaseModel):
    domain: Literal[DOMAINS]  # type: ignore[valid-type]
    detected_by: str = Field(..., min_length=1, max_length=64)
    metric_name: Optional[str] = None
    metric_baseline: Optional[float] = None
    metric_current: Optional[float] = None
    severity: Literal[SEVERITIES]  # type: ignore[valid-type]
    description: str = Field(..., min_length=1)


class BleedingPointPatch(BaseModel):
    metric_baseline: Optional[float] = None
    metric_current: Optional[float] = None
    severity: Optional[Literal[SEVERITIES]] = None  # type: ignore[valid-type]
    status: Optional[Literal[BLEEDING_STATUSES]] = None  # type: ignore[valid-type]
    addressed_by_experiment: Optional[UUID] = None


class BleedingPointEntry(BaseModel):
    id: int
    domain: str
    detected_by: str
    detected_at: datetime
    metric_name: Optional[str]
    metric_baseline: Optional[float]
    metric_current: Optional[float]
    severity: str
    description: str
    status: str
    addressed_by_experiment: Optional[UUID]


# ─────────────────────────────────────────────────────────────────────────────
# hypotheses
# ─────────────────────────────────────────────────────────────────────────────

class HypothesisSubmit(BaseModel):
    domain: Literal[DOMAINS]  # type: ignore[valid-type]
    generated_by: str = Field(..., min_length=1, max_length=64)
    bleeding_point_id: Optional[int] = None
    hypothesis: str = Field(..., min_length=1)
    expected_lift: Optional[str] = None
    evidence: Optional[str] = None
    proposed_experiment_type: Optional[Literal[EXPERIMENT_TYPES]] = None  # type: ignore[valid-type]


class HypothesisPatch(BaseModel):
    status: Optional[Literal[HYPOTHESIS_STATUSES]] = None  # type: ignore[valid-type]
    expected_lift: Optional[str] = None
    evidence: Optional[str] = None
    proposed_experiment_type: Optional[Literal[EXPERIMENT_TYPES]] = None  # type: ignore[valid-type]
    picked_by_manager_at: Optional[datetime] = None
    became_experiment_id: Optional[UUID] = None


class HypothesisEntry(BaseModel):
    id: int
    domain: str
    generated_by: str
    generated_at: datetime
    bleeding_point_id: Optional[int]
    hypothesis: str
    expected_lift: Optional[str]
    evidence: Optional[str]
    proposed_experiment_type: Optional[str]
    status: str
    picked_by_manager_at: Optional[datetime]
    became_experiment_id: Optional[UUID]


# ─────────────────────────────────────────────────────────────────────────────
# experiments
# ─────────────────────────────────────────────────────────────────────────────

class ExperimentSubmit(BaseModel):
    domain: Literal[DOMAINS]  # type: ignore[valid-type]
    authored_by: str = Field(..., min_length=1, max_length=64)
    thinking_id: Optional[int] = None
    github_issue: Optional[int] = None
    github_pr: Optional[int] = None
    problem_statement: str = Field(..., min_length=1)
    hypothesis: Optional[str] = None
    variant_logic: Optional[str] = None
    events_to_fire: list[dict[str, Any]] = Field(default_factory=list)
    retro_metric_query: RetroMetricQuery
    min_sample_size: int = Field(default=200, ge=1)
    expected_signal_hours: int = Field(default=72, ge=1)


class ExperimentPatch(BaseModel):
    state: Optional[Literal[EXPERIMENT_STATES]] = None  # type: ignore[valid-type]
    reason: Optional[str] = None  # logged to state_log via app.current_agent context
    agent_slug: Optional[str] = None  # sets app.current_agent for the trigger
    shipped_at: Optional[datetime] = None
    baseline_metric: Optional[float] = None
    outcome_metric: Optional[float] = None
    outcome_summary: Optional[str] = None
    github_issue: Optional[int] = None
    github_pr: Optional[int] = None


class ExperimentEntry(BaseModel):
    id: UUID
    domain: str
    authored_by: str
    thinking_id: Optional[int]
    github_issue: Optional[int]
    github_pr: Optional[int]
    problem_statement: str
    hypothesis: Optional[str]
    variant_logic: Optional[str]
    events_to_fire: Any
    retro_metric_query: Any
    min_sample_size: int
    expected_signal_hours: int
    state: str
    state_changed_at: datetime
    shipped_at: Optional[datetime]
    baseline_metric: Optional[float]
    outcome_metric: Optional[float]
    outcome_summary: Optional[str]
    created_at: datetime


# ─────────────────────────────────────────────────────────────────────────────
# metric_alerts
# ─────────────────────────────────────────────────────────────────────────────

class MetricAlertSubmit(BaseModel):
    agent_slug: str = Field(..., min_length=1, max_length=64)
    metric_name: str = Field(..., min_length=1)
    baseline: Optional[float] = None
    current: Optional[float] = None
    severity: Literal[SEVERITIES]  # type: ignore[valid-type]
    message: Optional[str] = None


class MetricAlertEntry(BaseModel):
    id: int
    agent_slug: str
    ts: datetime
    metric_name: str
    baseline: Optional[float]
    current: Optional[float]
    severity: str
    message: Optional[str]
