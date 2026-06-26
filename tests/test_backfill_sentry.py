"""
Wave A PR2 — A3 tests: backfill scripts capture exceptions to Sentry.

Three roundtrip tests, one per script:
  - backfill_pm_thinking.py
  - backfill_experiments_from_gh.py
  - cost-cap-kill-switch.sh

Each test runs the script in a subprocess with FORCE_SENTRY_TEST=1 (or
SENTRY_FORCE_FAIL=1 for bash) + SENTRY_TEST_RUN_ID=<uuid>, then polls Sentry
for an event tagged with that test_run_id. We assert:
  - the script exited non-zero (the sentry capture happens before re-raise)
  - the Sentry event arrived
  - it carries the expected `script=...` tag

Gated on RUN_SENTRY_ROUNDTRIP=1 + SENTRY_DSN + SENTRY_PERSONAL_AUTH_TOKEN.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))


def _require_roundtrip_env():
    if os.environ.get("RUN_SENTRY_ROUNDTRIP") != "1":
        pytest.skip("Set RUN_SENTRY_ROUNDTRIP=1 to enable Sentry roundtrip tests")
    for var in ("SENTRY_DSN", "SENTRY_PERSONAL_AUTH_TOKEN"):
        if not os.environ.get(var):
            pytest.skip(f"{var} required for Sentry roundtrip tests")


def _get_event_tags(issue_id: str) -> dict:
    from sentry_helpers import _CTX
    token = os.environ["SENTRY_PERSONAL_AUTH_TOKEN"]
    url = f"https://sentry.io/api/0/issues/{issue_id}/tags/"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, context=_CTX, timeout=10) as resp:
        return {t.get("key"): t for t in json.loads(resp.read())}


def _wrap_script_to_inject_test_run_id(script_basename: str) -> str:
    """Build a python -c that imports the script's module after monkey-patching
    sentry_sdk.set_tag to also stamp test_run_id from env. Cleaner: use scope.

    Simpler: we call the script directly; the script's wrapper calls
    sentry_sdk.set_tag(script=...). We add a custom event by ALSO setting a
    SENTRY_TEST_RUN_ID env var that the script-init code checks.

    To avoid editing every script with test-only logic, we instead use a
    sitecustomize-style wrapper: prepend a tiny .pth-equivalent via PYTHONSTARTUP
    that registers an at-init hook. But simpler still — see implementation in
    the test functions: we run the script with `python -c` and import-then-call,
    setting a global tag before invoking main.
    """
    return script_basename


def _run_python_script_with_sentry(script_path: Path, test_run_id: str, script_tag: str) -> int:
    """Run a python backfill script in a subprocess so its __main__ wrapper
    fires. We inject test_run_id by wrapping it: a tiny driver that imports
    sentry_sdk, sets the test_run_id tag globally, then execs the script.
    """
    driver = (
        "import os, sys, runpy, sentry_sdk\n"
        "dsn = os.environ.get('SENTRY_DSN','').strip()\n"
        "if dsn:\n"
        "    sentry_sdk.init(dsn=dsn, traces_sample_rate=0, send_default_pii=False)\n"
        f"    sentry_sdk.set_tag('test_run_id', {test_run_id!r})\n"
        f"    sentry_sdk.set_tag('test_kind', 'a3_backfill_{script_tag}')\n"
        # Now run the script as __main__. Its wrapper will see the env vars and
        # raise; its capture_exception will piggy-back on the already-init'd
        # client (which has our test_run_id tag set globally).
        f"runpy.run_path({str(script_path)!r}, run_name='__main__')\n"
    )
    env = os.environ.copy()
    env["FORCE_SENTRY_TEST"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", driver],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return proc.returncode


@pytest.mark.sentry_roundtrip
def test_backfill_pm_thinking_captures_to_sentry():
    _require_roundtrip_env()
    test_run_id = f"a3-pm-thinking-{uuid.uuid4()}"
    script = REPO_ROOT / "services" / "13-morning-meeting-service" / "scripts" / "backfill_pm_thinking.py"
    rc = _run_python_script_with_sentry(script, test_run_id, "pm_thinking")
    assert rc != 0, "script should exit non-zero after FORCE_SENTRY_TEST"

    import sentry_sdk
    sentry_sdk.flush(timeout=10)

    from sentry_helpers import assert_sentry_event_arrived
    issue = assert_sentry_event_arrived(test_run_id, timeout=60)
    tags = _get_event_tags(issue["id"])
    assert "script" in tags
    script_vals = [v.get("value") for v in tags["script"].get("topValues", [])]
    assert "backfill_pm_thinking" in script_vals, f"unexpected script tag: {script_vals}"


@pytest.mark.sentry_roundtrip
def test_backfill_experiments_from_gh_captures_to_sentry():
    _require_roundtrip_env()
    test_run_id = f"a3-gh-{uuid.uuid4()}"
    script = REPO_ROOT / "services" / "13-morning-meeting-service" / "scripts" / "backfill_experiments_from_gh.py"
    rc = _run_python_script_with_sentry(script, test_run_id, "gh_experiments")
    assert rc != 0, "script should exit non-zero after FORCE_SENTRY_TEST"

    import sentry_sdk
    sentry_sdk.flush(timeout=10)

    from sentry_helpers import assert_sentry_event_arrived
    issue = assert_sentry_event_arrived(test_run_id, timeout=60)
    tags = _get_event_tags(issue["id"])
    assert "script" in tags
    script_vals = [v.get("value") for v in tags["script"].get("topValues", [])]
    assert "backfill_experiments_from_gh" in script_vals, f"unexpected script tag: {script_vals}"


@pytest.mark.sentry_roundtrip
def test_cost_cap_kill_switch_captures_to_sentry():
    """Bash: ERR trap fires inline python helper that captures + flushes."""
    _require_roundtrip_env()
    test_run_id = f"a3-killswitch-{uuid.uuid4()}"
    script = REPO_ROOT / "apps" / "standup-os" / "scripts" / "cost-cap-kill-switch.sh"
    env = os.environ.copy()
    env["SENTRY_FORCE_FAIL"] = "1"
    env["SENTRY_TEST_RUN_ID"] = test_run_id
    env["COST_CAP_DRY_RUN"] = "1"
    proc = subprocess.run(
        ["bash", str(script)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0, "kill-switch must fail when SENTRY_FORCE_FAIL=1"

    from sentry_helpers import assert_sentry_event_arrived
    issue = assert_sentry_event_arrived(test_run_id, timeout=60)
    tags = _get_event_tags(issue["id"])
    assert "script" in tags
    script_vals = [v.get("value") for v in tags["script"].get("topValues", [])]
    assert "cost-cap-kill-switch.sh" in script_vals, f"unexpected script tag: {script_vals}"
