"""
StandupOS Meeting API — FastAPI Routes
=======================================

Full CRUD + search + trends for sprint meetings, prep reports, board memos, and tasks.
Swagger docs auto-generated at /docs.

Tables: standup_sprints, standup_sprint_prep_reports, standup_board_memos
SSOT: docs/SSOTs/STANDUP_OS_SSOT.md

This file is the entry point. Route logic is split into standup_routes/*.py.
Quality Gate: 300 LOC per file (pre-commit hook in scripts/pre-commit).
"""

import asyncio
import os
import logging
from contextlib import asynccontextmanager
from typing import Optional

import asyncpg
from fastapi import FastAPI, HTTPException, Query, Path, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Sentry — initialize as early as possible so import-time errors are captured.
# (Plain English: this turns on the error reporter that pings Dr. Rozen's
# Sentry dashboard whenever the service explodes.)
from sentry_init import init_sentry  # noqa: E402

init_sentry()

from standup_models import (
    SprintCreate, SprintResponse, SprintUpdate, PrepReportCreate,
    PrepReportResponse, MemoCreate, MemoResponse, SearchResult, SearchResponse,
    TaskResponse, AccountabilityResponse, ConfidenceTrend, BlockerTrend,
    AgentStatus, PaginatedResponse, MeetingMode, Decision,
    DoneSectionSubmit, WorkingOnSectionSubmit, MessagesSectionSubmit,
    DomainAssessmentSectionSubmit, SectionResponse, SectionStatus, AgentSectionStatus,
    PrepStatusResponse, EntityCreate, EntityUpdate, EntityReferenceCreate,
    EntityCommentCreate, AgendaItem, AgendaOpinionCreate, AgendaOpinionResponse,
    AgendaItemWithOpinions, QualityGateRequest, QualityGateResponse,
    QualityGateDecision, BulkResolveRequest, TopicCreate, TopicUpdate,
    TopicResponse, InboxMessageCreate, InboxMessageUpdate, InboxMessageResponse,
    InitiativeCreate, InitiativeUpdate, MilestoneCreate, MilestoneUpdate,
    InitiativeLinkCreate, ProtocolEntry,
)
from standup_responses import (
    PrepAuditResponse, SectionAuditStatus, AgentPrepReadiness, SprintReadinessResponse,
)
from standup_db import pool, DATABASE_URL, ASYNC_DB_URL

# ── Route imports ─────────────────────────────────────────────────────────────
from standup_routes.sprints import router as sprints_router
from standup_routes.memos_search_tasks import router as mst_router
from standup_routes.trends_agents import router as ta_router
from standup_routes.section_prep import router as section_prep_router
from standup_routes.section_prep2 import router as section_prep2_router
from standup_routes.entities import router as entities_router
from standup_routes.entities2 import router as entities2_router
from standup_routes.topics_inbox import router as topics_inbox_router
from standup_routes.initiatives import router as initiatives_router
from standup_routes.initiatives2 import router as initiatives2_router
from standup_routes.initiative_signals import router as initiative_signals_router
from standup_routes.protocol_observations import router as po_router
from standup_routes.scheduler_decisions import router as sd_router
from standup_routes.attendance import router as attendance_router
from standup_routes.github_webhook import router as github_webhook_router
from standup_routes.founder_queue import router as founder_queue_router
from standup_routes.live_stream import router as live_stream_router
from standup_routes.pm_routes import router as pm_router
from standup_routes.briefing_routes import router as briefing_router
from standup_routes.fleet_registry import router as fleet_registry_router
from standup_routes.fleet_control import router as fleet_control_router  # #2665 — toolbelt
from standup_routes.fleet_db_access import router as fleet_db_access_router  # #1718
from standup_routes.relay import router as relay_router  # #1473 async thinking-gate relay
from standup_routes.indydevdan import router as indydevdan_router  # noqa: E402
from standup_routes.meeting_deck import router as meeting_deck_router
from standup_routes.goals_12h import router as goals_12h_router  # 12h executive loop
from standup_routes.observability_routes import router as observability_router  # QW-2b #2583
from standup_routes.list_routes import router as list_routes_router  # QW-1 #2582 — 3 lists infra
from standup_routes.digest_routes import router as digest_router  # QW-5 #2586 — daily founder digest
from standup_routes.health_routes import router as health_router  # #2659 — sentry health smoke endpoint
from standup_routes.webhook_routes import (  # #2634 — GH PR-merge → experiments.shipped_at
    router as webhook_routes_router,
    PUBLIC_PATH as WEBHOOK_PR_MERGE_PATH,
)

# ── Scheduler state ───────────────────────────────────────────────────────────
scheduler_started = False

# API KEY AUTHENTICATION MIDDLEWARE
# ═════════════════════════════════════════════════════════════════════════════

_auth_logger = logging.getLogger("standup_api.auth")

# Paths that do NOT require API key authentication
_PUBLIC_PATHS = frozenset({
    "/", "/health", "/docs", "/redoc", "/openapi.json",
    WEBHOOK_PR_MERGE_PATH,  # #2634 — auth via GitHub HMAC, not API key
})


async def api_key_auth_middleware(request: Request, call_next):
    """
    Service-to-service API key authentication.

    - /health, /docs, /redoc, /openapi.json, / → open (health checks + swagger)
    - All /api/* routes → require X-API-Key header matching STANDUP_API_KEY env var
    - If STANDUP_API_KEY is not set, auth is skipped (dev convenience)
    """
    path = request.url.path.rstrip("/") or "/"

    # Allow public paths through without auth
    if path in _PUBLIC_PATHS:
        return await call_next(request)

    # Only protect /api/* paths
    if not path.startswith("/api/"):
        return await call_next(request)

    expected_key = os.getenv("STANDUP_API_KEY", "")

    # Skip auth in dev if no key configured
    if not expected_key:
        return await call_next(request)

    provided_key = request.headers.get("x-api-key", "")

    if not provided_key:
        _auth_logger.warning("Missing API key for %s %s", request.method, path)
        return JSONResponse(
            status_code=401,
            content={"error": "UNAUTHORIZED", "message": "Missing API key. Set X-API-Key header."},
        )

    if provided_key != expected_key:
        _auth_logger.warning("Invalid API key for %s %s", request.method, path)
        return JSONResponse(
            status_code=401,
            content={"error": "UNAUTHORIZED", "message": "Invalid API key."},
        )

    return await call_next(request)


# ═════════════════════════════════════════════════════════════════════════════
# DATABASE
# ═════════════════════════════════════════════════════════════════════════════

# ── Lifespan ──────────────────────────────────────────────────────────────────
async def _ensure_scheduled_meetings_table():
    from standup_db import execute
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_scheduled_meetings (
            id              SERIAL PRIMARY KEY,
            meeting_id      TEXT UNIQUE NOT NULL,
            cron_expression TEXT,
            scheduled_time TIMESTAMPTZ,
            participants   TEXT[] NOT NULL DEFAULT '{}',
            specialists     TEXT[] NOT NULL DEFAULT '{}',
            meeting_config JSONB NOT NULL DEFAULT '{}',
            status         TEXT NOT NULL DEFAULT 'scheduled',
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

async def _ensure_decisions_table():
    from standup_db import execute
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_decisions (
            id                  SERIAL PRIMARY KEY,
            meeting_id          TEXT NOT NULL,
            decision_topic      TEXT NOT NULL,
            decision_text       TEXT NOT NULL,
            participants        TEXT[] NOT NULL DEFAULT '{}',
            github_issue_url   TEXT,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    await execute("""
        CREATE TABLE IF NOT EXISTS standup_action_items (
            id                  SERIAL PRIMARY KEY,
            meeting_id          TEXT NOT NULL,
            description         TEXT NOT NULL,
            owner               TEXT NOT NULL,
            due_date            DATE,
            github_issue_url    TEXT,
            status              TEXT NOT NULL DEFAULT 'open',
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

async def _ensure_entity_tables():
    from standup_db import execute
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
    """)
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_entity ON standup_entity_references(entity_id)"
    )
    await execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_refs_sprint ON standup_entity_references(sprint_id)"
    )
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool, scheduler_started
    import standup_db

    # Use DATABASE_URL secret (injected via Cloud Run)
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL environment variable not set")

    # Convert to asyncpg URL (postgres://)
    async_db_url = db_url.replace("postgresql://", "postgres://").replace(
        "postgresql+asyncpg://", "postgres://"
    )

    # Initialize the module-level pool in standup_db with retry
    _pool_ref = None
    for attempt in range(3):
        try:
            _pool_ref = await asyncio.wait_for(
                asyncpg.create_pool(async_db_url, min_size=2, max_size=10),
                timeout=15.0
            )
            break
        except Exception as e:
            if attempt == 2:
                raise RuntimeError(f"DB pool init failed after 3 attempts: {e}")
            await asyncio.sleep(2 ** attempt)
    standup_db.pool = _pool_ref

    try:
        await __import__("prep_audit")._ensure_audit_table()
    except Exception:
        pass
    try:
        await _ensure_scheduled_meetings_table()
        scheduler_started = True
    except Exception:
        scheduler_started = False
    try:
        await _ensure_decisions_table()
    except Exception:
        pass
    try:
        await _ensure_entity_tables()
    except Exception:
        pass
    try:
        from standup_routes.fleet_registry import _ensure_agents_columns
        await _ensure_agents_columns()
    except Exception as e:
        log = __import__("logging").getLogger(__name__)
        log.warning(f"[lifespan] _ensure_agents_columns failed (non-fatal): {e}")
    try:
        # QW-1 #2582 — 3 lists infrastructure (bleeding_points, hypotheses,
        # experiments, metric_alerts + state-machine trigger).
        from standup_routes.list_routes import _ensure_lists_tables
        await _ensure_lists_tables()
    except Exception as e:
        log = __import__("logging").getLogger(__name__)
        log.warning(f"[lifespan] _ensure_lists_tables failed (non-fatal): {e}")
    yield
    if _pool_ref:
        await _pool_ref.close()


# ── FastAPI app ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="StandupOS Meeting API",
    description="""
## StandupOS — AI Team Meeting Intelligence

Full CRUD + search across all meeting artifacts:
- **Sprints** — Productivity sprint records with prep reports
- **Prep Reports** — Structured agent reports (work done, blockers, plans, confidence)
- **Board Memos** — Strategic decision documents from board discussions
- **Tasks** — Action items extracted from sprint plans
- **Trends** — Agent confidence, blocker patterns, velocity over time
- **Search** — Full-text search across all artifacts

### Architecture
```
run-meeting.ts (orchestrator) → PostgreSQL ← this API → clients
```

### SSOT
`docs/SSOTs/STANDUP_OS_SSOT.md`
    """,
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOWED_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.middleware("http")(api_key_auth_middleware)

# ── Register routers ──────────────────────────────────────────────────────────
app.include_router(sprints_router)
app.include_router(mst_router)
app.include_router(ta_router)
app.include_router(section_prep_router)
app.include_router(section_prep2_router)
app.include_router(entities_router)
app.include_router(entities2_router)
app.include_router(topics_inbox_router)
app.include_router(initiatives_router)
app.include_router(initiatives2_router)
app.include_router(initiative_signals_router)
app.include_router(po_router)
app.include_router(sd_router)
app.include_router(attendance_router)
app.include_router(github_webhook_router)
app.include_router(founder_queue_router)
app.include_router(live_stream_router)
app.include_router(pm_router)
app.include_router(briefing_router)
app.include_router(fleet_registry_router)
app.include_router(fleet_db_access_router)  # #1718
app.include_router(relay_router)  # #1473 async thinking-gate relay
app.include_router(indydevdan_router)  # #1448 Phase 3
app.include_router(meeting_deck_router)
app.include_router(goals_12h_router)  # 12h executive loop
app.include_router(observability_router)  # QW-2b #2583 Pulse observability
app.include_router(list_routes_router)  # QW-1 #2582 — 3 lists infra
app.include_router(digest_router)  # QW-5 #2586 — daily founder digest
app.include_router(health_router)  # #2659 — /api/__sentry_health smoke endpoint
app.include_router(webhook_routes_router)  # #2634 — GH PR-merge → experiments.shipped_at
app.include_router(fleet_control_router)  # #2665 — terminal-driven fleet control toolbelt


# ── Sentry roundtrip test endpoint (TDD-Sentry-roundtrip) ─────────────────────
# POST /api/__sentry_test  body={"test_run_id": "...", "extra": {...}?}
# Sets test_run_id as a Sentry tag and raises RuntimeError so the FastAPI
# integration captures it. Gated on STANDUP_API_KEY via the existing middleware.
# (Plain English: we deliberately crash this endpoint with a unique label so
# the test on the other end can prove the error actually arrived in Sentry.)
@app.post("/api/__sentry_test", include_in_schema=False)
async def __sentry_test(request: Request):
    body = await request.json()
    test_run_id = body.get("test_run_id")
    extra = body.get("extra") or {}
    if not test_run_id:
        raise HTTPException(status_code=400, detail="test_run_id required")
    try:
        import sentry_sdk
    except Exception:
        raise HTTPException(status_code=500, detail="sentry_sdk not installed")
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("test_run_id", test_run_id)
        scope.set_tag("sentry_test", "true")
        for k, v in extra.items():
            scope.set_extra(k, v)
        # Raise inside the scope so the captured event carries our tags.
        raise RuntimeError(f"sentry test {test_run_id}")


# ── Run ───────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8005)))
