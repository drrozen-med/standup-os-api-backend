"""
Integration tests for the Fleet Registry API.

Hits the live production endpoint — no mocks.

Run from service root:
    cd services/13-morning-meeting-service
    python3 -m pytest tests/test_fleet_registry.py -v

Env (optional — defaults below are the live production service):
    TEST_API_BASE=https://morning-meeting-service-972463294798.us-central1.run.app
    STANDUP_API_KEY=CyhbLaqLsPcwxiTvAW274EhNhqvf2CYi0zXAvnfNM94
"""

import os
import pytest
import requests

# ── Config ────────────────────────────────────────────────────────────────────

API_BASE = os.getenv(
    "TEST_API_BASE",
    "https://morning-meeting-service-972463294798.us-central1.run.app",
)
API_KEY = os.getenv(
    "STANDUP_API_KEY",
    "CyhbLaqLsPcwxiTvAW274EhNhqvf2CYi0zXAvnfNM94",
)

HEADERS = {"x-api-key": API_KEY}

TEST_SLUG = "test-registry-pytest"

REGISTRY_BASE = f"{API_BASE}/api/v1/registry"


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def test_agent():
    """
    Create a test agent at module start and soft-delete it at module end.

    Yields the slug so tests can reference it.  Even if the agent somehow
    already exists (re-run without cleanup), we treat it as usable and still
    soft-delete on teardown.
    """
    # Ensure clean slate — delete if it somehow survived a previous run
    requests.delete(f"{REGISTRY_BASE}/agents/{TEST_SLUG}", headers=HEADERS)

    payload = {
        "slug": TEST_SLUG,
        "name": "Pytest Test Agent",
        "full_name": "Pytest Fleet Registry Test Agent",
        "role": "qa-test",
        "agent_class": "worker",
        "status": "idle",
        "platform": "pytest",
    }
    resp = requests.post(f"{REGISTRY_BASE}/agents", json=payload, headers=HEADERS)
    assert resp.status_code == 201, (
        f"Fixture could not create test agent: {resp.status_code} {resp.text}"
    )

    yield TEST_SLUG

    # Teardown — soft-delete
    requests.delete(f"{REGISTRY_BASE}/agents/{TEST_SLUG}", headers=HEADERS)


# ── GET /api/v1/registry/agents ───────────────────────────────────────────────


class TestListAgents:
    def test_list_all_returns_200_and_items(self):
        """No filters → returns all agents with count and items list."""
        resp = requests.get(f"{REGISTRY_BASE}/agents", headers=HEADERS)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert "count" in data
        assert "items" in data
        assert isinstance(data["items"], list)
        assert data["count"] == len(data["items"])
        assert data["count"] > 0, "Expected at least one agent in the registry"

    def test_list_items_have_expected_fields(self):
        """Each item must contain the standard summary fields."""
        resp = requests.get(f"{REGISTRY_BASE}/agents", headers=HEADERS)
        assert resp.status_code == 200
        items = resp.json()["items"]
        required_fields = {
            "slug", "name", "agent_class", "status", "is_active",
        }
        for item in items:
            missing = required_fields - item.keys()
            assert not missing, f"Agent {item.get('slug')} missing fields: {missing}"

    def test_filter_by_agent_class_thinker(self):
        """agent_class=thinker returns only thinkers."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents",
            params={"agent_class": "thinker"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        for item in data["items"]:
            assert item["agent_class"] == "thinker", (
                f"Expected thinker, got {item['agent_class']} for {item['slug']}"
            )

    def test_filter_by_status_active(self):
        """status=active returns only agents with status='active'."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents",
            params={"status": "active"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        for item in data["items"]:
            assert item["status"] == "active", (
                f"Expected status=active, got {item['status']} for {item['slug']}"
            )

    def test_filter_by_is_active_true(self):
        """is_active=true returns only active agents."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents",
            params={"is_active": "true"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        for item in data["items"]:
            assert item["is_active"] is True, (
                f"Expected is_active=true for {item['slug']}, got {item['is_active']}"
            )

    def test_filter_by_is_active_false(self):
        """is_active=false returns only soft-deleted agents."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents",
            params={"is_active": "false"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        for item in data["items"]:
            assert item["is_active"] is False, (
                f"Expected is_active=false for {item['slug']}, got {item['is_active']}"
            )

    def test_combined_filters_agent_class_and_is_active(self):
        """Combining agent_class + is_active filters both conditions."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents",
            params={"agent_class": "thinker", "is_active": "true"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        for item in data["items"]:
            assert item["agent_class"] == "thinker"
            assert item["is_active"] is True


# ── GET /api/v1/registry/agents/{slug} ───────────────────────────────────────


class TestGetAgent:
    def test_get_dan_architect_returns_200(self):
        """dan-architect is a known agent — must be found."""
        resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert resp.status_code == 200, resp.text

    def test_get_dan_architect_has_expected_fields(self):
        """Single-agent response includes the full detail field set."""
        resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert resp.status_code == 200
        data = resp.json()

        required = {
            "slug", "name", "agent_class", "status", "is_active",
            "created_at", "updated_at",
        }
        missing = required - data.keys()
        assert not missing, f"dan-architect missing fields: {missing}"

    def test_get_dan_architect_correct_slug(self):
        """Returned slug matches requested slug."""
        resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert resp.status_code == 200
        assert resp.json()["slug"] == "dan-architect"

    def test_get_nonexistent_slug_returns_404(self):
        """Unknown slug → 404 with detail message."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/this-agent-does-not-exist-xyzzy",
            headers=HEADERS,
        )
        assert resp.status_code == 404, (
            f"Expected 404 for nonexistent slug, got {resp.status_code}: {resp.text}"
        )

    def test_get_nonexistent_slug_error_detail(self):
        """404 response includes a 'detail' message."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/no-such-agent-ever",
            headers=HEADERS,
        )
        assert resp.status_code == 404
        data = resp.json()
        assert "detail" in data, "404 response must include 'detail'"


# ── POST /api/v1/registry/agents ─────────────────────────────────────────────


class TestCreateAgent:
    def test_create_returns_201_and_slug(self, test_agent):
        """Fixture already created the agent — verify it landed."""
        # We verify by fetching — creation itself is asserted in the fixture
        resp = requests.get(f"{REGISTRY_BASE}/agents/{test_agent}", headers=HEADERS)
        assert resp.status_code == 200, f"Created agent not found: {resp.text}"
        assert resp.json()["slug"] == TEST_SLUG

    def test_create_duplicate_returns_409(self, test_agent):
        """Creating an agent with the same slug → 409 Conflict."""
        payload = {
            "slug": TEST_SLUG,
            "name": "Duplicate Test Agent",
            "agent_class": "worker",
        }
        resp = requests.post(f"{REGISTRY_BASE}/agents", json=payload, headers=HEADERS)
        assert resp.status_code == 409, (
            f"Expected 409 for duplicate, got {resp.status_code}: {resp.text}"
        )

    def test_create_invalid_agent_class_returns_422(self):
        """Invalid agent_class value → 422 Unprocessable Entity."""
        payload = {
            "slug": "test-invalid-class-agent",
            "name": "Invalid Class Agent",
            "agent_class": "not-a-valid-class",
        }
        resp = requests.post(f"{REGISTRY_BASE}/agents", json=payload, headers=HEADERS)
        assert resp.status_code == 422, (
            f"Expected 422 for invalid agent_class, got {resp.status_code}: {resp.text}"
        )

    def test_create_missing_required_fields_returns_422(self):
        """Missing required fields (name, agent_class) → 422."""
        payload = {"slug": "test-missing-fields"}
        resp = requests.post(f"{REGISTRY_BASE}/agents", json=payload, headers=HEADERS)
        assert resp.status_code == 422, (
            f"Expected 422 for missing required fields, got {resp.status_code}: {resp.text}"
        )

    def test_create_agent_appears_in_list(self, test_agent):
        """Newly created agent shows up in the unfiltered list."""
        resp = requests.get(f"{REGISTRY_BASE}/agents", headers=HEADERS)
        assert resp.status_code == 200
        slugs = [item["slug"] for item in resp.json()["items"]]
        # The test agent may be soft-deleted depending on test order, so we
        # check without is_active filter (list includes all)
        assert TEST_SLUG in slugs, (
            f"{TEST_SLUG} not found in registry list. Slugs found: {slugs[:10]}"
        )


# ── POST /api/v1/registry/agents/upsert ───────────────────────────────────────


class TestUpsertAgent:
    _UPSTERT_SLUG = "test-upsert-pytest"

    @pytest.fixture(autouse=True)
    def setup_teardown(self):
        """Ensure clean slate before each test."""
        requests.delete(
            f"{REGISTRY_BASE}/agents/{self._UPSTERT_SLUG}",
            headers=HEADERS,
        )
        yield
        requests.delete(
            f"{REGISTRY_BASE}/agents/{self._UPSTERT_SLUG}",
            headers=HEADERS,
        )

    def test_upsert_creates_new_agent(self):
        """Upsert on unknown slug → creates agent (200)."""
        resp = requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Upsert Test Agent",
                "agent_class": "worker",
                "status": "idle",
                "is_active": True,
                "tmux_session": "test-upsert-session",
            },
            headers=HEADERS,
        )
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
        data = resp.json()
        assert data["upserted"] == self._UPSTERT_SLUG
        assert data["current"]["slug"] == self._UPSTERT_SLUG

    def test_upsert_creates_agent_persisted(self):
        """After upsert-create, GET confirms the agent exists."""
        requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Upsert Test Agent",
                "agent_class": "worker",
                "status": "active",
            },
            headers=HEADERS,
        )
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/{self._UPSTERT_SLUG}",
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "active"

    def test_upsert_updates_existing_agent(self):
        """Upsert on known slug → updates fields, doesn't 409."""
        # First create via POST
        requests.post(
            f"{REGISTRY_BASE}/agents",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Original Name",
                "agent_class": "worker",
                "status": "idle",
            },
            headers=HEADERS,
        )
        # Then upsert with updated status
        resp = requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Updated Name",
                "status": "active",
            },
            headers=HEADERS,
        )
        assert resp.status_code == 200, (
            f"Upsert on existing should be 200, got {resp.status_code}: {resp.text}"
        )
        # Verify the update persisted
        get_resp = requests.get(
            f"{REGISTRY_BASE}/agents/{self._UPSTERT_SLUG}",
            headers=HEADERS,
        )
        assert get_resp.json()["status"] == "active"
        assert get_resp.json()["name"] == "Updated Name"

    def test_upsert_partial_payload_merges(self):
        """Upsert with only status field updates only status, leaves name unchanged."""
        # Create with full data
        requests.post(
            f"{REGISTRY_BASE}/agents",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Preserved Name",
                "agent_class": "worker",
                "status": "idle",
                "tmux_session": "session-original",
            },
            headers=HEADERS,
        )
        # Upsert with only status
        requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={
                "slug": self._UPSTERT_SLUG,
                "status": "active",
            },
            headers=HEADERS,
        )
        # Verify name and tmux_session preserved, status updated
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/{self._UPSTERT_SLUG}",
            headers=HEADERS,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Preserved Name"
        assert data["status"] == "active"
        assert data["tmux_session"] == "session-original"

    def test_upsert_empty_body_returns_422(self):
        """Upsert with empty body → 422 (slug is required)."""
        resp = requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={},
            headers=HEADERS,
        )
        assert resp.status_code == 422, (
            f"Expected 422 for empty upsert (slug required), got {resp.status_code}: {resp.text}"
        )

    def test_upsert_invalid_agent_class_returns_422(self):
        """Upsert with invalid agent_class → 422."""
        resp = requests.post(
            f"{REGISTRY_BASE}/agents/upsert",
            json={
                "slug": self._UPSTERT_SLUG,
                "name": "Invalid Class Test",
                "agent_class": "not-a-valid-class",
            },
            headers=HEADERS,
        )
        assert resp.status_code == 422, (
            f"Expected 422 for invalid agent_class upsert, got {resp.status_code}: {resp.text}"
        )


# ── PATCH /api/v1/registry/agents/{slug} ─────────────────────────────────────


class TestUpdateAgent:
    # Track the original health_label so we can restore it
    _original_health_label = None

    def test_patch_health_label_on_dan_architect(self):
        """PATCH health_label → 200, field is reflected in response."""
        # Capture original value first
        get_resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert get_resp.status_code == 200
        TestUpdateAgent._original_health_label = get_resp.json().get("health_label")

        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/dan-architect",
            json={"health_label": "pytest-test-label"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["updated"] == "dan-architect"
        assert "health_label" in data["fields"]

    def test_patch_health_label_persisted(self):
        """After PATCH, GET confirms updated health_label is stored."""
        resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert resp.status_code == 200
        assert resp.json()["health_label"] == "pytest-test-label"

    def test_patch_restores_original_health_label(self):
        """Restore dan-architect's health_label to its original value."""
        original = TestUpdateAgent._original_health_label
        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/dan-architect",
            json={"health_label": original},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        # Verify restoration
        get_resp = requests.get(f"{REGISTRY_BASE}/agents/dan-architect", headers=HEADERS)
        assert get_resp.json()["health_label"] == original

    def test_patch_nonexistent_slug_returns_404(self):
        """PATCH on unknown slug → 404."""
        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/no-such-agent-xyzzy",
            json={"health_label": "ghost"},
            headers=HEADERS,
        )
        assert resp.status_code == 404, (
            f"Expected 404 for nonexistent slug, got {resp.status_code}: {resp.text}"
        )

    def test_patch_empty_body_returns_400(self, test_agent):
        """PATCH with no fields → 400 Bad Request."""
        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/{test_agent}",
            json={},
            headers=HEADERS,
        )
        assert resp.status_code == 400, (
            f"Expected 400 for empty patch, got {resp.status_code}: {resp.text}"
        )

    def test_patch_status_on_test_agent(self, test_agent):
        """PATCH status field on the test agent → 200."""
        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/{test_agent}",
            json={"status": "active"},
            headers=HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["updated"] == TEST_SLUG
        assert "status" in data["fields"]

    def test_patch_invalid_agent_class_returns_422(self, test_agent):
        """PATCH with invalid agent_class → 422 Unprocessable Entity."""
        resp = requests.patch(
            f"{REGISTRY_BASE}/agents/{test_agent}",
            json={"agent_class": "not-valid"},
            headers=HEADERS,
        )
        assert resp.status_code == 422, (
            f"Expected 422 for invalid agent_class patch, got {resp.status_code}: {resp.text}"
        )


# ── DELETE /api/v1/registry/agents/{slug} ────────────────────────────────────


class TestDeleteAgent:
    def test_delete_test_agent_returns_200(self, test_agent):
        """DELETE (soft) on test agent → 200 with is_active=False."""
        resp = requests.delete(
            f"{REGISTRY_BASE}/agents/{test_agent}", headers=HEADERS
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["slug"] == TEST_SLUG
        assert data["is_active"] is False
        assert data["status"] == "stopped"

    def test_delete_sets_is_active_false_in_db(self, test_agent):
        """After DELETE, GET confirms is_active=False in the registry."""
        resp = requests.get(f"{REGISTRY_BASE}/agents/{test_agent}", headers=HEADERS)
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_active"] is False
        assert data["status"] == "stopped"

    def test_delete_already_inactive_returns_200(self, test_agent):
        """Soft-deleting an already-inactive agent is idempotent → 200."""
        resp = requests.delete(
            f"{REGISTRY_BASE}/agents/{test_agent}", headers=HEADERS
        )
        assert resp.status_code == 200, resp.text
        # The API returns already_inactive=True in this case
        data = resp.json()
        assert "already_inactive" in data or data.get("is_active") is False

    def test_delete_nonexistent_slug_returns_404(self):
        """DELETE on unknown slug → 404."""
        resp = requests.delete(
            f"{REGISTRY_BASE}/agents/no-such-agent-xyzzy",
            headers=HEADERS,
        )
        assert resp.status_code == 404, (
            f"Expected 404 for nonexistent slug, got {resp.status_code}: {resp.text}"
        )


# ── GET /api/v1/registry/agents/{slug}/pulse ─────────────────────────────────


class TestAgentPulse:
    def test_pulse_dan_architect_returns_200(self):
        """Pulse for known agent dan-architect → 200."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/dan-architect/pulse", headers=HEADERS
        )
        assert resp.status_code == 200, resp.text

    def test_pulse_response_has_expected_shape(self):
        """Pulse response includes all required fields."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/dan-architect/pulse", headers=HEADERS
        )
        assert resp.status_code == 200
        data = resp.json()
        required = {"slug", "status", "pulse_files", "pulse_file_count"}
        missing = required - data.keys()
        assert not missing, f"Pulse response missing fields: {missing}"

    def test_pulse_slug_matches_requested(self):
        """Returned slug matches the requested slug."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/dan-architect/pulse", headers=HEADERS
        )
        assert resp.status_code == 200
        assert resp.json()["slug"] == "dan-architect"

    def test_pulse_file_count_matches_pulse_files_length(self):
        """pulse_file_count must equal len(pulse_files)."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/dan-architect/pulse", headers=HEADERS
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["pulse_file_count"] == len(data["pulse_files"]), (
            f"pulse_file_count={data['pulse_file_count']} but "
            f"len(pulse_files)={len(data['pulse_files'])}"
        )

    def test_pulse_nonexistent_slug_returns_404(self):
        """Pulse for unknown slug → 404."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/no-such-agent-xyzzy/pulse",
            headers=HEADERS,
        )
        assert resp.status_code == 404, (
            f"Expected 404 for nonexistent pulse, got {resp.status_code}: {resp.text}"
        )

    def test_pulse_last_pulse_db_is_string_or_null(self):
        """last_pulse_db is either a datetime string or null — never a raw object."""
        resp = requests.get(
            f"{REGISTRY_BASE}/agents/dan-architect/pulse", headers=HEADERS
        )
        assert resp.status_code == 200
        last_pulse = resp.json().get("last_pulse_db")
        assert last_pulse is None or isinstance(last_pulse, str), (
            f"last_pulse_db must be a string ISO timestamp or null, got: {type(last_pulse)}"
        )
