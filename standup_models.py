"""
StandupOS — Pydantic Models for API
=====================================

All request/response schemas for the StandupOS Meeting API.
These models map 1:1 to the TypeScript types in apps/standup-os/scripts/types.ts
and the PostgreSQL tables created by apps/standup-os/scripts/migrate.sql.

Used by FastAPI for:
- Request validation
- Response serialization
- Swagger/OpenAPI documentation (auto-generated)
"""

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator


# ═════════════════════════════════════════════════════════════════════════════
# ENUMS
# ═════════════════════════════════════════════════════════════════════════════


class ImpactLevel(str, Enum):
    shipped = "shipped"
    progressed = "progressed"
    investigated = "investigated"
    blocked = "blocked"


class Priority(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"


class IssueStatus(str, Enum):
    in_progress = "in_progress"
    blocked = "blocked"
    ready_to_start = "ready_to_start"
    needs_review = "needs_review"
    done = "done"


class BlockerSeverity(str, Enum):
    hard_block = "hard_block"
    slowed = "slowed"
    workaround_exists = "workaround_exists"


class Urgency(str, Enum):
    now = "now"
    this_sprint = "this_sprint"
    next_sprint = "next_sprint"


class SprintPhase(str, Enum):
    ANNOUNCE = "ANNOUNCE"
    PREP = "PREP"
    COLLECT = "COLLECT"
    DISCUSS = "DISCUSS"
    RESOLVE = "RESOLVE"
    DISPATCH = "DISPATCH"
    COMPLETE = "COMPLETE"


class MeetingMode(str, Enum):
    sprint = "sprint"
    board = "board"
    strategy = "strategy"


class Decision(str, Enum):
    accept = "accept"
    reject = "reject"
    conditional = "conditional"
    defer = "defer"


class TaskStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"


# ═════════════════════════════════════════════════════════════════════════════
# PREP REPORT SUB-MODELS
# ═════════════════════════════════════════════════════════════════════════════


class WorkItem(BaseModel):
    """A completed work item with evidence (commits, issues, deploys)."""

    description: str = Field(
        ...,
        description="What was done",
        json_schema_extra={"example": "Fixed nudge overlay panel rendering"},
    )
    github_issues: list[str] = Field(
        default_factory=list,
        description="Related issue numbers",
        json_schema_extra={"example": ["#812", "#815"]},
    )
    commits: list[str] = Field(
        default_factory=list,
        description="Short commit SHAs",
        json_schema_extra={"example": ["f24b953"]},
    )
    deployments: list[str] = Field(
        default_factory=list,
        description="Service versions deployed",
        json_schema_extra={"example": ["ca-service rev 00068"]},
    )
    impact: ImpactLevel = Field(..., description="Impact level of this work item")

    model_config = {
        "json_schema_extra": {
            "example": {
                "description": "Fixed nudge overlay panel rendering",
                "github_issues": ["#812"],
                "commits": ["f24b953"],
                "deployments": ["ca-service rev 00068"],
                "impact": "shipped",
            }
        }
    }


class PriorityIssue(BaseModel):
    """A GitHub issue prioritized by the agent for this sprint."""

    issue_number: int = Field(..., ge=1, description="GitHub issue number")
    title: str = Field(..., description="Issue title")
    repo: str = Field(default="${STANDUP_OS_ROOT}", description="Repository name")
    priority: Priority
    status: IssueStatus
    estimated_hours: float = Field(..., gt=0, le=24, description="Estimated hours to complete")
    blocker: Optional[str] = Field(None, description="What's blocking this issue")
    assigned_to: str = Field(..., description="Agent assigned to this issue")
    labels: list[str] = Field(default_factory=list)

    model_config = {
        "json_schema_extra": {
            "example": {
                "issue_number": 815,
                "title": "Deep link quiz flow broken on iOS Safari",
                "repo": "${STANDUP_OS_ROOT}",
                "priority": "critical",
                "status": "in_progress",
                "estimated_hours": 2,
                "assigned_to": "rafael",
                "labels": ["bug", "mobile"],
            }
        }
    }


class Blocker(BaseModel):
    """Something blocking an agent's progress."""

    description: str = Field(..., description="What's blocked and why")
    blocking_issues: list[str] = Field(default_factory=list, description="GitHub issues affected")
    needs_from: str = Field(..., description="Which agent or team can unblock this")
    severity: BlockerSeverity
    suggested_fix: Optional[str] = Field(None, description="Agent's suggested resolution")

    model_config = {
        "json_schema_extra": {
            "example": {
                "description": "PostHog bridge not firing events on route change",
                "blocking_issues": ["#820"],
                "needs_from": "alex",
                "severity": "hard_block",
                "suggested_fix": "Add trackPageView() call to Next.js route change handler",
            }
        }
    }


class SprintPlanItem(BaseModel):
    """A planned work item for the next 4-hour sprint."""

    item: str = Field(..., description="Concrete task description")
    github_issue: Optional[str] = Field(None, description="Related GitHub issue")
    estimated_hours: float = Field(..., gt=0, le=4, description="Hours planned (max 4 per sprint)")
    depends_on: Optional[list[str]] = Field(None, description="Dependencies on other agents or PRs")
    will_spawn_subagents: bool = Field(False, description="Whether sub-agents will be spawned")
    deliverable: str = Field(..., description="What 'done' looks like — concrete output")

    model_config = {
        "json_schema_extra": {
            "example": {
                "item": "Fix deep link iOS Safari bug",
                "github_issue": "#815",
                "estimated_hours": 2,
                "will_spawn_subagents": False,
                "deliverable": "PR merged, tested on mobile Safari",
            }
        }
    }


class CrossAgentRequest(BaseModel):
    """A request from one agent to another."""

    to_agent: str = Field(..., description="Target agent name")
    request: str = Field(..., description="What is needed")
    urgency: Urgency
    context: Optional[str] = None

    model_config = {
        "json_schema_extra": {
            "example": {
                "to_agent": "alex",
                "request": "Fix PostHog page-view tracker before I can validate funnel",
                "urgency": "this_sprint",
            }
        }
    }


# ═════════════════════════════════════════════════════════════════════════════
# PREP REPORT (main model — stored in standup_sprint_prep_reports)
# ═════════════════════════════════════════════════════════════════════════════


class PrepReportCreate(BaseModel):
    """Request body for submitting a prep report."""

    agent: str = Field(..., description="Agent name", json_schema_extra={"example": "rafael"})
    goal_alignment: str = Field(
        default="", description="How this agent's work aligns to the sprint goal"
    )
    work_completed: list[WorkItem] = Field(default_factory=list)
    priority_issues: list[PriorityIssue] = Field(default_factory=list)
    blockers: list[Blocker] = Field(default_factory=list)
    sprint_plan: list[SprintPlanItem] = Field(default_factory=list)
    requests: list[CrossAgentRequest] = Field(default_factory=list)
    confidence: int = Field(
        ..., ge=0, le=100, description="Agent's confidence in their plan (0-100)"
    )
    risk_flag: Optional[str] = Field(None, description="Something feels off but can't pinpoint")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class PrepReportResponse(PrepReportCreate):
    """Response model for a prep report (includes DB fields)."""

    id: int
    sprint_id: str
    prepared_at: datetime
    goal_theme: str
    created_at: datetime

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# SPRINT (stored in standup_sprints)
# ═════════════════════════════════════════════════════════════════════════════


class SprintCreate(BaseModel):
    """Request body for creating a sprint record."""

    sprint_id: str = Field(
        ...,
        description="Unique sprint ID",
        json_schema_extra={"example": "2026-03-26T06-00-sprint"},
    )
    mode: MeetingMode = MeetingMode.sprint
    goal_theme: str = Field(..., description="Sprint goal / theme")
    facilitator: str = Field(..., description="Who facilitated the meeting")
    agents: list[str] = Field(..., description="Participating agents")
    started_at: datetime


class SprintResponse(BaseModel):
    """Response model for a sprint (includes computed fields)."""

    id: int
    sprint_id: str
    mode: str
    goal_theme: str
    facilitator: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    agents: list[str]
    resolved_blockers: Optional[list[str]] = None
    unresolved_blockers: Optional[list[str]] = None
    voice_summary_url: Optional[str] = None
    duration_minutes: Optional[float] = None
    created_at: datetime

    # Embedded prep reports (loaded on detail view)
    prep_reports: Optional[list[PrepReportResponse]] = None

    model_config = {"from_attributes": True}


class SprintUpdate(BaseModel):
    """Partial update for a sprint."""

    completed_at: Optional[datetime] = None
    resolved_blockers: Optional[list[str]] = None
    unresolved_blockers: Optional[list[str]] = None
    voice_summary_url: Optional[str] = None


# ═════════════════════════════════════════════════════════════════════════════
# BOARD MEMO (stored in standup_board_memos)
# ═════════════════════════════════════════════════════════════════════════════


class MemoCreate(BaseModel):
    """Request body for creating a board memo."""

    session_id: str
    brief_title: str
    decision: Decision
    vote_for: list[str] = Field(default_factory=list)
    vote_against: list[str] = Field(default_factory=list)
    memo_json: dict = Field(..., description="Full memo object (see Memo type in types.ts)")
    cost_usd: Optional[float] = Field(None, ge=0)
    duration_seconds: Optional[int] = Field(None, ge=0)


class MemoResponse(MemoCreate):
    """Response model for a board memo."""

    id: int
    created_at: datetime

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# V2 PREP REPORT SUB-MODELS (3-section: done / working_on / messages)
# ═════════════════════════════════════════════════════════════════════════════


class MessageType(str, Enum):
    question = "question"
    request = "request"
    fyi = "fyi"
    blocker_help = "blocker_help"


class GateStatus(str, Enum):
    accepted = "accepted"
    rejected = "rejected"


class Evidence(BaseModel):
    """Proof of work: commits, PRs, deployments."""

    commits: list[str] = Field(
        default_factory=list,
        description="Short commit SHAs",
        json_schema_extra={"example": ["f24b953", "a1b2c3d"]},
    )
    prs: list[str] = Field(
        default_factory=list,
        description="PR numbers",
        json_schema_extra={"example": ["#42", "#43"]},
    )
    deployments: list[str] = Field(
        default_factory=list,
        description="Service versions",
        json_schema_extra={"example": ["ca-service rev 00068"]},
    )


class DoneItem(BaseModel):
    """A completed work item with evidence and accountability link."""

    description: str = Field(..., description="What was done")
    github_issue: str = Field(
        ...,
        min_length=1,
        description="REQUIRED — e.g. '#815'",
        json_schema_extra={"example": "#815"},
    )
    evidence: Evidence = Field(default_factory=Evidence)
    impact: ImpactLevel = Field(..., description="Impact level")
    # QG-002: artifact_url provides proof-of-work for done items
    artifact_url: Optional[str] = Field(None, description="URL to deliverable: PR link, deployed URL, Figma, or file path in repo. Required context for 'shipped' items.")
    was_committed_last_sprint: bool = Field(
        False, description="Was this item committed in the previous sprint's dispatch contract?"
    )
    plain_english: str = Field(
        ..., min_length=1, description="2-3 sentences explaining this in non-technical language"
    )

    @field_validator("github_issue")
    @classmethod
    def validate_github_issue(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("github_issue is required and cannot be empty")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "description": "Fixed nudge overlay panel rendering",
                "github_issue": "#812",
                "evidence": {
                    "commits": ["f24b953"],
                    "prs": ["#45"],
                    "deployments": ["ca-service rev 00068"],
                },
                "impact": "shipped",
                "was_committed_last_sprint": True,
                "plain_english": "We fixed a visual glitch in the nudge panel that was confusing users. The overlay now renders correctly on all screen sizes.",
            }
        }
    }


class ActiveTask(BaseModel):
    """A task currently being worked on or planned for this sprint."""

    description: str = Field(..., description="What the task is")
    why: str = Field(..., description="Why this task, why now")
    github_issue: str = Field(..., min_length=1, description="REQUIRED — GitHub issue number")
    requirements: list[str] = Field(default_factory=list, description="What's needed to complete")
    blockers: list[Blocker] = Field(default_factory=list)
    estimated_hours: float = Field(..., gt=0, le=4, description="Must be <= 4 hours")
    estimated_completion: str = Field(..., description="ISO timestamp")
    deliverable: str = Field(..., min_length=1, description="REQUIRED — what does 'done' look like")
    will_spawn_subagents: bool = Field(False)
    worktree_branch: Optional[str] = None
    plain_english: str = Field(
        ..., min_length=1, description="2-3 sentences explaining this in non-technical language"
    )

    @field_validator("github_issue")
    @classmethod
    def validate_github_issue(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("github_issue is required and cannot be empty")
        return v

    @field_validator("deliverable")
    @classmethod
    def validate_deliverable(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("deliverable is required and cannot be empty")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "description": "Fix deep link iOS Safari bug",
                "why": "60% drop in funnel — blocks B2C conversion goal",
                "github_issue": "#815",
                "requirements": ["Safari debug access", "test device"],
                "blockers": [],
                "estimated_hours": 2,
                "estimated_completion": "2026-03-26T14:00:00Z",
                "deliverable": "PR merged, tested on mobile Safari",
                "will_spawn_subagents": False,
                "plain_english": "We need to fix a bug where users on iPhones cannot open quiz links. This blocks 60% of our new user signups.",
            }
        }
    }


class TeamMessage(BaseModel):
    """A message from one agent to another or to all."""

    to: str = Field(..., description="Agent name or 'all'")
    type: MessageType = Field(..., description="Message type")
    content: str = Field(..., description="Message content")
    urgency: Urgency = Field(..., description="How urgent")
    related_github_issue: Optional[str] = None
    plain_english: str = Field(
        ..., min_length=1, description="2-3 sentences explaining this in non-technical language"
    )

    @field_validator("to")
    @classmethod
    def validate_to(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "dan", "itamar", "all"}
        if v not in valid:
            raise ValueError(f"Unknown recipient: {v}. Valid: {', '.join(sorted(valid))}")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "to": "alex",
                "type": "request",
                "content": "Fix PostHog page-view tracker before I can validate funnel",
                "urgency": "this_sprint",
                "related_github_issue": "#820",
                "plain_english": "I need Alex to fix the analytics tracking so I can verify our marketing funnel is working correctly.",
            }
        }
    }


# ═════════════════════════════════════════════════════════════════════════════
# V2 PREP REPORT (stored in standup_sprint_prep_reports with report_version=2)
# ═════════════════════════════════════════════════════════════════════════════


class EightyTwentyIssue(BaseModel):
    """A single issue in the 80/20 domain assessment — what gets us to 80% if fixed."""

    github_issue: str = Field(..., min_length=1, description="REQUIRED — e.g. '#815'")
    title: str = Field(..., description="Issue title")
    why_critical: str = Field(..., description="Why THIS issue matters for the 80/20")
    effort: str = Field(
        ..., description="T-shirt: hours | day | days | week", pattern="^(hours|day|days|week)$"
    )
    impact: str = Field(..., description="high | medium | low", pattern="^(high|medium|low)$")
    blocks: list[str] = Field(
        default_factory=list, description="What other work is stuck until this is fixed"
    )
    suggested_sprint: str = Field(
        ...,
        description="now | next | this_week | backlog",
        pattern="^(now|next|this_week|backlog)$",
    )
    plain_english: str = Field(
        ..., min_length=1, description="2-3 sentences explaining this in non-technical language"
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "github_issue": "#815",
                "title": "Deep link handoff broken on iOS Safari",
                "why_critical": "75% of users lost at this step — blocks entire B2C conversion funnel",
                "effort": "hours",
                "impact": "high",
                "blocks": ["#820 PostHog tracking", "#830 app onboarding"],
                "suggested_sprint": "now",
                "plain_english": "When users on iPhones click our quiz link, they get stuck. Three quarters of potential users are lost at this point. Fixing this unblocks everything downstream.",
            }
        }
    }


class DomainAssessment(BaseModel):
    """Agent's 80/20 assessment of their domain — what needs fixing to reach a reasonable state."""

    domain: str = Field(
        ..., description="Domain name", json_schema_extra={"example": "NurseBot Funnel"}
    )
    health: str = Field(
        ...,
        description="critical | struggling | functional | solid",
        pattern="^(critical|struggling|functional|solid)$",
    )
    health_rationale: str = Field(..., description="One sentence: why this health rating")
    issues_for_80_20: list[EightyTwentyIssue] = Field(
        ..., min_length=1, description="5-10 issues that get us to 80%"
    )
    plain_english: str = Field(
        ...,
        min_length=1,
        description="2-3 sentences explaining domain health in non-technical language",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "domain": "NurseBot Funnel",
                "health": "struggling",
                "health_rationale": "Quiz completion is strong but deep link handoff loses 75% of users",
                "issues_for_80_20": [
                    {
                        "github_issue": "#815",
                        "title": "Deep link iOS Safari",
                        "why_critical": "Blocks entire conversion",
                        "effort": "hours",
                        "impact": "high",
                        "blocks": [],
                        "suggested_sprint": "now",
                        "plain_english": "iPhone users cannot open quiz links, losing 75% of potential signups.",
                    }
                ],
                "plain_english": "Our quiz bot is working well for students who complete it, but most users never get past the initial link. We are losing three quarters of potential users right at the door.",
            }
        }
    }


class PrepReportV2Create(BaseModel):
    """Request body for submitting a v2 prep report (4-section model)."""

    agent: str = Field(..., description="Agent name", json_schema_extra={"example": "rafael"})
    done: list[DoneItem] = Field(default_factory=list)
    working_on: list[ActiveTask] = Field(default_factory=list)
    messages: list[TeamMessage] = Field(default_factory=list)
    domain_assessment: DomainAssessment = Field(..., description="80/20 domain health assessment")
    confidence: int = Field(..., ge=0, le=100, description="Agent's confidence (0-100)")
    risk_flag: Optional[str] = None

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class PrepReportV2Response(PrepReportV2Create):
    """Response model for a v2 prep report (includes DB fields)."""

    id: int
    sprint_id: str
    prepared_at: datetime
    created_at: datetime
    report_version: int = 2

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# DISPATCH CONTRACT (immutable after signing)
# ═════════════════════════════════════════════════════════════════════════════


class CommittedTask(BaseModel):
    """A task committed to in a dispatch contract."""

    github_issue: str = Field(..., min_length=1, description="REQUIRED — validated against GH API")
    deliverable: str = Field(..., min_length=1, description="REQUIRED — concrete output")
    estimated_completion: str = Field(..., description="ISO timestamp")
    worktree_branch: Optional[str] = None
    will_spawn_subagents: bool = Field(False)

    @field_validator("github_issue")
    @classmethod
    def validate_github_issue(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("github_issue is required")
        return v

    @field_validator("deliverable")
    @classmethod
    def validate_deliverable(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("deliverable is required")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "github_issue": "#815",
                "deliverable": "PR merged, tested on mobile Safari",
                "estimated_completion": "2026-03-26T14:00:00Z",
                "will_spawn_subagents": False,
            }
        }
    }


class DispatchContractCreate(BaseModel):
    """Request body for creating a dispatch contract."""

    agent: str = Field(..., description="Agent name")
    sprint_id: str = Field(..., description="Sprint ID")
    committed_tasks: list[CommittedTask] = Field(
        ..., min_length=1, description="At least one committed task required"
    )
    next_meeting_accountability: str = Field(
        ..., min_length=1, description="'At the next meeting, I will show: ...'"
    )

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class DispatchContractResponse(DispatchContractCreate):
    """Response model for a dispatch contract (includes DB fields)."""

    id: int
    signed_at: datetime
    created_at: datetime

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# PREP GATE (validation results for prep report submissions)
# ═════════════════════════════════════════════════════════════════════════════


class PrepGateResult(BaseModel):
    """Result of a prep report gate check (validation pass/fail)."""

    sprint_id: str
    agent: str
    attempt: int = Field(1, ge=1)
    status: GateStatus
    rejection_reason: Optional[str] = None
    reviewed_by: Optional[str] = None
    validation_errors: list[str] = Field(
        default_factory=list, description="List of validation error messages"
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "sprint_id": "2026-03-26T10-00-sprint",
                "agent": "rafael",
                "attempt": 1,
                "status": "rejected",
                "rejection_reason": "ActiveTask missing deliverable",
                "reviewed_by": "gate_validator",
                "validation_errors": [
                    "working_on[0].deliverable is required",
                    "working_on[1].estimated_hours exceeds 4h",
                ],
            }
        }
    }


# ═════════════════════════════════════════════════════════════════════════════
# SEARCH
# ═════════════════════════════════════════════════════════════════════════════


class SearchResult(BaseModel):
    """A single search result with context."""

    type: str = Field(..., description="Result type: prep_report | sprint | memo")
    id: int
    sprint_id: Optional[str] = None
    agent: Optional[str] = None
    snippet: str = Field(..., description="Matching text snippet")
    score: float = Field(default=1.0, description="Relevance score")
    created_at: datetime


class SearchResponse(BaseModel):
    """Search results with pagination."""

    query: str
    total: int
    items: list[SearchResult]


# ═════════════════════════════════════════════════════════════════════════════
# TASKS (extracted from sprint plans)
# ═════════════════════════════════════════════════════════════════════════════


class TaskResponse(BaseModel):
    """An action item extracted from a sprint plan."""

    agent: str
    sprint_id: str
    item: str
    github_issue: Optional[str] = None
    estimated_hours: float
    deliverable: str
    status: TaskStatus = TaskStatus.pending
    committed_at: datetime
    completed_at: Optional[datetime] = None


class AccountabilityResponse(BaseModel):
    """What was committed vs what was delivered."""

    agent: str
    sprint_id: str
    committed_items: int
    delivered_items: int
    delivery_rate: float = Field(..., description="delivered / committed as percentage")
    missed_items: list[str] = Field(default_factory=list)


# ═════════════════════════════════════════════════════════════════════════════
# TRENDS
# ═════════════════════════════════════════════════════════════════════════════


class ConfidenceTrend(BaseModel):
    """Agent confidence over time."""

    agent: str
    sprint_id: str
    confidence: int
    date: datetime


class BlockerTrend(BaseModel):
    """Recurring blockers across sprints."""

    description: str
    agent: str
    occurrences: int
    first_seen: datetime
    last_seen: datetime
    resolved: bool = False


# ═════════════════════════════════════════════════════════════════════════════
# AGENTS
# ═════════════════════════════════════════════════════════════════════════════


class AgentStatus(BaseModel):
    """Current agent status summary."""

    name: str
    display_name: str
    latest_sprint_id: Optional[str] = None
    latest_confidence: Optional[int] = None
    active_blockers: int = 0
    pending_tasks: int = 0
    total_sprints_participated: int = 0


# ═════════════════════════════════════════════════════════════════════════════
# PAGINATION
# ═════════════════════════════════════════════════════════════════════════════


class PaginatedResponse(BaseModel):
    """Generic paginated response wrapper."""

    items: list = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
    has_more: bool = False


# ═════════════════════════════════════════════════════════════════════════════
# STRATEGIC INITIATIVES (CEO/VPR&D layer above entity backbone)
# ═════════════════════════════════════════════════════════════════════════════


class InitiativeCategory(str, Enum):
    growth = "growth"
    revenue = "revenue"
    product = "product"
    infrastructure = "infrastructure"
    measurement = "measurement"
    competitive = "competitive"


class InitiativeStatus(str, Enum):
    active = "active"
    on_track = "on_track"
    at_risk = "at_risk"
    blocked = "blocked"
    completed = "completed"
    deferred = "deferred"


class InitiativePriority(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class MilestoneStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    completed = "completed"
    blocked = "blocked"


class InitiativeLinkRelationship(str, Enum):
    contributes = "contributes"
    blocks = "blocks"
    validates = "validates"
    measures = "measures"


class InitiativeCreate(BaseModel):
    """Request body for creating a strategic initiative."""

    title: str = Field(..., min_length=1, description="Initiative title")
    plain_english: str = Field(
        ..., min_length=1, description="Plain-English description of the initiative"
    )
    category: InitiativeCategory = Field(
        InitiativeCategory.product, description="Initiative category"
    )
    owner_agents: list[str] = Field(
        default_factory=list, description="Agent names who own this initiative"
    )
    priority: InitiativePriority = Field(InitiativePriority.high, description="Initiative priority")
    target_date: Optional[str] = Field(None, description="Target completion date (ISO date)")
    target_metric: Optional[str] = Field(None, description="What success looks like, quantified")
    current_metric: Optional[str] = Field(None, description="Where we are today")
    the_80_20: Optional[str] = Field(None, description="The ONE thing that moves the needle most")

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Fix Messenger Funnel (97% failure rate)",
                "plain_english": "Only 3 of 117 quiz completers open the app. Target: 25% conversion.",
                "category": "growth",
                "owner_agents": ["alex", "rafael"],
                "priority": "critical",
                "target_date": "2026-04-10",
                "target_metric": "25% quiz-to-app conversion",
                "current_metric": "2.6% (3/117)",
                "the_80_20": "Fix deep link bridge + identity stitching.",
            }
        }
    }


class InitiativeUpdate(BaseModel):
    """Partial update for a strategic initiative."""

    title: Optional[str] = None
    plain_english: Optional[str] = None
    category: Optional[InitiativeCategory] = None
    owner_agents: Optional[list[str]] = None
    status: Optional[InitiativeStatus] = None
    priority: Optional[InitiativePriority] = None
    target_date: Optional[str] = None
    target_metric: Optional[str] = None
    current_metric: Optional[str] = None
    the_80_20: Optional[str] = None

    model_config = {
        "json_schema_extra": {
            "example": {
                "status": "on_track",
                "current_metric": "12% (14/117)",
            }
        }
    }


class MilestoneCreate(BaseModel):
    """Request body for adding a milestone to an initiative."""

    title: str = Field(..., min_length=1, description="Milestone title")
    plain_english: str = Field(
        ..., min_length=1, description="What this milestone means in plain English"
    )
    target_date: Optional[str] = Field(None, description="Target date (ISO date)")

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Deep link bridge deployed",
                "plain_english": "Users can tap a quiz link and land in the app with their session intact.",
                "target_date": "2026-04-03",
            }
        }
    }


class MilestoneUpdate(BaseModel):
    """Partial update for a milestone."""

    title: Optional[str] = None
    plain_english: Optional[str] = None
    status: Optional[MilestoneStatus] = None
    target_date: Optional[str] = None

    model_config = {
        "json_schema_extra": {
            "example": {
                "status": "completed",
            }
        }
    }


class InitiativeLinkCreate(BaseModel):
    """Link an initiative to an entity or GitHub issue."""

    entity_id: Optional[str] = Field(None, description="Entity UUID to link")
    github_issue: Optional[str] = Field(None, description="GitHub issue number (e.g. '#815')")
    relationship: InitiativeLinkRelationship = Field(
        InitiativeLinkRelationship.contributes, description="How this link relates"
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "github_issue": "#878",
                "relationship": "contributes",
            }
        }
    }


# ═════════════════════════════════════════════════════════════════════════════
# SECTION-BY-SECTION PREP SUBMISSION (v2 experimental)
# ═════════════════════════════════════════════════════════════════════════════


class SectionStatus(str, Enum):
    accepted = "accepted"
    rejected = "rejected"
    needs_revision = "needs_revision"


class DoneSectionSubmit(BaseModel):
    """Request body for submitting the 'done' section only."""

    agent: str = Field(..., description="Agent name")
    done: list[DoneItem] = Field(default_factory=list)

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class WorkingOnSectionSubmit(BaseModel):
    """Request body for submitting the 'working_on' section only."""

    agent: str = Field(..., description="Agent name")
    working_on: list[ActiveTask] = Field(default_factory=list)

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class MessagesSectionSubmit(BaseModel):
    """Request body for submitting the 'messages' section only."""

    agent: str = Field(..., description="Agent name")
    messages: list[TeamMessage] = Field(default_factory=list)

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class DomainAssessmentSectionSubmit(BaseModel):
    """Request body for submitting the 'domain_assessment' section only."""

    agent: str = Field(..., description="Agent name")
    domain_assessment: DomainAssessment = Field(..., description="80/20 domain health assessment")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


# ═════════════════════════════════════════════════════════════════════════════
# FOUNDER-FACING PREP SECTIONS (sections 5-8: agent-to-founder framing)
# ═════════════════════════════════════════════════════════════════════════════


class FounderBriefing(BaseModel):
    """One-page briefing written for the founder — the answer to 'what do I need to know?'"""

    one_sentence_state: str = Field(
        ...,
        description="Current situation in one sentence",
        json_schema_extra={"example": "We have a leaky bucket — users pour in and immediately pour out before ever seeing value."},
    )
    what_changed_since_last_meeting: str = Field(
        ...,
        description="Delta since last check-in",
        json_schema_extra={"example": "Ran 7 world-class consultants through our data. They all agree: the problem is the first 4 taps."},
    )
    the_one_decision_i_need: str = Field(
        ...,
        description="Single decision needed from founder",
        json_schema_extra={"example": "Should we fix the first-session experience BEFORE anything else, or pursue multiple fronts simultaneously?"},
    )
    what_i_would_do_if_i_were_you: str = Field(
        ...,
        description="Agent's recommendation",
        json_schema_extra={"example": "Focus entirely on making the first question appear instantly after signup. Everything else waits."},
    )
    what_could_go_wrong: str = Field(
        ...,
        description="Risk flag — what if we're wrong?",
        json_schema_extra={"example": "If we spend 2 weeks on this and zero-answer rate doesn't drop, it means the problem is content quality, not UX."},
    )
    by_when_will_we_know: str = Field(
        ...,
        description="Feedback loop timeline",
        json_schema_extra={"example": "Within 48 hours of deploying first-question auto-serve, we'll know if zero-answer rate drops."},
    )
    consultant_alignment: Optional[str] = Field(
        None,
        description="If consultants weighed in, note the consensus strength",
        json_schema_extra={"example": "7 out of 7 consultants independently identified the same root cause."},
    )


class TrajectoryPhase(BaseModel):
    """A single phase in the trajectory cascade — what gets unlocked next."""

    phase: str = Field(..., description="Phase name", json_schema_extra={"example": "phase_2"})
    description: str = Field(
        ...,
        description="What this phase looks like",
        json_schema_extra={"example": "D7 retention above 15% — users come back because streaks and nudges pull them"},
    )


class Trajectory(BaseModel):
    """The path from here to greatness — progress map for the founder."""

    current_reality: str = Field(
        ...,
        description="Where we are now",
        json_schema_extra={"example": "18 DAU, 75% zero-answer rate, 0.1% D1 retention."},
    )
    next_milestone: str = Field(
        ...,
        description="The immediate next goal",
        json_schema_extra={"example": "Zero-answer rate drops below 40%"},
    )
    milestone_means: str = Field(
        ...,
        description="What achieving this milestone proves",
        json_schema_extra={"example": "Users are actually answering at least one question. We proved the product CAN deliver value."},
    )
    milestone_requires: str = Field(
        ...,
        description="What's needed to reach the milestone",
        json_schema_extra={"example": "Auto-serve one question post-signup + fix session expiry + add celebration"},
    )
    milestone_owners: list[str] = Field(
        ...,
        description="Who's responsible",
        json_schema_extra={"example": ["dan (API endpoint)", "alex (FE rendering)"]},
    )
    milestone_timeline: str = Field(
        ...,
        description="When we'll know",
        json_schema_extra={"example": "1-2 weeks if focused"},
    )
    after_milestone: list[TrajectoryPhase] = Field(
        default_factory=list,
        description="The cascade of what each unlock enables",
    )
    honest_timeline_to_5000_dau: str = Field(
        ...,
        description="Honest assessment, not optimistic projection",
        json_schema_extra={"example": "200-500 DAU in 6 months is achievable. 5,000 requires 18-24 months and a viral moment."},
    )
    the_compounding_bet: str = Field(
        ...,
        description="Why sequencing matters — the compound return",
        json_schema_extra={"example": "Every week we fix retention BEFORE pouring users in, the compound return grows."},
    )


class Interdependency(BaseModel):
    """A single cross-sprint dependency link."""

    sprint: str = Field(..., description="Target sprint_id")
    what: str = Field(..., description="What the dependency is")
    si_referenced: Optional[str] = Field(None, description="Related SI number")
    milestone_needed: Optional[str] = Field(None, description="What unlocks it")


class Interdependencies(BaseModel):
    """Cross-sprint dependency map — what blocks what across all 5 sprints."""

    this_sprint_unblocks: list[Interdependency] = Field(
        default_factory=list,
        description="Sprints that become possible after this sprint succeeds",
    )
    this_sprint_depends_on: list[Interdependency] = Field(
        default_factory=list,
        description="Sprints that must deliver before this one can proceed",
    )
    parallel_work_safe: list[Interdependency] = Field(
        default_factory=list,
        description="Sprints that can run in parallel with no dependency",
    )


class ConsultantVoice(BaseModel):
    """A single consultant's relevant advice for this sprint."""

    name: str = Field(..., description="Consultant name")
    key_quote: str = Field(..., description="Most relevant one-liner")
    prescription_for_this_sprint: str = Field(..., description="What they'd do specifically here")
    confidence: str = Field(..., description="Their confidence level")
    source_file: str = Field(..., description="Path to full analysis file")


class Contradiction(BaseModel):
    """Where consultants disagree — the decision point for the founder."""

    topic: str = Field(..., description="What they disagree about")
    position_a: str = Field(..., description="One side's position")
    position_b: str = Field(..., description="Other side's position")
    question_for_founder: str = Field(..., description="The tie-breaking question")


class ConsultantEcho(BaseModel):
    """Which advisor voices matter for this sprint and where they disagree."""

    relevant_consultants: list[ConsultantVoice] = Field(
        default_factory=list,
        description="Consultants whose advice is most relevant",
    )
    contradictions_to_resolve: list[Contradiction] = Field(
        default_factory=list,
        description="Disagreements that need founder decision",
    )


class FounderBriefingSectionSubmit(BaseModel):
    """Request body for submitting the 'founder_briefing' section."""

    agent: str = Field(..., description="Agent name")
    founder_briefing: FounderBriefing = Field(..., description="One-page founder briefing")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class TrajectorySectionSubmit(BaseModel):
    """Request body for submitting the 'trajectory' section."""

    agent: str = Field(..., description="Agent name")
    trajectory: Trajectory = Field(..., description="Path from here to greatness")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class InterdependenciesSectionSubmit(BaseModel):
    """Request body for submitting the 'interdependencies' section."""

    agent: str = Field(..., description="Agent name")
    interdependencies: Interdependencies = Field(..., description="Cross-sprint dependency map")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class ConsultantEchoSectionSubmit(BaseModel):
    """Request body for submitting the 'consultant_echo' section."""

    agent: str = Field(..., description="Agent name")
    consultant_echo: ConsultantEcho = Field(..., description="Which consultants matter here")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v


class SectionResponse(BaseModel):
    """Response for a section submission — accepted, rejected, or needs_revision with correction."""

    sprint_id: str
    agent: str
    section: str
    status: SectionStatus
    errors: list[str] = Field(default_factory=list)
    score: float = Field(default=0.0, description="Audit score 0.0-1.0")
    issues: list[str] = Field(default_factory=list, description="Specific quality issues found")
    correction: Optional[Any] = Field(
        default=None,
        description="LLM-produced corrected JSON — agent can accept this directly",
    )


class AgentSectionStatus(BaseModel):
    """Which sections an agent has submitted for a sprint."""

    agent: str
    done: bool = False
    working_on: bool = False
    messages: bool = False
    domain_assessment: bool = False
    founder_briefing: bool = False
    trajectory: bool = False
    interdependencies: bool = False
    consultant_echo: bool = False
    all_complete: bool = False


class PrepStatusResponse(BaseModel):
    """Status of all agents' section submissions for a sprint."""

    sprint_id: str
    agents: list[AgentSectionStatus] = Field(default_factory=list)


# ═════════════════════════════════════════════════════════════════════════════
# ISSUE ENTITIES (cross-agent, cross-sprint persistent concerns)
# ═════════════════════════════════════════════════════════════════════════════


class EntityStatus(str, Enum):
    open = "open"
    investigating = "investigating"
    resolved = "resolved"
    deferred = "deferred"
    escalated = "escalated"


class EntityPriority(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class EntitySentiment(str, Enum):
    fixed = "fixed"
    broken = "broken"
    blocked = "blocked"
    monitoring = "monitoring"
    neutral = "neutral"
    progressing = "progressing"


class EntityCreate(BaseModel):
    """Request body for creating a new issue entity."""

    title: str = Field(..., description="Short entity title")
    plain_english: str = Field(..., description="Plain-English description of the issue")
    github_issues: list[str] = Field(
        default_factory=list,
        description="Related GitHub issue numbers",
        json_schema_extra={"example": ["#815", "#820"]},
    )
    owner_agent: Optional[str] = Field(None, description="Agent who owns this entity")
    priority: EntityPriority = Field(EntityPriority.medium, description="Entity priority")

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "iOS Safari deep link broken",
                "plain_english": "Users on iPhones cannot open quiz links. 75% of potential users are lost at this step.",
                "github_issues": ["#815"],
                "owner_agent": "rafael",
                "priority": "high",
            }
        }
    }


class EntityUpdate(BaseModel):
    """Partial update for an issue entity."""

    title: Optional[str] = None
    plain_english: Optional[str] = None
    status: Optional[EntityStatus] = None
    github_issues: Optional[list[str]] = None
    owner_agent: Optional[str] = None
    priority: Optional[EntityPriority] = None


class EntityReferenceCreate(BaseModel):
    """Add an agent's perspective on an entity for a specific sprint."""

    sprint_id: str = Field(..., description="Sprint this reference belongs to")
    agent: str = Field(..., description="Agent providing the perspective")
    section: str = Field(..., description="Which report section references this entity")
    perspective: str = Field(..., description="Agent's perspective on this entity")
    sentiment: EntitySentiment = Field(EntitySentiment.neutral, description="Agent's sentiment")

    @field_validator("agent")
    @classmethod
    def validate_agent(cls, v: str) -> str:
        valid = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}
        if v not in valid:
            raise ValueError(f"Unknown agent: {v}. Valid: {', '.join(sorted(valid))}")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "sprint_id": "2026-03-27T06-00-sprint",
                "agent": "rafael",
                "section": "working_on",
                "perspective": "Deep link fix is in progress, PR ready for review",
                "sentiment": "progressing",
            }
        }
    }


class EntityCommentCreate(BaseModel):
    """Add a human comment or decision to an entity."""

    sprint_id: Optional[str] = Field(None, description="Sprint context for this comment")
    author: str = Field("dr_rozen", description="Comment author")
    comment: str = Field(..., description="Comment text")

    model_config = {
        "json_schema_extra": {
            "example": {
                "sprint_id": "2026-03-27T06-00-sprint",
                "author": "dr_rozen",
                "comment": "Escalate this — users are churning because of it.",
            }
        }
    }


class AgendaItem(BaseModel):
    """A single entity rendered as a meeting agenda item."""

    entity_id: str
    title: str
    plain_english: str
    status: str
    priority: str
    github_issues: list[str] = Field(default_factory=list)
    owner_agent: Optional[str] = None
    perspectives: list[dict] = Field(
        default_factory=list, description="References from this sprint"
    )
    contradiction_detected: bool = Field(False, description="True if agents disagree on sentiment")
    human_comments: list[dict] = Field(default_factory=list)
    meeting_state: Optional[str] = Field(None, description="Discussion state in current meeting")


class OpinionPosition(str, Enum):
    accept = "accept"
    reject = "reject"
    conditional = "conditional"


class AgendaOpinionCreate(BaseModel):
    """Structured opinion submitted by a participant during sprint prep phase.

    Forces founder-level thinking: take a position, explain it concisely,
    back it with evidence, flag conditions, and surface new ideas.
    """

    agent: str = Field(..., description="Agent submitting the opinion")
    target_sprint_id: Optional[str] = Field(
        None, description="Sprint this opinion targets (resolved from entity if not provided)"
    )
    position: OpinionPosition = Field(..., description="Your stance on this agenda item")
    reasoning: str = Field(
        ..., max_length=2000, description="3-5 sentences. Direct. Name tradeoffs, evidence, constraints."
    )
    evidence: list[str] = Field(
        default_factory=list, description="Commit hashes, issue numbers, links"
    )
    conditions: Optional[str] = Field(
        None, max_length=500, description="Only if conditional — specific, checkable, realistic"
    )
    suggestions: list[str] = Field(
        default_factory=list, description="Proactive ideas relative to this item"
    )
    new_ideas: list[str] = Field(
        default_factory=list,
        description="Wildcards — things completely outside the agenda worth surfacing",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "agent": "shani",
                "position": "reject",
                "reasoning": "Launching before fixing auth will create a trust debt we can't recover. Retention is already dropping.",
                "evidence": ["#860", "#912"],
                "conditions": "Only proceed if we can ship auth within 48h of launch",
                "suggestions": ["Delay launch 48h, fix auth first, then launch clean"],
                "new_ideas": [
                    "Consider magic link auth instead of passwords — lower friction, better retention"
                ],
            }
        }
    }


class AgendaOpinionResponse(BaseModel):
    """Opinion as stored in DB and returned via API."""

    opinion_id: str
    entity_id: str
    sprint_id: str
    agent: str
    position: OpinionPosition
    reasoning: str
    evidence: list[str]
    conditions: Optional[str]
    suggestions: list[str]
    new_ideas: list[str]
    submitted_at: datetime


class AgendaItemWithOpinions(BaseModel):
    """Agenda item with all submitted opinions attached."""

    entity_id: str
    title: str
    plain_english: str
    status: str
    priority: str
    github_issues: list[str] = Field(default_factory=list)
    owner_agent: Optional[str] = None
    contradiction_detected: bool = Field(False, description="True if agents disagree on position")
    human_comments: list[dict] = Field(default_factory=list)
    meeting_state: Optional[str] = Field(None, description="Discussion state in current meeting")
    opinions: list[AgendaOpinionResponse] = Field(
        default_factory=list, description="Structured opinions from participants"
    )
    suggestions: list[str] = Field(
        default_factory=list, description="All suggestions pooled from opinions"
    )
    new_ideas: list[str] = Field(
        default_factory=list, description="All new ideas pooled from opinions"
    )


class QualityGateRequest(BaseModel):
    """Opinion data + agenda context for quality gate validation."""

    position: OpinionPosition
    reasoning: str
    evidence: list[str] = Field(default_factory=list)
    conditions: Optional[str] = None
    suggestions: list[str] = Field(default_factory=list)
    new_ideas: list[str] = Field(default_factory=list)
    agenda_title: str = Field(..., description="Title of the agenda item being opining on")
    agenda_plain_english: str = Field(
        ..., description="Plain English description of the agenda item"
    )


class QualityGateDecision(str, Enum):
    approved = "approved"
    rejected = "rejected"


class QualityGateResponse(BaseModel):
    """Result from the quality gate — decision plus actionable feedback."""

    decision: QualityGateDecision
    feedback: str = Field(..., description="Specific feedback on what to fix. Empty if approved.")


class OpinionAuditResult(BaseModel):
    """Result of the Haiku opinion audit — verdict, score, issues, and optional correction."""

    verdict: Literal["ready_to_discuss", "needs_revision"]
    score: float = Field(..., ge=0.0, le=1.0)
    issues: list[str] = Field(default_factory=list, description="Specific quality problems detected")
    correction: Optional[dict[str, Any]] = Field(
        default=None,
        description="LLM-produced corrected opinion — agent can accept this directly",
    )


class BulkResolveRequest(BaseModel):
    """Request body for bulk-resolving entities."""

    entity_ids: list[str] = Field(..., min_length=1, description="List of entity UUIDs to resolve")


# ═════════════════════════════════════════════════════════════════════════════
# STANDUP TOPICS QUEUE (founder / orchestrator injected meeting topics)
# ═════════════════════════════════════════════════════════════════════════════


class TopicSource(str, Enum):
    founder = "founder"
    orchestrator = "orchestrator"
    agent = "agent"
    auto = "auto"


class TopicPriority(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class TopicStatus(str, Enum):
    pending = "pending"
    scheduled = "scheduled"
    discussed = "discussed"
    dismissed = "dismissed"


class TopicCreate(BaseModel):
    """Request body for creating a standup topic."""

    title: str = Field(..., min_length=1, description="Short topic title")
    plain_english: str = Field(..., min_length=1, description="What to discuss, in plain English")
    source: TopicSource = Field(TopicSource.founder, description="Who added this topic")
    source_agent: Optional[str] = Field(None, description="Agent name if source is 'agent'")
    priority: TopicPriority = Field(TopicPriority.medium, description="Topic priority")
    related_github_issues: list[str] = Field(
        default_factory=list, description="Related GitHub issue numbers"
    )
    related_entity_id: Optional[str] = Field(None, description="Related entity UUID")
    target_sprint_id: Optional[str] = Field(None, description="Target sprint for this topic")

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Discuss retention cohort drop",
                "plain_english": "D7 retention dropped from 40% to 28% last week. Need to investigate root cause and decide on intervention.",
                "source": "founder",
                "priority": "high",
                "related_github_issues": ["#860"],
            }
        }
    }


class TopicUpdate(BaseModel):
    """Partial update for a standup topic."""

    title: Optional[str] = None
    plain_english: Optional[str] = None
    status: Optional[TopicStatus] = None
    priority: Optional[TopicPriority] = None
    target_sprint_id: Optional[str] = None

    model_config = {
        "json_schema_extra": {
            "example": {
                "status": "discussed",
                "priority": "critical",
            }
        }
    }


class TopicResponse(BaseModel):
    """Response model for a standup topic."""

    id: int
    topic_id: str
    title: str
    plain_english: str
    source: str
    source_agent: Optional[str] = None
    priority: str
    status: str
    related_github_issues: list[str] = Field(default_factory=list)
    related_entity_id: Optional[str] = None
    target_sprint_id: Optional[str] = None
    created_at: datetime
    discussed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# ORCHESTRATOR INBOX (stored in standup_orchestrator_inbox)
# ═════════════════════════════════════════════════════════════════════════════


class InboxPriority(str, Enum):
    urgent = "urgent"
    normal = "normal"
    low = "low"


class InboxStatus(str, Enum):
    pending = "pending"
    read = "read"
    actioned = "actioned"
    dismissed = "dismissed"


class InboxMessageCreate(BaseModel):
    """Request body for sending a message to the orchestrator."""

    message: str = Field(
        ..., min_length=1, max_length=2000, description="Directive or question for the orchestrator"
    )
    priority: InboxPriority = Field(InboxPriority.normal, description="Message priority")
    from_user: str = Field("dr_rozen", description="Who sent this message")

    model_config = {
        "json_schema_extra": {
            "example": {
                "message": "There's a contradiction between Itamar and Alex on deep links — settle this",
                "priority": "urgent",
                "from_user": "dr_rozen",
            }
        }
    }


class InboxMessageUpdate(BaseModel):
    """Partial update for an inbox message (orchestrator responds / marks status)."""

    status: Optional[InboxStatus] = None
    response: Optional[str] = Field(None, max_length=4000, description="Orchestrator response")
    actioned_in_sprint: Optional[str] = Field(None, description="Sprint ID where this was actioned")

    model_config = {
        "json_schema_extra": {
            "example": {
                "status": "actioned",
                "response": "Resolved in sprint 2026-03-27. Alex and Itamar aligned on deep link approach.",
                "actioned_in_sprint": "2026-03-27T06-00-sprint",
            }
        }
    }


class InboxMessageResponse(BaseModel):
    """Response model for an orchestrator inbox message."""

    id: int
    message_id: str
    from_user: str
    message: str
    priority: str
    status: str
    actioned_in_sprint: Optional[str] = None
    response: Optional[str] = None
    created_at: datetime
    actioned_at: Optional[datetime] = None


# ═════════════════════════════════════════════════════════════════════════════
# MEETING PROTOCOL — cabinet-style meeting minutes
# ═════════════════════════════════════════════════════════════════════════════


class ProtocolEntry(BaseModel):
    """A single statement in a meeting protocol — like government cabinet minutes."""

    sprint_id: str = Field(..., description="Sprint ID this entry belongs to")
    entity_id: Optional[str] = Field(None, description="Entity being discussed (UUID)")
    meeting_minute: Optional[int] = Field(
        None, ge=0, description="Minutes elapsed since meeting start"
    )
    speaker: str = Field(..., description="Who said this (agent name or 'orchestrator')")
    addressed_to: Optional[str] = Field(None, description="Who this was directed at")
    entry_type: str = Field(..., description="Type of protocol entry")
    content: str = Field(
        ..., min_length=1, description="The actual statement / prompt / decision text"
    )
    adversarial_variant: Optional[str] = Field(
        None, description="Adversarial variant used (e.g. devils_advocate)"
    )
    response_chars: Optional[int] = Field(
        None, ge=0, description="Length of the response in characters"
    )
    response_source: Optional[str] = Field(None, description="Where the response came from")
    round_number: Optional[int] = Field(None, ge=0, description="Discussion round number")

    @field_validator("entry_type")
    @classmethod
    def validate_entry_type(cls, v: str) -> str:
        allowed = {
            "agenda_item",
            "adversarial_prompt",
            "agent_response",
            "follow_up",
            "cross_examination",
            "human_input",
            "decision",
            "synthesis",
            "backroom",
        }
        if v not in allowed:
            raise ValueError(f"entry_type must be one of {sorted(allowed)}, got '{v}'")
        return v

    @field_validator("response_source")
    @classmethod
    def validate_response_source(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            allowed = {"api", "tmux_capture", "mattermost", "human_fe"}
            if v not in allowed:
                raise ValueError(f"response_source must be one of {sorted(allowed)}, got '{v}'")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "sprint_id": "2026-03-27T06-00-sprint",
                "speaker": "orchestrator",
                "entry_type": "agenda_item",
                "content": "Follow up on 3 high-priority issues: diagnostic deployment, nudge engine, identity bridge",
                "meeting_minute": 0,
            }
        }
    }

    model_config = {"from_attributes": True}


# ═════════════════════════════════════════════════════════════════════════════
# MEETING DECK MODELS
# ═════════════════════════════════════════════════════════════════════════════

class MeetingDeckCreate(BaseModel):
    title: str
    sprint_id: Optional[str] = None
    scheduled_at: Optional[datetime] = None


class MeetingDeckResponse(BaseModel):
    meeting_id: str
    title: str
    sprint_id: Optional[str] = None
    scheduled_at: Optional[datetime] = None
    status: str
    created_at: datetime
    items_count: int = 0
    decided_count: int = 0

    model_config = {"from_attributes": True}


class MeetingItemOption(BaseModel):
    label: str
    effort: str = ""
    risk: str = ""
    recommended: bool = False


class SlideSpecOption(BaseModel):
    label: str
    effort: Optional[str] = None
    risk: Optional[str] = None
    recommended: bool = False


class SlideSpec(BaseModel):
    type: str = "simple"
    headline: str = ""
    tldr: Optional[str] = None
    options: list[SlideSpecOption] = []
    bottom_line: Optional[str] = None
    metric: Optional[str] = None
    trend: Optional[str] = None
    next_step: Optional[str] = None


class MeetingItemResponse(BaseModel):
    item_id: str
    meeting_id: str
    github_issue: int
    github_issue_url: str
    github_issue_title: Optional[str] = None
    github_issue_labels: list[str] = []
    github_issue_state: Optional[str] = None
    github_issue_body_excerpt: Optional[str] = None
    initiative: Optional[str] = None
    plain_english: str = ""
    agent_position: str = "neutral"
    why_now: str = ""
    options: list[MeetingItemOption] = []
    needs_founder: bool = False
    blocked_issues: list[int] = []
    slide_spec: Optional[SlideSpec] = None
    decision: Optional[str] = None
    decision_at: Optional[datetime] = None
    decided_by: Optional[str] = None
    created_at: datetime
    item_index: int = 0

    model_config = {"from_attributes": True}


class MeetingDeckDetailResponse(BaseModel):
    meeting_id: str
    title: str
    sprint_id: Optional[str] = None
    status: str
    created_at: datetime
    items: list[MeetingItemResponse] = []
    total: int = 0
    decided: int = 0

    model_config = {"from_attributes": True}


class DecisionSubmit(BaseModel):
    decision: str  # "approve" | "defer" | "reject"
    decided_by: str = "founder"


class PrepItemCreate(BaseModel):
    github_issue: int
    plain_english: str
    agent_position: str = "neutral"
    why_now: str = ""
    options: list[MeetingItemOption] = []
    blocked_issues: list[int] = []
    needs_founder: bool = False
