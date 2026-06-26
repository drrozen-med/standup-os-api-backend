"""StandupOS Routes — auto-generated from standup_api.py."""
# Routes are registered on the `app` instance from standup_api
from standup_api import app
@app.get("/health", tags=["Health"])
async def health():
    """Service health check."""
    try:
        row = await fetchrow("SELECT 1 as ok")
        return {
            "status": "healthy",
            "db": "connected",
            "service": "standup-os-meeting-api",
            "version": "2.0.0",
        }
    except Exception as e:
        return {"status": "unhealthy", "db": str(e)}


@app.get("/api/v1/status", tags=["Health"])
async def status():
    """Detailed service status with DB stats."""
    sprints = await fetchrow("SELECT COUNT(*) as count FROM standup_sprints")
    reports = await fetchrow("SELECT COUNT(*) as count FROM standup_sprint_prep_reports")
    memos = await fetchrow("SELECT COUNT(*) as count FROM standup_board_memos")
    return {
        "service": "standup-os-meeting-api",
        "version": "2.0.0",
        "db": "connected",
        "counts": {
            "sprints": sprints["count"] if sprints else 0,
            "prep_reports": reports["count"] if reports else 0,
            "board_memos": memos["count"] if memos else 0,
        },
    }


# ═════════════════════════════════════════════════════════════════════════════
# SPRINTS
# ═════════════════════════════════════════════════════════════════════════════


@app.get(
    "/api/v1/sprints",