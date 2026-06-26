"""
Data models for post-decision pipeline.
"""

from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List
from datetime import datetime

@dataclass
class DecisionContext:
    """Context from founder_decision_queue row"""
    id: int
    github_issue: str
    title: str
    plain_english: str
    decision: str
    decided_at: datetime
    blocked_agents: List[str] = field(default_factory=list)
    category: str = "decision"
    priority: str = "normal"
    handover_status: str = "notified"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "github_issue": self.github_issue,
            "title": self.title,
            "decision": self.decision,
            "blocked_agents": self.blocked_agents,
        }

@dataclass
class ActionResult:
    """Result of an outbound action"""
    action: str
    success: bool
    detail: Optional[str] = None
    error: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "success": self.success,
            "detail": self.detail,
            "error": self.error,
        }

@dataclass
class DispatchResult:
    """Aggregate result of full dispatch"""
    decision_id: int
    github: ActionResult
    agents: ActionResult
    handover: ActionResult
    all_success: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "steps": {
                "github": self.github.as_dict(),
                "agents": self.agents.as_dict(),
                "handover": self.handover.as_dict(),
            },
            "all_success": self.github.success and self.agents.success and self.handover.success,
        }
