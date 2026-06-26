#!/bin/bash
# Start morning-meeting-service with proper environment

set -a
source /${STANDUP_OS_ROOT:-/opt/standup-os}/credentials/env_files/.env.13-morning-meeting-service
set +a

# Override DATABASE_URL to use the correct one
export DATABASE_URL="postgresql://taxonomy_admin:NurseBridge2025Admin@34.126.168.55:5432/itamar_meeting"

cd /${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service
exec python3 main.py
