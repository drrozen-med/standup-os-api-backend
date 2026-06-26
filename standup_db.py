# standup_db.py
"""StandupOS shared database pool and helpers.

All standup_routes/* files import from this module.
"""

import os
from typing import Optional

import asyncpg

# Module-level pool — initialized once in standup_api.py lifespan
pool: Optional[asyncpg.Pool] = None

DATABASE_URL = os.getenv("DATABASE_URL_SYNC") or os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL_SYNC or DATABASE_URL must be set. "
        "Public IP fallback removed for security (#937)."
    )
ASYNC_DB_URL = DATABASE_URL.replace("postgresql://", "postgres://").replace(
    "postgresql+asyncpg://", "postgres://"
)

AGENT_DISPLAY = {
    "rafael": "Rafael (Funnel Ops)",
    "shani": "Shani (Product)",
    "alex": "Alex (Engineering)",
    "dan": "Dan (Architecture)",
    "itamar": "Itamar (VPR&D)",
    "david": "David (QA)",
}


async def get_db_pool() -> asyncpg.Pool:
    """Return (or create) the shared asyncpg connection pool.

    Convenience helper for scripts and tests that don't go through the
    lifespan startup. Safe to call multiple times — returns existing pool.
    """
    global pool
    if pool is None:
        pool = await asyncpg.create_pool(ASYNC_DB_URL, min_size=1, max_size=5)
    return pool


async def fetch(sql: str, *args) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, *args)
        return [dict(r) for r in rows]


async def fetchrow(sql: str, *args) -> Optional[dict]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(sql, *args)
        return dict(row) if row else None


async def execute(sql: str, *args):
    async with pool.acquire() as conn:
        return await conn.execute(sql, *args)
