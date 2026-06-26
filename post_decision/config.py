"""
Configuration for post-decision outbound pipeline.

Environment variables (optional):
- POST_DECISION_ENABLED: "1" to enable outbound actions (default: 1)
- DRY_RUN: "1" to log actions without executing (default: 0)
- DEFAULT_GITHUB_ACTION: "comment" or "comment_and_close" (default: comment)
- MATTERMOST_CHANNEL: channel for agent notifications (default: #founder-decisions)
- AUTO_ASSIGN_AGENT: "1" to auto-assign based on blocked_agents (default: 1)
"""

import os

def get_env(name: str, default: str) -> str:
    return os.getenv(name, default)

POST_DECISION_ENABLED = get_env("POST_DECISION_ENABLED", "1") == "1"
DRY_RUN = get_env("POST_DECISION_DRY_RUN", "0") == "1"
DEFAULT_GITHUB_ACTION = get_env("POST_DECISION_GITHUB_ACTION", "comment")  # "comment" | "none"
MATTERMOST_CHANNEL = get_env("POST_DECISION_MM_CHANNEL", "founder-decisions")
AUTO_ASSIGN_AGENT = get_env("POST_DECISION_AUTO_ASSIGN", "1") == "1"

# GitHub action mapping
ACTION_COMMENT = "comment_issue"
ACTION_CLOSE = "close_issue"
ACTION_NONE = "none"

# Logging prefix
LOG_PREFIX = "[PostDecision]"
