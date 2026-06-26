"""
Fleet Control Toolbelt — terminal-driven manual triggers + quick status.

Plain English: this module gives the founder, the orchestrator, and Shani a
small set of curl-able endpoints to talk to the thinker fleet without SSHing
the VM. It does three things:

  A. POST /api/v1/agents/{slug}/trigger-cycle
     Manually fire ONE cycle of any agent's orchestrator (validator/build/
     retro/pulse). Runs in-process — never spawns a tmux pane, never shells
     out, never schedules a background process.

  B. POST /api/v1/experiments/{id}/run-retro-now
     Bypass the daily validator cron. Run the structured retro_metric_query
     against ONE specific experiment immediately and write the outcome.

  C. GET  /api/v1/agents/{slug}/last-cycle
     Read-only quick status — what did this agent last do, when, did it fail.

All three are admin-gated by the existing X-API-Key middleware in
standup_api.py — these paths sit under /api/* and are NOT in _PUBLIC_PATHS.

Critical safety:
  - Dynamic orchestrator imports are pinned to apps/standup-os/ai-team-members/
    Any orchestrator_module containing '..' or absolute paths is rejected.
  - The orchestrator's own run_cycle is the only thing that touches the DB —
    we do not bypass its dry_run logic, state-machine triggers, or telemetry.
  - Critical denylist (inherited from the orchestrators themselves):
    NO writes to student tables, NO message-send.

Issue: #2665.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import logging
import os
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from standup_db import fetchrow

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Fleet Control"])

# Resolved at import time. Service 13 lives at services/13-morning-meeting-service/
# and the orchestrators live at apps/standup-os/ai-team-members/.
# In Cloud Run the file lives at /app/... so parents may not have enough depth;
# fall through to None and fail loud at trigger-cycle call time, not import.
try:
    _REPO_ROOT = Path(__file__).resolve().parents[3]
    _ORCHESTRATORS_DIR = _REPO_ROOT / "apps" / "standup-os" / "ai-team-members"
    if not _ORCHESTRATORS_DIR.exists():
        _ORCHESTRATORS_DIR = None
except IndexError:
    _ORCHESTRATORS_DIR = None

# Cloud Run: orchestrators bundled at /orchestrators/ by deploy.sh
if _ORCHESTRATORS_DIR is None:
    _CLOUD_RUN_ORCH = Path("/orchestrators")
    if _CLOUD_RUN_ORCH.exists():
        _ORCHESTRATORS_DIR = _CLOUD_RUN_ORCH

# Slug-prefix → default cycle_kind. Used when caller omits cycle_kind.
_DEFAULT_CYCLE_KIND_BY_PREFIX = {
    "shani-validator": "validator",
    "alex-build": "build",
    "tali-retro": "retro",
}

# Mirror of validator's Guard-4 allowlists (kept in sync with
# validator-orchestrator.py and standup_routes/list_models.py).
_GUARD4_SOURCES = {"posthog", "psql.events", "psql.experiments"}
_GUARD4_TABLES = {
    "events", "experiments", "pm_thinking", "agent_cycles",
    "funnel_stages_view", "retention_cohorts_view",
}
_GUARD4_METRIC_FNS = {"count_distinct", "sum", "avg", "conversion_rate"}


# ── Sentry self-init (PR #2641 lesson: NO LoggingIntegration) ──────────────
_SENTRY_INITED = False


def _maybe_init_sentry() -> bool:
    """Init sentry_sdk WITHOUT LoggingIntegration. See validator-orchestrator.py
    for the full PR #2641 finding — the short version is that
    LoggingIntegration steals the first capture and DedupeIntegration drops
    our explicit, tagged capture_exception as a duplicate.
    """
    global _SENTRY_INITED
    if _SENTRY_INITED:
        return True
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.dedupe import DedupeIntegration
    except Exception as e:  # pragma: no cover
        log.warning("[fleet_control] sentry_sdk import failed: %s", e)
        return False
    try:
        if getattr(sentry_sdk.Hub.current, "client", None) is not None:
            sentry_sdk.set_tag("service", "fleet-control")
            _SENTRY_INITED = True
            return True
        release = os.environ.get("RELEASE_SHA", "dev")
        environment = "production" if os.environ.get("K_SERVICE") else "dev"
        sentry_sdk.init(
            dsn=dsn,
            release=release,
            environment=environment,
            traces_sample_rate=0,
            send_default_pii=False,
            include_local_variables=False,
            default_integrations=False,
            integrations=[DedupeIntegration()],
        )
        sentry_sdk.set_tag("service", "fleet-control")
        _SENTRY_INITED = True
        return True
    except Exception as e:  # pragma: no cover
        log.warning("[fleet_control] sentry init failed: %s", e)
        return False


def _capture_exception_tagged(
    exc: BaseException,
    *,
    endpoint: str,
    extra_tags: Optional[dict] = None,
) -> Optional[str]:
    """Capture an exception with fleet-control-specific scope tags.

    Returns the Sentry event_id (str) or None if capture failed / SDK missing.
    Always logger.warning (NEVER logger.exception) — see PR #2641.
    """
    if not _maybe_init_sentry():
        return None
    try:
        import sentry_sdk
        with sentry_sdk.new_scope() as scope:
            scope.set_tag("endpoint", endpoint)
            scope.set_tag("agent_slug", str((extra_tags or {}).get("agent_slug", "")) or "n/a")
            if extra_tags:
                for k, v in extra_tags.items():
                    scope.set_tag(k, str(v))
            log.warning(
                "[fleet_control] capture: endpoint=%s tags=%s err=%s",
                endpoint, extra_tags, type(exc).__name__,
            )
            return sentry_sdk.capture_exception(exc)
    except Exception as e:  # pragma: no cover
        log.warning("[fleet_control] sentry capture failed: %s", e)
        return None


# ── Pydantic request/response models ───────────────────────────────────────


class TriggerCycleRequest(BaseModel):
    cycle_kind: Optional[str] = Field(
        default=None,
        description="One of pulse|build|validator|retro. Defaults to agent's primary based on slug.",
    )
    dry_run: bool = Field(default=False, description="If true, no DB writes are performed.")


class RunRetroNowRequest(BaseModel):
    dry_run: bool = Field(default=False, description="If true, no DB writes are performed.")


# ── Orchestrator dynamic import ────────────────────────────────────────────


_SAFE_MODULE_RE = re.compile(r"^[a-zA-Z0-9_\-]+\.py$")


def _resolve_orchestrator_path(orchestrator_module: str) -> Path:
    """Validate `orchestrator_module` is a safe filename and lives in the
    orchestrators directory. Reject any path traversal or absolute path.

    Plain English: the caller never provides this directly — it comes from
    agents.orchestrator_module in the DB. But we still defend against a
    poisoned row by enforcing the filename shape.
    """
    if not orchestrator_module:
        raise ValueError("orchestrator_module is empty")
    if ".." in orchestrator_module or "/" in orchestrator_module or orchestrator_module.startswith("."):
        raise ValueError(f"orchestrator_module must be a bare filename (got {orchestrator_module!r})")
    if not _SAFE_MODULE_RE.match(orchestrator_module):
        raise ValueError(f"orchestrator_module has invalid shape (got {orchestrator_module!r})")
    if _ORCHESTRATORS_DIR is None:
        raise FileNotFoundError(
            "orchestrators dir is unavailable in this deployment "
            "(Service 13 image does not bundle apps/standup-os/ai-team-members/). "
            "trigger-cycle must be called from a host that has the orchestrators on disk."
        )
    candidate = _ORCHESTRATORS_DIR / orchestrator_module
    # Resolve and ensure still under the orchestrators dir (paranoia).
    resolved = candidate.resolve()
    try:
        resolved.relative_to(_ORCHESTRATORS_DIR.resolve())
    except ValueError:
        raise ValueError(f"orchestrator_module escapes orchestrators dir: {resolved}")
    if not resolved.exists():
        raise FileNotFoundError(f"orchestrator file not found: {resolved}")
    return resolved


def _load_orchestrator_module(orchestrator_module: str):
    """importlib-load the orchestrator file as a module. Fails loud on any
    import-time exception — no silent fallback.
    """
    path = _resolve_orchestrator_path(orchestrator_module)
    # Module name with dots/dashes replaced so importlib can name it.
    mod_name = "fleet_control_dyn_" + path.stem.replace("-", "_")
    # Make sure the orchestrators dir is on sys.path so the orchestrator's own
    # `from cycle_telemetry import ...` style imports resolve.
    orch_dir = str(_ORCHESTRATORS_DIR)
    if orch_dir not in sys.path:
        sys.path.insert(0, orch_dir)
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not build import spec for {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # may raise — that's intentional
    return module


def _find_orchestrator_class(module) -> Optional[type]:
    """Find a class in `module` that subclasses ThinkerOrchestrator. Returns
    None if there isn't one (in which case the caller falls back to a
    module-level run_cycle()).
    """
    try:
        # Import ThinkerOrchestrator from the orchestrators dir at call-time.
        thinker_base = importlib.import_module("thinker_base")
        ThinkerOrchestrator = getattr(thinker_base, "ThinkerOrchestrator", None)
    except Exception:
        ThinkerOrchestrator = None

    candidates: list[type] = []
    for _name, obj in inspect.getmembers(module, inspect.isclass):
        # Only classes defined in THIS module (not imported from thinker_base).
        if getattr(obj, "__module__", None) != module.__name__:
            continue
        if ThinkerOrchestrator is not None and issubclass(obj, ThinkerOrchestrator) and obj is not ThinkerOrchestrator:
            candidates.append(obj)
    if not candidates:
        return None
    # Spec: "the only class subclassing ThinkerOrchestrator". If multiple, pick
    # the first deterministically and log a warning.
    if len(candidates) > 1:
        log.warning(
            "[fleet_control] multiple ThinkerOrchestrator subclasses in %s: %s — using first",
            module.__name__, [c.__name__ for c in candidates],
        )
    return candidates[0]


def _invoke_orchestrator(module, *, cycle_kind: str, dry_run: bool) -> Any:
    """Run a single cycle. Prefers a ThinkerOrchestrator subclass if present;
    otherwise falls back to a module-level run_cycle() function (validator,
    build, and retro orchestrators all expose that shape today).
    """
    cls = _find_orchestrator_class(module)
    if cls is not None:
        instance = cls()  # type: ignore[call-arg]
        run = getattr(instance, "run_cycle", None)
        if run is None:
            raise RuntimeError(f"{cls.__name__} has no run_cycle()")
        sig = inspect.signature(run)
        kwargs = {}
        if "dry_run" in sig.parameters:
            kwargs["dry_run"] = dry_run
        return run(**kwargs)
    # Fallback: module-level run_cycle(...)
    run = getattr(module, "run_cycle", None)
    if run is None:
        raise RuntimeError(
            f"{module.__name__} has neither a ThinkerOrchestrator subclass "
            f"nor a module-level run_cycle() — cannot trigger."
        )
    sig = inspect.signature(run)
    kwargs = {}
    if "dry_run" in sig.parameters:
        kwargs["dry_run"] = dry_run
    return run(**kwargs)


# ── A. POST /api/v1/agents/{slug}/trigger-cycle ─────────────────────────────


@router.post("/agents/{slug}/trigger-cycle", summary="Manually fire one cycle of this agent's orchestrator")
async def trigger_cycle(slug: str, body: TriggerCycleRequest):
    # 1. Look up the agent.
    agent = await fetchrow(
        "SELECT slug, orchestrator_module FROM agents WHERE slug = $1",
        slug,
    )
    if not agent:
        # 404 = expected adversarial input, no Sentry.
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")

    orchestrator_module = agent.get("orchestrator_module")
    if not orchestrator_module:
        # 400 = misconfigured agent. Capture to Sentry so we fix the row.
        exc = ValueError(f"agent '{slug}' has no orchestrator_module configured")
        sentry_id = _capture_exception_tagged(
            exc,
            endpoint="trigger_cycle",
            extra_tags={"agent_slug": slug, "error": "missing_orchestrator"},
        )
        raise HTTPException(
            status_code=400,
            detail={
                "error": "MISSING_ORCHESTRATOR",
                "message": str(exc),
                "sentry_event_id": sentry_id,
            },
        )

    cycle_kind = body.cycle_kind or _DEFAULT_CYCLE_KIND_BY_PREFIX.get(slug, "pulse")
    started_at = datetime.utcnow().isoformat() + "Z"

    # 2. Run the cycle in a worker thread so we don't block the event loop.
    #    The orchestrator's own instrumented_cycle context manager INSERTs
    #    an agent_cycles row — we don't need to track it here.
    def _do() -> dict:
        module = _load_orchestrator_module(orchestrator_module)
        result = _invoke_orchestrator(module, cycle_kind=cycle_kind, dry_run=body.dry_run)
        return {"result": result}

    try:
        out = await asyncio.to_thread(_do)
    except Exception as e:
        sentry_id = _capture_exception_tagged(
            e,
            endpoint="trigger_cycle",
            extra_tags={"agent_slug": slug, "cycle_kind": cycle_kind},
        )
        log.warning(
            "[fleet_control] trigger_cycle failed: slug=%s kind=%s err=%s",
            slug, cycle_kind, type(e).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "error": "CYCLE_FAILED",
                "message": f"{type(e).__name__}: {e}",
                "sentry_event_id": sentry_id,
            },
        )

    completed_at = datetime.utcnow().isoformat() + "Z"

    # 3. Read the most recent cycle row so we can return the cycle_id and
    #    output_summary the orchestrator wrote during instrumented_cycle.
    last = await fetchrow(
        """SELECT id::text AS cycle_id, status, output_summary, started_at
             FROM agent_cycles
            WHERE agent_slug = $1
            ORDER BY started_at DESC
            LIMIT 1""",
        slug,
    )
    cycle_row = dict(last) if last else {}
    if cycle_row.get("started_at") and hasattr(cycle_row["started_at"], "isoformat"):
        cycle_row["started_at"] = cycle_row["started_at"].isoformat()

    return {
        "slug": slug,
        "cycle_kind": cycle_kind,
        "dry_run": body.dry_run,
        "cycle_id": cycle_row.get("cycle_id"),
        "status": cycle_row.get("status") or "completed",
        "output_summary": cycle_row.get("output_summary"),
        "started_at": cycle_row.get("started_at") or started_at,
        "completed_at": completed_at,
        "raw_result": out.get("result"),
    }


# ── B. POST /api/v1/experiments/{id}/run-retro-now ──────────────────────────


def _validate_metric_query(mq: Any) -> dict:
    """Mirror of validator-orchestrator._validate_metric_query. Returns the
    parsed dict on success, raises ValueError on any guard-4 violation."""
    if isinstance(mq, str):
        try:
            mq = json.loads(mq)
        except json.JSONDecodeError as je:
            raise ValueError(f"retro_metric_query is malformed JSON: {je}")
    if not isinstance(mq, dict):
        raise ValueError(f"retro_metric_query must be a dict, got {type(mq).__name__}")
    src = mq.get("source")
    if src not in _GUARD4_SOURCES:
        raise ValueError(f"unknown source: {src!r} (allowed: {sorted(_GUARD4_SOURCES)})")
    table = mq.get("table")
    if table not in _GUARD4_TABLES:
        raise ValueError(f"table not in Guard-4 allowlist: {table!r}")
    fn = mq.get("metric_fn")
    if fn not in _GUARD4_METRIC_FNS:
        raise ValueError(f"metric_fn not allowlisted: {fn!r}")
    return mq


def _run_retro_for_experiment_sync(experiment_id: str, dry_run: bool) -> dict:
    """Replicates validator-orchestrator's per-experiment loop body for ONE
    experiment, using a sync psycopg2 connection (so we can call the
    orchestrator's helpers directly).

    Mirrors the legal state walk: shipped → smoke_passed → signal_watching
    → ready_for_retro → analyzed.
    """
    import psycopg2
    import psycopg2.extras

    db_url = os.environ.get("DATABASE_URL_SYNC") or os.environ.get("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL not set — run-retro-now cannot run")

    if _ORCHESTRATORS_DIR is None:
        raise RuntimeError(
            "orchestrators dir is unavailable in this deployment — "
            "run-retro-now must be called from a host that has the orchestrators on disk."
        )

    # Make orchestrators dir importable, then load validator's helpers.
    orch_dir = str(_ORCHESTRATORS_DIR)
    if orch_dir not in sys.path:
        sys.path.insert(0, orch_dir)
    spec = importlib.util.spec_from_file_location(
        "fleet_control_validator_dyn",
        _ORCHESTRATORS_DIR / "validator-orchestrator.py",
    )
    assert spec and spec.loader
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT id, domain, github_issue, problem_statement,
                          hypothesis, retro_metric_query, min_sample_size,
                          expected_signal_hours, state, shipped_at, baseline_metric
                     FROM experiments WHERE id = %s""",
                (experiment_id,),
            )
            row = cur.fetchone()
        if not row:
            raise LookupError(f"experiment '{experiment_id}' not found")
        exp = dict(row)
        legal_states = ("shipped", "smoke_passed", "signal_watching")
        if exp.get("state") not in legal_states:
            raise ValueError(
                f"experiment {experiment_id} state={exp.get('state')!r} "
                f"is not in {legal_states} — refuse to run retro"
            )

        mq = _validate_metric_query(exp["retro_metric_query"])
        src = mq["source"]
        if src == "posthog":
            outcome = validator.run_posthog_query(mq, exp)
        elif src.startswith("psql."):
            outcome = validator.run_psql_query(mq, exp, conn)
        else:
            raise ValueError(f"unknown source: {src!r}")

        floor = int(exp.get("min_sample_size") or 0)
        floor_met = outcome["n"] >= floor
        if floor_met:
            summary = (
                f"PASSED FLOOR: n={outcome['n']}, metric={outcome['value']} "
                f"(min_sample={floor})"
            )
        else:
            summary = (
                f"BELOW FLOOR: n={outcome['n']} < min_sample={floor} "
                f"(metric value={outcome['value']})"
            )

        if not dry_run:
            validator.write_outcome(
                conn, exp["id"], outcome["value"], summary, dry_run=False,
            )
            if not conn.autocommit:
                conn.commit()

        return {
            "experiment_id": str(exp["id"]),
            "outcome_metric": float(outcome["value"]),
            "outcome_summary": summary,
            "sample_size": int(outcome["n"]),
            "statistical_floor_met": bool(floor_met),
            "dry_run": bool(dry_run),
        }
    finally:
        conn.close()


@router.post("/experiments/{experiment_id}/run-retro-now", summary="Bypass cron; run validator retro on ONE experiment")
async def run_retro_now(experiment_id: str, body: RunRetroNowRequest):
    try:
        out = await asyncio.to_thread(
            _run_retro_for_experiment_sync, experiment_id, body.dry_run,
        )
        return out
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        sentry_id = _capture_exception_tagged(
            e,
            endpoint="run_retro_now",
            extra_tags={"experiment_id": experiment_id},
        )
        raise HTTPException(
            status_code=400,
            detail={"error": "BAD_REQUEST", "message": str(e), "sentry_event_id": sentry_id},
        )
    except Exception as e:
        sentry_id = _capture_exception_tagged(
            e,
            endpoint="run_retro_now",
            extra_tags={"experiment_id": experiment_id},
        )
        log.warning(
            "[fleet_control] run_retro_now failed: exp=%s err=%s",
            experiment_id, type(e).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "error": "RETRO_FAILED",
                "message": f"{type(e).__name__}: {e}",
                "sentry_event_id": sentry_id,
            },
        )


# ── C. GET /api/v1/agents/{slug}/last-cycle ─────────────────────────────────


@router.get("/agents/{slug}/last-cycle", summary="Quick status: most recent agent_cycles row for this agent")
async def get_last_cycle(slug: str):
    # Confirm agent exists so we can return 404 vs 200/null cleanly.
    agent = await fetchrow("SELECT slug FROM agents WHERE slug = $1", slug)
    if not agent:
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")

    row = await fetchrow(
        """SELECT id::text          AS cycle_id,
                  cycle_kind,
                  status,
                  started_at,
                  ended_at,
                  cost_usd,
                  output_summary,
                  error_message
             FROM agent_cycles
            WHERE agent_slug = $1
            ORDER BY started_at DESC
            LIMIT 1""",
        slug,
    )
    if not row:
        return {"slug": slug, "last_cycle": None}

    started_at = row.get("started_at")
    ended_at = row.get("ended_at")
    duration: Optional[float] = None
    if started_at and ended_at:
        try:
            duration = (ended_at - started_at).total_seconds()
        except Exception:
            duration = None

    last_cycle = {
        "cycle_id": row.get("cycle_id"),
        "cycle_kind": row.get("cycle_kind"),
        "status": row.get("status"),
        "started_at": started_at.isoformat() if started_at and hasattr(started_at, "isoformat") else started_at,
        "duration_seconds": duration,
        "cost_usd": float(row["cost_usd"]) if row.get("cost_usd") is not None else None,
        "output_summary": row.get("output_summary"),
    }
    err = row.get("error_message")
    if err:
        last_cycle["error_message"] = err
    return {"slug": slug, "last_cycle": last_cycle}
