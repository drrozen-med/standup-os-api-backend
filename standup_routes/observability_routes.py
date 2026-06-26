"""
Observability routes (StandupOS Layer 3 — read API surface for Pulse).
QW-2b, Part 2 of #2583. SSOT: docs/SSOTs/standupOS/revised_thinker_team/04_OBSERVABILITY.md.

These endpoints expose the telemetry tables created in QW-2a:
  - GET /api/v1/observability/active-cycles
  - GET /api/v1/observability/recent-failures?hours=24
  - GET /api/v1/observability/stale-heartbeats
  - GET /api/v1/observability/token-burn?hours=24
  - GET /api/v1/observability/experiment-states  (graceful empty if table missing)

Auth: X-API-Key middleware in standup_api.py protects /api/* paths.
The admin app's Pulse page consumes these by way of /api/standup-agents/observability,
which queries the same DB directly today (faster path) — these endpoints exist for
parity with the SSOT and for any external tooling that needs API access.
"""

from fastapi import APIRouter, Query

from standup_db import fetch

router = APIRouter(prefix="/api/v1/observability", tags=["observability"])


@router.get("/active-cycles")
async def active_cycles():
    rows = await fetch(
        """
        SELECT id::text, agent_slug, cycle_kind, started_at, status,
               tokens_in, tokens_out, cost_usd, output_summary
          FROM agent_cycles
         WHERE status = 'running'
         ORDER BY started_at DESC
         LIMIT 50
        """
    )
    return {"items": rows, "count": len(rows)}


@router.get("/recent-failures")
async def recent_failures(hours: int = Query(24, ge=1, le=168)):
    rows = await fetch(
        f"""
        SELECT id::text, agent_slug, cycle_kind, started_at, ended_at,
               error_message, output_summary
          FROM agent_cycles
         WHERE status = 'failed'
           AND started_at > now() - interval '{hours} hours'
         ORDER BY started_at DESC
         LIMIT 100
        """
    )
    return {"items": rows, "count": len(rows), "hours": hours}


@router.get("/stale-heartbeats")
async def stale_heartbeats():
    """Agents whose last heartbeat is older than 2 × cadence_seconds.
    Default cadence 5400s (90min) when NULL."""
    rows = await fetch(
        """
        SELECT a.slug                                       AS agent_slug,
               a.name                                       AS agent_name,
               COALESCE(a.cadence_seconds, 5400)            AS cadence_seconds,
               MAX(h.ts)                                    AS last_ts,
               EXTRACT(EPOCH FROM (now() - MAX(h.ts)))::int AS age_seconds
          FROM agents a
          LEFT JOIN agent_heartbeats h ON h.agent_slug = a.slug
         GROUP BY a.slug, a.name, a.cadence_seconds
        HAVING MAX(h.ts) IS NULL
            OR EXTRACT(EPOCH FROM (now() - MAX(h.ts))) > 2 * COALESCE(a.cadence_seconds, 5400)
         ORDER BY age_seconds DESC NULLS LAST
         LIMIT 50
        """
    )
    return {"items": rows, "count": len(rows)}


@router.get("/token-burn")
async def token_burn(hours: int = Query(24, ge=1, le=168)):
    rows = await fetch(
        f"""
        SELECT agent_slug,
               SUM(COALESCE(cost_usd, 0))::numeric(10,4) AS cost_usd,
               SUM(COALESCE(tokens_in, 0))::bigint        AS tokens_in,
               SUM(COALESCE(tokens_out, 0))::bigint       AS tokens_out,
               COUNT(*)                                  AS cycles
          FROM agent_cycles
         WHERE started_at > now() - interval '{hours} hours'
         GROUP BY agent_slug
         ORDER BY cost_usd DESC NULLS LAST
         LIMIT 50
        """
    )
    return {"items": rows, "count": len(rows), "hours": hours}


@router.get("/experiment-states")
async def experiment_states():
    """Counts of experiments by state. Empty list if experiments table not yet migrated."""
    try:
        rows = await fetch(
            """
            SELECT state, COUNT(*)::int AS n
              FROM experiments
             GROUP BY state
             ORDER BY n DESC
            """
        )
        return {"items": rows, "count": len(rows), "table_missing": False}
    except Exception as e:
        # 'relation "experiments" does not exist' — graceful empty
        return {"items": [], "count": 0, "table_missing": True, "note": str(e)[:200]}
