# Overnight Briefing — TTS-Optimized Founder Summary

## Overview

The `GET /api/v1/briefing/overnight` endpoint generates a structured overnight summary of AI agent activity, optimized for text-to-speech narration on a bicycle commute.

**Purpose**: Give Dr. Rozen (founder) a 2-3 minute audio briefing covering:
- North Star metrics status (DAU, retention, completion)
- Agent overnight activity (thinking cycles, key decisions)
- Founder decision queue (items awaiting input)
- System health (incidents, restarts)

**Architecture**:
```
Database (12h of data)
  ↓
Data gathering functions (parallel queries)
  ↓
Pydantic models + formatting
  ↓
LLM enhancement (Gemini Flash) — optional, graceful fallback
  ↓
6-hour cache
  ↓
OvernightBriefing JSON (TTS-ready)
```

## Endpoints

### `GET /api/v1/briefing/overnight`

Returns the overnight briefing for the founder.

**Query Parameters**:
- `cached: bool` (default: `true`) — Use cached version if available
- `force_refresh: bool` (default: `false`) — Regenerate even if cache is fresh

**Response**:
```json
{
  "generated_at": "2026-04-11T06:00:00Z",
  "time_window": "22:00 → 06:00 PHT",
  "briefing_duration_minutes": 5,
  "north_star": {
    "metrics": [
      {
        "name": "DAU",
        "current": 18,
        "target": 400,
        "status": "at_risk",
        "tts_text": "DAU is significantly below target at 18 out of 400 users."
      }
    ],
    "tts_summary": "DAU at risk. Retention on track. MCQ completion off target."
  },
  "agents": [
    {
      "name": "shani",
      "role": "Product Manager",
      "thinking_cycles": 5,
      "decisions_made": 2,
      "tts_intro": "Overnight, Shani ran five thinking cycles and made two product decisions.",
      "items": [
        {
          "title": "Student funnel analysis",
          "tts_text": "Analyzed dropout patterns at assessment stage. Found 60% drop due to difficulty. Proposed adaptive scaling."
        }
      ]
    }
  ],
  "founder_inbox": [
    {
      "id": 1,
      "github_issue": "#1220",
      "title": "Approve MCQ replacement",
      "priority": "high",
      "days_waiting": 2.5
    }
  ],
  "agent_health": {
    "total_incidents": 1,
    "tts_summary": "One minor incident overnight. Alex had a timeout, resolved."
  }
}
```

### `POST /api/v1/briefing/generate`

Manually trigger briefing regeneration (runs in background).

**Response**:
```json
{
  "status": "queued",
  "message": "Briefing generation triggered in background"
}
```

### `GET /api/v1/briefing/health`

Check briefing generation health and cache status.

**Response**:
```json
{
  "status": "healthy",
  "briefing_date": "2026-04-11",
  "last_generated": "2026-04-11T06:00:00Z",
  "cache_expires": "2026-04-11T12:00:00Z"
}
```

## Data Sources

The briefing aggregates data from these PM tables:

| Table | Query | Purpose |
|-------|-------|---------|
| `pm_goals` | All active goals | North star metrics |
| `pm_updates` | Last 12 hours, `update_type IN ('thinking_complete', 'decision')` | Agent activity |
| `pm_sprint_objectives` | Last 12 hours | Sprint progress |
| `founder_decision_queue` | `status = 'pending'` | Items awaiting founder decision |
| `standup_health_escalations` | Last 12 hours | System incidents |
| `standup_strategic_observations` | Last 12 hours, non-empty | Strategic insights |

## LLM Enhancement (Optional)

If `GOOGLE_AI_STUDIO_API_KEY` is set, the briefing uses **Gemini Flash** to convert raw data into high-quality spoken narration:

- **Metric summaries**: "DAU is significantly below target at 18 out of 400 users — this is our biggest constraint."
- **Agent intros**: "Overnight, Shani ran five thinking cycles and explored three potential directions for the student funnel."
- **Item details**: Multi-sentence explanations of decisions and their impact
- **Health summaries**: Calm, factual incident summaries

**Fallback**: If the API key is missing or Gemini fails, the endpoint gracefully falls back to simple text formatting (still suitable for TTS, just less polished).

## Cache Strategy

- **Cache table**: `standup_briefing_cache` (auto-created)
- **TTL**: 6 hours per briefing
- **Key**: `briefing_date` (one cache entry per day)
- **Expiry**: Automatic stale check on each request

Query `?cached=false` to skip cache, `?force_refresh=true` to regenerate immediately.

## Testing

### 1. Mock Data Test (No DB Required)

```bash
cd services/13-morning-meeting-service
python test_briefing_output.py
```

Shows what briefing output looks like with mock data. Demonstrates:
- North star metric formatting
- Agent briefing structure
- Founder inbox items
- Complete JSON response

**Sample output** (excerpt):
```
Founder Inbox (2 items):
  • [HIGH] Approve MCQ replacement budget (#1220)
    Waiting: 2.5 days | Blocked: shani
  • [URGENT] Prioritize FRA partnership vs organic growth (#1221)
    Waiting: 0.5 days | Blocked: alex, rafael

Agent Health:
  1 incidents detected overnight.
```

### 2. Data Gathering Test (Requires DB)

```bash
python test_briefing.py
```

Tests database connectivity and checks which PM tables exist.

### 3. Live Endpoint Test

```bash
curl -s http://localhost:8005/api/v1/briefing/overnight | jq .
```

(Requires service running with valid DATABASE_URL and optionally GOOGLE_AI_STUDIO_API_KEY)

## Integration with TTS

The `OvernightBriefing` response is optimized for text-to-speech:

- **`tts_summary` fields**: Plain English, no jargon, suitable for voice reading
- **No code/filenames**: All examples use business terminology
- **Short sentences**: Max 2-3 sentences per item (16-30 word sentences)
- **Conversational tone**: Reads naturally when spoken aloud

**Example TTS narration** (end-to-end):

> "Overnight briefing for Thursday, April 11th. North Star status: DAU is significantly below target at 18 users out of our 400 goal — this is our biggest constraint. D7 retention is on track at 31 percent. MCQ completion is off target at 4 students completed out of 50.
>
> Agent activity. Shani ran five thinking cycles overnight and made two key product decisions. Overnight, Shani explored three potential directions for the student funnel. She analyzed dropout patterns at the assessment stage and found a 60 percent dropout rate due to difficulty. She proposed implementing adaptive difficulty scaling.
>
> Founder inbox. One high-priority item waiting for approval: the MCQ replacement budget of 800 dollars. One urgent decision awaiting input: should we prioritize FRA partnership development or student funnel optimization?
>
> Agent health. One minor incident overnight. Alex experienced a request timeout during data sync. The issue was resolved. All other systems healthy."

## Configuration

**Environment Variables**:

| Variable | Purpose | Required |
|----------|---------|----------|
| `DATABASE_URL` | PostgreSQL connection string | ✓ |
| `GOOGLE_AI_STUDIO_API_KEY` | Gemini API key for TTS enhancement | Optional |
| `STANDUP_API_KEY` | Service-to-service auth | Optional (dev only) |

**Set in Cloud Run**:

```bash
gcloud run deploy morning-meeting-service \
  --set-env-vars DATABASE_URL=postgresql://... \
  --set-env-vars GOOGLE_AI_STUDIO_API_KEY=sk-...
```

## Performance

- **Data gathering**: ~500ms (parallel queries)
- **LLM enhancement**: ~2-5 seconds (5 API calls to Gemini, parallelizable)
- **Total E2E (uncached)**: ~3-6 seconds
- **Cached response**: ~50ms

**Optimization opportunities**:
- Batch LLM calls (single request for all summaries)
- Parallel LLM calls during data gathering
- Background refresh 30 minutes before TTL expires

## Monitoring & Debugging

### Check cache status
```bash
curl http://localhost:8005/api/v1/briefing/health
```

### Force refresh
```bash
curl -X POST http://localhost:8005/api/v1/briefing/generate
```

### View logs
```bash
gcloud logging read "resource.labels.service_name=morning-meeting-service AND textPayload=~'briefing'" --limit 50
```

## Files

- `standup_routes/briefing_routes.py` — Main endpoint and data gathering
- `standup_routes/briefing_llm.py` — LLM enhancement (Gemini Flash)
- `standup_api.py` — Router registration
- `test_briefing_output.py` — Mock data test (recommended first run)
- `test_briefing.py` — Database connectivity test

## Next Steps

1. **Deploy to staging** and test with real database
2. **Verify LLM output quality** with GOOGLE_AI_STUDIO_API_KEY set
3. **Add cron job** to trigger `POST /api/v1/briefing/generate` daily at 05:50 PHT (10 minutes before 06:00 briefing time)
4. **Wire to TTS frontend** — call endpoint, read `tts_summary` and `tts_intro` fields aloud
5. **Monitor latency** — set alert if generation takes >10 seconds

---

**SSOT**: `docs/SSOTs/STANDUP_OS_SSOT.md`
