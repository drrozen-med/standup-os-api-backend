"""
Morning Meeting Service - Main FastAPI Application
==================================================

Autonomous morning meeting orchestration with specialist consultants.
Manages meeting scheduling, execution, action item extraction, and approval workflows.

Integration:
- Mattermost (chat platform)
- PostgreSQL (state persistence)
- Claude API (specialist consultants)
- GitHub/Plane (action item routing)

Author: Morning Meeting Team
Version: 1.0.0
"""

from contextlib import asynccontextmanager
from typing import Optional
import os
import structlog

from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware

from autonomous.integration import create_meeting_scheduler
from dependencies import state_store, websocket_client, meeting_scheduler, meeting_executor
import dependencies
from models import HealthResponse

# Routers
from routes.dashboard import router as dashboard_router
from routes.meetings import router as meetings_router
from routes.scheduling import router as scheduling_router
from routes.action_items import router as action_items_router

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()

# =============================================================================
# Configuration
# =============================================================================

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/morning_meeting"
)
SERVICE_NAME = "morning-meeting-service"
SERVICE_VERSION = "1.0.0"
SERVICE_PORT = int(os.getenv("PORT", 8005))


# =============================================================================
# Lifespan Management
# =============================================================================


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage service lifespan and initialize components"""
    from state.db import StateStore

    logger.info(
        "Starting Morning Meeting Service",
        service=SERVICE_NAME,
        version=SERVICE_VERSION,
        port=SERVICE_PORT,
    )

    try:
        dependencies.state_store = StateStore(DATABASE_URL)
        await dependencies.state_store.initialize()
        logger.info("State store initialized", database_url=DATABASE_URL[:30] + "...")

        # FIXME: WebSocket client disabled — class expects 'url'/'bot_token',
        # code was passing 'mattermost_url'/'token'. Needs argument fix before re-enabling.
        logger.warning("Mattermost WebSocket client disabled — fix argument mismatch first")

        executor, scheduler = await create_meeting_scheduler()
        dependencies.meeting_executor = executor
        dependencies.meeting_scheduler = scheduler
        logger.info("Meeting executor + scheduler initialized")
        await scheduler.start()
        logger.info("Meeting scheduler started")

    except Exception as e:
        logger.error("Failed to initialize service", error=str(e))
        raise

    yield

    logger.info("Shutting down Morning Meeting Service")

    if dependencies.meeting_executor:
        await dependencies.meeting_executor.message_router.disconnect()
    if dependencies.meeting_scheduler:
        await dependencies.meeting_scheduler.stop()
        logger.info("Meeting scheduler stopped")

    if dependencies.websocket_client:
        await dependencies.websocket_client.disconnect()

    if dependencies.state_store:
        await dependencies.state_store.close()
        logger.info("State store closed")


# =============================================================================
# FastAPI Application
# =============================================================================

app = FastAPI(
    title="Morning Meeting Service",
    description="Autonomous morning meeting orchestration with specialist consultants",
    version=SERVICE_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount route modules
app.include_router(dashboard_router)
app.include_router(meetings_router)
app.include_router(scheduling_router)
app.include_router(action_items_router)


# =============================================================================
# Health Check
# =============================================================================


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """Health check endpoint"""
    db_connected = False
    if dependencies.state_store:
        try:
            await dependencies.state_store._fetch_with_retry("SELECT 1", fetch_one=True)
            db_connected = True
        except Exception as e:
            logger.warning("Database health check failed", error=str(e))

    return HealthResponse(
        ok=db_connected,
        database_connected=db_connected,
        mattermost_connected=bool(dependencies.websocket_client),
        scheduler_running=bool(dependencies.meeting_scheduler),
    )


# =============================================================================
# Main Entry Point
# =============================================================================

if __name__ == "__main__":
    import uvicorn

    logger.info("Starting Morning Meeting Service directly", port=SERVICE_PORT)
    uvicorn.run(app, host="0.0.0.0", port=SERVICE_PORT)
