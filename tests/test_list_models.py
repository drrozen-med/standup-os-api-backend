"""
Unit tests for QW-1 Pydantic models — no DB required.

Covers:
- Required-field enforcement (ValidationError on missing fields)
- Allowlist enforcement (domain, severity, state, status)
- Guard-4 retro_metric_query schema validation (table/source/metric_fn allowlists)
"""

import pytest
from pydantic import ValidationError

from standup_routes.list_models import (
    BleedingPointSubmit, BleedingPointPatch,
    HypothesisSubmit, HypothesisPatch,
    ExperimentSubmit, ExperimentPatch,
    MetricAlertSubmit,
    RetroMetricQuery,
)


# ─────────────────────────────────────────────────────────────────────────────
# RetroMetricQuery — Guard 4
# ─────────────────────────────────────────────────────────────────────────────

def test_retro_metric_query_happy():
    q = RetroMetricQuery(
        source="psql.events",
        table="events",
        metric_fn="conversion_rate",
        group_by=["variant"],
        filter={"event": "signup_completed", "since_offset_hours": 24},
        min_sample_per_arm=200,
    )
    assert q.table == "events"
    assert q.metric_fn == "conversion_rate"


def test_retro_metric_query_rejects_off_allowlist_table():
    with pytest.raises(ValidationError) as ei:
        RetroMetricQuery(
            source="psql.events", table="users",  # not in allowlist
            metric_fn="count_distinct",
        )
    assert "allowlist" in str(ei.value).lower()


def test_retro_metric_query_rejects_invalid_source():
    with pytest.raises(ValidationError):
        RetroMetricQuery(source="bigquery", table="events", metric_fn="sum")


def test_retro_metric_query_rejects_invalid_metric_fn():
    with pytest.raises(ValidationError):
        RetroMetricQuery(source="psql.events", table="events", metric_fn="median")


def test_retro_metric_query_min_sample_must_be_positive():
    with pytest.raises(ValidationError):
        RetroMetricQuery(
            source="psql.events", table="events",
            metric_fn="sum", min_sample_per_arm=0,
        )


# ─────────────────────────────────────────────────────────────────────────────
# BleedingPointSubmit
# ─────────────────────────────────────────────────────────────────────────────

def test_bleeding_point_happy():
    bp = BleedingPointSubmit(
        domain="pm", detected_by="shani-spotter",
        severity="high", description="signups dropped 30%",
    )
    assert bp.domain == "pm"


def test_bleeding_point_missing_required():
    with pytest.raises(ValidationError):
        BleedingPointSubmit(domain="pm", detected_by="x", severity="high")  # no description


def test_bleeding_point_invalid_domain():
    with pytest.raises(ValidationError):
        BleedingPointSubmit(
            domain="biz-dev", detected_by="x", severity="high", description="x",
        )


def test_bleeding_point_invalid_severity():
    with pytest.raises(ValidationError):
        BleedingPointSubmit(
            domain="pm", detected_by="x", severity="urgent", description="x",
        )


def test_bleeding_point_patch_status_allowlist():
    BleedingPointPatch(status="addressed")
    with pytest.raises(ValidationError):
        BleedingPointPatch(status="closed")


# ─────────────────────────────────────────────────────────────────────────────
# HypothesisSubmit
# ─────────────────────────────────────────────────────────────────────────────

def test_hypothesis_happy():
    h = HypothesisSubmit(
        domain="funnel", generated_by="rafael-analyzer",
        hypothesis="Adding social proof above CTA lifts signup 5%",
    )
    assert h.proposed_experiment_type is None


def test_hypothesis_missing_text():
    with pytest.raises(ValidationError):
        HypothesisSubmit(domain="pm", generated_by="x")


def test_hypothesis_experiment_type_allowlist():
    HypothesisSubmit(domain="pm", generated_by="x",
                     hypothesis="test", proposed_experiment_type="copy")
    with pytest.raises(ValidationError):
        HypothesisSubmit(domain="pm", generated_by="x",
                         hypothesis="test", proposed_experiment_type="ui")


def test_hypothesis_patch_status_allowlist():
    HypothesisPatch(status="approved")
    with pytest.raises(ValidationError):
        HypothesisPatch(status="archived")


# ─────────────────────────────────────────────────────────────────────────────
# ExperimentSubmit
# ─────────────────────────────────────────────────────────────────────────────

VALID_RMQ = {
    "source": "psql.events", "table": "events",
    "metric_fn": "conversion_rate", "group_by": ["variant"],
    "filter": {"event": "signup_completed", "since_offset_hours": 24},
    "min_sample_per_arm": 200,
}


def test_experiment_happy():
    e = ExperimentSubmit(
        domain="funnel", authored_by="shani-build",
        problem_statement="Mobile signup conversion at 12%",
        retro_metric_query=VALID_RMQ,
    )
    assert e.min_sample_size == 200
    assert e.retro_metric_query.table == "events"


def test_experiment_missing_problem_statement():
    with pytest.raises(ValidationError):
        ExperimentSubmit(
            domain="pm", authored_by="x",
            retro_metric_query=VALID_RMQ,
        )


def test_experiment_missing_retro_metric_query():
    with pytest.raises(ValidationError):
        ExperimentSubmit(
            domain="pm", authored_by="x",
            problem_statement="test",
        )


def test_experiment_retro_metric_query_off_allowlist():
    bad = dict(VALID_RMQ)
    bad["table"] = "users"
    with pytest.raises(ValidationError):
        ExperimentSubmit(
            domain="pm", authored_by="x", problem_statement="t",
            retro_metric_query=bad,
        )


def test_experiment_invalid_domain():
    with pytest.raises(ValidationError):
        ExperimentSubmit(
            domain="ops", authored_by="x", problem_statement="t",
            retro_metric_query=VALID_RMQ,
        )


def test_experiment_patch_state_allowlist():
    ExperimentPatch(state="shipped")
    with pytest.raises(ValidationError):
        ExperimentPatch(state="completed")


def test_experiment_min_sample_size_must_be_positive():
    with pytest.raises(ValidationError):
        ExperimentSubmit(
            domain="pm", authored_by="x", problem_statement="t",
            retro_metric_query=VALID_RMQ, min_sample_size=0,
        )


# ─────────────────────────────────────────────────────────────────────────────
# MetricAlertSubmit
# ─────────────────────────────────────────────────────────────────────────────

def test_metric_alert_happy():
    a = MetricAlertSubmit(
        agent_slug="rafael-spotter", metric_name="signup_rate",
        baseline=0.15, current=0.10, severity="high",
    )
    assert a.severity == "high"


def test_metric_alert_missing_metric_name():
    with pytest.raises(ValidationError):
        MetricAlertSubmit(agent_slug="x", severity="low")


def test_metric_alert_invalid_severity():
    with pytest.raises(ValidationError):
        MetricAlertSubmit(agent_slug="x", metric_name="m", severity="critical")
