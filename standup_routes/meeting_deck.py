"""StandupOS Routes — V1 Meeting Deck (router pattern)."""
from fastapi import APIRouter, HTTPException, Path, Query
from standup_db import fetch, fetchrow, execute
from datetime import datetime
from uuid import uuid4
import json
from standup_models import (
    MeetingDeckCreate, MeetingDeckResponse, MeetingItemResponse,
    MeetingDeckDetailResponse, DecisionSubmit, SlideSpec, SlideSpecOption,
    MeetingItemOption, PrepItemCreate,
)

router = APIRouter()

_meeting_table_initialized = False

async def _ensure_meeting_columns():
    global _meeting_table_initialized
    if _meeting_table_initialized:
        return
    try:
        await execute("""
            ALTER TABLE standup_issue_entities
            ADD COLUMN IF NOT EXISTS meeting_id TEXT,
            ADD COLUMN IF NOT EXISTS slide_spec JSONB,
            ADD COLUMN IF NOT EXISTS decision TEXT CHECK (decision IN ('approve','defer','reject')),
            ADD COLUMN IF NOT EXISTS decision_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS decided_by TEXT,
            ADD COLUMN IF NOT EXISTS agent_position TEXT,
            ADD COLUMN IF NOT EXISTS why_now TEXT,
            ADD COLUMN IF NOT EXISTS item_options JSONB DEFAULT '[]',
            ADD COLUMN IF NOT EXISTS blocked_issues INT[] DEFAULT '{}'
        """)
    except Exception:
        pass
    try:
        await execute("""
            CREATE TABLE IF NOT EXISTS standup_meeting_sessions (
                meeting_id   TEXT PRIMARY KEY,
                title       TEXT NOT NULL,
                sprint_id   TEXT,
                scheduled_at TIMESTAMPTZ,
                status      TEXT NOT NULL DEFAULT 'prep'
                              CHECK (status IN ('prep','active','complete')),
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
    except Exception:
        pass
    _meeting_table_initialized = True


async def _generate_slide_spec(
    github_issue_title: str, github_issue_body: str, plain_english: str,
    agent_position: str, why_now: str, options: list[dict], initiative: str | None,
) -> SlideSpec:
    try:
        from shared.handlers.llm.gemini_provider import GeminiProvider
        options_str = "\n".join(
            f"- {o['label']} (effort: {o['effort']}, risk: {o['risk']}"
            + (" \u2190 RECOMMENDED" if o.get("recommended") else "") + ")"
            for o in options
        ) if options else "(none provided)"
        prompt = f"""You are a presentation designer for a startup founder decision meeting.
Generate a slide_spec JSON for this agenda item.
ISSUE TITLE: {github_issue_title}
ISSUE BODY EXCERPT: {github_issue_body[:500] if github_issue_body else '(no description)'}
AGENT POSITION: {agent_position}
WHY NOW: {why_now}
OPTIONS: {options_str}
INITIATIVE: {initiative or 'General'}
Choose slide type: "decision" (needs approval, show options), "status" (progress, metric+trend),
"comparison" (tradeoff table), "timeline" (multi-step phases), "simple" (FYI).
Respond ONLY with valid JSON: {{"type":"...","headline":"...","tldr":"...","options":[{{"label":"...","effort":"...","risk":"...","recommended":true|false}}],"bottom_line":"...","metric":"...","trend":"...","next_step":"..."}}"""
        provider = GeminiProvider()
        response = await provider.generate(prompt, system="You are a JSON-only response generator.")
        text = response.text.strip()
        if text.startswith("```"):
            parts = text.split("```")
            text = parts[1] if len(parts) > 1 else parts[0]
            if text.startswith("json"):
                text = text[4:]
        data = json.loads(text.strip())
        return SlideSpec(
            type=data.get("type", "simple"),
            headline=data.get("headline", github_issue_title[:80]),
            tldr=data.get("tldr"),
            options=[SlideSpecOption(label=o.get("label",""), effort=o.get("effort"),
                risk=o.get("risk"), recommended=o.get("recommended", False))
                for o in data.get("options", [])],
            bottom_line=data.get("bottom_line"),
            metric=data.get("metric"), trend=data.get("trend"),
            next_step=data.get("next_step"),
        )
    except Exception:
        return SlideSpec(
            type="decision" if options else "simple",
            headline=github_issue_title[:80],
            tldr=plain_english,
            options=[SlideSpecOption(label=o.get("label",""), effort=o.get("effort",""),
                risk=o.get("risk",""), recommended=o.get("recommended", False))
                for o in options] if options else [],
            bottom_line=f"Position: {agent_position}",
        )


@router.get("/api/v1/meetings", tags=["Meeting Deck"], summary="List meeting sessions")
async def list_meetings(
    status: str = Query(None),
    sprint_id: str = Query(None),
    limit: int = Query(20, ge=1, le=100)
):
    await _ensure_meeting_columns()
    conditions = []
    args = []
    if status:
        args.append(status)
        conditions.append(f"status = ${len(args)}")
    if sprint_id:
        args.append(sprint_id)
        conditions.append(f"sprint_id = ${len(args)}")
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    args.append(limit)
    rows = await fetch(
        f"""SELECT m.*,
            (SELECT COUNT(*) FROM standup_issue_entities WHERE meeting_id = m.meeting_id) AS items_count,
            (SELECT COUNT(*) FROM standup_issue_entities WHERE meeting_id = m.meeting_id AND decision IS NOT NULL) AS decided_count
            FROM standup_meeting_sessions m {where}
            ORDER BY m.created_at DESC LIMIT ${len(args)}""",
        *args,
    )
    return {"meetings": rows, "total": len(rows)}


@router.post("/api/v1/meetings", tags=["Meeting Deck"], status_code=201, summary="Create meeting")
async def create_meeting(body: MeetingDeckCreate):
    await _ensure_meeting_columns()
    meeting_id = f"meeting-{uuid4()}"
    now = datetime.utcnow()
    await execute(
        """INSERT INTO standup_meeting_sessions (meeting_id,title,sprint_id,scheduled_at,status,created_at)
           VALUES ($1,$2,$3,$4,'prep',$5)""",
        meeting_id, body.title, body.sprint_id, body.scheduled_at, now,
    )
    return MeetingDeckResponse(meeting_id=meeting_id, title=body.title, sprint_id=body.sprint_id,
        scheduled_at=body.scheduled_at, status="prep", created_at=now, items_count=0, decided_count=0)


@router.get("/api/v1/meetings/{meeting_id}", tags=["Meeting Deck"], summary="Get meeting deck")
async def get_meeting_deck(meeting_id: str = Path(...)):
    await _ensure_meeting_columns()
    meeting = await fetchrow("SELECT * FROM standup_meeting_sessions WHERE meeting_id = $1", meeting_id)
    if not meeting:
        raise HTTPException(404, f"Meeting {meeting_id} not found")
    items = await fetch(
        "SELECT * FROM standup_issue_entities WHERE meeting_id = $1 ORDER BY created_at ASC", meeting_id)
    responses = []
    for idx, item in enumerate(items):
        gh_issue = item.get("github_issues", ["#0"])[0] if item.get("github_issues") else "#0"
        gh_num = int(str(gh_issue).lstrip("#")) if isinstance(gh_issue, str) else 0
        opts = [MeetingItemOption(label=o.get("label",""), effort=o.get("effort",""),
            risk=o.get("risk",""), recommended=o.get("recommended", False))
            for o in (item.get("item_options") or [])]
        ss = None
        if item.get("slide_spec"):
            d = item["slide_spec"]
            ss = SlideSpec(type=d.get("type","simple"), headline=d.get("headline",""), tldr=d.get("tldr"),
                options=[SlideSpecOption(label=o.get("label",""), effort=o.get("effort"),
                    risk=o.get("risk"), recommended=o.get("recommended",False))
                    for o in d.get("options",[])],
                bottom_line=d.get("bottom_line"), metric=d.get("metric"),
                trend=d.get("trend"), next_step=d.get("next_step"))
        responses.append(MeetingItemResponse(
            item_id=str(item["entity_id"]), meeting_id=item.get("meeting_id") or "",
            github_issue=gh_num, github_issue_url=f"https://github.com/drrozen-med/${STANDUP_OS_ROOT}/issues/{gh_num}",
            github_issue_title=item.get("title"),
            github_issue_labels=item.get("labels") or [],
            github_issue_state=None,
            github_issue_body_excerpt=item.get("plain_english"),
            initiative=item.get("initiative"),
            plain_english=item.get("plain_english",""),
            agent_position=item.get("agent_position","neutral"),
            why_now=item.get("why_now",""),
            options=opts, needs_founder=bool(item.get("needs_founder")),
            blocked_issues=item.get("blocked_issues") or [],
            slide_spec=ss, decision=item.get("decision"),
            decision_at=item.get("decision_at"), decided_by=item.get("decided_by"),
            created_at=item.get("created_at", datetime.utcnow()), item_index=idx,
        ))
    now = meeting.get("created_at", datetime.utcnow())
    return MeetingDeckDetailResponse(meeting_id=meeting["meeting_id"], title=meeting["title"],
        sprint_id=meeting.get("sprint_id"), status=meeting["status"], created_at=now,
        items=responses, total=len(responses),
        decided=sum(1 for r in responses if r.decision is not None))


@router.post("/api/v1/meetings/{meeting_id}/items", tags=["Meeting Deck"], status_code=201,
    summary="File a structured prep item")
async def submit_prep_item(meeting_id: str = Path(...), body: PrepItemCreate = ...):
    await _ensure_meeting_columns()
    m = await fetchrow("SELECT meeting_id FROM standup_meeting_sessions WHERE meeting_id = $1", meeting_id)
    if not m:
        raise HTTPException(404, f"Meeting {meeting_id} not found")
    gh_title = f"Issue #{body.github_issue}"
    gh_body = ""
    try:
        import subprocess, os
        api_key = os.getenv("GH_TOKEN", "")
        if api_key:
            result = subprocess.run(
                ["gh","api",f"repos/drrozen-med/${STANDUP_OS_ROOT}/issues/{body.github_issue}",
                 "-q",".title,.body"],
                capture_output=True, text=True, timeout=5,
                env={**os.environ, "GH_TOKEN": api_key})
            if result.returncode == 0:
                lines = result.stdout.strip().split("\n", 1)
                gh_title = lines[0] or gh_title
                gh_body = lines[1][:300] if len(lines) > 1 else ""
    except Exception:
        pass
    item_id = str(uuid4())
    now = datetime.utcnow()
    await execute(
        """INSERT INTO standup_issue_entities
           (entity_id,title,plain_english,github_issues,owner_agent,priority,
            meeting_id,agent_position,why_now,item_options,blocked_issues,needs_founder,created_at)
           VALUES ($1::uuid,$2,$3,$4,'shani','medium',$5,$6,$7,$8,$9,$10,$11)
           ON CONFLICT DO NOTHING""",
        item_id, gh_title, body.plain_english, [f"#{body.github_issue}"],
        meeting_id, body.agent_position, body.why_now,
        [{"label":o.label,"effort":o.effort,"risk":o.risk,"recommended":o.recommended}
         for o in body.options],
        body.blocked_issues, body.needs_founder, now,
    )
    return {"item_id": item_id, "meeting_id": meeting_id, "github_issue": body.github_issue, "created": True}


@router.post("/api/v1/meetings/{meeting_id}/generate-slides", tags=["Meeting Deck"],
    summary="Generate slide_spec for all un-slided items")
async def generate_meeting_slides(meeting_id: str = Path(...)):
    await _ensure_meeting_columns()
    items = await fetch(
        "SELECT * FROM standup_issue_entities WHERE meeting_id = $1 AND slide_spec IS NULL ORDER BY created_at ASC",
        meeting_id)
    updated = 0
    for item in items:
        gh_num = 0
        try:
            gh_num = int(str(item["github_issues"][0]).lstrip("#")) if item.get("github_issues") else 0
        except Exception:
            pass
        slide_spec = await _generate_slide_spec(
            github_issue_title=item.get("title",""),
            github_issue_body=item.get("plain_english",""),
            plain_english=item.get("plain_english",""),
            agent_position=item.get("agent_position","neutral"),
            why_now=item.get("why_now",""),
            options=item.get("item_options") or [],
            initiative=item.get("initiative"),
        )
        await execute(
            "UPDATE standup_issue_entities SET slide_spec = $1 WHERE entity_id = $2::uuid",
            slide_spec.model_dump(mode="json"), str(item["entity_id"]))
        updated += 1
    return {"meeting_id": meeting_id, "slides_generated": updated}


@router.post("/api/v1/meetings/{meeting_id}/decide/{item_id}", tags=["Meeting Deck"],
    summary="Submit founder decision")
async def submit_decision(meeting_id: str = Path(...), item_id: str = Path(...), body: DecisionSubmit = ...):
    await _ensure_meeting_columns()
    valid = {"approve", "defer", "reject"}
    if body.decision not in valid:
        raise HTTPException(400, f"decision must be one of: {', '.join(valid)}")
    now = datetime.utcnow()
    result = await execute(
        """UPDATE standup_issue_entities SET decision=$1,decision_at=$2,decided_by=$3
           WHERE entity_id=$4::uuid AND meeting_id=$5""",
        body.decision, now, body.decided_by, item_id, meeting_id)
    if "UPDATE 0" in str(result):
        raise HTTPException(404, f"Item {item_id} not found in meeting {meeting_id}")
    return {"item_id": item_id, "decision": body.decision, "decided_by": body.decided_by,
            "decision_at": now.isoformat()}


@router.get("/api/v1/meetings/{meeting_id}/item/{item_id}/context", tags=["Meeting Deck"],
    summary="Get full context JSON for a meeting item")
async def get_item_context(meeting_id: str = Path(...), item_id: str = Path(...)):
    await _ensure_meeting_columns()
    item = await fetchrow(
        "SELECT * FROM standup_issue_entities WHERE entity_id=$1::uuid AND meeting_id=$2", item_id, meeting_id)
    if not item:
        raise HTTPException(404, f"Item {item_id} not found in meeting {meeting_id}")
    gh_num = 0
    try:
        gh_num = int(str(item["github_issues"][0]).lstrip("#")) if item.get("github_issues") else 0
    except Exception:
        pass
    items = await fetch(
        "SELECT entity_id FROM standup_issue_entities WHERE meeting_id=$1 ORDER BY created_at ASC", meeting_id)
    item_index = next((i for i, r in enumerate(items) if str(r["entity_id"])==item_id), 0)
    return {
        "meeting_id": meeting_id, "item_index": item_index,
        "github_issue": {"number": gh_num, "title": item.get("title"), "state": "open",
            "labels": item.get("labels") or [],
            "url": f"https://github.com/drrozen-med/${STANDUP_OS_ROOT}/issues/{gh_num}",
            "body_excerpt": (item.get("plain_english") or "")[:300]},
        "initiative": {"id": item.get("initiative",""), "title": item.get("initiative","")},
        "slide_spec": item.get("slide_spec"),
        "prep": {"agent": item.get("owner_agent","shani"),
            "position": item.get("agent_position","neutral"),
            "plain_english": item.get("plain_english"),
            "options": item.get("item_options") or [],
            "why_now": item.get("why_now"),
            "blocked_issues": item.get("blocked_issues") or []},
        "decision": item.get("decision"),
        "timestamp": (item.get("decision_at") or datetime.utcnow()).isoformat(),
    }
