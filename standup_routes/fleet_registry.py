"""
Fleet Registry API — CRUD for the `agents` table.

Endpoints:
  GET    /api/v1/registry/agents          — list (filterable by class, status, active)
  GET    /api/v1/registry/agents/{slug}   — single agent detail
  POST   /api/v1/registry/agents           — register new agent
  POST   /api/v1/registry/agents/upsert   — upsert (bootstrap-safe)
  PATCH  /api/v1/registry/agents/{slug}    — update fields
  DELETE /api/v1/registry/agents/{slug}    — soft-delete (is_active=false)
  GET    /api/v1/registry/agents/{slug}/pulse — live heartbeat from /tmp/pulse/
"""

import glob
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from standup_db import fetch, fetchrow, execute

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/registry", tags=["Fleet Registry"])

VALID_CLASSES = {"companion", "thinker", "housekeeper", "worker", "consultant"}

PULSE_DIR = Path("/tmp/pulse")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _check_pulse_file(slug: str) -> tuple[Optional[str], bool]:
    """Returns (last_heartbeat_iso, is_live) from /tmp/pulse/ files."""
    if not PULSE_DIR.exists():
        return None, False
    latest_hb = None
    for path in PULSE_DIR.glob(f"{slug}*.json"):
        try:
            data = json.loads(path.read_text())
            hb = data.get("last_heartbeat")
            if hb:
                if latest_hb is None or hb > latest_hb:
                    latest_hb = hb
        except (json.JSONDecodeError, OSError):
            pass
    if latest_hb:
        try:
            hb_dt = datetime.fromisoformat(latest_hb.replace("Z", "+00:00"))
            is_live = (datetime.now(timezone.utc) - hb_dt).total_seconds() < 300
            return latest_hb, is_live
        except Exception:
            pass
    return None, False


# ── DB Migrations ─────────────────────────────────────────────────────────────

async def _ensure_agents_columns():
    """Idempotently add launch columns to the agents table.

    Called from standup_api.py lifespan so the columns exist before any
    fleet-registry endpoint is hit.  Safe to run on every startup.
    """
    from standup_db import execute
    await execute("""
        ALTER TABLE agents
          ADD COLUMN IF NOT EXISTS api_base_url    TEXT,
          ADD COLUMN IF NOT EXISTS api_key_env_var TEXT,
          ADD COLUMN IF NOT EXISTS cc_project_dir  TEXT DEFAULT '${STANDUP_OS_ROOT}',
          ADD COLUMN IF NOT EXISTS cc_session_id   TEXT,
          ADD COLUMN IF NOT EXISTS cadence_seconds         INTEGER,
          ADD COLUMN IF NOT EXISTS orchestrator_module     TEXT,
          ADD COLUMN IF NOT EXISTS personality_prompt_path TEXT,
          ADD COLUMN IF NOT EXISTS mm_channel_id           TEXT,
          ADD COLUMN IF NOT EXISTS last_cycle_at           TIMESTAMPTZ,
          ADD COLUMN IF NOT EXISTS read_primitives         JSONB NOT NULL DEFAULT '[]'::jsonb,
          ADD COLUMN IF NOT EXISTS write_primitives        JSONB NOT NULL DEFAULT '[]'::jsonb
    """)
    log.info("[fleet] _ensure_agents_columns: launch + launcher SSOT + primitive whitelist columns present")


# ── Pydantic Models ───────────────────────────────────────────────────────────

class AgentCreate(BaseModel):
    slug: str = Field(..., min_length=2, max_length=50, json_schema_extra={"example": "dan-architect"})
    name: str = Field(..., min_length=1, max_length=100)
    full_name: Optional[str] = None
    role: Optional[str] = None
    category: Optional[str] = None
    agent_class: str = Field(..., json_schema_extra={"example": "thinker"})
    status: str = Field(default="idle")
    platform: Optional[str] = None
    tmux_session: Optional[str] = None
    mm_channel_id: Optional[str] = None
    mm_username: Optional[str] = None
    model_id: Optional[str] = None
    model_provider: Optional[str] = None
    profile_path: Optional[str] = None
    domain_keywords: list[str] = Field(default_factory=list)
    specialties: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    cc_session_id: Optional[str] = None
    api_base_url: Optional[str] = None
    api_key_env_var: Optional[str] = None
    cc_project_dir: Optional[str] = None

    @field_validator("agent_class")
    @classmethod
    def validate_class(cls, v: str) -> str:
        if v not in VALID_CLASSES:
            raise ValueError(f"Invalid agent_class '{v}'. Valid: {', '.join(sorted(VALID_CLASSES))}")
        return v


class AgentUpsert(BaseModel):
    """Full agent payload for upsert — used by orchestrators and instantiate-agent.sh.

    All fields are optional so callers can send partial payloads for updates.
    Omitted fields are NOT inserted (upsert ON CONFLICT preserves DB values).
    Required fields (slug) always go in; everything else is truly optional.
    """
    slug: str = Field(..., min_length=2, max_length=50)
    name: Optional[str] = None
    full_name: Optional[str] = None
    role: Optional[str] = None
    category: Optional[str] = None
    agent_class: Optional[str] = None
    status: Optional[str] = None
    is_active: Optional[bool] = None
    platform: Optional[str] = None
    tmux_session: Optional[str] = None
    mm_channel_id: Optional[str] = None
    mm_username: Optional[str] = None
    model_id: Optional[str] = None
    model_provider: Optional[str] = None
    profile_path: Optional[str] = None
    domain_keywords: Optional[list[str]] = None
    specialties: Optional[list[str]] = None
    metadata: Optional[dict] = None
    cc_session_id: Optional[str] = None
    current_task: Optional[str] = None
    current_issue_id: Optional[int] = None
    api_base_url: Optional[str] = None
    api_key_env_var: Optional[str] = None
    cc_project_dir: Optional[str] = None
    # Launcher SSOT columns (migration 005)
    cadence_seconds: Optional[int] = None
    orchestrator_module: Optional[str] = None
    personality_prompt_path: Optional[str] = None
    last_cycle_at: Optional[datetime] = None
    # Primitive whitelist columns (migration 006) — enforced by Guard 3
    read_primitives: Optional[list[str]] = None
    write_primitives: Optional[list[str]] = None

    @field_validator("agent_class")
    @classmethod
    def validate_class(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in VALID_CLASSES:
            raise ValueError(f"Invalid agent_class '{v}'. Valid: {', '.join(sorted(VALID_CLASSES))}")
        return v


class AgentPatch(BaseModel):
    name: Optional[str] = None
    full_name: Optional[str] = None
    role: Optional[str] = None
    category: Optional[str] = None
    agent_class: Optional[str] = None
    status: Optional[str] = None
    health_label: Optional[str] = None
    platform: Optional[str] = None
    tmux_session: Optional[str] = None
    mm_channel_id: Optional[str] = None
    mm_username: Optional[str] = None
    model_id: Optional[str] = None
    model_provider: Optional[str] = None
    current_issue_id: Optional[int] = None
    current_task: Optional[str] = None
    profile_path: Optional[str] = None
    domain_keywords: Optional[list[str]] = None
    specialties: Optional[list[str]] = None
    metadata: Optional[dict] = None
    cc_session_id: Optional[str] = None
    api_base_url: Optional[str] = None
    api_key_env_var: Optional[str] = None
    cc_project_dir: Optional[str] = None
    # Launcher SSOT columns (migration 005)
    cadence_seconds: Optional[int] = None
    orchestrator_module: Optional[str] = None
    personality_prompt_path: Optional[str] = None
    last_cycle_at: Optional[datetime] = None
    # Primitive whitelist columns (migration 006) — enforced by Guard 3
    read_primitives: Optional[list[str]] = None
    write_primitives: Optional[list[str]] = None
    is_active: Optional[bool] = None

    @field_validator("agent_class")
    @classmethod
    def validate_class(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in VALID_CLASSES:
            raise ValueError(f"Invalid agent_class '{v}'. Valid: {', '.join(sorted(VALID_CLASSES))}")
        return v


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/agents", summary="List agents with optional filters")
async def list_agents(
    agent_class: Optional[str] = Query(None, description="Filter by class: companion, thinker, housekeeper, worker, consultant"),
    status: Optional[str] = Query(None, description="Filter by status: active, idle, stuck, stopped"),
    is_active: Optional[bool] = Query(None, description="Filter by is_active flag"),
):
    conditions = []
    params = []
    idx = 1

    if agent_class:
        conditions.append(f"agent_class = ${idx}::agent_class")
        params.append(agent_class)
        idx += 1
    if status:
        conditions.append(f"status = ${idx}")
        params.append(status)
        idx += 1
    if is_active is not None:
        conditions.append(f"is_active = ${idx}")
        params.append(is_active)
        idx += 1

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT slug, name, full_name, role, category, agent_class::text,
               status,
               CASE
                 WHEN last_pulse > NOW() - INTERVAL '5 minutes'  THEN 'Excellent'
                 WHEN last_pulse > NOW() - INTERVAL '30 minutes' THEN 'Good'
                 WHEN last_pulse > NOW() - INTERVAL '2 hours'    THEN 'Warning'
                 WHEN last_pulse IS NOT NULL                      THEN 'Critical'
                 ELSE NULL
               END AS health_label,
               is_active,
               platform, tmux_session, mm_username,
               model_id, model_provider,
               current_issue_id, current_task,
               last_pulse, last_session_start,
               domain_keywords, specialties,
               cc_session_id,
               api_base_url, api_key_env_var, cc_project_dir,
               cadence_seconds, orchestrator_module, personality_prompt_path,
               last_cycle_at
        FROM agents {where}
        ORDER BY agent_class, slug
    """
    rows = await fetch(sql, *params)
    items = []
    for row in rows:
        item = dict(row)
        slug = item.get("slug", "")
        # Serialize last_pulse for comparison
        lp = item.get("last_pulse")
        if lp and hasattr(lp, "isoformat"):
            item["last_pulse"] = lp.isoformat()
        lc = item.get("last_cycle_at")
        if lc and hasattr(lc, "isoformat"):
            item["last_cycle_at"] = lc.isoformat()
        # Override with authoritative pulse file data if available
        hb, is_live = _check_pulse_file(slug)
        if is_live and hb:
            item["last_pulse"] = hb
            item["health_label"] = "Excellent"
        items.append(item)
    return {"count": len(items), "items": items}


@router.get("/agents/{slug}", summary="Get single agent by slug")
async def get_agent(slug: str):
    row = await fetchrow(
        """SELECT slug, name, full_name, role, category, agent_class::text,
                  status,
                  CASE
                    WHEN last_pulse > NOW() - INTERVAL '5 minutes'  THEN 'Excellent'
                    WHEN last_pulse > NOW() - INTERVAL '30 minutes' THEN 'Good'
                    WHEN last_pulse > NOW() - INTERVAL '2 hours'    THEN 'Warning'
                    WHEN last_pulse IS NOT NULL                      THEN 'Critical'
                    ELSE NULL
                  END AS health_label,
                  is_active,
                  platform, tmux_session, mm_username, mm_channel_id,
                  model_id, model_provider,
                  current_issue_id, current_task, current_file_path,
                  last_pulse, last_session_start, last_session_end,
                  goals, learnings, known_issues,
                  domain_keywords, specialties, metadata,
                  profile_path, loop_cadences,
                  can_claim_issues, can_deploy_backend, can_deploy_frontend,
                  can_post_mattermost, can_write_production,
                  opinion_weight, participates_in_standup, standup_roles,
                  cc_session_id,
                  api_base_url, api_key_env_var, cc_project_dir,
                  cadence_seconds, orchestrator_module, personality_prompt_path,
                  last_cycle_at,
                  read_primitives, write_primitives,
                  created_at, updated_at
           FROM agents WHERE slug = $1""",
        slug,
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")

    # Convert non-serializable types
    result = dict(row)
    for k in ("created_at", "updated_at", "last_pulse", "last_session_start", "last_session_end", "last_cycle_at"):
        if result.get(k) and hasattr(result[k], "isoformat"):
            result[k] = result[k].isoformat()
    if result.get("opinion_weight") is not None:
        result["opinion_weight"] = float(result["opinion_weight"])
    return result


@router.post("/agents", status_code=201, summary="Register a new agent")
async def create_agent(body: AgentCreate):
    existing = await fetchrow("SELECT slug FROM agents WHERE slug = $1", body.slug)
    if existing:
        raise HTTPException(status_code=409, detail=f"Agent '{body.slug}' already exists")

    await execute(
        """INSERT INTO agents (slug, name, full_name, role, category, agent_class,
                              status, platform, tmux_session, mm_channel_id, mm_username,
                              model_id, model_provider, profile_path,
                              domain_keywords, specialties, metadata,
                              cc_session_id)
           VALUES ($1, $2, $3, $4, $5, $6::agent_class,
                   $7, $8, $9, $10, $11,
                   $12, $13, $14,
                   $15, $16, $17,
                   $18)""",
        body.slug, body.name, body.full_name, body.role, body.category, body.agent_class,
        body.status, body.platform, body.tmux_session, body.mm_channel_id, body.mm_username,
        body.model_id, body.model_provider, body.profile_path,
        json.dumps(body.domain_keywords), json.dumps(body.specialties), json.dumps(body.metadata),
        body.cc_session_id,
    )
    log.info(f"[fleet] Created agent: {body.slug} ({body.agent_class})")
    return {"created": body.slug, "agent_class": body.agent_class}


@router.post("/agents/upsert", status_code=200, summary="Upsert agent — creates if absent, updates if present")
async def upsert_agent(body: AgentUpsert):
    """INSERT ... ON CONFLICT DO UPDATE — safe for new and existing agents.

    This is the bootstrap-safe endpoint. Unlike POST which fails on duplicate slug,
    upsert creates the agent record if it doesn't exist and updates it if it does.
    Used by orchestrators and instantiate-agent.sh to self-register without needing
    a pre-existing DB row.
    """
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="No fields to upsert")

    # Build column/value lists for upsert
    JSONB_FIELDS = ("domain_keywords", "specialties", "metadata",
                    "read_primitives", "write_primitives")
    columns = list(data.keys())
    values = [json.dumps(data[k]) if k in JSONB_FIELDS else data[k] for k in columns]
    params = []
    placeholders = []

    for i, field in enumerate(columns, start=1):
        if field == "agent_class":
            placeholders.append(f"${i}::agent_class")
            params.append(f"{field} = EXCLUDED.{field}")
        elif field in JSONB_FIELDS:
            placeholders.append(f"${i}::jsonb")
            params.append(f"{field} = EXCLUDED.{field}")
        else:
            placeholders.append(f"${i}")
            params.append(f"{field} = EXCLUDED.{field}")

    params.append("updated_at = NOW()")
    if "is_active" not in data:
        params.append("is_active = COALESCE(EXCLUDED.is_active, agents.is_active, true)")

    # Preserve DB-default columns on conflict when caller omits them
    # Note: domain_keywords and specialties are jsonb columns in the DB
    if "domain_keywords" not in data:
        params.append("domain_keywords = COALESCE(agents.domain_keywords, '[]'::jsonb)")
    if "specialties" not in data:
        params.append("specialties = COALESCE(agents.specialties, '[]'::jsonb)")
    if "metadata" not in data:
        params.append("metadata = COALESCE(agents.metadata, '{}'::jsonb)")

    col_list = ", ".join(columns)
    set_list = ", ".join(params)

    sql = f"""
        INSERT INTO agents ({col_list})
        VALUES ({', '.join(placeholders)})
        ON CONFLICT (slug) DO UPDATE SET {set_list}
        RETURNING slug, agent_class::text, status, is_active
    """
    row = await fetchrow(sql, *values)
    log.info(f"[fleet] Upserted agent: {body.slug} (action=upsert)")
    return {"upserted": body.slug, "current": dict(row) if row else {}}


@router.patch("/agents/{slug}", summary="Update agent fields")
async def update_agent(slug: str, body: AgentPatch):
    existing = await fetchrow("SELECT id FROM agents WHERE slug = $1", slug)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")

    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    set_clauses = []
    params = []
    idx = 1
    for field, value in updates.items():
        if field == "agent_class":
            set_clauses.append(f"{field} = ${idx}::agent_class")
        elif field in ("domain_keywords", "specialties", "metadata", "read_primitives", "write_primitives"):
            set_clauses.append(f"{field} = ${idx}::jsonb")
            value = json.dumps(value)
        else:
            set_clauses.append(f"{field} = ${idx}")
        params.append(value)
        idx += 1

    set_clauses.append(f"updated_at = NOW()")

    params.append(slug)
    sql = f"UPDATE agents SET {', '.join(set_clauses)} WHERE slug = ${idx} RETURNING slug, status, agent_class::text"
    row = await fetchrow(sql, *params)
    log.info(f"[fleet] Updated agent: {slug} fields={list(updates.keys())}")
    return {"updated": slug, "fields": list(updates.keys()), "current": dict(row) if row else {}}


@router.delete("/agents/{slug}", summary="Soft-delete agent (set is_active=false)")
async def delete_agent(slug: str):
    existing = await fetchrow("SELECT slug, is_active FROM agents WHERE slug = $1", slug)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")
    if not existing["is_active"]:
        return {"slug": slug, "already_inactive": True}

    await execute(
        "UPDATE agents SET is_active = false, status = 'stopped', updated_at = NOW() WHERE slug = $1",
        slug,
    )
    log.info(f"[fleet] Soft-deleted agent: {slug}")
    return {"slug": slug, "is_active": False, "status": "stopped"}


@router.get("/agents/{slug}/pulse", summary="Live heartbeat from /tmp/pulse/")
async def get_agent_pulse(slug: str):
    existing = await fetchrow(
        "SELECT slug, status, last_pulse, tmux_session FROM agents WHERE slug = $1", slug
    )
    if not existing:
        raise HTTPException(status_code=404, detail=f"Agent '{slug}' not found")

    # Collect all pulse files matching this slug
    pulse_files = {}
    live_model: Optional[str] = None
    live_heartbeat: Optional[str] = None
    if PULSE_DIR.exists():
        for path in sorted(PULSE_DIR.glob(f"{slug}*.json")):
            try:
                data = json.loads(path.read_text())
                suffix = path.stem.replace(f"{slug}-", "").replace(slug, "heartbeat")
                pulse_files[suffix] = data
                # Extract live model and heartbeat from pulse data
                if not live_model and data.get("llm_model"):
                    live_model = data["llm_model"]
                if not live_heartbeat and data.get("last_heartbeat"):
                    live_heartbeat = data["last_heartbeat"]
            except (json.JSONDecodeError, OSError):
                pulse_files[path.stem] = {"error": "unreadable"}

    # If pulse has live model info, update DB so registry stays accurate
    if live_model:
        provider = "zai" if "glm" in live_model.lower() else (
            "minimax" if "minimax" in live_model.lower() else
            "anthropic" if "claude" in live_model.lower() else None
        )
        updates: dict = {"model_id": live_model}
        if provider:
            updates["model_provider"] = provider
        if live_heartbeat:
            updates["last_pulse"] = live_heartbeat
        set_clause = ", ".join(f"{k} = ${i+2}" for i, k in enumerate(updates))
        await execute(
            f"UPDATE agents SET {set_clause}, updated_at = NOW() WHERE slug = $1",
            slug, *updates.values()
        )

    last_pulse = existing.get("last_pulse")
    if last_pulse and hasattr(last_pulse, "isoformat"):
        last_pulse = last_pulse.isoformat()

    return {
        "slug": slug,
        "status": existing["status"],
        "tmux_session": existing.get("tmux_session"),
        "last_pulse_db": live_heartbeat or last_pulse,
        "live_model": live_model,
        "pulse_files": pulse_files,
        "pulse_file_count": len(pulse_files),
    }
