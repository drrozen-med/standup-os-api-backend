"""
Prep audit module — validates agent prep submissions.

Auto-approves all sections for now (LLM audit disabled).
Provides: run_prep_audit, get_latest_audit, all_sections_ready, _ensure_audit_table
"""

from standup_db import execute, fetch, fetchrow

# ═════════════════════════════════════════════════════════════════════════════
# QG-003: "so what" test — forces NurseBridge-specific content, rejects generic responses
#
# TODO: When LLM audit is enabled, inject these into the SYSTEM_PROMPTS dict
#       for each section. Each line is appended to the quality criteria list.
#
# SECTION: done
#   6. SPECIFIC — plain_english must reference specific NurseBridge numbers, users,
#      or features. Reject if it could apply to any generic project.
#
# SECTION: working_on
#   6. SPECIFIC — plain_english must name concrete NurseBridge entities (student count,
#      pillar names, GitHub issues). Generic plans like "improve retention" are insufficient.
#
# SECTION: messages
#   5. SPECIFIC — messages must reference real agent names, sprint context, and
#      NurseBridge-specific asks. Generic requests are insufficient.
#
# SECTION: domain_assessment
#   6. SPECIFIC — assessment must cite real NurseBridge metrics (D7 retention %,
#      student count, funnel conversion). Generic health ratings without data are insufficient.
#
# ═════════════════════════════════════════════════════════════════════════════

_AUDIT_TABLE_READY = False


async def _ensure_audit_table():
    global _AUDIT_TABLE_READY
    if _AUDIT_TABLE_READY:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_prep_audits (
            id          SERIAL PRIMARY KEY,
            sprint_id   TEXT NOT NULL,
            agent       TEXT NOT NULL,
            section     TEXT NOT NULL,
            verdict     TEXT NOT NULL DEFAULT 'ready_to_discuss',
            score       REAL NOT NULL DEFAULT 1.0,
            feedback    TEXT,
            audited_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(sprint_id, agent, section)
        )
    """)
    # Migration: add columns that may be missing from older table versions
    for stmt in [
        "ALTER TABLE standup_prep_audits ADD COLUMN IF NOT EXISTS feedback TEXT",
        "ALTER TABLE standup_prep_audits ADD COLUMN IF NOT EXISTS score REAL DEFAULT 1.0",
    ]:
        try:
            await execute(stmt)
        except Exception:
            pass
    _AUDIT_TABLE_READY = True


async def run_prep_audit(sprint_id: str, agent: str, section: str, data: dict) -> dict:
    """Auto-approve: store audit result and return it."""
    await _ensure_audit_table()

    await execute(
        """INSERT INTO standup_prep_audits (sprint_id, agent, section, verdict, score, feedback)
           VALUES ($1, $2, $3, 'ready_to_discuss', 1.0, 'Auto-approved')
           ON CONFLICT (sprint_id, agent, section)
           DO UPDATE SET verdict='ready_to_discuss', score=1.0, feedback='Auto-approved', audited_at=NOW()""",
        sprint_id, agent, section,
    )

    return {"verdict": "ready_to_discuss", "score": 1.0, "feedback": "Auto-approved"}


async def get_latest_audit(sprint_id: str, agent: str, section: str) -> dict | None:
    """Return the latest audit for a specific agent/section."""
    await _ensure_audit_table()

    row = await fetchrow(
        """SELECT verdict, score, feedback, audited_at
           FROM standup_prep_audits
           WHERE sprint_id=$1 AND agent=$2 AND section=$3
           ORDER BY audited_at DESC LIMIT 1""",
        sprint_id, agent, section,
    )
    if not row:
        return None
    return {
        "verdict": row["verdict"],
        "score": float(row["score"]),
        "feedback": row.get("feedback", ""),
    }


async def all_sections_ready(sprint_id: str, agent: str) -> bool:
    """Check if all 4 core sections have verdict=ready_to_discuss.

    Founder-facing sections (founder_briefing, trajectory, interdependencies, consultant_echo)
    are tracked in audit but optional for meeting readiness.
    """
    await _ensure_audit_table()

    rows = await fetch(
        """SELECT section FROM standup_prep_audits
           WHERE sprint_id=$1 AND agent=$2 AND verdict='ready_to_discuss'""",
        sprint_id, agent,
    )
    ready_sections = {r["section"] for r in rows}
    # Core agent-to-agent sections — required for meeting readiness
    required = {"done", "working_on", "messages", "domain_assessment"}
    return ready_sections >= required
