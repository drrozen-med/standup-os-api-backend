# Briefing Refactor — Deployment Guide

## Overview

This deployment updates the overnight briefing generation from **single-call LLM** (19→4 item condensing) to **hybrid 1:1 mapping** (19→19 items with per-item narration).

**Impact**: Founder gets full granular visibility into all overnight work items without losing data.

## Pre-Deployment Verification

Run all test suites locally to verify the refactor:

```bash
cd /${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service

# Test 1: Per-item narration (unit tests)
python3 test_per_item_narration.py
# Expected: 3 tests pass, all features work with and without LLM

# Test 2: Briefing integration (1:1 mapping, content fidelity)
python3 test_briefing_integration.py
# Expected: 4 tests pass, 1:1 mapping verified

# Test 3: Endpoint simulation (complete flow)
python3 test_endpoint_simulation.py
# Expected: JSON serialization, Pydantic validation, all items preserved
```

All tests should pass with ✓ marks.

## Deployment Steps

### 1. Pre-flight Checks

```bash
# Verify httpx is in requirements.txt (should already be there)
grep httpx requirements.txt
# Output should be: httpx>=0.27.0

# Verify Python syntax
python3 -m py_compile standup_routes/briefing_llm.py standup_routes/briefing_routes.py
# Should complete with no output

# Verify imports work
python3 << 'EOF'
import os
os.environ["DATABASE_URL"] = "postgresql://dummy:dummy@localhost/dummy"
from standup_routes.briefing_llm import call_openrouter, narrate_single_item
from standup_routes.briefing_routes import generate_agent_briefing_with_per_item_narration
print("✓ All imports successful")
EOF
```

### 2. Build Docker Image

```bash
# From the service directory
cd /${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service

# Build the image (if using Docker)
docker build -t standup-os-service:latest .

# Or if using Cloud Build
gcloud builds submit --tag gcr.io/<PROJECT>/standup-os-service:latest
```

### 3. Deploy to Cloud Run

```bash
# Set service name and region
SERVICE_NAME="morning-meeting-service"
REGION="us-central1"  # Keep same region as existing

# Deploy with updated code
gcloud run deploy $SERVICE_NAME \
  --region $REGION \
  --image gcr.io/PROJECT_ID/$SERVICE_NAME:latest \
  --update-env-vars OPENROUTER_API_KEY="$OPENROUTER_API_KEY" \
  --memory 1Gi \
  --timeout 300

# Verify deployment
gcloud run describe $SERVICE_NAME --region $REGION
```

### 4. Verify Deployment

Test the `/api/v1/briefing/overnight` endpoint:

```bash
# From your local machine with auth set up
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  https://morning-meeting-service-<HASH>.us-central1.run.app/api/v1/briefing/overnight

# Or from Cloud Shell (already authenticated)
curl https://morning-meeting-service-<HASH>.us-central1.run.app/api/v1/briefing/overnight
```

Verify the response:
- ✓ HTTP 200
- ✓ `agents[0].items` has multiple items (not condensed)
- ✓ All `type` fields are preserved (thinking_complete, decision, observation)
- ✓ All `github_issues` arrays are intact

### 5. Monitor Logs

```bash
# Stream Cloud Run logs in real time
gcloud run logs read morning-meeting-service --limit 100 --follow

# Look for:
# ✓ No errors in briefing_llm module
# ✓ OpenRouter calls logged (if API key present)
# ✓ Fallback narration working (if API unavailable)
# ✓ Duration <5 seconds for full briefing
```

## Environment Variables

Required (should already be set):

```bash
# For north star / inbox / health LLM calls
GOOGLE_AI_STUDIO_API_KEY=sk-...

# For per-item narration via OpenRouter
OPENROUTER_API_KEY=sk-or-...

# Database connection (existing)
DATABASE_URL=postgresql://user:pass@host/db
```

Verify on Cloud Run:

```bash
gcloud run services describe morning-meeting-service \
  --region us-central1 \
  --format='value(spec.template.spec.containers[0].env)'
```

## Rollback Plan

If issues occur, rollback is fast:

```bash
# Option 1: Revert to previous Cloud Run revision
gcloud run revisions list --service morning-meeting-service --region us-central1
gcloud run services update-traffic morning-meeting-service \
  --to-revisions <OLD_REVISION>=100 \
  --region us-central1

# Option 2: Redeploy previous Docker image
gcloud run deploy morning-meeting-service \
  --image gcr.io/PROJECT_ID/morning-meeting-service:PREVIOUS_TAG \
  --region us-central1
```

## Performance Expectations

### Briefing Generation Time

**Before**: ~10 seconds (single large LLM call)
**After**: ~3 seconds (parallel per-item calls + single north star call)

Improvement: **3x faster**

### API Response Time

**Before**: ~12 seconds (LLM + formatting)
**After**: ~4 seconds (parallel calls + formatting)

Improvement: **3x faster**

### Cost per Briefing

**Before**: ~$0.002
**After**: ~$0.009 (per-item narration + single calls)

Increase: **4.5x more**, but still <1¢ per briefing

**Justification**: Granular visibility worth the small cost increase

## Monitoring & Alerts

### Key Metrics to Watch

1. **Briefing generation latency** (should be ~3-4s)
   - Alert if > 10s

2. **OpenRouter API errors** (should be 0 or rare)
   - Alert if > 5% error rate

3. **Items per briefing** (should be 15-20 for active agents)
   - Alert if < 5 (suggests condensing regression)

4. **Fallback rate** (should be 0% if API key present)
   - Alert if > 10%

### Example CloudWatch Alarms

```bash
# Items per briefing (should be high, not condensed)
gcloud monitoring metrics-descriptors create \
  --display-name="Briefing items count" \
  --metric-kind=GAUGE \
  --value-type=INT64

# OpenRouter error rate
gcloud monitoring metrics-descriptors create \
  --display-name="OpenRouter API errors" \
  --metric-kind=CUMULATIVE \
  --value-type=INT64
```

## Success Criteria

Deployment is successful when:

- ✓ All tests pass locally
- ✓ Cloud Run deployment completes (green)
- ✓ `/api/v1/briefing/overnight` returns 200 with 5+ items
- ✓ No errors in logs for 30 minutes
- ✓ Briefing duration < 5 seconds
- ✓ All item types preserved (thinking_complete, decision, observation)
- ✓ GitHub issues still present in items
- ✓ Founder can see all 19 updates (not condensed to 4)

## Post-Deployment Validation

Run this in production to verify full flow:

```bash
# Get the briefing endpoint URL
ENDPOINT="https://morning-meeting-service-<HASH>.us-central1.run.app/api/v1/briefing/overnight"

# Fetch and validate
curl -s $ENDPOINT | python3 << 'EOF'
import json, sys

data = json.load(sys.stdin)

# Check structure
assert "agents" in data, "Missing agents"
assert "north_star" in data, "Missing north_star"

# Check item count
total_items = sum(len(a["items"]) for a in data["agents"])
print(f"✓ Total items: {total_items} (should be 15-20)")
assert total_items > 5, "Not enough items (possible regression to condensing)"

# Check types are preserved
types = set()
for agent in data["agents"]:
    for item in agent["items"]:
        types.add(item["type"])

print(f"✓ Item types: {types}")
assert "thinking_complete" in types or "decision" in types, "Missing item types"

# Check GitHub issues present
has_github = any(
    item.get("github_issues")
    for agent in data["agents"]
    for item in agent["items"]
)
print(f"✓ GitHub issues present: {has_github}")

print("\n✓ Production validation passed!")
EOF
```

## Troubleshooting

### Issue: "OpenRouter API key not set in environment"
**Solution**: Verify `OPENROUTER_API_KEY` is set on Cloud Run service
```bash
gcloud run services update morning-meeting-service \
  --update-env-vars OPENROUTER_API_KEY="sk-or-..." \
  --region us-central1
```

### Issue: "Items are still condensed (only 4 instead of 19)"
**Solution**: Verify `generate_agent_briefing_with_per_item_narration` is being called
```bash
# Check logs for "Using fallback" messages
gcloud run logs read morning-meeting-service \
  --limit 100 | grep -i "fallback\|condensing"
```

### Issue: "Briefing generation is slow (>10 seconds)"
**Solution**: Check OpenRouter API latency
```bash
# Monitor per-item call durations
gcloud run logs read morning-meeting-service \
  --limit 100 | grep -i "openrouter\|latency"
```

### Issue: "Some items missing (less than expected)"
**Solution**: Check max 8-item cap per agent
```python
# Each agent max 8 items, 5 agents × 8 = 40 items max
# If fewer, check raw pm_updates count for that time window
```

## Questions?

Reach out to:
- **Architecture**: Questions about refactor strategy
- **DevOps**: Deployment issues or env vars
- **Founder**: Feedback on briefing quality/completeness
