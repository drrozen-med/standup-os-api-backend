"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
    tags=["Sprints"],
    response_model=PaginatedResponse,
    summary="List sprints",
    description="List all sprints with optional filters. Returns newest first.",
)
async def list_sprints(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    mode: Optional[MeetingMode] = None,
    facilitator: Optional[str] = None,
    agent: Optional[str] = Query(None, description="Filter sprints where this agent participated"),
    date_from: Optional[str] = Query(None, description="ISO date: 2026-03-25"),
    date_to: Optional[str] = Query(None, description="ISO date: 2026-03-26"),
):
    conditions = []
    args = []
    idx = 1

    if mode:
        conditions.append(f"mode = ${idx}")
        args.append(mode.value)
        idx += 1
    if facilitator:
        conditions.append(f"facilitator = ${idx}")
        args.append(facilitator)
        idx += 1
    if agent:
        conditions.append(f"${idx} = ANY(agents)")
        args.append(agent)
        idx += 1
    if date_from:
        conditions.append(f"started_at >= ${idx}::timestamptz")
        args.append(date_from)
        idx += 1
    if date_to:
        conditions.append(f"started_at < ${idx}::timestamptz")
        args.append(date_to)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (page - 1) * page_size

    total_row = await fetchrow(f"SELECT COUNT(*) as count FROM standup_sprints {where}", *args)
    total = total_row["count"] if total_row else 0

    rows = await fetch(
        f"SELECT * FROM standup_sprints {where} ORDER BY started_at DESC LIMIT ${idx} OFFSET ${idx + 1}",
        *args,
        page_size,
        offset,
    )

    items = []
    for r in rows:
        r["duration_minutes"] = (
            round((r["completed_at"] - r["started_at"]).total_seconds() / 60, 1)
            if r.get("completed_at") and r.get("started_at")
            else None
        )
        items.append(r)

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": offset + page_size < total,
    }


@app.post(
    "/api/v1/sprints",
    tags=["Sprints"],
    response_model=dict,
    status_code=201,
    summary="Create sprint",
    description="Record a new sprint meeting.",
)
async def create_sprint(sprint: SprintCreate):
    await execute(
        """INSERT INTO standup_sprints (sprint_id, mode, goal_theme, facilitator, started_at, agents)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        sprint.sprint_id,
        sprint.mode.value,
        sprint.goal_theme,
        sprint.facilitator,
        sprint.started_at,
        sprint.agents,
    )
    return {"sprint_id": sprint.sprint_id, "created": True}


@app.get(
    "/api/v1/sprints/{sprint_id}",
    tags=["Sprints"],
    response_model=dict,
    summary="Get sprint detail",
    description="Full sprint with embedded prep reports.",
)
async def get_sprint(sprint_id: str = Path(..., description="Sprint ID")):
    sprint = await fetchrow("SELECT * FROM standup_sprints WHERE sprint_id = $1", sprint_id)
    if not sprint:
        raise HTTPException(404, f"Sprint {sprint_id} not found")

    reports = await fetch(
        "SELECT * FROM standup_sprint_prep_reports WHERE sprint_id = $1 ORDER BY agent", sprint_id
    )

    # Also check section-based submissions (v2 flow)
    # If no legacy prep reports exist, build them from standup_prep_sections
    if not reports:
        try:
            sections = await fetch(
                "SELECT agent, section, data, submitted_at FROM standup_prep_sections WHERE sprint_id = $1 ORDER BY agent, section",
                sprint_id,
            )
            if sections:
                # Group sections by agent
                agent_sections: dict = {}
                for s in sections:
                    agent = s["agent"]
                    if agent not in agent_sections:
                        agent_sections[agent] = {
                            "agent": agent,
                            "sprint_id": sprint_id,
                            "prepared_at": s["submitted_at"],
                        }
                    sec_name = s["section"]
                    sec_data = s["data"]
                    if isinstance(sec_data, str):
                        sec_data = json.loads(sec_data)
                    agent_sections[agent][sec_name] = sec_data
                    # Use latest submitted_at
                    if s["submitted_at"] and (
                        not agent_sections[agent].get("prepared_at")
                        or s["submitted_at"] > agent_sections[agent]["prepared_at"]
                    ):
                        agent_sections[agent]["prepared_at"] = s["submitted_at"]

                reports = list(agent_sections.values())
                # Add synthetic fields for FE compatibility
                for r in reports:
                    r.setdefault("id", hash(f"{sprint_id}-{r['agent']}") % 2**31)
                    r.setdefault("confidence", 70)
                    r.setdefault("report_version", 2)
        except Exception:
            pass  # Table may not exist yet

    sprint["duration_minutes"] = (
        round((sprint["completed_at"] - sprint["started_at"]).total_seconds() / 60, 1)
        if sprint.get("completed_at") and sprint.get("started_at")
        else None
    )
    sprint["prep_reports"] = reports
    return sprint


@app.patch(
    "/api/v1/sprints/{sprint_id}",
    tags=["Sprints"],
    response_model=dict,
    summary="Update sprint",
    description="Update sprint completion, blockers, voice summary URL.",
)
async def update_sprint(sprint_id: str, update: SprintUpdate):
    sprint = await fetchrow("SELECT id FROM standup_sprints WHERE sprint_id = $1", sprint_id)
    if not sprint:
        raise HTTPException(404, f"Sprint {sprint_id} not found")

    sets = []
    args = []
    idx = 1
    if update.completed_at:
        sets.append(f"completed_at = ${idx}")
        args.append(update.completed_at)
        idx += 1
    if update.resolved_blockers is not None:
        sets.append(f"resolved_blockers = ${idx}")
        args.append(update.resolved_blockers)
        idx += 1
    if update.unresolved_blockers is not None:
        sets.append(f"unresolved_blockers = ${idx}")
        args.append(update.unresolved_blockers)
        idx += 1
    if update.voice_summary_url:
        sets.append(f"voice_summary_url = ${idx}")
        args.append(update.voice_summary_url)
        idx += 1

    if not sets:
        return {"updated": False, "reason": "No fields to update"}

    await execute(
        f"UPDATE standup_sprints SET {', '.join(sets)} WHERE sprint_id = ${idx}", *args, sprint_id
    )
    return {"sprint_id": sprint_id, "updated": True}


# ═════════════════════════════════════════════════════════════════════════════
# PREP REPORTS
# ═════════════════════════════════════════════════════════════════════════════


@app.get(
    "/api/v1/sprints/{sprint_id}/prep-reports",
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

