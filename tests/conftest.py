"""
Shared pytest fixtures for Service 13 (morning meeting).

The `db` fixture provides a per-test psycopg2 connection wrapped in a
transaction that is rolled back at teardown — so tests never leak rows.

The `client` fixture spins up the FastAPI app with the X-API-Key middleware
disabled (no STANDUP_API_KEY in env) and uses TestClient.
"""

import os
from typing import Iterator

import pytest

# These tests only run when TEST_DATABASE_URL or DATABASE_URL is set.
# Without one, the fixtures are skipped — keeping pure-unit tests runnable.
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")


@pytest.fixture(scope="session")
def db_url() -> str:
    if not TEST_DB_URL:
        pytest.skip("No TEST_DATABASE_URL / DATABASE_URL configured")
    return TEST_DB_URL


@pytest.fixture()
def db(db_url):
    """Sync psycopg2 connection per test, auto-rollback on teardown."""
    psycopg2 = pytest.importorskip("psycopg2")
    conn = psycopg2.connect(db_url)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture()
def client(db_url, monkeypatch) -> Iterator:
    """FastAPI TestClient with auth middleware in dev-skip mode (no STANDUP_API_KEY)."""
    fastapi_testclient = pytest.importorskip("fastapi.testclient")
    # Make sure middleware skips auth for the test session (matches dev convenience).
    monkeypatch.delenv("STANDUP_API_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE_URL_SYNC", db_url)
    # Import lazily so env vars are honored at import time.
    import importlib
    import standup_api
    importlib.reload(standup_api)
    with fastapi_testclient.TestClient(standup_api.app) as c:
        yield c
