"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
    tags=["Prep Reports"],
    summary="List prep reports for a sprint",
)
async def list_sprint_prep_reports(sprint_id: str):
    rows = await fetch(
        "SELECT * FROM standup_sprint_prep_reports WHERE sprint_id = $1 ORDER BY agent", sprint_id
    )
    return {"sprint_id": sprint_id, "items": rows, "total": len(rows)}


@app.get(
    "/api/v1/sprints/{sprint_id}/prep-reports/{agent}",
    tags=["Prep Reports"],
    summary="Get single agent's prep report",
)
async def get_prep_report(sprint_id: str, agent: str):
    row = await fetchrow(
        "SELECT * FROM standup_sprint_prep_reports WHERE sprint_id = $1 AND agent = $2",
        sprint_id,
        agent,
    )
    if not row:
        raise HTTPException(404, f"No prep report for {agent} in sprint {sprint_id}")
    return row


@app.post(
    "/api/v1/sprints/{sprint_id}/prep-reports",
    tags=["Prep Reports"],
    status_code=201,
    summary="Submit a prep report",
    description="Agent submits their structured prep report for a sprint.",
)
async def submit_prep_report(sprint_id: str, report: PrepReportCreate):
    work_completed_json = json.dumps([w.model_dump() for w in report.work_completed])
    priority_issues_json = json.dumps([p.model_dump() for p in report.priority_issues])
    sprint_plan_json = json.dumps([s.model_dump() for s in report.sprint_plan])
    requests_json = json.dumps([r.model_dump() for r in report.requests])

    await execute(
        """INSERT INTO standup_sprint_prep_reports
           (sprint_id, agent, prepared_at, goal_theme,
            goal_alignment_v1, work_completed_v1, priority_issues_v1, blockers, sprint_plan_v1, requests_v1,
            done, working_on, messages,
            confidence, risk_flag, report_version)
           VALUES ($1, $2, NOW(), $3,
                   $4, $5, $6, $7, $8, $9,
                   $5, $8, $9,
                   $10, $11, 1)
           ON CONFLICT (sprint_id, agent) DO UPDATE SET
             prepared_at = NOW(), goal_alignment_v1 = EXCLUDED.goal_alignment_v1,
             work_completed_v1 = EXCLUDED.work_completed_v1, priority_issues_v1 = EXCLUDED.priority_issues_v1,
             blockers = EXCLUDED.blockers, sprint_plan_v1 = EXCLUDED.sprint_plan_v1,
             requests_v1 = EXCLUDED.requests_v1,
             done = EXCLUDED.done, working_on = EXCLUDED.working_on, messages = EXCLUDED.messages,
             confidence = EXCLUDED.confidence, risk_flag = EXCLUDED.risk_flag,
             report_version = EXCLUDED.report_version""",
        sprint_id,
        report.agent,
        "pending",
        report.goal_alignment,
        work_completed_json,
        priority_issues_json,
        json.dumps([b.model_dump() for b in report.blockers]),
        sprint_plan_json,
        requests_json,
        report.confidence,
        report.risk_flag,
    )
    return {"sprint_id": sprint_id, "agent": report.agent, "created": True}


@app.get(
    "/api/v1/prep-reports",
    tags=["Prep Reports"],
    summary="Cross-sprint prep report query",
    description="Search prep reports across all sprints. Filter by agent, date range, blockers.",
)
async def query_prep_reports(
    agent: Optional[str] = None,
    days: int = Query(7, ge=1, le=90, description="Look back N days"),
    has_blockers: Optional[bool] = Query(None, description="Only reports with blockers"),
    min_confidence: Optional[int] = Query(None, ge=0, le=100),
    max_confidence: Optional[int] = Query(None, ge=0, le=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1

    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1
    if has_blockers is True:
        conditions.append("jsonb_array_length(blockers) > 0")
    if min_confidence is not None:
        conditions.append(f"confidence >= ${idx}")
        args.append(min_confidence)
        idx += 1
    if max_confidence is not None:
        conditions.append(f"confidence <= ${idx}")
        args.append(max_confidence)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    offset = (page - 1) * page_size

    total_row = await fetchrow(
        f"SELECT COUNT(*) as count FROM standup_sprint_prep_reports {where}", *args
    )
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_sprint_prep_reports {where} ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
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


# ═════════════════════════════════════════════════════════════════════════════
# BOARD MEMOS
# ═════════════════════════════════════════════════════════════════════════════


@app.get("/api/v1/memos", tags=["Board Memos"], summary="List board memos")
async def list_memos(
    decision: Optional[Decision] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    conditions = []
    args = []
    idx = 1
    if decision:
        conditions.append(f"decision = ${idx}")
        args.append(decision.value)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(f"SELECT COUNT(*) as count FROM standup_board_memos {where}", *args)
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_board_memos {where} ORDER BY created_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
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


@app.post("/api/v1/memos", tags=["Board Memos"], status_code=201, summary="Create board memo")
async def create_memo(memo: MemoCreate):
    await execute(
        """INSERT INTO standup_board_memos (session_id, brief_title, decision, vote_for, vote_against, memo_json, cost_usd, duration_seconds)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
        memo.session_id,
        memo.brief_title,
        memo.decision.value,
        memo.vote_for,
        memo.vote_against,
        json.dumps(memo.memo_json),
        memo.cost_usd,
        memo.duration_seconds,
    )
    return {"session_id": memo.session_id, "created": True}


@app.get("/api/v1/memos/{session_id}", tags=["Board Memos"], summary="Get board memo detail")
async def get_memo(session_id: str):
    row = await fetchrow("SELECT * FROM standup_board_memos WHERE session_id = $1", session_id)
    if not row:
        raise HTTPException(404, f"Memo {session_id} not found")
    return row


# ═════════════════════════════════════════════════════════════════════════════
# SEARCH
# ═════════════════════════════════════════════════════════════════════════════


@app.get(
    "/api/v1/search",
    tags=["Search"],
    response_model=SearchResponse,
    summary="Full-text search across all meeting artifacts",
    description="Searches prep reports (all JSONB fields), sprint goals, and board memos.",
)
async def search(
    q: str = Query(..., min_length=2, description="Search query"),
    type: Optional[str] = Query(None, description="Comma-separated: prep_reports,sprints,memos"),
):
    pattern = f"%{q}%"
    results: list[dict] = []
    search_types = type.split(",") if type else ["prep_reports", "sprints", "memos"]

    if "prep_reports" in search_types:
        rows = await fetch(
            """SELECT id, sprint_id, agent, created_at,
                      COALESCE(goal_alignment_v1, '') || ' ' || work_completed_v1::text || ' ' || blockers::text || ' ' || sprint_plan_v1::text || ' ' || done::text || ' ' || working_on::text || ' ' || messages::text AS content
               FROM standup_sprint_prep_reports
               WHERE COALESCE(goal_alignment_v1, '') ILIKE $1
                  OR work_completed_v1::text ILIKE $1
                  OR blockers::text ILIKE $1
                  OR sprint_plan_v1::text ILIKE $1
                  OR requests_v1::text ILIKE $1
                  OR done::text ILIKE $1
                  OR working_on::text ILIKE $1
                  OR messages::text ILIKE $1
                  OR risk_flag ILIKE $1
               ORDER BY created_at DESC LIMIT 20""",
            pattern,
        )
        for r in rows:
            content = r.get("content", "")
            # Find snippet around match
            lower = content.lower()
            pos = lower.find(q.lower())
            start = max(0, pos - 50)
            end = min(len(content), pos + len(q) + 50)
            snippet = content[start:end].strip()

            results.append(
                {
                    "type": "prep_report",
                    "id": r["id"],
                    "sprint_id": r["sprint_id"],
                    "agent": r["agent"],
                    "snippet": f"...{snippet}...",
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    if "sprints" in search_types:
        rows = await fetch(
            "SELECT id, sprint_id, goal_theme, created_at FROM standup_sprints WHERE goal_theme ILIKE $1 ORDER BY created_at DESC LIMIT 10",
            pattern,
        )
        for r in rows:
            results.append(
                {
                    "type": "sprint",
                    "id": r["id"],
                    "sprint_id": r["sprint_id"],
                    "agent": None,
                    "snippet": r["goal_theme"],
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    if "memos" in search_types:
        rows = await fetch(
            "SELECT id, session_id, brief_title, memo_json::text, created_at FROM standup_board_memos WHERE brief_title ILIKE $1 OR memo_json::text ILIKE $1 ORDER BY created_at DESC LIMIT 10",
            pattern,
        )
        for r in rows:
            results.append(
                {
                    "type": "memo",
                    "id": r["id"],
                    "sprint_id": r["session_id"],
                    "agent": None,
                    "snippet": r["brief_title"],
                    "score": 1.0,
                    "created_at": r["created_at"],
                }
            )

    return {"query": q, "total": len(results), "items": results}


# ═════════════════════════════════════════════════════════════════════════════
# TASKS
# ═════════════════════════════════════════════════════════════════════════════


@app.get(
    "/api/v1/tasks",
    tags=["Tasks"],
    summary="List action items from sprint plans",
    description="Extracts tasks from sprint_plan JSONB across all prep reports.",
)
async def list_tasks(
    agent: Optional[str] = None,
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1

    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, sprint_plan_v1, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at DESC LIMIT ${idx}",
        *args,
        page_size,
    )

    tasks = []
    for r in rows:
        plan = (
            r.get("working_on", [])
            if r.get("report_version", 1) >= 2
            else r.get("sprint_plan_v1", [])
        )
        if isinstance(plan, str):
            plan = json.loads(plan)
        for item in plan:
            tasks.append(
                {
                    "agent": r["agent"],
                    "sprint_id": r["sprint_id"],
                    "item": item.get("item", ""),
                    "github_issue": item.get("github_issue"),
                    "estimated_hours": item.get("estimated_hours", 0),
                    "deliverable": item.get("deliverable", ""),
                    "status": "pending",
                    "committed_at": r["created_at"],
                }
            )

    return {
        "items": tasks,
        "total": len(tasks),
        "page": page,
        "page_size": page_size,
        "has_more": False,
    }


@app.get(
    "/api/v1/tasks/accountability",
    tags=["Tasks"],
    summary="Accountability: committed vs delivered",
    description="Compares what agents committed in sprint plans vs what appeared in next sprint's work_completed.",
)
async def accountability(
    agent: Optional[str] = None,
    days: int = Query(14, ge=1, le=90),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1
    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, sprint_plan_v1, work_completed_v1, done, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY agent, created_at",
        *args,
    )

    # Group by agent
    by_agent: dict[str, list] = {}
    for r in rows:
        by_agent.setdefault(r["agent"], []).append(r)

    results = []
    for ag, reports in by_agent.items():
        total_committed = 0
        total_delivered = 0
        missed = []

        for i, r in enumerate(reports):
            plan = (
                r.get("working_on", [])
                if r.get("report_version", 1) >= 2
                else r.get("sprint_plan_v1", [])
            )
            if isinstance(plan, str):
                plan = json.loads(plan)
            total_committed += len(plan)

            work = (
                r.get("done", [])
                if r.get("report_version", 1) >= 2
                else r.get("work_completed_v1", [])
            )
            if isinstance(work, str):
                work = json.loads(work)
            total_delivered += len(work)

        rate = (total_delivered / total_committed * 100) if total_committed > 0 else 0
        results.append(
            {
                "agent": ag,
                "sprint_id": reports[-1]["sprint_id"] if reports else "",
                "committed_items": total_committed,
                "delivered_items": total_delivered,
                "delivery_rate": round(rate, 1),
                "missed_items": missed,
            }
        )

    return {"items": results}


# ═════════════════════════════════════════════════════════════════════════════
# TRENDS
# ═════════════════════════════════════════════════════════════════════════════


@app.get(
    "/api/v1/trends/confidence",
    tags=["Trends"],
    summary="Agent confidence over time",
    description="Track each agent's confidence score across sprints.",
)
async def confidence_trend(
    agent: Optional[str] = None,
    days: int = Query(14, ge=1, le=90),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1
    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, confidence, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at",
        *args,
    )
    return {
        "items": [
            {
                "agent": r["agent"],
                "sprint_id": r["sprint_id"],
                "confidence": r["confidence"],
                "date": r["created_at"],
            }
            for r in rows
        ]
    }


@app.get("/api/v1/trends/blockers", tags=["Trends"], summary="Recurring blockers across sprints")
async def blocker_trends(days: int = Query(14, ge=1, le=90)):
    rows = await fetch(
        f"SELECT agent, blockers, created_at FROM standup_sprint_prep_reports WHERE created_at > NOW() - INTERVAL '{days} days' AND jsonb_array_length(blockers) > 0 ORDER BY created_at"
    )

    blocker_map: dict[str, dict] = {}
    for r in rows:
        blockers = r.get("blockers", [])
        if isinstance(blockers, str):
            blockers = json.loads(blockers)
        for b in blockers:
            desc = b.get("description", "")[:100]
            key = f"{r['agent']}:{desc}"
            if key not in blocker_map:
                blocker_map[key] = {
                    "description": desc,
                    "agent": r["agent"],
                    "occurrences": 0,
                    "first_seen": r["created_at"],
                    "last_seen": r["created_at"],
                    "resolved": False,
                }
            blocker_map[key]["occurrences"] += 1
            blocker_map[key]["last_seen"] = r["created_at"]

    return {"items": sorted(blocker_map.values(), key=lambda x: x["occurrences"], reverse=True)}


@app.get("/api/v1/trends/velocity", tags=["Trends"], summary="Items completed per sprint per agent")
async def velocity_trend(
    agent: Optional[str] = None,
    days: int = Query(14, ge=1, le=90),
):
    conditions = [f"created_at > NOW() - INTERVAL '{days} days'"]
    args = []
    idx = 1
    if agent:
        conditions.append(f"agent = ${idx}")
        args.append(agent)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}"
    rows = await fetch(
        f"SELECT agent, sprint_id, work_completed_v1, sprint_plan_v1, done, working_on, report_version, created_at FROM standup_sprint_prep_reports {where} ORDER BY created_at",
        *args,
    )

    items = []
    for r in rows:
        work = (
            r.get("done", []) if r.get("report_version", 1) >= 2 else r.get("work_completed_v1", [])
        )
        plan = (
            r.get("working_on", [])
            if r.get("report_version", 1) >= 2
            else r.get("sprint_plan_v1", [])
        )
        if isinstance(work, str):
            work = json.loads(work)
        if isinstance(plan, str):
            plan = json.loads(plan)
        items.append(
            {
                "agent": r["agent"],
                "sprint_id": r["sprint_id"],
                "completed": len(work),
                "planned": len(plan),
                "date": r["created_at"],
            }
        )

    return {"items": items}


# ═════════════════════════════════════════════════════════════════════════════
# AGENTS
# ═════════════════════════════════════════════════════════════════════════════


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
            sprint_id    TEXT,
            created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
            resolved_at  TIMESTAMPTZ
        )
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_status ON standup_issue_entities(status)"
    )
    # Migration: add sprint_id column to existing tables (Phase 2)
    await execute(
        "ALTER TABLE standup_issue_entities ADD COLUMN IF NOT EXISTS sprint_id TEXT"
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