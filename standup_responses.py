# ── Audit response model ─────────────────────────────────────────────────────────
from typing import Optional, List
from pydantic import BaseModel

class PrepAuditResponse(BaseModel):
    sprint_id: str
    agent: str
    section: str
    verdict: str = "pending"
    score: float = 0.0
    issues: List[str] = []
    correction: dict = {}
    audited_at: Optional[str] = None


class SectionAuditStatus(BaseModel):
    section: str
    submitted: bool = False
    verdict: str = "pending"
    score: float = 0.0
    ready_to_discuss: bool = False


class AgentPrepReadiness(BaseModel):
    agent: str
    all_sections_ready: bool = False
    sections: List["SectionAuditStatus"] = []


class SprintReadinessResponse(BaseModel):
    sprint_id: str
    ready_to_meet: bool = False
    agents: List[AgentPrepReadiness] = []

