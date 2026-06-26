#!/usr/bin/env bash
# QW-5 (#2586) — Register/refresh the Cloud Scheduler job that POSTs to
# /api/v1/digest/send at 06:00 PHT (= 22:00 UTC) daily.
#
# Critical denylist: target is FOUNDER_DM_CHANNEL_ID — never a public channel.
#
# Usage:
#   FOUNDER_DM_CHANNEL_ID=... STANDUP_API_KEY=... ./register_digest_cron.sh
set -euo pipefail

PROJECT="${PROJECT:-nursebridge-prep}"
REGION="${REGION:-us-central1}"
JOB_NAME="${JOB_NAME:-standup-os-daily-digest}"
SERVICE_URL="${SERVICE_URL:-https://morning-meeting-service-972463294798.us-central1.run.app}"

if [[ -z "${STANDUP_API_KEY:-}" ]]; then
  echo "STANDUP_API_KEY not set — required for X-API-Key header." >&2
  exit 1
fi

# 22:00 UTC = 06:00 PHT (UTC+8). Cloud Scheduler honors --time-zone, so we
# also accept Asia/Manila and let the scheduler do the conversion.
SCHEDULE="${SCHEDULE:-0 6 * * *}"
TZ="${TZ:-Asia/Manila}"

URI="${SERVICE_URL}/api/v1/digest/send"
BODY='{"dry_run": false}'

CMD=create
if gcloud scheduler jobs describe "$JOB_NAME" \
      --location="$REGION" --project="$PROJECT" >/dev/null 2>&1; then
  CMD=update
fi

gcloud scheduler jobs "$CMD" http "$JOB_NAME" \
  --project="$PROJECT" \
  --location="$REGION" \
  --schedule="$SCHEDULE" \
  --time-zone="$TZ" \
  --uri="$URI" \
  --http-method=POST \
  --headers="Content-Type=application/json,X-API-Key=${STANDUP_API_KEY}" \
  --message-body="$BODY" \
  --description="QW-5 #2586 daily founder digest at 06:00 PHT"

echo "OK: scheduler job '${JOB_NAME}' ${CMD}d ($SCHEDULE $TZ → $URI)"
