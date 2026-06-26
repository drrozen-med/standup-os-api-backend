#!/bin/bash
#####################################################################
# MORNING MEETING SERVICE - DEPLOYMENT TO CLOUD RUN
#
# Autonomous morning meeting orchestration with specialist consultants.
# Manages meeting scheduling, execution, action item extraction, and approval workflows.
#
# Usage:
#   ./deploy.sh --production                    # Deploy to production
#   ./deploy.sh --staging                      # Deploy to staging
#
# Port: 8005
# Database: morning_meeting (PostgreSQL)
# Integration: Mattermost, Claude API, GitHub/Plane
#
#####################################################################

# Strict error handling
set -e
set -o pipefail

# =============================================================================
# IMPORT SHARED UTILITIES
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHARED_LIB="$SCRIPT_DIR/../shared/lib/deploy_utils.sh"

if [ ! -f "$SHARED_LIB" ]; then
    echo "❌ ERROR: Shared utilities not found at: $SHARED_LIB"
    echo "   Expected path: services/shared/lib/deploy_utils.sh"
    exit 1
fi
# shellcheck source=/dev/null
source "$SHARED_LIB"

# =============================================================================
# CONFIGURATION
# =============================================================================

readonly BASE_PROJECT_ID="${PROJECT_ID:-nursebridge-prep}"
SERVICE_NAME="morning-meeting-service"
REGION="us-central1"
ENVIRONMENT="production"

# Parse arguments
while [[ "$#" -gt 0 ]]; do
    case $1 in
        --staging) ENVIRONMENT="staging" ;;
        --production) ENVIRONMENT="production" ;;
        *) log_error "Unknown option: $1"; exit 1 ;;
    esac
    shift
done

# Determine actual project ID based on environment
if [ "$ENVIRONMENT" = "staging" ]; then
    PROJECT_ID="${BASE_PROJECT_ID}-staging"
else
    PROJECT_ID="$BASE_PROJECT_ID"
fi

# Acquire deployment lock
log_section "Acquiring Deployment Lock"
acquire_deployment_lock "$SERVICE_NAME" || error_exit "Could not acquire deployment lock"

# Get git metadata
log_section "Collecting Git Metadata"
if get_git_metadata; then
    DEPLOYMENT_VERSION=$(create_deployment_version "$SERVICE_NAME")
    log_info "Deployment Version: $DEPLOYMENT_VERSION"
else
    DEPLOYMENT_VERSION="v1.0.0-$(date '+%Y%m%d_%H%M%S')"
    log_warning "Using timestamp-based version"
fi

log_section "Deploying Morning Meeting Service to Cloud Run"
log_info "Environment: $ENVIRONMENT"
log_info "Project: $PROJECT_ID"
log_info "Region: $REGION"
log_info "Version: $DEPLOYMENT_VERSION"

# Verify Docker is available
log_section "Docker Availability Check"
if ! command -v docker > /dev/null 2>&1; then
    log_error "❌ CRITICAL: Docker is NOT installed"
    log_error "Install Docker: https://www.docker.com/products/docker-desktop/"
    exit 1
fi

if ! sudo docker info > /dev/null 2>&1; then
    log_error "❌ Docker daemon is NOT running"
    exit 1
fi

log_success "Docker verified: $(docker --version)"

# Store current revision for rollback
log_section "Pre-Deployment Backup"
CURRENT_REVISION=$(gcloud run revisions list \
  --service=$SERVICE_NAME \
  --project=$PROJECT_ID \
  --region=$REGION \
  --format="value(name)" \
  --filter="status.conditions[0].status=True" 2>/dev/null | head -1)

if [ -n "$CURRENT_REVISION" ]; then
    log_info "Current healthy revision: $CURRENT_REVISION"
    BACKUP_AVAILABLE=true
else
    log_info "No current revision found (first deployment)"
    BACKUP_AVAILABLE=false
fi

# Check required secrets
log_section "Validating Required Secrets"

# Check for database secret
DB_SECRET=""
for secret_name in "MORNING_MEETING_DATABASE_URL" "morning-meeting-database-url" "DATABASE_URL"; do
    if gcloud secrets describe "$secret_name" --project="$PROJECT_ID" >/dev/null 2>&1; then
        DB_SECRET="$secret_name"
        log_success "✅ Found database secret: $secret_name"
        break
    fi
done

if [ -z "$DB_SECRET" ]; then
    log_error "❌ FATAL: Database secret not found!"
    log_error "Required: MORNING_MEETING_DATABASE_URL"
    log_error "Create with:"
    log_error "  echo -n 'postgresql://...' | gcloud secrets create MORNING_MEETING_DATABASE_URL \\"
    log_error "    --data-file=- --project=$PROJECT_ID"
    exit 1
fi

# Check for other required secrets
REQUIRED_SECRETS=("ANTHROPIC_API_KEY" "MATTERMOST_TOKEN" "OPENROUTER_API_KEY" "MATTERMOST_BOT_TOKEN")
for secret_name in "${REQUIRED_SECRETS[@]}"; do
    if gcloud secrets describe "$secret_name" --project="$PROJECT_ID" >/dev/null 2>&1; then
        log_success "✅ Found secret: $secret_name"
    else
        log_warning "⚠️  Secret not found: $secret_name"
        log_warning "Create with: gcloud secrets create $secret_name --project=$PROJECT_ID"
    fi
done

# Build and deploy
log_section "Step 1: Building Docker image"
IMAGE_REGISTRY="us-central1-docker.pkg.dev"
IMAGE_REPO="cloud-run-source-deploy"
IMAGE_TAG="${IMAGE_REGISTRY}/${PROJECT_ID}/${IMAGE_REPO}/${SERVICE_NAME}:latest"

# Bundle orchestrators so the fleet-control toolbelt trigger-cycle works in Cloud Run.
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
rm -rf orchestrators
cp -r "$REPO_ROOT/../apps/standup-os/ai-team-members" orchestrators

sudo docker build --platform linux/amd64 -f Dockerfile -t $IMAGE_TAG .
BUILD_RC=$?
rm -rf orchestrators  # clean up temp copy regardless of build outcome

if [ $BUILD_RC -ne 0 ]; then
    log_error "Docker build failed"
    exit 1
fi
log_success "Docker image built"

log_section "Step 2: Pushing to Artifact Registry"
sudo docker push $IMAGE_TAG

if [ $? -ne 0 ]; then
    log_error "Docker push failed"
    exit 1
fi
log_success "Image pushed successfully"

log_section "Step 3: Deploying to Cloud Run"

# Set up secrets and environment variables
SECRETS_ARGS="--set-secrets=DATABASE_URL=${DB_SECRET}:latest"

# Optional secrets (GitHub, Plane, OpenRouter, Mattermost)
for secret_name in "GITHUB_TOKEN" "GITHUB_WEBHOOK_SECRET" "PLANE_API_KEY" "OPENROUTER_API_KEY" "MATTERMOST_BOT_TOKEN" "GOOGLE_AI_STUDIO_API_KEY" "STANDUP_OS_FLEET_SENTRY_DSN" "PUSHOVER_TOKEN" "PUSHOVER_USER"; do
    if gcloud secrets describe "$secret_name" --project="$PROJECT_ID" >/dev/null 2>&1; then
        SECRETS_ARGS="$SECRETS_ARGS,$secret_name=$secret_name:latest"
        log_success "  Added secret: $secret_name"
    fi
done

# Environment variables
ENV_VARS="ENVIRONMENT=$ENVIRONMENT,PLATFORM=mattermost"

gcloud run deploy $SERVICE_NAME \
  --image $IMAGE_TAG \
  --platform managed \
  --region $REGION \
  --project $PROJECT_ID \
  --allow-unauthenticated \
  --port 8005 \
  --memory 512Mi \
  --cpu 1 \
  --timeout 300 \
  --max-instances 10 \
  --min-instances 0 \
  --set-env-vars="$ENV_VARS" \
  $SECRETS_ARGS

if [ $? -ne 0 ]; then
    log_error "Cloud Run deployment failed"
    log_deployment_audit "$SERVICE_NAME" "$ENVIRONMENT" "$DEPLOYMENT_VERSION" "FAILED"

    # Attempt rollback
    if [ "$BACKUP_AVAILABLE" = true ]; then
        log_section "🔄 ATTEMPTING ROLLBACK"
        gcloud run services update-traffic $SERVICE_NAME \
          --to-revisions="$CURRENT_REVISION=100" \
          --region=$REGION \
          --project=$PROJECT_ID
    fi
    exit 1
fi

# Get service URL
SERVICE_URL=$(gcloud run services describe $SERVICE_NAME \
  --region $REGION \
  --project $PROJECT_ID \
  --format="value(status.url)")

log_section "Step 4: Post-Deployment Verification"
log_info "Waiting for service to be ready..."
sleep 10

# Health check
log_info "Testing health endpoint..."
HEALTH_CHECK_PASSED=false
for i in {1..6}; do
    if curl -sf "$SERVICE_URL/health" > /dev/null 2>&1; then
        HEALTH_CHECK_PASSED=true
        break
    fi
    if [ $i -lt 6 ]; then
        log_info "Health check attempt $i/6 failed, retrying in 10s..."
        sleep 10
    fi
done

if [ "$HEALTH_CHECK_PASSED" = false ]; then
    log_error "❌ Health endpoint failed after 6 attempts"

    if [ "$BACKUP_AVAILABLE" = true ]; then
        gcloud run services update-traffic $SERVICE_NAME \
          --to-revisions="$CURRENT_REVISION=100" \
          --region=$REGION \
          --project=$PROJECT_ID
    fi

    log_deployment_audit "$SERVICE_NAME" "$ENVIRONMENT" "$DEPLOYMENT_VERSION" "FAILED"
    exit 1
fi
log_success "✅ Health endpoint responding"

# Test meeting creation
log_info "Testing meeting creation..."
MEETING_RESPONSE=$(curl -sf -X POST "$SERVICE_URL/v1/meeting" \
  -H "Content-Type: application/json" \
  -d '{"meeting_id":"test-meeting-001","participants":["alice","bob"],"rounds":2}' 2>/dev/null)

if [ $? -eq 0 ]; then
    log_success "✅ Meeting creation endpoint responding"
else
    log_warning "⚠️ Meeting creation endpoint not responding"
fi

log_deployment_audit "$SERVICE_NAME" "$ENVIRONMENT" "$DEPLOYMENT_VERSION" "SUCCESS"

echo ""
echo "🎉 Deployment successful!"
echo ""
echo "Service URL: $SERVICE_URL"
echo "Health: $SERVICE_URL/health"
echo "API Docs: $SERVICE_URL/docs"
echo "Approval Dashboard: $SERVICE_URL/approval"
echo "Version: $DEPLOYMENT_VERSION"
echo ""
echo "To start a meeting manually:"
echo "curl -X POST $SERVICE_URL/v1/meeting \\"
echo "  -H 'Content-Type: application/json' \\"
echo "  -d '{\"meeting_id\":\"daily-standup\",\"participants\":[\"alice\",\"bob\"]}'"
echo ""
echo "To schedule daily meetings:"
echo "curl -X POST $SERVICE_URL/v1/schedule \\"
echo "  -H 'Content-Type: application/json' \\"
echo "  -d '{\"meeting_id\":\"daily-standup\",\"cron_expression\":\"0 9 * * 1-5\",\"participants\":[\"alice\",\"bob\"]}'"