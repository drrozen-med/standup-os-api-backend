"""
Shared validation helpers for agent API submissions.

Enforces quality at the field level — not just "is it present" but "is it useful".
The API is opinionated: vague strings are rejected, numbers must be numbers.
"""

from typing import Any


VALID_AGENTS = {"rafael", "shani", "alex", "alex-fe", "dan", "itamar"}


def validate_agent(agent: str) -> list[str]:
    """Agent must be a known team member."""
    if agent not in VALID_AGENTS:
        return [f"Unknown agent '{agent}'. Valid: {', '.join(sorted(VALID_AGENTS))}"]
    return []


def validate_nonempty_string(value: str, field: str, min_words: int = 5) -> list[str]:
    """
    Reject empty strings and strings too short to be meaningful.
    min_words=5 prevents "retention will improve" passing as a metric statement.
    """
    errors = []
    stripped = (value or "").strip()
    if not stripped:
        errors.append(f"{field} is required and cannot be empty")
    elif len(stripped.split()) < min_words:
        errors.append(
            f"{field} is too vague ({len(stripped.split())} words). "
            f"Minimum {min_words} words required — be specific."
        )
    return errors


def validate_metric(metric: dict, prefix: str) -> list[str]:
    """
    Metrics must have a name, a baseline (number), a target (number), and a timeframe.
    Rejects: {"name": "retention", "baseline": "low", "target": "higher"}
    Accepts:  {"name": "D7 retention", "baseline": 0.31, "target": 0.36, "timeframe": "30 days"}
    """
    errors = []
    if not metric.get("name", "").strip():
        errors.append(f"{prefix}.name is required")
    if not isinstance(metric.get("baseline"), (int, float)):
        errors.append(f"{prefix}.baseline must be a number (current value). Got: {metric.get('baseline')!r}")
    if not isinstance(metric.get("target"), (int, float)):
        errors.append(f"{prefix}.target must be a number (goal value). Got: {metric.get('target')!r}")
    if not metric.get("timeframe", "").strip():
        errors.append(f"{prefix}.timeframe is required (e.g. '30 days', 'this sprint')")
    return errors


def validate_metrics_list(metrics: list[dict], field: str) -> list[str]:
    """At least one metric required. Each metric must pass validate_metric."""
    if not metrics:
        return [f"{field} must contain at least one metric with baseline and target numbers"]
    errors = []
    for i, m in enumerate(metrics):
        errors.extend(validate_metric(m, f"{field}[{i}]"))
    return errors


def validate_alternatives(alternatives: list[Any], field: str) -> list[str]:
    """At least two alternatives must be considered and each must explain why rejected."""
    if len(alternatives) < 2:
        return [
            f"{field} must contain at least 2 alternatives considered and rejected. "
            f"Got {len(alternatives)}. Think harder — what else could solve this?"
        ]
    errors = []
    for i, alt in enumerate(alternatives):
        if isinstance(alt, dict):
            if not alt.get("option", "").strip():
                errors.append(f"{field}[{i}].option is required")
            if not alt.get("rejected_because", "").strip():
                errors.append(f"{field}[{i}].rejected_because is required — why did you not choose this?")
        elif isinstance(alt, str):
            if len(alt.strip().split()) < 5:
                errors.append(f"{field}[{i}] is too brief — explain the alternative and why you rejected it")
    return errors


def validate_github_issue_ref(value: str, field: str) -> list[str]:
    """GitHub issue reference must be #NNN format."""
    if not value or not value.startswith("#"):
        return [f"{field} must start with # (e.g. '#1102'). Got: {value!r}"]
    try:
        int(value[1:])
    except ValueError:
        return [f"{field} must be #NNN (e.g. '#1102'). Got: {value!r}"]
    return []


def validate_assignee(assignee: str, field: str = "assignee") -> list[str]:
    """Worker assignee must be a known agent. Assignment is mandatory — no empty strings."""
    workers = {"rafael", "dan", "alex", "itamar", "shani"}
    if not assignee or not assignee.strip():
        return [f"{field} is required — every issue must be explicitly assigned to a worker"]
    if assignee.strip() not in workers:
        return [f"{field} must be one of: {', '.join(sorted(workers))}. Got: {assignee!r}"]
    return []
