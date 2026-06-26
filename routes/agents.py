"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
@app.get("/api/v1/agents", tags=["Agents"], summary="List all agents with latest status")
async def list_agents():
    agents = []
    for name, display in AGENT_DISPLAY.items():
        latest = await fetchrow(
            "SELECT sprint_id, confidence, blockers, sprint_plan_v1, working_on, report_version, created_at FROM standup_sprint_prep_reports WHERE agent = $1 ORDER BY created_at DESC LIMIT 1",
            name,
        )
        total = await fetchrow(
            "SELECT COUNT(*) as count FROM standup_sprint_prep_reports WHERE agent = $1", name
        )

        blockers = latest.get("blockers", []) if latest else []
        if isinstance(blockers, str):
            blockers = json.loads(blockers)
        plan = (
            (
                latest.get("working_on", [])
                if latest.get("report_version", 1) >= 2
                else latest.get("sprint_plan_v1", [])
            )
            if latest
            else []
        )
        if isinstance(plan, str):
            plan = json.loads(plan)

        agents.append(
            {
                "name": name,
                "display_name": display,
                "latest_sprint_id": latest["sprint_id"] if latest else None,
                "latest_confidence": latest["confidence"] if latest else None,
                "active_blockers": len(blockers),
                "pending_tasks": len(plan),
                "total_sprints_participated": total["count"] if total else 0,
            }
        )

    return {"items": agents}


# ═════════════════════════════════════════════════════════════════════════════
# SECTION-BY-SECTION PREP SUBMISSION (v2 experimental)
# ═════════════════════════════════════════════════════════════════════════════
#
# Instead of one massive JSON, agents submit 4 small sections independently.
# Each section is validated separately. Only failed sections need resubmission.
# Sections are stored in a dedicated table: standup_prep_sections
#
# CREATE TABLE IF NOT EXISTS standup_prep_sections (
#   id          SERIAL PRIMARY KEY,
#   sprint_id   TEXT NOT NULL,
#   agent       TEXT NOT NULL,
#   section     TEXT NOT NULL,          -- 'done' | 'working_on' | 'messages' | 'domain_assessment'
#   data        JSONB NOT NULL,
#   submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
#   UNIQUE(sprint_id, agent, section)
# );
# CREATE INDEX IF NOT EXISTS idx_prep_sections_sprint ON standup_prep_sections(sprint_id);
# CREATE INDEX IF NOT EXISTS idx_prep_sections_agent ON standup_prep_sections(agent);


async def _ensure_prep_sections_table():
    """Create the standup_prep_sections table if it doesn't exist."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_prep_sections (
            id          SERIAL PRIMARY KEY,
            sprint_id   TEXT NOT NULL,
            agent       TEXT NOT NULL,
            section     TEXT NOT NULL,
            data        JSONB NOT NULL,
            submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(sprint_id, agent, section)
        )
    """)


def _validate_plain_english(items: list[dict], prefix: str) -> list[str]:
    """Check that every item in a list has a non-empty plain_english field."""
    errors = []
    for i, item in enumerate(items):
        if not item.get("plain_english", "").strip():
            errors.append(f"{prefix}[{i}].plain_english is required")
    return errors


@app.post(
    "/api/v1/sprints/{sprint_id}/prep/done",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit done section",
    description="Agent submits what they completed since last meeting. Validates, audits synchronously, returns correction if needed.",
)
async def submit_done_section(sprint_id: str, body: DoneSectionSubmit):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    done_dicts = [d.model_dump() for d in body.done]

    # Validate plain_english on each item
    errors.extend(_validate_plain_english(done_dicts, "done"))

    # Validate github_issue format
    for i, item in enumerate(done_dicts):
        gi = item.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(f'done[{i}].github_issue must start with #. Got: "{gi}"')

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="done",
            status=SectionStatus.rejected,
            errors=errors,
        )

    # Store (upsert)
    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'done', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(done_dicts),
    )

    # Run audit SYNCHRONOUSLY — return correction directly to agent
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "done", done_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="done",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="done",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@app.post(
    "/api/v1/sprints/{sprint_id}/prep/working-on",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit working-on section",
    description="Agent submits what they will work on this sprint. Validates hours and deliverables.",
)
async def submit_working_on_section(sprint_id: str, body: WorkingOnSectionSubmit):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    tasks_dicts = [t.model_dump() for t in body.working_on]

    # Validate plain_english
    errors.extend(_validate_plain_english(tasks_dicts, "working_on"))

    # Validate hours
    total_hours = 0.0
    for i, task in enumerate(tasks_dicts):
        h = task.get("estimated_hours", 0)
        if isinstance(h, (int, float)) and h > 4:
            errors.append(f"working_on[{i}].estimated_hours cannot exceed 4h. Got: {h}h")
        if isinstance(h, (int, float)):
            total_hours += h
        gi = task.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(f'working_on[{i}].github_issue must start with #. Got: "{gi}"')

    if total_hours > 4:
        errors.append(f"Total estimated_hours is {total_hours}h — exceeds 4h sprint budget")

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="working_on",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'working_on', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(tasks_dicts),
    )

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "working_on", tasks_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="working_on",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="working_on",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@app.post(
    "/api/v1/sprints/{sprint_id}/prep/messages",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit messages section",
    description="Agent submits messages to team members. Empty array is valid.",
)
async def submit_messages_section(
    sprint_id: str, body: MessagesSectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    msg_dicts = [m.model_dump() for m in body.messages]

    # Only validate plain_english if there are messages
    if msg_dicts:
        errors.extend(_validate_plain_english(msg_dicts, "messages"))

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="messages",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'messages', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(msg_dicts),
    )

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "messages", msg_dicts
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="messages",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="messages",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@app.post(
    "/api/v1/sprints/{sprint_id}/prep/domain-assessment",
    tags=["Section Prep"],
    status_code=200,
    summary="Submit domain assessment section",
    description="Agent submits their 80/20 domain health assessment.",
)
async def submit_domain_assessment_section(
    sprint_id: str, body: DomainAssessmentSectionSubmit
):
    await _ensure_prep_sections_table()

    errors: list[str] = []
    da_dict = body.domain_assessment.model_dump()

    # Validate plain_english on domain assessment itself
    if not da_dict.get("plain_english", "").strip():
        errors.append("domain_assessment.plain_english is required")

    # Validate plain_english on each 80/20 issue
    issues = da_dict.get("issues_for_80_20", [])
    errors.extend(_validate_plain_english(issues, "domain_assessment.issues_for_80_20"))

    # Validate github_issue format on each issue
    for i, issue in enumerate(issues):
        gi = issue.get("github_issue", "")
        if not gi.startswith("#"):
            errors.append(
                f'domain_assessment.issues_for_80_20[{i}].github_issue must start with #. Got: "{gi}"'
            )

    if errors:
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="domain_assessment",
            status=SectionStatus.rejected,
            errors=errors,
        )

    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, 'domain_assessment', $3, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        body.agent,
        json.dumps(da_dict),
    )

    # Run audit SYNCHRONOUSLY
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, body.agent, "domain_assessment", da_dict
    )

    if audit.get("verdict") == "needs_revision":
        return SectionResponse(
            sprint_id=sprint_id,
            agent=body.agent,
            section="domain_assessment",
            status=SectionStatus.needs_revision,
            errors=[],
            score=audit.get("score", 0.0),
            issues=audit.get("issues", []),
            correction=audit.get("correction"),
        )

    return SectionResponse(
        sprint_id=sprint_id,
        agent=body.agent,
        section="domain_assessment",
        status=SectionStatus.accepted,
        errors=[],
        score=audit.get("score", 1.0),
    )


@app.post(
    "/api/v1/sprints/{sprint_id}/prep/{section}/accept",
    tags=["Section Prep"],
    status_code=200,
    summary="Accept auditor correction",
    description="Agent accepts the LLM-produced correction and stores it as their submission.",
)
async def accept_correction(
    sprint_id: str,
    section: str,
    body: dict,  # flexible: accepts the corrected JSON directly
):
    """Accept a correction from the auditor and store it as the agent's submission."""
    valid_sections = {"done", "working_on", "messages", "domain_assessment"}
    if section not in valid_sections:
        return {"error": f"Invalid section. Must be one of: {valid_sections}"}

    # Determine which field key to use based on section
    section_key_map = {
        "done": "done",
        "working_on": "working_on",
        "messages": "messages",
        "domain_assessment": "domain_assessment",
    }
    data_key = section_key_map[section]

    # Extract agent name from body if present
    agent = body.get("agent", "")
    if not agent:
        return {"error": "agent field is required"}

    # Store the accepted correction
    await execute(
        """INSERT INTO standup_prep_sections (sprint_id, agent, section, data, submitted_at)
           VALUES ($1, $2, $3, $4, NOW())
           ON CONFLICT (sprint_id, agent, section) DO UPDATE SET data = EXCLUDED.data, submitted_at = NOW()""",
        sprint_id,
        agent,
        section,
        json.dumps(body.get(data_key, body)),
    )

    # Re-run audit on the accepted correction to confirm it passes
    section_data = body.get(data_key, body)
    audit = await __import__("prep_audit").run_prep_audit(
        sprint_id, agent, section, section_data
    )

    return {
        "sprint_id": sprint_id,
        "agent": agent,
        "section": section,
        "status": "accepted",
        "verdict": audit.get("verdict"),
        "score": audit.get("score", 1.0),
    }


@app.get(
    "/api/v1/sprints/{sprint_id}/prep/status",
    tags=["Section Prep"],
    summary="Section submission status",
    description="Returns which sections each agent has submitted for this sprint.",
)
async def prep_section_status(sprint_id: str):
    await _ensure_prep_sections_table()

    rows = await fetch(
        "SELECT agent, section FROM standup_prep_sections WHERE sprint_id = $1",
        sprint_id,
    )

    # Build a map: agent -> set of submitted sections
    agent_sections: dict[str, set[str]] = {}
    for r in rows:
        agent_sections.setdefault(r["agent"], set()).add(r["section"])

    all_sections = {"done", "working_on", "messages", "domain_assessment"}
    agents = []
    for agent_name, sections in sorted(agent_sections.items()):
        agents.append(
            AgentSectionStatus(
                agent=agent_name,
                done="done" in sections,
                working_on="working_on" in sections,
                messages="messages" in sections,
                domain_assessment="domain_assessment" in sections,
                all_complete=sections >= all_sections,
            )
        )

    return PrepStatusResponse(sprint_id=sprint_id, agents=agents)


@app.get(
    "/api/v1/sprints/{sprint_id}/prep/{agent}/{section}/audit",
    tags=["Section Prep"],
    summary="Get prep section audit result",
    description="Returns the LLM audit result for a specific agent/section in a sprint.",
    response_model=PrepAuditResponse,
)
async def get_prep_audit(
    sprint_id: str,
    agent: str = Path(..., description="Agent name"),
    section: str = Path(..., description="Section name: done, working_on, messages, or domain_assessment"),
):
    audit = await __import__("prep_audit").get_latest_audit(sprint_id, agent, section)
    if not audit:
        raise HTTPException(status_code=404, detail=f"No audit found for {agent}/{section} in {sprint_id}")
    return PrepAuditResponse(sprint_id=sprint_id, agent=agent, section=section, **audit)


@app.get(
    "/api/v1/sprints/{sprint_id}/prep/readiness",
    tags=["Section Prep"],
    summary="Check if all agents are ready to meet",
    description="Returns readiness per agent — True only if all 4 sections passed the LLM audit (verdict=ready_to_discuss).",
    response_model=SprintReadinessResponse,
)
async def sprint_prep_readiness(sprint_id: str):
    await __import__("prep_audit")._ensure_audit_table()
    all_sections_ready_fn = __import__("prep_audit").all_sections_ready
    get_latest_audit_fn = __import__("prep_audit").get_latest_audit

    rows = await fetch(
        "SELECT DISTINCT agent FROM standup_prep_sections WHERE sprint_id=$1",
        sprint_id,
    )
    agents_readiness = []
    all_ready = True
    for row in rows:
        agent = row["agent"]
        ready = await all_sections_ready_fn(sprint_id, agent)
        if not ready:
            all_ready = False
        section_names = ["done", "working_on", "messages", "domain_assessment"]
        section_statuses = []
        for sec in section_names:
            audit = await get_latest_audit_fn(sprint_id, agent, sec)
            section_statuses.append(
                SectionAuditStatus(
                    section=sec,
                    submitted=True,
                    verdict=audit["verdict"] if audit else "pending",
                    score=float(audit["score"]) if audit else 0.0,
                    ready_to_discuss=(audit.get("verdict") == "ready_to_discuss") if audit else False,
                )
            )
        agents_readiness.append(
            AgentPrepReadiness(agent=agent, all_sections_ready=ready, sections=section_statuses)
        )
    return SprintReadinessResponse(sprint_id=sprint_id, ready_to_meet=all_ready, agents=agents_readiness)


# ═════════════════════════════════════════════════════════════════════════════
# ISSUE ENTITIES — cross-agent, cross-sprint persistent concerns
# ═════════════════════════════════════════════════════════════════════════════


async def _ensure_entity_tables():
    """Create entity tables if they don't exist (auto-migration)."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_issue_entities (
            id           SERIAL       PRIMARY KEY,
            entity_id    UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title        TEXT         NOT NULL,
            plain_english TEXT        NOT NULL,
            status       TEXT         NOT NULL DEFAULT 'open'
                                     CHECK (status IN ('open','investigating','resolved','deferred','escalated')),
            github_issues TEXT[]      DEFAULT '{}',
            owner_agent  TEXT,
            priority     TEXT         DEFAULT 'medium'
                                     CHECK (priority IN ('critical','high','medium','low')),
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            resolved_at  TIMESTAMPTZ
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_status ON standup_issue_entities(status)"
    )
    await execute(
        """CREATE TABLE IF NOT EXISTS standup_agenda_opinions (
            id             SERIAL       PRIMARY KEY,
            opinion_id     UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            entity_id      UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
            sprint_id      TEXT         NOT NULL,
            agent          TEXT         NOT NULL,
            position       TEXT         NOT NULL CHECK (position IN ('accept','reject','conditional')),
            reasoning      TEXT         NOT NULL,
            evidence       TEXT[]       DEFAULT '{}',
            conditions     TEXT,
            suggestions    TEXT[]       DEFAULT '{}',
            new_ideas      TEXT[]       DEFAULT '{}',
            quality_status TEXT         NOT NULL DEFAULT 'approved'
                              CHECK (quality_status IN ('approved', 'rejected')),
            submitted_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            UNIQUE (entity_id, sprint_id, agent)
        )
    """
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_entity ON standup_entity_references(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_sprint ON standup_entity_references(sprint_id)"
    )

    # meeting_state column: per-entity-per-sprint discussion tracking
    await execute("""
        ALTER TABLE standup_entity_references
        ADD COLUMN IF NOT EXISTS meeting_state TEXT
        DEFAULT 'scheduled'
        CHECK (meeting_state IN ('scheduled','pending','approved','discussed'))
    """)

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_entity_comments (
            id           SERIAL       PRIMARY KEY,
            entity_id    UUID         NOT NULL REFERENCES standup_issue_entities(entity_id),
            sprint_id    TEXT,
            author       TEXT         NOT NULL DEFAULT 'dr_rozen',
            comment      TEXT         NOT NULL,
            action_taken TEXT,
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_comments_entity ON standup_entity_comments(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_opinions_entity ON standup_agenda_opinions(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_opinions_sprint ON standup_agenda_opinions(sprint_id)"
    )


@app.get(
    "/api/v1/entities",
    tags=["Issue Entities"],
    response_model=PaginatedResponse,
    summary="List issue entities",
    description="List all issue entities with optional filters by status, agent, priority.",
)
async def list_entities(
    status: Optional[str] = Query(
        None, description="Filter by status: open, investigating, resolved, deferred, escalated"
    ),
    agent: Optional[str] = Query(None, description="Filter by owner_agent"),
    priority: Optional[str] = Query(
        None, description="Filter by priority: critical, high, medium, low"
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    await _ensure_entity_tables()

    conditions = []
    args = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    if agent:
        conditions.append(f"owner_agent = ${idx}")
        args.append(agent)
        idx += 1
    if priority:
        conditions.append(f"priority = ${idx}")
        args.append(priority)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_issue_entities {where}", *args
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_issue_entities {where} ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
        *args,
        page_size,
        offset,
    )

    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": offset + page_size < total,
    }


@app.get(
    "/api/v1/entities/by-github/{issue_number}",
    tags=["Issue Entities"],
    summary="Find entity by GitHub issue number",
    description="Look up entities that reference a specific GitHub issue number (e.g. '#815').",
)
async def get_entity_by_github(
    issue_number: str = Path(..., description="GitHub issue number, e.g. '#815' or '815'"),
):
    await _ensure_entity_tables()

    # Normalize: accept both '#815' and '815'
    normalized = issue_number if issue_number.startswith("#") else f"#{issue_number}"

    rows = await fetch(
        "SELECT * FROM standup_issue_entities WHERE $1 = ANY(github_issues) ORDER BY created_at DESC",
        normalized,
    )

    if not rows:
        raise HTTPException(404, f"No entity references GitHub issue {normalized}")
    return {"items": rows, "total": len(rows)}


@app.get(
    "/api/v1/entities/{entity_id}",
    tags=["Issue Entities"],
    summary="Get entity with references and comments",
    description="Full entity detail including all agent references and human comments.",
)
async def get_entity(entity_id: str = Path(..., description="Entity UUID")):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT * FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    references = await fetch(
        "SELECT * FROM standup_entity_references WHERE entity_id = $1::uuid ORDER BY created_at DESC",
        entity_id,
    )
    comments = await fetch(
        "SELECT * FROM standup_entity_comments WHERE entity_id = $1::uuid ORDER BY created_at DESC",
        entity_id,
    )

    entity["references"] = references
    entity["comments"] = comments
    return entity


@app.post(
    "/api/v1/entities",
    tags=["Issue Entities"],
    status_code=201,
    summary="Create issue entity",
    description="Create a new persistent issue entity that can be referenced across sprints.",
)
async def create_entity(body: EntityCreate):
    await _ensure_entity_tables()

    row = await fetchrow(
        """INSERT INTO standup_issue_entities (title, plain_english, github_issues, owner_agent, priority)
           VALUES ($1, $2, $3, $4, $5)
           RETURNING entity_id, id""",
        body.title,
        body.plain_english,
        body.github_issues,
        body.owner_agent,
        body.priority.value,
    )
    return {"entity_id": str(row["entity_id"]), "id": row["id"], "created": True}


@app.patch(
    "/api/v1/entities/{entity_id}",
    tags=["Issue Entities"],
    summary="Update issue entity",
    description="Partial update: status, plain_english, owner, priority, github_issues, title.",
)
async def update_entity(entity_id: str, body: EntityUpdate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    sets = []
    args = []
    idx = 1

    if body.title is not None:
        sets.append(f"title = ${idx}")
        args.append(body.title)
        idx += 1
    if body.plain_english is not None:
        sets.append(f"plain_english = ${idx}")
        args.append(body.plain_english)
        idx += 1
    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "resolved":
            sets.append("resolved_at = NOW()")
    if body.github_issues is not None:
        sets.append(f"github_issues = ${idx}")
        args.append(body.github_issues)
        idx += 1
    if body.owner_agent is not None:
        sets.append(f"owner_agent = ${idx}")
        args.append(body.owner_agent)
        idx += 1
    if body.priority is not None:
        sets.append(f"priority = ${idx}")
        args.append(body.priority.value)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    sets.append("updated_at = NOW()")
    await execute(
        f"UPDATE standup_issue_entities SET {', '.join(sets)} WHERE entity_id = ${idx}::uuid",
        *args,
        entity_id,
    )
    return {"entity_id": entity_id, "updated": True}


@app.post(
    "/api/v1/entities/{entity_id}/references",
    tags=["Issue Entities"],
    status_code=201,
    summary="Add entity reference",
    description="An agent adds their perspective on an entity for a specific sprint.",
)
async def add_entity_reference(entity_id: str, body: EntityReferenceCreate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    await execute(
        """INSERT INTO standup_entity_references (entity_id, sprint_id, agent, section, perspective, sentiment)
           VALUES ($1::uuid, $2, $3, $4, $5, $6)
           ON CONFLICT (entity_id, sprint_id, agent, section) DO NOTHING""",
        entity_id,
        body.sprint_id,
        body.agent,
        body.section,
        body.perspective,
        body.sentiment.value,
    )
    return {
        "entity_id": entity_id,
        "agent": body.agent,
        "sprint_id": body.sprint_id,
        "created": True,
    }


@app.post(
    "/api/v1/entities/{entity_id}/comments",
    tags=["Issue Entities"],
    status_code=201,
    summary="Add human comment",
    description="Dr. Rozen or another human adds a comment or decision to an entity.",
)
async def add_entity_comment(entity_id: str, body: EntityCommentCreate):
    await _ensure_entity_tables()

    entity = await fetchrow(
        "SELECT id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
    )
    if not entity:
        raise HTTPException(404, f"Entity {entity_id} not found")

    await execute(
        """INSERT INTO standup_entity_comments (entity_id, sprint_id, author, comment)
           VALUES ($1::uuid, $2, $3, $4)""",
        entity_id,
        body.sprint_id,
        body.author,
        body.comment,
    )
    return {"entity_id": entity_id, "author": body.author, "created": True}


@app.post(
    "/api/v1/entities/resolve",
    tags=["Issue Entities"],
    summary="Bulk resolve entities",
    description="Mark multiple entities as resolved in one call.",
)
async def bulk_resolve_entities(body: BulkResolveRequest):
    await _ensure_entity_tables()

    resolved_count = 0
    for eid in body.entity_ids:
        result = await execute(
            "UPDATE standup_issue_entities SET status = 'resolved', resolved_at = NOW(), updated_at = NOW() WHERE entity_id = $1::uuid AND status != 'resolved'",
            eid,
        )
        # asyncpg execute returns 'UPDATE N' string
        if result and "UPDATE 1" in result:
            resolved_count += 1

    return {"resolved": resolved_count, "requested": len(body.entity_ids)}


class MeetingStateUpdate(BaseModel):
    sprint_id: str
    meeting_state: str = Field(..., description="scheduled | pending | approved | discussed")


@app.patch(
    "/api/v1/entities/{entity_id}/meeting-state",
    tags=["Issue Entities"],
    summary="Update meeting state for an entity reference",
    description="Track an entity's progress through the meeting: scheduled → pending → approved → discussed. Used by the orchestrator for gradual disclosure.",
)
async def update_meeting_state(entity_id: str, body: MeetingStateUpdate):
    await _ensure_entity_tables()

    valid_states = {"scheduled", "pending", "approved", "discussed"}
    if body.meeting_state not in valid_states:
        raise HTTPException(400, f"meeting_state must be one of: {', '.join(valid_states)}")

    result = await execute(
        """UPDATE standup_entity_references
           SET meeting_state = $1
           WHERE entity_id = $2::uuid AND sprint_id = $3""",
        body.meeting_state,
        entity_id,
        body.sprint_id,
    )

    updated = result and "UPDATE" in result
    return {
        "entity_id": entity_id,
        "sprint_id": body.sprint_id,
        "meeting_state": body.meeting_state,
        "updated": updated,
    }


@app.get(
    "/api/v1/sprints/{sprint_id}/agenda",
    tags=["Issue Entities"],
    summary="Get meeting agenda",
    description="Returns entities with references for this sprint, ordered by priority. Detects sentiment contradictions.",
)
async def get_sprint_agenda(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    # Get all references for this sprint
    refs = await fetch(
        """SELECT r.*, e.title, e.plain_english, e.status, e.priority, e.github_issues, e.owner_agent
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
           ORDER BY
             CASE e.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
             e.created_at""",
        sprint_id,
    )

    # Group by entity_id
    entity_map: dict = {}
    for r in refs:
        eid = str(r["entity_id"])
        if eid not in entity_map:
            entity_map[eid] = {
                "entity_id": eid,
                "title": r["title"],
                "plain_english": r["plain_english"],
                "status": r["status"],
                "priority": r["priority"],
                "github_issues": r["github_issues"] or [],
                "owner_agent": r["owner_agent"],
                "perspectives": [],
                "contradiction_detected": False,
                "human_comments": [],
            }
        entity_map[eid]["perspectives"].append(
            {
                "agent": r["agent"],
                "section": r["section"],
                "perspective": r["perspective"],
                "sentiment": r["sentiment"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
            }
        )

    # Detect contradictions: if sentiments for the same entity diverge meaningfully
    positive_sentiments = {"fixed", "progressing"}
    negative_sentiments = {"broken", "blocked"}
    for item in entity_map.values():
        sentiments = {p["sentiment"] for p in item["perspectives"]}
        if sentiments & positive_sentiments and sentiments & negative_sentiments:
            item["contradiction_detected"] = True

    # Load human comments for these entities
    if entity_map:
        entity_ids = list(entity_map.keys())
        for eid in entity_ids:
            comments = await fetch(
                "SELECT * FROM standup_entity_comments WHERE entity_id = $1::uuid ORDER BY created_at DESC",
                eid,
            )
            entity_map[eid]["human_comments"] = [
                {
                    "author": c["author"],
                    "comment": c["comment"],
                    "action_taken": c.get("action_taken"),
                    "sprint_id": c.get("sprint_id"),
                    "created_at": c["created_at"].isoformat() if c.get("created_at") else None,
                }
                for c in comments
            ]

    return {
        "sprint_id": sprint_id,
        "agenda_items": list(entity_map.values()),
        "total": len(entity_map),
    }


@app.post(
    "/api/v1/quality-gate/opinion",
    tags=["Quality Gate"],
    summary="Validate an opinion before submission",
    description="Calls Gemini Flash to quality-gate the opinion. Returns approved/rejected with specific feedback. Use this before calling submit_agenda_opinion.",
)
async def quality_gate_opinion(body: QualityGateRequest):
    from quality_gate import validate_opinion

    decision, feedback = await validate_opinion(
        position=body.position.value,
        reasoning=body.reasoning,
        evidence=body.evidence,
        conditions=body.conditions,
        suggestions=body.suggestions,
        new_ideas=body.new_ideas,
        agenda_title=body.agenda_title,
        agenda_plain_english=body.agenda_plain_english,
    )

    return {"decision": decision, "feedback": feedback}


@app.post(
    "/api/v1/agenda-items/{entity_id}/opinions",
    tags=["Agenda Opinions"],
    status_code=201,
    summary="Submit a structured opinion on an agenda item",
    description="Participants submit positions, reasoning, evidence, and new ideas during the prep phase.",
)
async def submit_agenda_opinion(
    entity_id: str = Path(..., description="Entity/agenda item UUID"),
    body: AgendaOpinionCreate = ...,
):
    await _ensure_entity_tables()

    opinion_id = str(uuid.uuid4())
    sprint_id = body.target_sprint_id

    entity_row = await fetchrow(
        "SELECT entity_id, title, plain_english FROM standup_issue_entities WHERE entity_id = $1::uuid",
        entity_id,
    )
    if not entity_row:
        raise HTTPException(404, f"Entity {entity_id} not found")

    if sprint_id is None:
        sprint_row = await fetchrow(
            "SELECT sprint_id FROM standup_issue_entities WHERE entity_id = $1::uuid", entity_id
        )
        if not sprint_row:
            raise HTTPException(404, f"Entity {entity_id} not found")
        sprint_id = str(sprint_row["sprint_id"])

    from quality_gate import validate_opinion

    decision, feedback = await validate_opinion(
        position=body.position.value,
        reasoning=body.reasoning,
        evidence=body.evidence,
        conditions=body.conditions,
        suggestions=body.suggestions,
        new_ideas=body.new_ideas,
        agenda_title=entity_row["title"],
        agenda_plain_english=entity_row["plain_english"],
    )

    if decision == "rejected":
        raise HTTPException(
            status_code=422,
            detail={
                "opinion_id": None,
                "entity_id": entity_id,
                "state": "rejected",
                "feedback": feedback,
                "message": "Opinion rejected by quality gate. Revise and resubmit.",
            },
        )

    now = datetime.utcnow()
    await execute(
        """INSERT INTO standup_agenda_opinions
           (opinion_id, entity_id, sprint_id, agent, position, reasoning, evidence, conditions, suggestions, new_ideas, quality_status, submitted_at)
            VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, 'approved', $11)
           ON CONFLICT (entity_id, sprint_id, agent)
           DO UPDATE SET
               position = EXCLUDED.position,
               reasoning = EXCLUDED.reasoning,
               evidence = EXCLUDED.evidence,
               conditions = EXCLUDED.conditions,
               suggestions = EXCLUDED.suggestions,
               new_ideas = EXCLUDED.new_ideas,
               quality_status = 'approved',
               submitted_at = EXCLUDED.submitted_at""",
        opinion_id,
        entity_id,
        sprint_id,
        body.agent,
        body.position.value,
        body.reasoning,
        body.evidence,
        body.conditions,
        body.suggestions,
        body.new_ideas,
        now,
    )

    return {
        "opinion_id": opinion_id,
        "entity_id": entity_id,
        "sprint_id": sprint_id,
        "submitted_at": now.isoformat(),
        "state": "approved",
    }


@app.get(
    "/api/v1/sprints/{sprint_id}/agenda-with-opinions",
    tags=["Agenda Opinions"],
    summary="Get agenda items with all submitted opinions attached",
)
async def get_agenda_with_opinions(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    refs = await fetch(
        """SELECT r.*, e.title, e.plain_english, e.status, e.priority, e.github_issues, e.owner_agent
           FROM standup_entity_references r
           JOIN standup_issue_entities e ON e.entity_id = r.entity_id
           WHERE r.sprint_id = $1
           ORDER BY CASE e.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END""",
        sprint_id,
    )

    entity_map: dict = {}
    for r in refs:
        eid = str(r["entity_id"])
        if eid not in entity_map:
            entity_map[eid] = {
                "entity_id": eid,
                "title": r["title"],
                "plain_english": r["plain_english"],
                "status": r["status"],
                "priority": r["priority"],
                "github_issues": r["github_issues"] or [],
                "owner_agent": r["owner_agent"],
                "has_contradiction": False,
                "contradiction_detected": False,
                "human_comments": [],
                "perspectives": [],
                "opinions": [],
                "suggestions": [],
                "new_ideas": [],
            }
        entity_map[eid]["perspectives"].append(
            {
                "agent": r["agent"],
                "section": r["section"],
                "sentiment": r["sentiment"],
                "text": r["perspective"],
            }
        )

    opinion_rows = await fetch(
        """SELECT * FROM standup_agenda_opinions WHERE sprint_id = $1 ORDER BY submitted_at""",
        sprint_id,
    )

    for row in opinion_rows:
        eid = str(row["entity_id"])
        if eid in entity_map:
            opinion = {
                "opinion_id": str(row["opinion_id"]),
                "entity_id": eid,
                "sprint_id": sprint_id,
                "agent": row["agent"],
                "position": row["position"],
                "reasoning": row["reasoning"],
                "evidence": row["evidence"] or [],
                "conditions": row["conditions"],
                "suggestions": row["suggestions"] or [],
                "new_ideas": row["new_ideas"] or [],
                "submitted_at": row["submitted_at"].isoformat()
                if row.get("submitted_at")
                else None,
            }
            entity_map[eid]["opinions"].append(opinion)
            entity_map[eid]["suggestions"].extend(row["suggestions"] or [])
            entity_map[eid]["new_ideas"].extend(row["new_ideas"] or [])

    positions_by_entity = {}
    for eid, item in entity_map.items():
        positions_by_entity[eid] = {o["position"] for o in item["opinions"]}
        if (
            {"accept", "reject"} <= positions_by_entity[eid]
            or {"accept", "conditional"} <= positions_by_entity[eid]
            or {"reject", "conditional"} <= positions_by_entity[eid]
        ):
            item["contradiction_detected"] = True
            item["has_contradiction"] = True

        sentiments = {p["sentiment"] for p in item["perspectives"]}
        positive_s = {"fixed", "progressing"}
        negative_s = {"broken", "blocked"}
        if sentiments & positive_s and sentiments & negative_s:
            item["contradiction_detected"] = True
            item["has_contradiction"] = True

    return {
        "sprint_id": sprint_id,
        "agenda_items": list(entity_map.values()),
        "total": len(entity_map),
    }


@app.post(
    "/api/v1/sprints/{sprint_id}/agenda",
    tags=["Issue Entities"],
    status_code=201,
    summary="Build meeting agenda from prep reports",
    description="Orchestrator calls this to build the agenda. Extracts entity references from all prep reports for this sprint and links them to entities.",
)
async def build_sprint_agenda(sprint_id: str = Path(..., description="Sprint ID")):
    await _ensure_entity_tables()

    # Check sprint exists (or at least has prep data)
    reports = await fetch(
        "SELECT agent, done, working_on, messages FROM standup_sprint_prep_reports WHERE sprint_id = $1",
        sprint_id,
    )

    # Also check section-based submissions
    if not reports:
        try:
            sections = await fetch(
                "SELECT agent, section, data FROM standup_prep_sections WHERE sprint_id = $1",
                sprint_id,
            )
            if not sections:
                raise HTTPException(404, f"No prep reports found for sprint {sprint_id}")
        except Exception as e:
            if "404" in str(e):
                raise
            # Table may not exist — that's OK, just means no section data either
            raise HTTPException(404, f"No prep reports found for sprint {sprint_id}")

    # Return the built agenda (entities are linked via POST /entities/{id}/references by the orchestrator)
    # This endpoint signals that the agenda-building phase is complete for this sprint
    return await get_sprint_agenda(sprint_id)


# ═════════════════════════════════════════════════════════════════════════════
# STANDUP TOPICS QUEUE — founder / orchestrator injected meeting topics
# ═════════════════════════════════════════════════════════════════════════════


async def _ensure_topics_table():
    """Create topics queue table if it doesn't exist (auto-migration)."""
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_topics_queue (
            id               SERIAL       PRIMARY KEY,
            topic_id         UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            source           TEXT         NOT NULL DEFAULT 'founder'
                                         CHECK (source IN ('founder','orchestrator','agent','auto')),
            source_agent     TEXT,
            priority         TEXT         NOT NULL DEFAULT 'medium'
                                         CHECK (priority IN ('critical','high','medium','low')),
            status           TEXT         NOT NULL DEFAULT 'pending'
                                         CHECK (status IN ('pending','scheduled','discussed','dismissed')),
            related_github_issues TEXT[]  DEFAULT '{}',
            related_entity_id UUID,
            target_sprint_id TEXT,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            discussed_at     TIMESTAMPTZ
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_topics_status ON standup_topics_queue(status)")
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_topics_priority ON standup_topics_queue(priority)"
    )


@app.get(
    "/api/v1/topics",
    tags=["Topics Queue"],
    response_model=PaginatedResponse,
    summary="List standup topics",
    description="List topics for upcoming meetings. Filter by status, source, or priority.",
)
async def list_topics(
    status: Optional[str] = Query(
        None, description="Filter by status: pending, scheduled, discussed, dismissed"
    ),
    source: Optional[str] = Query(
        None, description="Filter by source: founder, orchestrator, agent, auto"
    ),
    priority: Optional[str] = Query(
        None, description="Filter by priority: critical, high, medium, low"
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
):
    await _ensure_topics_table()

    conditions = []
    args = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        args.append(status)
        idx += 1
    if source:
        conditions.append(f"source = ${idx}")
        args.append(source)
        idx += 1
    if priority:
        conditions.append(f"priority = ${idx}")
        args.append(priority)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(f"SELECT COUNT(*) as count FROM standup_topics_queue {where}", *args)
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"""SELECT *, topic_id::text as topic_id, related_entity_id::text as related_entity_id
            FROM standup_topics_queue {where}
            ORDER BY
                CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
                created_at DESC
            LIMIT ${idx} OFFSET ${idx + 1}""",
        *args,
        page_size,
        offset,
    )

    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": offset + page_size < total,
    }


@app.get(
    "/api/v1/topics/pending",
    tags=["Topics Queue"],
    summary="Get pending topics for next meeting",
    description="Returns all pending and scheduled topics, ordered by priority then creation date.",
)
async def get_pending_topics():
    await _ensure_topics_table()

    rows = await fetch(
        """SELECT *, topic_id::text as topic_id, related_entity_id::text as related_entity_id
           FROM standup_topics_queue
           WHERE status IN ('pending', 'scheduled')
           ORDER BY
               CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 END,
               created_at ASC"""
    )
    return {"items": rows, "total": len(rows)}


@app.post(
    "/api/v1/topics",
    tags=["Topics Queue"],
    status_code=201,
    summary="Create standup topic",
    description="Dr. Rozen or the orchestrator adds a topic for an upcoming meeting.",
)
async def create_topic(body: TopicCreate):
    await _ensure_topics_table()

    row = await fetchrow(
        """INSERT INTO standup_topics_queue
           (title, plain_english, source, source_agent, priority, related_github_issues, related_entity_id, target_sprint_id)
           VALUES ($1, $2, $3, $4, $5, $6, $7::uuid, $8)
           RETURNING topic_id::text as topic_id, id""",
        body.title,
        body.plain_english,
        body.source.value,
        body.source_agent,
        body.priority.value,
        body.related_github_issues,
        body.related_entity_id,
        body.target_sprint_id,
    )
    return {"topic_id": row["topic_id"], "id": row["id"], "created": True}


@app.patch(
    "/api/v1/topics/{topic_id}",
    tags=["Topics Queue"],
    summary="Update standup topic",
    description="Update a topic's status, priority, or target sprint.",
)
async def update_topic(
    topic_id: str = Path(..., description="Topic UUID"), body: TopicUpdate = ...
):
    await _ensure_topics_table()

    existing = await fetchrow(
        "SELECT id FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id
    )
    if not existing:
        raise HTTPException(404, f"Topic {topic_id} not found")

    sets = []
    args = []
    idx = 1

    if body.title is not None:
        sets.append(f"title = ${idx}")
        args.append(body.title)
        idx += 1
    if body.plain_english is not None:
        sets.append(f"plain_english = ${idx}")
        args.append(body.plain_english)
        idx += 1
    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "discussed":
            sets.append("discussed_at = NOW()")
    if body.priority is not None:
        sets.append(f"priority = ${idx}")
        args.append(body.priority.value)
        idx += 1
    if body.target_sprint_id is not None:
        sets.append(f"target_sprint_id = ${idx}")
        args.append(body.target_sprint_id)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_topics_queue SET {', '.join(sets)} WHERE topic_id = ${idx}::uuid",
        *args,
        topic_id,
    )
    return {"topic_id": topic_id, "updated": True}


@app.delete(
    "/api/v1/topics/{topic_id}",
    tags=["Topics Queue"],
    summary="Delete standup topic",
    description="Remove a topic from the queue entirely.",
)
async def delete_topic(topic_id: str = Path(..., description="Topic UUID")):
    await _ensure_topics_table()

    existing = await fetchrow(
        "SELECT id FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id
    )
    if not existing:
        raise HTTPException(404, f"Topic {topic_id} not found")

    await execute("DELETE FROM standup_topics_queue WHERE topic_id = $1::uuid", topic_id)
    return {"topic_id": topic_id, "deleted": True}


# ═════════════════════════════════════════════════════════════════════════════
# ORCHESTRATOR INBOX — founder directives to the meeting orchestrator
# ═════════════════════════════════════════════════════════════════════════════

_inbox_table_created = False


async def _ensure_inbox_table():
    """Create orchestrator inbox table if it doesn't exist (auto-migration)."""
    global _inbox_table_created
    if _inbox_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_orchestrator_inbox (
            id                 SERIAL       PRIMARY KEY,
            message_id         UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            from_user          TEXT         NOT NULL DEFAULT 'dr_rozen',
            message            TEXT         NOT NULL,
            priority           TEXT         DEFAULT 'normal' CHECK (priority IN ('urgent','normal','low')),
            status             TEXT         NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','read','actioned','dismissed')),
            actioned_in_sprint TEXT,
            response           TEXT,
            created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            actioned_at        TIMESTAMPTZ
        );
    """)
    _inbox_table_created = True


def _serialize_inbox(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict."""
    return {
        "id": row["id"],
        "message_id": str(row["message_id"]),
        "from_user": row["from_user"],
        "message": row["message"],
        "priority": row["priority"],
        "status": row["status"],
        "actioned_in_sprint": row.get("actioned_in_sprint"),
        "response": row.get("response"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "actioned_at": row["actioned_at"].isoformat() if row.get("actioned_at") else None,
    }


@app.post(
    "/api/v1/orchestrator/inbox",
    tags=["Orchestrator Inbox"],
    status_code=201,
    summary="Send a message to the orchestrator",
    description="Dr. Rozen sends a directive or question that the orchestrator should read before the next meeting.",
)
async def create_inbox_message(body: InboxMessageCreate):
    await _ensure_inbox_table()

    row = await fetchrow(
        """INSERT INTO standup_orchestrator_inbox (from_user, message, priority)
           VALUES ($1, $2, $3)
           RETURNING *""",
        body.from_user,
        body.message,
        body.priority.value,
    )
    return _serialize_inbox(row)


@app.get(
    "/api/v1/orchestrator/inbox",
    tags=["Orchestrator Inbox"],
    summary="List orchestrator inbox messages",
    description="Retrieve messages, optionally filtered by status. Ordered by creation time, newest first.",
)
async def list_inbox_messages(
    status: Optional[str] = Query(
        None, description="Filter by status: pending, read, actioned, dismissed"
    ),
    limit: int = Query(50, ge=1, le=200),
):
    await _ensure_inbox_table()

    if status:
        rows = await fetch(
            "SELECT * FROM standup_orchestrator_inbox WHERE status = $1 ORDER BY created_at DESC LIMIT $2",
            status,
            limit,
        )
    else:
        rows = await fetch(
            "SELECT * FROM standup_orchestrator_inbox ORDER BY created_at DESC LIMIT $1",
            limit,
        )
    return {"items": [_serialize_inbox(r) for r in rows]}


@app.patch(
    "/api/v1/orchestrator/inbox/{message_id}",
    tags=["Orchestrator Inbox"],
    summary="Update an inbox message",
    description="Orchestrator marks a message as read/actioned/dismissed, optionally adds a response.",
)
async def update_inbox_message(
    message_id: str = Path(..., description="Message UUID"),
    body: InboxMessageUpdate = ...,
):
    await _ensure_inbox_table()

    existing = await fetchrow(
        "SELECT id FROM standup_orchestrator_inbox WHERE message_id = $1::uuid",
        message_id,
    )
    if not existing:
        raise HTTPException(404, f"Inbox message {message_id} not found")

    sets = []
    args = []
    idx = 1

    if body.status is not None:
        sets.append(f"status = ${idx}")
        args.append(body.status.value)
        idx += 1
        if body.status.value == "actioned":
            sets.append("actioned_at = NOW()")
    if body.response is not None:
        sets.append(f"response = ${idx}")
        args.append(body.response)
        idx += 1
    if body.actioned_in_sprint is not None:
        sets.append(f"actioned_in_sprint = ${idx}")
        args.append(body.actioned_in_sprint)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_orchestrator_inbox SET {', '.join(sets)} WHERE message_id = ${idx}::uuid",
        *args,
        message_id,
    )

    updated = await fetchrow(
        "SELECT * FROM standup_orchestrator_inbox WHERE message_id = $1::uuid",
        message_id,
    )
    return _serialize_inbox(updated)


# ═════════════════════════════════════════════════════════════════════════════
# STRATEGIC INITIATIVES — CEO/VPR&D meta-backbone above entity layer
# ═════════════════════════════════════════════════════════════════════════════

_initiatives_table_created = False


async def _ensure_initiative_tables():
    """Create strategic initiative tables if they don't exist (auto-migration)."""
    global _initiatives_table_created
    if _initiatives_table_created:
        return
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_strategic_initiatives (
            id               SERIAL       PRIMARY KEY,
            initiative_id    UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            category         TEXT         NOT NULL DEFAULT 'product'
                                         CHECK (category IN ('growth','revenue','product','infrastructure','measurement','competitive')),
            owner_agents     TEXT[]       DEFAULT '{}',
            status           TEXT         NOT NULL DEFAULT 'active'
                                         CHECK (status IN ('active','on_track','at_risk','blocked','completed','deferred')),
            priority         TEXT         NOT NULL DEFAULT 'high'
                                         CHECK (priority IN ('critical','high','medium','low')),
            target_date      DATE,
            target_metric    TEXT,
            current_metric   TEXT,
            the_80_20        TEXT,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            completed_at     TIMESTAMPTZ
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiatives_status ON standup_strategic_initiatives(status)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiatives_category ON standup_strategic_initiatives(category)"
    )

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_initiative_milestones (
            id               SERIAL       PRIMARY KEY,
            milestone_id     UUID         NOT NULL DEFAULT gen_random_uuid() UNIQUE,
            initiative_id    UUID         NOT NULL,
            title            TEXT         NOT NULL,
            plain_english    TEXT         NOT NULL,
            status           TEXT         NOT NULL DEFAULT 'pending'
                                         CHECK (status IN ('pending','in_progress','completed','blocked')),
            target_date      DATE,
            completed_at     TIMESTAMPTZ,
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_milestones_initiative ON standup_initiative_milestones(initiative_id)"
    )

    await execute("""
        CREATE TABLE IF NOT EXISTS standup_initiative_links (
            id               SERIAL       PRIMARY KEY,
            initiative_id    UUID         NOT NULL,
            entity_id        UUID,
            github_issue     TEXT,
            relationship     TEXT         DEFAULT 'contributes'
                                         CHECK (relationship IN ('contributes','blocks','validates','measures')),
            created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_initiative_links ON standup_initiative_links(initiative_id)"
    )
    _initiatives_table_created = True


def _serialize_initiative(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for an initiative."""
    return {
        "id": row["id"],
        "initiative_id": str(row["initiative_id"]),
        "title": row["title"],
        "plain_english": row["plain_english"],
        "category": row["category"],
        "owner_agents": row.get("owner_agents") or [],
        "status": row["status"],
        "priority": row["priority"],
        "target_date": row["target_date"].isoformat() if row.get("target_date") else None,
        "target_metric": row.get("target_metric"),
        "current_metric": row.get("current_metric"),
        "the_80_20": row.get("the_80_20"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "completed_at": row["completed_at"].isoformat() if row.get("completed_at") else None,
    }


def _serialize_milestone(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for a milestone."""
    return {
        "id": row["id"],
        "milestone_id": str(row["milestone_id"]),
        "initiative_id": str(row["initiative_id"]),
        "title": row["title"],
        "plain_english": row["plain_english"],
        "status": row["status"],
        "target_date": row["target_date"].isoformat() if row.get("target_date") else None,
        "completed_at": row["completed_at"].isoformat() if row.get("completed_at") else None,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


def _serialize_link(row: dict) -> dict:
    """Convert asyncpg Record to JSON-safe dict for an initiative link."""
    return {
        "id": row["id"],
        "initiative_id": str(row["initiative_id"]),
        "entity_id": str(row["entity_id"]) if row.get("entity_id") else None,
        "github_issue": row.get("github_issue"),
        "relationship": row["relationship"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }


@app.get(
    "/api/v1/initiatives",