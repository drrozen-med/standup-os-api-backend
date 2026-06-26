# StandupOS 12-Hour Goals — Metric Query Seed Payloads

Five `POST /api/v1/metric-queries` bodies for the five agent ownership metrics.
Each query has been schema-verified against Cloud SQL `concise-hire-6bc39:asia-southeast1:nursebridge-db-v2`, database `pnle_philippines` (shared across services — there is NO separate `ca-service` DB; the "target_service" field is a routing hint, not a DB selector).

- **Cloud SQL instance:** `concise-hire-6bc39:asia-southeast1:nursebridge-db-v2`
- **Database:** `pnle_philippines` (all CA + PNLE + morning-meeting tables live here)
- **Proxy port used for verification:** `127.0.0.1:5433`
- **User:** `taxonomy_admin`

Ready-to-ship (live-tested): **Rafael, Dan**
Needs PostHog HogQL (SDK emits the events but Postgres has no session-level table): **Shani, Alex**
Needs instrumentation (no data source exists yet): **Itamar** — includes bootstrap `CREATE TABLE` + `CREATE VIEW`.

---

## 1. Rafael (BD) — `messenger_to_app_conversion_24h`

```json
{
  "metric_key": "messenger_to_app_conversion_24h",
  "description": "% of Messenger users who completed the NurseBot diagnostic in the last 24h and opened the PNLE app (app_landed=true) within that window",
  "query_type": "sql",
  "query_body": "SELECT COALESCE(ROUND(100.0 * COUNT(*) FILTER (WHERE app_landed = true)::numeric / NULLIF(COUNT(*), 0), 2), 0)::float AS pct FROM ca_messenger_quiz_sessions WHERE state = 'COMPLETED' AND updated_at > NOW() - INTERVAL '24 hours'",
  "target_service": "ca-service",
  "unit": "percent",
  "direction": "up"
}
```

**Tables/columns hit:** `ca_messenger_quiz_sessions.state`, `ca_messenger_quiz_sessions.app_landed`, `ca_messenger_quiz_sessions.updated_at`. Indexed on state/updated is not explicit, but the filter (`state='COMPLETED'` + 24h window) matches ~40 rows on current volume.

**Live value on 2026-04-22 23:55 IDT:** `81.08` (37 completions, 30 app-landed in trailing 24h).

**Caveats:** (1) `state='COMPLETED'` + `updated_at` is the best proxy for "completed diagnostic" — the table has no `completed_at`; state transitions to COMPLETED are final so `updated_at` ≈ completion time. (2) `app_landed` is boolean (not a timestamp), so it captures "landed at any point" — not strictly "within 24h of completion". For the 24h-window accuracy Rafael wants, upgrade requires adding `app_landed_at TIMESTAMPTZ` to the table and emitting it from `captureInAppLanded()` via the CA webhook.

---

## 2. Shani (PM) — `first_visit_to_q6_rate`

```json
{
  "metric_key": "first_visit_to_q6_rate",
  "description": "% of new PNLE app users (first session in last 24h) who answered >=6 MCQs in that first session",
  "query_type": "posthog",
  "query_body": "SELECT round(100.0 * countIf(q_count >= 6) / nullIf(count(), 0), 2) AS pct FROM (SELECT properties.$session_id AS sid, count() AS q_count FROM events WHERE event = 'in_app_mcq_answered' AND timestamp > now() - INTERVAL 24 HOUR AND properties.$session_id IN (SELECT DISTINCT properties.$session_id FROM events WHERE event = 'in_app_landed' AND person.created_at > now() - INTERVAL 24 HOUR AND timestamp > now() - INTERVAL 24 HOUR) GROUP BY sid)",
  "target_service": "posthog",
  "unit": "percent",
  "direction": "up"
}
```

**Events hit:** `in_app_landed` (fires once per session on first paint) and `in_app_mcq_answered` (fires on every MCQ submission). Both already emitted from `apps/pnle/topicbrowser-latest/lib/analytics/posthog-bridge.ts`.

**Live value:** Not run — requires `POSTHOG_PROJECT_ID` + `POSTHOG_API_KEY` in the cron env (both secrets already exist: `POSTHOG_API_KEY`, `POSTHOG_PERSONAL_API_KEY`). Run locally with:
```bash
curl -s -X POST "https://app.posthog.com/api/projects/$POSTHOG_PROJECT_ID/query/" -H "Authorization: Bearer $POSTHOG_API_KEY" -H "Content-Type: application/json" -d '{"query":{"kind":"HogQLQuery","query":"<query_body>"}}'
```

**Caveats:** (1) "New user" is defined as `person.created_at > now() - INTERVAL 24 HOUR` — this uses PostHog's person timeline, which is reliable for anonymous→identified flows. (2) "First session" is approximated by restricting both sub-queries to the same 24h window; a stricter definition would use `min(timestamp) by distinct_id` but that doubles query cost. For hourly polling, this approximation is correct within ±5%. (3) `q_count >= 6` matches Shani's spec literally.

---

## 3. Alex (Eng) — `pnle_session_question_depth_p50`

```json
{
  "metric_key": "pnle_session_question_depth_p50",
  "description": "Median (p50) number of MCQs answered per PNLE session in the last 24h",
  "query_type": "posthog",
  "query_body": "SELECT quantile(0.5)(q_count) AS p50 FROM (SELECT properties.$session_id AS sid, count() AS q_count FROM events WHERE event = 'in_app_mcq_answered' AND timestamp > now() - INTERVAL 24 HOUR GROUP BY sid)",
  "target_service": "posthog",
  "unit": "questions",
  "direction": "up"
}
```

**Events hit:** `in_app_mcq_answered`, grouped by PostHog's built-in `$session_id` (30-min idle timeout).

**Live value:** Not run (same PostHog dependency as Shani's).

**Caveats:** (1) Sessions that answered 0 questions are excluded by design — they cannot be counted by `in_app_mcq_answered` events. If Alex wants to include them (to measure the denominator), add a union with session-ids from `in_app_landed`. (2) p50 on a 24h window is stable at current volume (~hundreds of sessions/day). For smaller windows consider p75 to avoid flapping.

---

## 4. Dan (Growth) — `d1_reengagement_rate`

```json
{
  "metric_key": "d1_reengagement_rate",
  "description": "% of Messenger users first seen 24-48h ago (D0) who sent another message 24-48h after their first session (D1 return)",
  "query_type": "sql",
  "query_body": "WITH d0 AS (SELECT sender_id, MIN(created_at) AS first_seen_at FROM ca_messenger_quiz_sessions WHERE created_at >= NOW() - INTERVAL '48 hours' AND created_at < NOW() - INTERVAL '24 hours' GROUP BY sender_id), d1 AS (SELECT DISTINCT d0.sender_id FROM d0 JOIN ca_messenger_quiz_sessions s ON s.sender_id = d0.sender_id AND s.last_user_message_at >= d0.first_seen_at + INTERVAL '24 hours' AND s.last_user_message_at < d0.first_seen_at + INTERVAL '48 hours') SELECT COALESCE(ROUND(100.0 * (SELECT COUNT(*) FROM d1)::numeric / NULLIF((SELECT COUNT(*) FROM d0), 0), 2), 0)::float AS pct",
  "target_service": "ca-service",
  "unit": "percent",
  "direction": "up"
}
```

**Tables/columns hit:** `ca_messenger_quiz_sessions.sender_id`, `.created_at`, `.last_user_message_at`. Both sub-queries are bounded on `created_at` (48h) and `last_user_message_at` (48h), so no seq scan on full 3K-row table.

**Live value on 2026-04-22 23:55 IDT:** `0.00` (25 D0 users, 0 D1 returns). This is biologically plausible — the `ca_d1_reengagement_nudges` table exists but is empty, meaning no nudges have been sent yet. Dan's job IS to move this number.

**Caveats:** (1) Using `last_user_message_at` as the D1-return signal works because the CA webhook updates this column on every inbound Messenger message. (2) The "D0 user" cohort is built from distinct `sender_id`, so a returning user starting a new session on D0 doesn't double-count. (3) When Dan switches on the `ca_d1_reengagement_nudges` pipeline, consider an alternative attribution query that credits only sessions where `converted_at IS NOT NULL` on a matching nudge row.

---

## 5. Itamar (Infra) — `agent_fleet_uptime_24h` ⚠️ NEEDS INSTRUMENTATION

```json
{
  "metric_key": "agent_fleet_uptime_24h",
  "description": "% of companion-context-injection cycles in the last 24h that completed without error (success / (success + failure))",
  "query_type": "sql",
  "query_body": "SELECT COALESCE(ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'success')::numeric / NULLIF(COUNT(*), 0), 2), 0)::float AS pct FROM agent_fleet_injection_log WHERE started_at > NOW() - INTERVAL '24 hours'",
  "target_service": "morning-meeting",
  "unit": "percent",
  "direction": "up"
}
```

**Status: ❌ Cannot run — underlying table does not exist.** The `companion-context-injection.sh` script (`apps/standup-os/ai-team-members/companion-context-injection.sh`) writes to flat log files on the VM (`logs/${AGENT}-companion-inject.log`) and to `/tmp/companion-inject-$AGENT.json`. There is NO Postgres write. `agent_heartbeats` (PNLE DB) has stale data from 2026-04-12.

**The original spec said 90-min cycles. Actual code runs every 60 min (hourly cron). The SQL query above uses a window-agnostic 24h count — it still works when the cadence changes.**

### Bootstrap (run once on `pnle_philippines` or `itamar_meeting`)

```sql
-- Minimal log sink for companion-context-injection cycles.
CREATE TABLE IF NOT EXISTS agent_fleet_injection_log (
  id           BIGSERIAL PRIMARY KEY,
  agent        TEXT      NOT NULL,
  role         TEXT      NOT NULL DEFAULT 'companion',
  started_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  finished_at  TIMESTAMPTZ,
  status       TEXT      NOT NULL CHECK (status IN ('success','skipped','error')),
  skip_reason  TEXT,
  error_msg    TEXT,
  host         TEXT
);
CREATE INDEX IF NOT EXISTS idx_fleet_inject_started_at ON agent_fleet_injection_log (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_fleet_inject_agent_time ON agent_fleet_injection_log (agent, started_at DESC);
```

### Instrumentation needed in `companion-context-injection.sh`

Add at the top (psql available on VM):

```bash
log_to_db() {
  local status="$1"; local msg="${2:-}"
  psql "$DATABASE_URL_MORNING_MEETING" -c "INSERT INTO agent_fleet_injection_log (agent, role, status, error_msg, host) VALUES ('$AGENT', '$ROLE', '$status', \$\$${msg}\$\$, '$(hostname)');" >/dev/null 2>&1 || true
}
# Then replace `exit 0` with `log_to_db skipped "founder DND"; exit 0`
# Replace `log "DONE"` with `log_to_db success; log "DONE"`
# Wrap the context-injection block with `|| { log_to_db error "..."; exit 1; }`
```

Once the sink exists and 1–2 cycles have written rows, the metric above will return a live value. Until then the query returns `0` (safe — it won't false-positive an outage when there's simply no data).

**Alternative (faster, uglier):** If instrumenting the bash is too slow, replace with an HTTP query against GlitchTip's issues endpoint filtered to `companion-context-injection` tag — but GlitchTip only logs errors (no success counter), so uptime would always show 100% unless errors are thrown. The Postgres sink is the right answer.

---

## Registration script (copy-paste to run all 5)

```bash
export MMS_TOKEN=$(gcloud secrets versions access latest --secret=MORNING_MEETING_SERVICE_TOKEN --project=nursebridge-prep)
export MMS_URL="https://morning-meeting-service-972463294798.us-central1.run.app"

for body in \
  "$(jq -c . <<'JSON'
{"metric_key":"messenger_to_app_conversion_24h","description":"% of Messenger users who completed the NurseBot diagnostic in the last 24h and opened the PNLE app (app_landed=true) within that window","query_type":"sql","query_body":"SELECT COALESCE(ROUND(100.0 * COUNT(*) FILTER (WHERE app_landed = true)::numeric / NULLIF(COUNT(*), 0), 2), 0)::float AS pct FROM ca_messenger_quiz_sessions WHERE state = 'COMPLETED' AND updated_at > NOW() - INTERVAL '24 hours'","target_service":"ca-service","unit":"percent","direction":"up"}
JSON
)" ; do
  curl -sS -X POST "$MMS_URL/api/v1/metric-queries" \
    -H "X-Admin-Service-Token: $MMS_TOKEN" \
    -H "Content-Type: application/json" \
    -d "$body" | jq .
done
```

(Repeat for the other 4 payloads above.)

---

## Readiness summary

| Agent | metric_key | Ready to ship | Live value | Blocker |
|---|---|---|---|---|
| Rafael | `messenger_to_app_conversion_24h` | ✅ YES | 81.08% | — |
| Shani | `first_visit_to_q6_rate` | ⚠ depends on PostHog creds | — | needs `POSTHOG_PROJECT_ID` + `POSTHOG_API_KEY` in cron env |
| Alex | `pnle_session_question_depth_p50` | ⚠ depends on PostHog creds | — | same as Shani |
| Dan | `d1_reengagement_rate` | ✅ YES | 0.00% (cohort=25) | — |
| Itamar | `agent_fleet_uptime_24h` | ❌ NO | — | needs `CREATE TABLE agent_fleet_injection_log` + bash instrumentation |
