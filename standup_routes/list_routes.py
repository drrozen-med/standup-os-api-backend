"""
list_routes.py — QW-1 3 Lists infrastructure routes (issue #2582).

Endpoints (all under /api/v1/lists/, auto-protected by the X-API-Key middleware
in standup_api.py — no per-route dependency needed):

  POST   /api/v1/lists/bleeding-points
  GET    /api/v1/lists/bleeding-points
  GET    /api/v1/lists/bleeding-points/{id}
  PATCH  /api/v1/lists/bleeding-points/{id}

  POST   /api/v1/lists/hypotheses
  GET    /api/v1/lists/hypotheses
  GET    /api/v1/lists/hypotheses/{id}
  PATCH  /api/v1/lists/hypotheses/{id}

  POST   /api/v1/lists/experiments
  GET    /api/v1/lists/experiments
  GET    /api/v1/lists/experiments/{id}
  PATCH  /api/v1/lists/experiments/{id}   (drives state-machine trigger)

  POST   /api/v1/lists/metric-alerts
  GET    /api/v1/lists/metric-alerts
"""

from __future__ import annotations

import json
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import ValidationError

from standup_db import fetch, fetchrow, execute, get_db_pool

from ._sentry_capture import capture_route_exception
from .list_models import (
    BleedingPointSubmit, BleedingPointPatch, BleedingPointEntry,
    HypothesisSubmit, HypothesisPatch, HypothesisEntry,
    ExperimentSubmit, ExperimentPatch, ExperimentEntry,
    MetricAlertSubmit, MetricAlertEntry,
)

logger = logging.getLogger("standup.lists")

router = APIRouter(prefix="/api/v1/lists", tags=["3-Lists Infrastructure"])


# ═════════════════════════════════════════════════════════════════════════════
# Lifespan helper — invoked from standup_api.py lifespan().
# Mirrors PR #2488's _ensure_agents_columns() pattern.
# ═════════════════════════════════════════════════════════════════════════════

async def _ensure_lists_tables() -> None:
    """Idempotent CREATE TABLE / INDEX / TRIGGER statements for QW-1 lists.

    Defensive lifespan-time bootstrap so pre-deploy migrations are not strictly
    required (matches the existing pattern for other tables in this service).
    """
    # extension
    await execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    # events — Guard-4 allowlisted table for validator retro queries.
    # Minimal schema matching validator-orchestrator's run_psql_query expectations.
    await execute("""
        CREATE TABLE IF NOT EXISTS events (
          id          BIGSERIAL PRIMARY KEY,
          event       TEXT NOT NULL,
          timestamp   TIMESTAMPTZ NOT NULL DEFAULT now(),
          distinct_id TEXT NOT NULL,
          properties  JSONB DEFAULT '{}'::jsonb
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_events_event_ts ON events(event, timestamp)")
    await execute("CREATE INDEX IF NOT EXISTS idx_events_distinct_id ON events(distinct_id)")

    # experiments
    await execute("""
        CREATE TABLE IF NOT EXISTS experiments (
          id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          domain          TEXT NOT NULL,
          authored_by     TEXT NOT NULL,
          thinking_id     INT,
          github_issue    INT,
          github_pr       INT,
          problem_statement TEXT NOT NULL,
          hypothesis      TEXT,
          variant_logic   TEXT,
          events_to_fire  JSONB NOT NULL DEFAULT '[]'::jsonb,
          retro_metric_query JSONB NOT NULL,
          min_sample_size INT NOT NULL DEFAULT 200,
          expected_signal_hours INT NOT NULL DEFAULT 72,
          state           TEXT NOT NULL DEFAULT 'pending',
          state_changed_at TIMESTAMPTZ DEFAULT now(),
          shipped_at      TIMESTAMPTZ,
          baseline_metric NUMERIC,
          outcome_metric  NUMERIC,
          outcome_summary TEXT,
          created_at      TIMESTAMPTZ DEFAULT now(),
          CONSTRAINT valid_state CHECK (state IN (
            'pending','shipped','smoke_passed','signal_watching','ready_for_retro',
            'analyzed','archived','broken','killed','insufficient_signal'
          )),
          CONSTRAINT valid_domain CHECK (domain IN (
            'pm','funnel','architect','rnd','acquisition'
          ))
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_experiments_state_domain ON experiments(state, domain)")
    await execute("CREATE INDEX IF NOT EXISTS idx_experiments_authored_by ON experiments(authored_by)")
    await execute("CREATE INDEX IF NOT EXISTS idx_experiments_state_changed ON experiments(state_changed_at)")

    # state log
    await execute("""
        CREATE TABLE IF NOT EXISTS experiment_state_log (
          id              BIGSERIAL PRIMARY KEY,
          experiment_id   UUID NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
          from_state      TEXT,
          to_state        TEXT NOT NULL,
          reason          TEXT,
          agent_slug      TEXT NOT NULL,
          ts              TIMESTAMPTZ DEFAULT now()
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_state_log_experiment ON experiment_state_log(experiment_id, ts)")

    # state-machine trigger
    await execute("""
        CREATE OR REPLACE FUNCTION enforce_experiment_state_transitions()
        RETURNS TRIGGER AS $func$
        DECLARE
          legal_transitions JSONB := '{
            "pending": ["shipped","killed"],
            "shipped": ["smoke_passed","broken"],
            "smoke_passed": ["signal_watching"],
            "signal_watching": ["ready_for_retro","insufficient_signal"],
            "ready_for_retro": ["analyzed"],
            "broken": ["killed","shipped"],
            "analyzed": ["archived"],
            "killed": ["archived"],
            "insufficient_signal": ["archived"]
          }'::JSONB;
        BEGIN
          IF OLD.state = NEW.state THEN
            RETURN NEW;
          END IF;
          IF NOT (legal_transitions->OLD.state ? NEW.state) THEN
            RAISE EXCEPTION 'Illegal state transition % -> % on experiment %',
              OLD.state, NEW.state, NEW.id;
          END IF;
          INSERT INTO experiment_state_log (experiment_id, from_state, to_state, agent_slug, ts)
          VALUES (
            NEW.id, OLD.state, NEW.state,
            COALESCE(current_setting('app.current_agent', true), 'unknown'),
            now()
          );
          NEW.state_changed_at := now();
          RETURN NEW;
        END;
        $func$ LANGUAGE plpgsql
    """)
    await execute("DROP TRIGGER IF EXISTS trg_experiments_state ON experiments")
    await execute("""
        CREATE TRIGGER trg_experiments_state
          BEFORE UPDATE OF state ON experiments
          FOR EACH ROW EXECUTE FUNCTION enforce_experiment_state_transitions()
    """)

    # bleeding_points
    await execute("""
        CREATE TABLE IF NOT EXISTS bleeding_points (
          id              BIGSERIAL PRIMARY KEY,
          domain          TEXT NOT NULL,
          detected_by     TEXT NOT NULL,
          detected_at     TIMESTAMPTZ DEFAULT now(),
          metric_name     TEXT,
          metric_baseline NUMERIC,
          metric_current  NUMERIC,
          severity        TEXT NOT NULL,
          description     TEXT NOT NULL,
          status          TEXT DEFAULT 'open',
          addressed_by_experiment UUID REFERENCES experiments(id),
          CONSTRAINT bleeding_severity CHECK (severity IN ('low','medium','high','p0')),
          CONSTRAINT bleeding_status CHECK (status IN ('open','addressed','wont-fix','duplicate'))
        )
    """)
    await execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_bleeding_unique_open
          ON bleeding_points(domain, metric_name)
          WHERE status = 'open'
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_bleeding_domain_status ON bleeding_points(domain, status)")

    # hypotheses
    await execute("""
        CREATE TABLE IF NOT EXISTS hypotheses (
          id BIGSERIAL PRIMARY KEY,
          domain TEXT NOT NULL,
          generated_by TEXT NOT NULL,
          generated_at TIMESTAMPTZ DEFAULT now(),
          bleeding_point_id BIGINT REFERENCES bleeding_points(id),
          hypothesis TEXT NOT NULL,
          expected_lift TEXT,
          evidence TEXT,
          proposed_experiment_type TEXT,
          status TEXT DEFAULT 'proposed',
          picked_by_manager_at TIMESTAMPTZ,
          became_experiment_id UUID REFERENCES experiments(id),
          CONSTRAINT hypothesis_status CHECK (status IN ('proposed','approved','rejected','duplicate')),
          CONSTRAINT hypothesis_type CHECK (
            proposed_experiment_type IS NULL
            OR proposed_experiment_type IN ('feature','funnel','copy')
          )
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_hypotheses_domain_status ON hypotheses(domain, status)")
    await execute("CREATE INDEX IF NOT EXISTS idx_hypotheses_bleeding_point ON hypotheses(bleeding_point_id)")

    # metric_alerts
    await execute("""
        CREATE TABLE IF NOT EXISTS metric_alerts (
          id              BIGSERIAL PRIMARY KEY,
          agent_slug      TEXT NOT NULL,
          ts              TIMESTAMPTZ DEFAULT now(),
          metric_name     TEXT NOT NULL,
          baseline        NUMERIC,
          current         NUMERIC,
          severity        TEXT NOT NULL,
          message         TEXT,
          CONSTRAINT metric_severity CHECK (severity IN ('low','medium','high','p0'))
        )
    """)
    await execute("CREATE INDEX IF NOT EXISTS idx_alerts_recent ON metric_alerts(ts DESC)")


# ═════════════════════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════════════════════

def _row_to_bleeding(r: dict) -> dict:
    out = dict(r)
    if "metric_baseline" in out and out["metric_baseline"] is not None:
        out["metric_baseline"] = float(out["metric_baseline"])
    if "metric_current" in out and out["metric_current"] is not None:
        out["metric_current"] = float(out["metric_current"])
    return out


def _row_to_experiment(r: dict) -> dict:
    out = dict(r)
    for f in ("baseline_metric", "outcome_metric"):
        if out.get(f) is not None:
            out[f] = float(out[f])
    for f in ("events_to_fire", "retro_metric_query"):
        v = out.get(f)
        if isinstance(v, str):
            try:
                out[f] = json.loads(v)
            except Exception:
                pass
    return out


def _row_to_alert(r: dict) -> dict:
    out = dict(r)
    for f in ("baseline", "current"):
        if out.get(f) is not None:
            out[f] = float(out[f])
    return out


# ═════════════════════════════════════════════════════════════════════════════
# bleeding_points endpoints
# ═════════════════════════════════════════════════════════════════════════════

@router.post("/bleeding-points", response_model=BleedingPointEntry, status_code=201)
async def create_bleeding_point(body: BleedingPointSubmit) -> BleedingPointEntry:
    """Insert a bleeding_point. Dedup on (domain, metric_name) when status=open
    via UNIQUE partial index — refresh metric_current via ON CONFLICT."""
    try:
        return await _create_bleeding_point_impl(body)
    except Exception as exc:
        logger.warning("create_bleeding_point exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "lists_bleeding_points",
                "domain": getattr(body, "domain", None) or "unknown",
            },
        )
        raise


async def _create_bleeding_point_impl(body: BleedingPointSubmit) -> BleedingPointEntry:
    sql = """
        INSERT INTO bleeding_points
          (domain, detected_by, metric_name, metric_baseline, metric_current,
           severity, description)
        VALUES ($1,$2,$3,$4,$5,$6,$7)
        ON CONFLICT (domain, metric_name) WHERE status = 'open'
        DO UPDATE SET
            metric_current = EXCLUDED.metric_current,
            metric_baseline = COALESCE(EXCLUDED.metric_baseline, bleeding_points.metric_baseline),
            severity = EXCLUDED.severity,
            description = EXCLUDED.description,
            detected_at = now()
        RETURNING *
    """
    row = await fetchrow(
        sql,
        body.domain, body.detected_by, body.metric_name,
        body.metric_baseline, body.metric_current,
        body.severity, body.description,
    )
    return BleedingPointEntry(**_row_to_bleeding(row))


@router.get("/bleeding-points", response_model=list[BleedingPointEntry])
async def list_bleeding_points(
    domain: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    where, args = [], []
    if domain:
        args.append(domain); where.append(f"domain = ${len(args)}")
    if status:
        args.append(status); where.append(f"status = ${len(args)}")
    if severity:
        args.append(severity); where.append(f"severity = ${len(args)}")
    args.append(limit)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = await fetch(
        f"SELECT * FROM bleeding_points {clause} ORDER BY detected_at DESC LIMIT ${len(args)}",
        *args,
    )
    return [BleedingPointEntry(**_row_to_bleeding(r)) for r in rows]


@router.get("/bleeding-points/{bp_id}", response_model=BleedingPointEntry)
async def get_bleeding_point(bp_id: int = Path(..., ge=1)):
    row = await fetchrow("SELECT * FROM bleeding_points WHERE id = $1", bp_id)
    if not row:
        raise HTTPException(status_code=404, detail="bleeding_point not found")
    return BleedingPointEntry(**_row_to_bleeding(row))


@router.patch("/bleeding-points/{bp_id}", response_model=BleedingPointEntry)
async def patch_bleeding_point(bp_id: int, body: BleedingPointPatch):
    sets, args = [], []
    for field, value in body.model_dump(exclude_unset=True).items():
        args.append(value)
        sets.append(f"{field} = ${len(args)}")
    if not sets:
        raise HTTPException(status_code=400, detail="empty patch")
    args.append(bp_id)
    row = await fetchrow(
        f"UPDATE bleeding_points SET {', '.join(sets)} WHERE id = ${len(args)} RETURNING *",
        *args,
    )
    if not row:
        raise HTTPException(status_code=404, detail="bleeding_point not found")
    return BleedingPointEntry(**_row_to_bleeding(row))


# ═════════════════════════════════════════════════════════════════════════════
# hypotheses endpoints
# ═════════════════════════════════════════════════════════════════════════════

@router.post("/hypotheses", response_model=HypothesisEntry, status_code=201)
async def create_hypothesis(body: HypothesisSubmit) -> HypothesisEntry:
    try:
        return await _create_hypothesis_impl(body)
    except Exception as exc:
        logger.warning("create_hypothesis exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "lists_hypotheses",
                "domain": getattr(body, "domain", None) or "unknown",
            },
        )
        raise


async def _create_hypothesis_impl(body: HypothesisSubmit) -> HypothesisEntry:
    row = await fetchrow(
        """
        INSERT INTO hypotheses
          (domain, generated_by, bleeding_point_id, hypothesis,
           expected_lift, evidence, proposed_experiment_type)
        VALUES ($1,$2,$3,$4,$5,$6,$7)
        RETURNING *
        """,
        body.domain, body.generated_by, body.bleeding_point_id,
        body.hypothesis, body.expected_lift, body.evidence,
        body.proposed_experiment_type,
    )
    return HypothesisEntry(**dict(row))


@router.get("/hypotheses", response_model=list[HypothesisEntry])
async def list_hypotheses(
    domain: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    bleeding_point_id: Optional[int] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    where, args = [], []
    if domain:
        args.append(domain); where.append(f"domain = ${len(args)}")
    if status:
        args.append(status); where.append(f"status = ${len(args)}")
    if bleeding_point_id is not None:
        args.append(bleeding_point_id); where.append(f"bleeding_point_id = ${len(args)}")
    args.append(limit)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = await fetch(
        f"SELECT * FROM hypotheses {clause} ORDER BY generated_at DESC LIMIT ${len(args)}",
        *args,
    )
    return [HypothesisEntry(**dict(r)) for r in rows]


@router.get("/hypotheses/{h_id}", response_model=HypothesisEntry)
async def get_hypothesis(h_id: int = Path(..., ge=1)):
    row = await fetchrow("SELECT * FROM hypotheses WHERE id = $1", h_id)
    if not row:
        raise HTTPException(status_code=404, detail="hypothesis not found")
    return HypothesisEntry(**dict(row))


@router.patch("/hypotheses/{h_id}", response_model=HypothesisEntry)
async def patch_hypothesis(h_id: int, body: HypothesisPatch):
    sets, args = [], []
    for field, value in body.model_dump(exclude_unset=True).items():
        args.append(value)
        sets.append(f"{field} = ${len(args)}")
    if not sets:
        raise HTTPException(status_code=400, detail="empty patch")
    args.append(h_id)
    row = await fetchrow(
        f"UPDATE hypotheses SET {', '.join(sets)} WHERE id = ${len(args)} RETURNING *",
        *args,
    )
    if not row:
        raise HTTPException(status_code=404, detail="hypothesis not found")
    return HypothesisEntry(**dict(row))


# ═════════════════════════════════════════════════════════════════════════════
# experiments endpoints (PATCH state drives the trigger)
# ═════════════════════════════════════════════════════════════════════════════

@router.post("/experiments", response_model=ExperimentEntry, status_code=201)
async def create_experiment(body: ExperimentSubmit) -> ExperimentEntry:
    try:
        return await _create_experiment_impl(body)
    except Exception as exc:
        logger.warning("create_experiment exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "lists_experiments",
                "domain": getattr(body, "domain", None) or "unknown",
            },
        )
        raise


async def _create_experiment_impl(body: ExperimentSubmit) -> ExperimentEntry:
    row = await fetchrow(
        """
        INSERT INTO experiments
          (domain, authored_by, thinking_id, github_issue, github_pr,
           problem_statement, hypothesis, variant_logic, events_to_fire,
           retro_metric_query, min_sample_size, expected_signal_hours)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,$11,$12)
        RETURNING *
        """,
        body.domain, body.authored_by, body.thinking_id,
        body.github_issue, body.github_pr,
        body.problem_statement, body.hypothesis, body.variant_logic,
        json.dumps(body.events_to_fire),
        body.retro_metric_query.model_dump_json(),
        body.min_sample_size, body.expected_signal_hours,
    )
    return ExperimentEntry(**_row_to_experiment(row))


@router.get("/experiments", response_model=list[ExperimentEntry])
async def list_experiments(
    domain: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    authored_by: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    where, args = [], []
    if domain:
        args.append(domain); where.append(f"domain = ${len(args)}")
    if state:
        args.append(state); where.append(f"state = ${len(args)}")
    if authored_by:
        args.append(authored_by); where.append(f"authored_by = ${len(args)}")
    args.append(limit)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = await fetch(
        f"SELECT * FROM experiments {clause} ORDER BY created_at DESC LIMIT ${len(args)}",
        *args,
    )
    return [ExperimentEntry(**_row_to_experiment(r)) for r in rows]


@router.get("/experiments/{exp_id}", response_model=ExperimentEntry)
async def get_experiment(exp_id: UUID):
    row = await fetchrow("SELECT * FROM experiments WHERE id = $1", exp_id)
    if not row:
        raise HTTPException(status_code=404, detail="experiment not found")
    return ExperimentEntry(**_row_to_experiment(row))


@router.patch("/experiments/{exp_id}", response_model=ExperimentEntry)
async def patch_experiment(exp_id: UUID, body: ExperimentPatch):
    """PATCH triggers state machine when `state` changes.
    Pass `agent_slug` to identify the actor in experiment_state_log; the
    trigger reads it from the `app.current_agent` GUC for the same connection.
    """
    data = body.model_dump(exclude_unset=True)
    agent_slug = data.pop("agent_slug", None) or "unknown"
    # `reason` isn't a column — drop it (state_log captures via trigger; we
    # let the orchestrator log reasons separately if needed).
    data.pop("reason", None)

    if not data:
        raise HTTPException(status_code=400, detail="empty patch")

    sets, args = [], []
    for field, value in data.items():
        args.append(value)
        sets.append(f"{field} = ${len(args)}")
    args.append(exp_id)

    pool = await get_db_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # SET LOCAL only inside a txn — exposes the agent slug to the trigger.
            await conn.execute("SELECT set_config('app.current_agent', $1, true)", agent_slug)
            try:
                row = await conn.fetchrow(
                    f"UPDATE experiments SET {', '.join(sets)} WHERE id = ${len(args)} RETURNING *",
                    *args,
                )
            except Exception as e:
                msg = str(e)
                if "Illegal state transition" in msg:
                    raise HTTPException(status_code=409, detail=msg)
                raise
    if not row:
        raise HTTPException(status_code=404, detail="experiment not found")
    return ExperimentEntry(**_row_to_experiment(dict(row)))


# ═════════════════════════════════════════════════════════════════════════════
# metric_alerts endpoints
# ═════════════════════════════════════════════════════════════════════════════

@router.post("/metric-alerts", response_model=MetricAlertEntry, status_code=201)
async def create_metric_alert(body: MetricAlertSubmit) -> MetricAlertEntry:
    try:
        return await _create_metric_alert_impl(body)
    except Exception as exc:
        logger.warning("create_metric_alert exception: %r", exc)
        capture_route_exception(
            exc,
            tags={
                "endpoint": "lists_metric_alerts",
                "agent_slug": getattr(body, "agent_slug", None) or "unknown",
            },
        )
        raise


async def _create_metric_alert_impl(body: MetricAlertSubmit) -> MetricAlertEntry:
    row = await fetchrow(
        """
        INSERT INTO metric_alerts
          (agent_slug, metric_name, baseline, current, severity, message)
        VALUES ($1,$2,$3,$4,$5,$6) RETURNING *
        """,
        body.agent_slug, body.metric_name, body.baseline, body.current,
        body.severity, body.message,
    )
    return MetricAlertEntry(**_row_to_alert(row))


@router.get("/metric-alerts", response_model=list[MetricAlertEntry])
async def list_metric_alerts(
    agent_slug: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    where, args = [], []
    if agent_slug:
        args.append(agent_slug); where.append(f"agent_slug = ${len(args)}")
    if severity:
        args.append(severity); where.append(f"severity = ${len(args)}")
    args.append(limit)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = await fetch(
        f"SELECT * FROM metric_alerts {clause} ORDER BY ts DESC LIMIT ${len(args)}",
        *args,
    )
    return [MetricAlertEntry(**_row_to_alert(r)) for r in rows]
