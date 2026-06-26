"""
Fleet DB Access Telemetry API — Agent Database Access Monitoring
================================================================
Issue: #1718

Endpoints for viewing and analyzing agent database access telemetry.

Endpoints:
  GET /api/v1/registry/agents/{slug}/db-access         — per-agent query history
  GET /api/v1/registry/agents/{slug}/db-sessions        — per-agent DB sessions
  GET /api/v1/registry/db-access/summary                — fleet-wide aggregate stats
  GET /api/v1/registry/db-access/high-risk              — mutations on high-risk tables
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from standup_db import fetch, fetchrow

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/registry", tags=["Fleet DB Access"])


# ── Per-Agent Endpoints ───────────────────────────────────────────────────────

@router.get("/agents/{agent_slug}/db-access", summary="DB query history for an agent")
async def agent_db_access(
    agent_slug: str,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    query_type: Optional[str] = Query(None, description="Filter: SELECT, INSERT, UPDATE, DELETE"),
    status: Optional[str] = Query(None, description="Filter: success, error"),
    since_hours: int = Query(24, ge=1, le=720, description="Lookback window in hours"),
):
    """
    Returns recent database queries executed by a specific agent.
    Ordered by timestamp DESC, paginated.
    """
    conditions = ["agent_slug = $1", "timestamp > NOW() - INTERVAL '1 hour' * $" + str(3)]
    params = [agent_slug, since_hours]
    idx = 4

    if query_type:
        conditions.append(f"query_type = ${idx}")
        params.append(query_type)
        idx += 1
    if status:
        conditions.append(f"status = ${idx}")
        params.append(status)
        idx += 1

    where = " AND ".join(conditions)
    params.extend([limit, offset])

    rows = await fetch(
        f"""
        SELECT
            id,
            agent_slug,
            timestamp,
            execution_time_ms,
            query_type,
            query_template,
            table_names,
            row_count,
            status,
            error_message,
            github_issue_id,
            task_description,
            connection_source,
            metadata
        FROM agent_database_access
        WHERE {where}
        ORDER BY timestamp DESC
        LIMIT ${idx} OFFSET ${idx + 1}
        """,
        *params
    )

    # Count total
    total_rows = await fetchrow(
        f"SELECT COUNT(*) as count FROM agent_database_access WHERE {where}",
        *params[:idx - 2]  # strip limit/offset
    )

    return {
        "agent_slug": agent_slug,
        "since_hours": since_hours,
        "total": total_rows["count"] if total_rows else 0,
        "returned": len(rows),
        "queries": rows,
    }


@router.get("/agents/{agent_slug}/db-sessions", summary="DB sessions for an agent")
async def agent_db_sessions(
    agent_slug: str,
    limit: int = Query(20, ge=1, le=200),
    since_hours: int = Query(72, ge=1, le=720),
):
    """
    Returns aggregate DB session stats per agent work session.
    """
    rows = await fetch(
        """
        SELECT
            id,
            agent_slug,
            started_at,
            ended_at,
            query_count,
            mutation_count,
            total_rows_affected,
            total_queries_time_ms,
            error_count,
            outcome,
            connection_source,
            metadata
        FROM agent_database_sessions
        WHERE agent_slug = $1
          AND started_at > NOW() - INTERVAL '1 hour' * $2
        ORDER BY started_at DESC
        LIMIT $3
        """,
        agent_slug, since_hours, limit
    )
    return {"agent_slug": agent_slug, "sessions": rows}


# ── Fleet-Wide Endpoints ──────────────────────────────────────────────────────

@router.get("/db-access/summary", summary="Fleet-wide DB access aggregate")
async def db_access_summary(
    since_hours: int = Query(24, ge=1, le=720),
    limit_agents: int = Query(20, ge=1, le=50, description="Top N agents by query count"),
):
    """
    Returns fleet-wide DB access aggregates:
    - Per-agent query counts by type (SELECT vs mutations)
    - Error rates
    - Average execution times
    - Top accessed tables
    """
    # Per-agent breakdown
    agent_stats = await fetch(
        """
        SELECT
            agent_slug,
            COUNT(*) AS total_queries,
            COUNT(*) FILTER (WHERE query_type = 'SELECT') AS select_count,
            COUNT(*) FILTER (WHERE query_type IN ('INSERT','UPDATE','DELETE')) AS mutation_count,
            COUNT(*) FILTER (WHERE status = 'error') AS error_count,
            ROUND(AVG(execution_time_ms)) AS avg_execution_ms,
            MAX(execution_time_ms) AS max_execution_ms,
            SUM(row_count) AS total_rows
        FROM agent_database_access
        WHERE timestamp > NOW() - INTERVAL '1 hour' * $1
        GROUP BY agent_slug
        ORDER BY total_queries DESC
        LIMIT $2
        """,
        since_hours, limit_agents
    )

    # Top accessed tables
    top_tables = await fetch(
        """
        SELECT
            unnest(table_names) AS table_name,
            COUNT(*) AS query_count,
            COUNT(*) FILTER (WHERE query_type IN ('INSERT','UPDATE','DELETE')) AS mutation_count
        FROM agent_database_access
        WHERE timestamp > NOW() - INTERVAL '1 hour' * $1
          AND table_names IS NOT NULL
        GROUP BY table_name
        ORDER BY query_count DESC
        LIMIT 20
        """,
        since_hours
    )

    # High-risk table mutations
    high_risk_mutations = await fetch(
        """
        SELECT
            agent_slug,
            query_type,
            table_names,
            github_issue_id,
            timestamp,
            row_count
        FROM agent_database_access
        WHERE timestamp > NOW() - INTERVAL '1 hour' * $1
          AND query_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'ALTER', 'DROP')
          AND table_names && ARRAY[
                'agents', 'standup_issue_entities', 'ca_people_intelligence',
                'ca_processing_queue', 'ca_wave_log', 'ca_messenger_nudges'
            ]::TEXT[]
        ORDER BY timestamp DESC
        LIMIT 50
        """,
        since_hours
    )

    # Session-level aggregates
    session_stats = await fetch(
        """
        SELECT
            COUNT(*) AS total_db_sessions,
            COUNT(*) FILTER (WHERE outcome = 'completed') AS completed,
            COUNT(*) FILTER (WHERE outcome = 'failed') AS failed,
            COUNT(*) FILTER (WHERE outcome = 'interrupted') AS interrupted,
            SUM(query_count) AS total_queries,
            SUM(mutation_count) AS total_mutations,
            SUM(error_count) AS total_errors
        FROM agent_database_sessions
        WHERE started_at > NOW() - INTERVAL '1 hour' * $1
        """,
        since_hours
    )

    return {
        "since_hours": since_hours,
        "agent_stats": agent_stats,
        "top_tables": top_tables,
        "high_risk_mutations": high_risk_mutations,
        "session_summary": session_stats[0] if session_stats else {},
    }


@router.get("/db-access/high-risk", summary="High-risk table mutations")
async def db_access_high_risk(
    since_hours: int = Query(24, ge=1, le=720),
    limit: int = Query(100, ge=1, le=500),
):
    """
    Returns all mutations (INSERT/UPDATE/DELETE) on high-risk tables.
    High-risk: agents, standup_issue_entities, ca_people_intelligence,
               ca_processing_queue, ca_wave_log, ca_messenger_nudges
    """
    rows = await fetch(
        """
        SELECT
            a.id,
            a.agent_slug,
            a.timestamp,
            a.query_type,
            a.table_names,
            a.row_count,
            a.status,
            a.error_message,
            a.github_issue_id,
            a.task_description,
            s.outcome AS db_session_outcome,
            s.mutation_count AS session_mutation_count,
            s.total_queries_time_ms AS session_total_time_ms
        FROM agent_database_access a
        LEFT JOIN agent_database_sessions s ON s.id = a.db_session_id
        WHERE a.timestamp > NOW() - INTERVAL '1 hour' * $1
          AND a.query_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'ALTER', 'DROP')
          AND a.table_names && ARRAY[
                'agents', 'standup_issue_entities', 'ca_people_intelligence',
                'ca_processing_queue', 'ca_wave_log', 'ca_messenger_nudges'
            ]::TEXT[]
        ORDER BY a.timestamp DESC
        LIMIT $2
        """,
        since_hours, limit
    )
    return {
        "since_hours": since_hours,
        "count": len(rows),
        "mutations": rows,
    }
