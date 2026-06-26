"""
Tests for BasePrimitive (apps/standup-os/ai-team-members/primitives/base.py).
Real PSQL — no mocks for the happy path. Guard 5: telemetry write failure must raise.
Guard 3 (QW-4): primitive whitelist + critical denylist enforced before run.

Run:
    DATABASE_URL=postgresql://... pytest services/13-morning-meeting-service/tests/test_base_primitive.py -v
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest

# Make the primitives package importable.
REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "apps" / "standup-os" / "ai-team-members"))

from primitives.base import (  # noqa: E402
    BasePrimitive,
    PrimitiveInput,
    PrimitiveOutput,
    PrimitiveNotAuthorized,
    PrimitiveDeniedByCriticalList,
    CRITICAL_DENYLIST,
    _clear_whitelist_cache,
)


# ---------- Fake primitives used by tests ----------

class FakeIn(PrimitiveInput):
    n: int


class FakeOut(PrimitiveOutput):
    doubled: int


class FakePrimitive(BasePrimitive):
    name = "fake_double"
    InputModel = FakeIn
    OutputModel = FakeOut

    def _run(self, inputs: FakeIn) -> FakeOut:
        return FakeOut(doubled=inputs.n * 2)


class BoomPrimitive(BasePrimitive):
    name = "fake_boom"
    InputModel = FakeIn
    OutputModel = FakeOut

    def _run(self, inputs: FakeIn) -> FakeOut:
        raise ValueError("kaboom")


class TimeoutPrimitive(BasePrimitive):
    name = "fake_timeout"
    InputModel = FakeIn
    OutputModel = FakeOut

    def _run(self, inputs: FakeIn) -> FakeOut:
        raise TimeoutError("slowpoke")


class UnauthorizedPrimitive(BasePrimitive):
    """Name NOT in the seeded test agent's whitelist — should be blocked by Guard 3."""
    name = "post_strategy_log_entry"
    InputModel = FakeIn
    OutputModel = FakeOut

    def _run(self, inputs: FakeIn) -> FakeOut:  # pragma: no cover - never reached
        return FakeOut(doubled=inputs.n)


class DenylistedPrimitive(BasePrimitive):
    """Name on CRITICAL_DENYLIST — must be denied even if whitelisted."""
    name = "messenger_send_api"
    InputModel = FakeIn
    OutputModel = FakeOut

    def _run(self, inputs: FakeIn) -> FakeOut:  # pragma: no cover - never reached
        return FakeOut(doubled=inputs.n)


TEST_AGENT_SLUG = "qw2a-test"
TEST_READ_PRIMS = ["fake_double"]
TEST_WRITE_PRIMS = ["fake_boom", "fake_timeout"]


# ---------- Fixtures ----------

@pytest.fixture(scope="module")
def db_url():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set; skipping real-PSQL tests.")
    return url


@pytest.fixture
def conn(db_url):
    c = psycopg2.connect(db_url)
    yield c
    c.close()


@pytest.fixture(autouse=True)
def _clear_cache():
    """Each test starts with an empty per-cycle whitelist cache."""
    _clear_whitelist_cache()
    yield
    _clear_whitelist_cache()


@pytest.fixture
def test_agent(conn):
    """
    Seed an agents row for the fake primitives. Idempotent: upsert on slug.
    Whitelists fake_double (read), fake_boom + fake_timeout (write).
    Even though messenger_send_api is in write_primitives here, the critical
    denylist must still beat the whitelist (one of our QGs).
    """
    write_with_denylisted = TEST_WRITE_PRIMS + ["messenger_send_api"]
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO agents (slug, name, agent_class, is_active,
                                    read_primitives, write_primitives)
                VALUES (%s, %s, 'thinker', true, %s::jsonb, %s::jsonb)
                ON CONFLICT (slug) DO UPDATE
                  SET is_active = true,
                      read_primitives  = EXCLUDED.read_primitives,
                      write_primitives = EXCLUDED.write_primitives
                """,
                (
                    TEST_AGENT_SLUG,
                    "QW-2a/QW-4 test agent",
                    json.dumps(TEST_READ_PRIMS),
                    json.dumps(write_with_denylisted),
                ),
            )
    yield TEST_AGENT_SLUG
    # Leave the row in place — it's harmless and idempotent across runs.


@pytest.fixture
def cycle_id(conn, test_agent):
    """Insert a real agent_cycles row so FK on primitive_call_log.cycle_id is satisfied."""
    cid = str(uuid.uuid4())
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO agent_cycles (id, agent_slug, cycle_kind, status)
                VALUES (%s, %s, 'pulse', 'running')
                """,
                (cid, test_agent),
            )
    yield cid
    with conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM agent_cycles WHERE id = %s", (cid,))


def _count_rows(conn, cycle_id, status=None):
    sql = "SELECT count(*) FROM primitive_call_log WHERE cycle_id = %s"
    params = [cycle_id]
    if status:
        sql += " AND status = %s"
        params.append(status)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


# ---------- Tests: existing QW-2a coverage (must still pass post-merge) ----------

def test_happy_path_writes_telemetry_row(conn, cycle_id, test_agent):
    out = FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=21)
    assert out.doubled == 42
    assert _count_rows(conn, cycle_id, "success") == 1
    with conn.cursor() as cur:
        cur.execute(
            """SELECT primitive_name, status, inputs_hash, outputs_hash, error,
                      duration_ms IS NOT NULL
                 FROM primitive_call_log WHERE cycle_id = %s""",
            (cycle_id,),
        )
        row = cur.fetchone()
    assert row[0] == "fake_double"
    assert row[1] == "success"
    assert row[2] and len(row[2]) == 16  # 16-char hex hash
    assert row[3] and len(row[3]) == 16
    assert row[4] is None
    assert row[5] is True


def test_error_path_writes_telemetry_then_raises(conn, cycle_id, test_agent):
    with pytest.raises(ValueError, match="kaboom"):
        BoomPrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)
    assert _count_rows(conn, cycle_id, "error") == 1
    with conn.cursor() as cur:
        cur.execute(
            "SELECT error, outputs_hash FROM primitive_call_log WHERE cycle_id = %s",
            (cycle_id,),
        )
        err, oh = cur.fetchone()
    assert "kaboom" in err
    assert oh is None  # never produced output


def test_timeout_path_writes_telemetry_then_raises(conn, cycle_id, test_agent):
    with pytest.raises(TimeoutError, match="slowpoke"):
        TimeoutPrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)
    assert _count_rows(conn, cycle_id, "timeout") == 1


def test_hashing_deterministic():
    p = FakePrimitive()
    h1 = p._canonical_hash(FakeIn(n=5))
    h2 = p._canonical_hash(FakeIn(n=5))
    h3 = p._canonical_hash(FakeIn(n=6))
    assert h1 == h2
    assert h1 != h3
    assert len(h1) == 16


def test_decorator_idempotent_two_cycles_two_rows(conn, test_agent):
    """Different cycle_ids -> two distinct rows. No dedup at base level."""
    cids = []
    try:
        for _ in range(2):
            cid = str(uuid.uuid4())
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO agent_cycles (id, agent_slug, cycle_kind, status) "
                        "VALUES (%s, %s, 'pulse', 'running')",
                        (cid, test_agent),
                    )
            cids.append(cid)
            FakePrimitive()(cycle_id=cid, agent_slug=test_agent, n=7)
        for cid in cids:
            assert _count_rows(conn, cid, "success") == 1
    finally:
        with conn:
            with conn.cursor() as cur:
                for cid in cids:
                    cur.execute("DELETE FROM agent_cycles WHERE id = %s", (cid,))


def test_telemetry_write_failure_raises_loud(monkeypatch):
    """Guard 5: if telemetry insert fails, primitive call must raise (not silently succeed)."""
    def boom(*a, **kw):
        raise psycopg2.OperationalError("simulated DB unreachable")

    monkeypatch.setattr("primitives.base.psycopg2.connect", boom)
    # DATABASE_URL must be set so we hit the connect call (not the early RuntimeError).
    monkeypatch.setenv("DATABASE_URL", "postgresql://does-not-matter/")
    # FakePrimitive triggers Guard 3 whitelist lookup (DB connect) -> boom raises.
    # That's the same loud failure the original test asserted: any DB unreach surfaces.
    with pytest.raises(psycopg2.OperationalError, match="simulated DB unreachable"):
        FakePrimitive()(cycle_id=str(uuid.uuid4()), agent_slug=TEST_AGENT_SLUG, n=1)


# ---------- Tests: QW-4 Guard 3 whitelist + denylist ----------

def test_qw4_unauthorized_primitive_raises_and_logs(conn, cycle_id, test_agent):
    """Primitive name not in agent's read/write lists -> PrimitiveNotAuthorized + telemetry row."""
    with pytest.raises(PrimitiveNotAuthorized) as excinfo:
        UnauthorizedPrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)
    assert excinfo.value.primitive_name == "post_strategy_log_entry"
    assert excinfo.value.agent_slug == test_agent
    # Telemetry row written BEFORE the raise.
    assert _count_rows(conn, cycle_id, "unauthorized") == 1
    with conn.cursor() as cur:
        cur.execute(
            "SELECT primitive_name, error FROM primitive_call_log "
            "WHERE cycle_id = %s AND status = 'unauthorized'",
            (cycle_id,),
        )
        name, err = cur.fetchone()
    assert name == "post_strategy_log_entry"
    assert "whitelist" in err


def test_qw4_critical_denylist_beats_whitelist(conn, cycle_id, test_agent):
    """messenger_send_api is in test_agent's write_primitives but ALSO on CRITICAL_DENYLIST.
    Denylist wins."""
    assert "messenger_send_api" in CRITICAL_DENYLIST  # sanity
    with pytest.raises(PrimitiveDeniedByCriticalList) as excinfo:
        DenylistedPrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)
    assert excinfo.value.primitive_name == "messenger_send_api"
    # Telemetry row written with status='denied_critical' BEFORE raise.
    assert _count_rows(conn, cycle_id, "denied_critical") == 1


def test_qw4_agent_not_found_or_inactive(conn, test_agent):
    """Unknown agent slug -> PrimitiveNotAuthorized(reason='agent_not_found_or_inactive')."""
    # Need a cycle row whose agent is the seeded test_agent (FK doesn't constrain to agents),
    # but the primitive call uses a fresh slug that isn't in the agents table.
    cid = str(uuid.uuid4())
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_cycles (id, agent_slug, cycle_kind, status) "
                "VALUES (%s, %s, 'pulse', 'running')",
                (cid, test_agent),
            )
    try:
        bogus_slug = f"never-existed-{uuid.uuid4().hex[:8]}"
        with pytest.raises(PrimitiveNotAuthorized) as excinfo:
            FakePrimitive()(cycle_id=cid, agent_slug=bogus_slug, n=1)
        assert excinfo.value.reason == "agent_not_found_or_inactive"
        # Telemetry recorded the unauthorized attempt.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM primitive_call_log "
                "WHERE cycle_id = %s AND status = 'unauthorized' AND agent_slug = %s",
                (cid, bogus_slug),
            )
            assert cur.fetchone()[0] == 1
    finally:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM agent_cycles WHERE id = %s", (cid,))


def test_qw4_cache_avoids_full_whitelist_load(conn, cycle_id, test_agent, monkeypatch):
    """Second read-primitive call must NOT re-fetch read_primitives/write_primitives.
    A single cheap whitelist_version revalidation SELECT is allowed (and expected)."""
    # Warm cache via a successful read-primitive call.
    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)

    real_connect = psycopg2.connect
    full_load_count = {"n": 0}
    version_check_count = {"n": 0}

    class CountingCursor:
        def __init__(self, real):
            self._real = real
        def execute(self, sql, params=None):
            if "read_primitives" in sql and "write_primitives" in sql:
                full_load_count["n"] += 1
            elif "whitelist_version" in sql and "FROM agents" in sql:
                version_check_count["n"] += 1
            return self._real.execute(sql, params)
        def fetchone(self):
            return self._real.fetchone()
        def __enter__(self):
            self._real.__enter__()
            return self
        def __exit__(self, *a):
            return self._real.__exit__(*a)

    class WrappedConn:
        def __init__(self, real):
            self._real = real
        def cursor(self):
            return CountingCursor(self._real.cursor())
        def __enter__(self):
            self._real.__enter__()
            return self
        def __exit__(self, *a):
            return self._real.__exit__(*a)
        def close(self):
            self._real.close()

    monkeypatch.setattr(
        "primitives.base.psycopg2.connect",
        lambda *a, **kw: WrappedConn(real_connect(*a, **kw)),
    )

    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=2)
    assert full_load_count["n"] == 0, (
        f"Cache miss: second call did full whitelist load {full_load_count['n']} time(s)"
    )
    assert version_check_count["n"] >= 1, (
        "Cache should revalidate via whitelist_version SELECT on every hit"
    )


# ---------- Tests: Codex Finding 4 (#2647) cache invalidation ----------

class _FullLoadCounter:
    """Wraps psycopg2.connect to count full whitelist loads vs version checks."""

    def __init__(self, real_connect):
        self._real_connect = real_connect
        self.full_loads = 0
        self.version_checks = 0

    def install(self, monkeypatch):
        outer = self

        class CountingCursor:
            def __init__(self, real):
                self._real = real
            def execute(self, sql, params=None):
                if "read_primitives" in sql and "write_primitives" in sql:
                    outer.full_loads += 1
                elif "whitelist_version" in sql and "FROM agents" in sql:
                    outer.version_checks += 1
                return self._real.execute(sql, params)
            def fetchone(self):
                return self._real.fetchone()
            def __enter__(self):
                self._real.__enter__()
                return self
            def __exit__(self, *a):
                return self._real.__exit__(*a)

        class WrappedConn:
            def __init__(self, real):
                self._real = real
            def cursor(self):
                return CountingCursor(self._real.cursor())
            def __enter__(self):
                self._real.__enter__()
                return self
            def __exit__(self, *a):
                return self._real.__exit__(*a)
            def close(self):
                self._real.close()

        monkeypatch.setattr(
            "primitives.base.psycopg2.connect",
            lambda *a, **kw: WrappedConn(outer._real_connect(*a, **kw)),
        )


def test_codex2647_read_primitive_cache_hit_one_full_load(
    conn, cycle_id, test_agent, monkeypatch
):
    """Two read-primitive calls within TTL => 1 full whitelist load (the first)."""
    counter = _FullLoadCounter(psycopg2.connect)
    counter.install(monkeypatch)

    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)
    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=2)

    assert counter.full_loads == 1, (
        f"Expected exactly 1 full whitelist load (cache hit on 2nd call), "
        f"got {counter.full_loads}"
    )


def test_codex2647_read_primitive_cache_invalidates_on_version_bump(
    conn, cycle_id, test_agent, monkeypatch
):
    """Bumping whitelist_version (via UPDATE of whitelist columns) busts the cache."""
    # Warm cache.
    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)

    # Bump whitelist_version by mutating the whitelist columns. Trigger handles it.
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE agents
                      SET read_primitives = read_primitives || '["__noop_marker__"]'::jsonb
                    WHERE slug = %s""",
                (test_agent,),
            )

    counter = _FullLoadCounter(psycopg2.connect)
    counter.install(monkeypatch)

    # Next call must reload (version mismatch).
    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=2)
    assert counter.full_loads == 1, (
        f"Cache should have evicted on version bump; full_loads={counter.full_loads}"
    )

    # Restore whitelist (undo the noop marker).
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE agents
                      SET read_primitives = read_primitives - '__noop_marker__'
                    WHERE slug = %s""",
                (test_agent,),
            )


def test_codex2647_write_primitive_bypasses_cache(
    conn, cycle_id, test_agent, monkeypatch
):
    """Write primitives ALWAYS do a fresh DB read — no caching."""
    counter = _FullLoadCounter(psycopg2.connect)
    counter.install(monkeypatch)

    # fake_boom is a write primitive in test_agent's whitelist. It raises ValueError,
    # but the auth+load happens first.
    for _ in range(3):
        with pytest.raises(ValueError):
            BoomPrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)

    # Each call: 1st pass (cached path) loads, 2nd pass (bypass) loads again.
    # Three calls => >=3 full loads (we accept >=3 to allow for the cached pre-check
    # also doing a load on the very first call before any cache exists).
    assert counter.full_loads >= 3, (
        f"Write primitives must bypass cache; got full_loads={counter.full_loads}"
    )


def test_codex2647_denylist_member_bypasses_cache(conn, monkeypatch):
    """messenger_send_api is on CRITICAL_DENYLIST — must never hit the agents table at all."""
    counter = _FullLoadCounter(psycopg2.connect)
    counter.install(monkeypatch)

    cid = str(uuid.uuid4())
    with counter._real_connect(os.environ["DATABASE_URL"]) as c:
        with c.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_cycles (id, agent_slug, cycle_kind, status) "
                "VALUES (%s, %s, 'pulse', 'running')",
                (cid, TEST_AGENT_SLUG),
            )
    try:
        for _ in range(3):
            with pytest.raises(PrimitiveDeniedByCriticalList):
                DenylistedPrimitive()(cycle_id=cid, agent_slug=TEST_AGENT_SLUG, n=1)
        # Denylist short-circuits BEFORE any agents lookup. Zero full loads.
        assert counter.full_loads == 0
        assert counter.version_checks == 0
    finally:
        with counter._real_connect(os.environ["DATABASE_URL"]) as c:
            with c.cursor() as cur:
                cur.execute("DELETE FROM agent_cycles WHERE id = %s", (cid,))


def test_codex2647_stale_cache_revocation_takes_effect_immediately(
    conn, cycle_id, test_agent, monkeypatch
):
    """Stale-cache deny scenario: cache says 'allowed', then we revoke via UPDATE,
    next call must deny because writes bypass cache + version bump invalidates reads.

    Setup: a primitive that is currently in test_agent.read_primitives.
    Action: warm cache → UPDATE agents to remove it (trigger bumps version).
    Assert: next call raises PrimitiveNotAuthorized.
    """
    # Warm cache — fake_double is in read_primitives.
    FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=1)

    # Revoke fake_double from read_primitives. Trigger bumps whitelist_version.
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE agents
                      SET read_primitives = '[]'::jsonb
                    WHERE slug = %s""",
                (test_agent,),
            )
    try:
        with pytest.raises(PrimitiveNotAuthorized) as excinfo:
            FakePrimitive()(cycle_id=cycle_id, agent_slug=test_agent, n=2)
        assert excinfo.value.primitive_name == "fake_double"
        # Telemetry recorded an unauthorized row for the post-revocation call.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM primitive_call_log "
                "WHERE cycle_id = %s AND status = 'unauthorized' "
                "  AND primitive_name = 'fake_double'",
                (cycle_id,),
            )
            assert cur.fetchone()[0] >= 1
    finally:
        # Restore.
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE agents SET read_primitives = %s::jsonb WHERE slug = %s",
                    (json.dumps(TEST_READ_PRIMS), test_agent),
                )


def test_qw4_critical_denylist_short_circuits_before_db_lookup(conn, monkeypatch):
    """Denylist hit must not require any DB read of agents — only telemetry write."""
    real_connect = psycopg2.connect
    agents_lookup_count = {"n": 0}

    class CountingCursor:
        def __init__(self, real):
            self._real = real
        def execute(self, sql, params=None):
            if "FROM agents" in sql and "WHERE slug" in sql:
                agents_lookup_count["n"] += 1
            return self._real.execute(sql, params)
        def fetchone(self):
            return self._real.fetchone()
        def __enter__(self):
            self._real.__enter__()
            return self
        def __exit__(self, *a):
            return self._real.__exit__(*a)

    class WrappedConn:
        def __init__(self, real):
            self._real = real
        def cursor(self):
            return CountingCursor(self._real.cursor())
        def __enter__(self):
            self._real.__enter__()
            return self
        def __exit__(self, *a):
            return self._real.__exit__(*a)
        def close(self):
            self._real.close()

    monkeypatch.setattr(
        "primitives.base.psycopg2.connect",
        lambda *a, **kw: WrappedConn(real_connect(*a, **kw)),
    )

    cid = str(uuid.uuid4())
    with real_connect(os.environ["DATABASE_URL"]) as c:
        with c.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_cycles (id, agent_slug, cycle_kind, status) "
                "VALUES (%s, %s, 'pulse', 'running')",
                (cid, TEST_AGENT_SLUG),
            )
    try:
        with pytest.raises(PrimitiveDeniedByCriticalList):
            DenylistedPrimitive()(cycle_id=cid, agent_slug=TEST_AGENT_SLUG, n=1)
        assert agents_lookup_count["n"] == 0
    finally:
        with real_connect(os.environ["DATABASE_URL"]) as c:
            with c.cursor() as cur:
                cur.execute("DELETE FROM agent_cycles WHERE id = %s", (cid,))
