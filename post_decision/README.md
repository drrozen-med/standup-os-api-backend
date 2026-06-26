# Post-Decision Pipeline

## Overview

The **post-decision outbound pipeline** automatically propagates founder decisions from the StandupOS queue to external systems:

1. **GitHub** — Posts a decision comment and removes `needs:founder` label (optionally closes issue)
2. **Agents** — Auto-assigns the issue to the responsible agent and sends Mattermost DM
3. **Handover** — Updates handover tracking (`handover_status = 'notified'`) in the DB

**Trigger:** `POST /api/v1/founder/queue/{id}/decide` endpoint
**Execution:** Fire-and-forget background task (non-blocking)

---

## File Structure

```
services/13-morning-meeting-service/
├── post_decision/
│   ├── __init__.py             # Package entry, exports dispatch_decision
│   ├── config.py               # Toggles (DRY_RUN, POST_DECISION_ENABLED)
│   ├── models.py               # Data classes: DecisionContext, ActionResult, DispatchResult
│   ├── dispatcher.py           # Main orchestrator
│   ├── github.py               # GitHub actions: comment, label removal, close
│   ├── agents.py               # Agent assignment + Mattermost DM
│   └── handover_updater.py     # DB handover tracking update
└── standup_routes/
    └── founder_queue.py        # Modified: calls dispatch_decision as background task
```

---

## Configuration

Environment variables (optional):

| Variable | Default | Purpose |
|----------|---------|---------|
| `POST_DECISION_ENABLED` | `1` | Master toggle — set `0` to disable outbound actions (for debugging) |
| `POST_DECISION_DRY_RUN` | `0` | Set `1` to log actions without executing (safe testing) |
| `POST_DECISION_GITHUB_ACTION` | `comment` | Default GitHub action: `comment` (just comment) or `none` |
| `MATTERMOST_WEBHOOK_URL` | *unset* | If set, DMs are sent via webhook (else skipped with warning) |
| `GITHUB_REPO` | `NurseBridge/NurseBridge-prep` | Repository for gh CLI commands |

---

## Data Flow

```
Founder FE → POST /api/v1/founder/queue/{id}/decide
    ↓
DB: UPDATE founder_decision_queue SET status='decided', decision=..., handover_status='notified'
    ↓
Background task: dispatch_decision(id, action)
    ↓
┌─────────────────────────────────────────────────────────────┐
│ 1. GitHub:   remove_needs_founder_label(issue)              │
│             post_comment(issue, title, decision)            │
│             (optional) close_issue(issue)                    │
├─────────────────────────────────────────────────────────────┤
│ 2. Agents:   auto_assign_issue(context)                      │
│             notify_agents(context) → MM DM to blocked_agents│
├─────────────────────────────────────────────────────────────┤
│ 3. Handover: mark_notified(context) → UPDATE handover_status│
└─────────────────────────────────────────────────────────────────────┘
    ↓
Each step logs success/failure; overall result aggregated but not returned
to API caller (fire-and-forget). All failures are logged.
```

---

## Design Principles

- **Single Responsibility** — Each module handles one concern (GitHub, agents, handover)
- **Idempotency** — All operations safe to retry (label removal is no-op if absent; handover update is idempotent)
- **Best-Effort** — Failure in one step (e.g., MM DM) does not block others
- **Observable** — All actions logged with structured messages; failures include error details
- **Configurable** — Toggle via env vars; dry-run mode for safe testing

---

## Testing

### Unit tests (future)
- Mock `gh` CLI and verify correct args
- Mock DB and verify updates
- Mock Mattermost webhook and verify payloads

### Manual dry-run
```bash
export POST_DECISION_DRY_RUN=1
curl -X POST https://.../api/v1/founder/queue/25/decide \
  -H "X-API-Key: $KEY" \
  -d '{"decision": "Approve test"}'
# Check service logs — should show [DRY-RUN] for all actions
```

### Live smoke test
```bash
# On a test queue item (non-critical)
export POST_DECISION_DRY_RUN=0
curl -X POST .../decide ...
# Verify:
# - GitHub issue comment posted
# - needs:founder label removed
# - Agent receives MM DM
# - DB handover_status='notified' (already set)
```

---

## Error Handling

- **GitHub errors**: Logged; issue may lack comment/label removal — manual fix required
- **Agent assignment failures**: Logged; issue may be unassigned — needs manual assignment
- **Mattermost webhook failures**: Logged; agent may not get DM — follow-up via watchdog/nudge
- **DB errors**: Propagate — handover update failure logged, triggers alert

All errors are logged with `ERROR` level (except MM webhook misconfiguration which logs `WARNING` once).

---

## Observability

Log format (structured): `[PostDecision] <message>`

Key log lines:
- `Dispatching decision id=## for #ISSUE`
- `Commented on #ISSUE`, `Removed needs:founder from #ISSUE`, `Assigned #ISSUE to @agent`
- `Handover marked notified for #ISSUE`
- Errors include exception details

Future: Add metrics (Prometheus counters: decisions_total, github_success, agents_success, handover_success).

---

## Future Enhancements

- ✅ **Close issue automatically** based on decision context (config flag)
- ✅ **Agent auto-assignment** based on domain tags (currently blocked_agents only)
- ✅ **Retry logic** for transient failures (network, rate limits)
- ✅ **Webhook integration** with other systems (Slack, Discord)
- ✅ **Persistent outbox table** for guaranteed delivery (if needed)
- ✅ **Metrics & alerting** (failure rate >5% → pager)

---

## SSOT Alignment

- StandupOS SSOT §3 — Founder Decision Queue lifecycle
- StandupOS SSOT §4 — Handover protocol (watchdog uses handover_status columns)
- Design Philosophy: Loud failures, structured logging, idempotent operations
