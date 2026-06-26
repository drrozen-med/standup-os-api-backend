# Overnight Briefing — Quick Start

## Test It Locally (No Database Required)

```bash
cd services/13-morning-meeting-service

# Run the mock data test
python test_briefing_output.py
```

This generates a complete briefing with mock data and shows:
- North Star metrics summary
- Agent activity (3 agents with cycles and decisions)
- Founder inbox items (pending decisions)
- Health incident tracking
- Full JSON response

Expected output: ~150 lines showing briefing summary + formatted JSON.

## Deploy to Cloud Run

### Prerequisites
- `DATABASE_URL` env var (required) pointing to PostgreSQL with PM tables
- `GOOGLE_AI_STUDIO_API_KEY` (optional) for LLM enhancement

### Deploy Command
```bash
gcloud run deploy morning-meeting-service \
  --source . \
  --set-env-vars DATABASE_URL=postgresql://... \
  --set-env-vars GOOGLE_AI_STUDIO_API_KEY=sk-... \
  --region us-central1 \
  --memory 512Mi \
  --timeout 30s
```

### Test Endpoint
```bash
# Get briefing (uses cache if available)
curl https://morning-meeting-service-*.run.app/api/v1/briefing/overnight \
  -H "X-API-Key: ${STANDUP_API_KEY}"

# Force refresh
curl -X POST https://morning-meeting-service-*.run.app/api/v1/briefing/generate \
  -H "X-API-Key: ${STANDUP_API_KEY}"

# Check health
curl https://morning-meeting-service-*.run.app/api/v1/briefing/health \
  -H "X-API-Key: ${STANDUP_API_KEY}"
```

## Set Up Daily Cron

Schedule the briefing to regenerate every day at 05:50 PHT (10 minutes before 06:00 briefing time).

Using Cloud Scheduler:
```bash
gcloud scheduler jobs create http briefing-daily \
  --schedule "50 5 * * *" \
  --time-zone "Asia/Manila" \
  --uri "https://morning-meeting-service-*.run.app/api/v1/briefing/generate" \
  --http-method POST \
  --oidc-service-account-email morning-meeting-service@*.iam.gserviceaccount.com \
  --oidc-token-audience "https://morning-meeting-service-*.run.app"
```

## Response Structure

The endpoint returns `OvernightBriefing` with these fields:

```json
{
  "generated_at": "2026-04-11T06:00:00Z",
  "time_window": "22:00 → 06:00 PHT",
  "briefing_duration_minutes": 5,
  "north_star": {
    "metrics": [...],
    "tts_summary": "DAU is off target..."  ← Speak this
  },
  "agents": [
    {
      "name": "shani",
      "tts_intro": "Overnight, Shani ran five cycles...",  ← Speak this
      "items": [
        {
          "title": "...",
          "tts_text": "..."  ← Speak this
        }
      ]
    }
  ],
  "founder_inbox": [...],
  "agent_health": {
    "tts_summary": "All systems healthy..."  ← Speak this
  }
}
```

**TTS Fields** (ready for voice):
- `north_star.tts_summary` — Metrics status (1-2 sentences)
- `agents[*].tts_intro` — Agent activity intro
- `agents[*].items[*].tts_text` — Work item details
- `agent_health.tts_summary` — Health status

## Files

| File | Purpose |
|------|---------|
| `standup_routes/briefing_routes.py` | Main endpoint (550 lines) |
| `standup_routes/briefing_llm.py` | LLM enhancement (240 lines) |
| `test_briefing_output.py` | Mock data test (run this first!) |
| `test_briefing.py` | DB connectivity test |
| `BRIEFING_README.md` | Full documentation |
| `BRIEFING_QUICK_START.md` | This file |

## Troubleshooting

**Missing GOOGLE_AI_STUDIO_API_KEY**: Endpoint still works, but falls back to simple text (not LLM-enhanced). Log message: "GOOGLE_AI_STUDIO_API_KEY not set — LLM enhancement disabled"

**Database connection fails**: Check DATABASE_URL format and firewall rules. Test with `python test_briefing.py`.

**Slow response (>10 seconds)**: Likely LLM timeouts. Check Gemini API status and increase timeout in LLM module if needed.

**Cache not working**: Check `standup_briefing_cache` table exists. Endpoint auto-creates it on first request.

## Monitoring

```bash
# View logs
gcloud logging read "resource.labels.service_name=morning-meeting-service" --limit 50

# Check recent briefing generation time
gcloud logging read "textPayload=~'briefing.*generated'" --limit 10

# Monitor LLM costs
# (Check Google Cloud Billing for Generative Language API usage)
```

## Next: Wire to TTS

Once endpoint is live, call it from frontend and play `tts_summary`/`tts_intro` fields via:
- ElevenLabs API
- Google Cloud Text-to-Speech
- macOS `say` command (local)
- Anthropic Voices (if available)

Example Python:
```python
import requests

resp = requests.get("https://morning-meeting-service-*.run.app/api/v1/briefing/overnight")
briefing = resp.json()

# Collect all TTS text
tts_texts = [
    briefing['north_star']['tts_summary'],
    *(agent['tts_intro'] for agent in briefing['agents']),
    briefing['agent_health']['tts_summary'],
]

# Speak (example with ElevenLabs)
for text in tts_texts:
    speak_with_elevenlabs(text)
```

---

**Documentation**: See `BRIEFING_README.md` for full architecture, performance, and deployment details.
