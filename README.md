# standup-os-api

FastAPI backend for StandupOS — sprint management, briefing generation, fleet registry.

## What's extracted here

- `standup_api.py` — main FastAPI entry point
- `standup_models.py` — Pydantic schemas (request/response)
- `standup_db.py` — asyncpg connection pool
- `standup_routes/` — all route modules (sprints, entities, initiatives, topics, protocol, etc.)
- `migrations/` — SQL schema migrations
- `shared/` — shared handlers (GitHub client, LLM config)
- `tests/` — API tests
- `docs/` — implementation plans

## API Base

Production: `https://morning-meeting-service-972463294798.us-central1.run.app`

## Local dev

```bash
cd standup-os-api
pip install -e .
uvicorn standup_api:app --reload --port 8010
```

## Environment vars

```bash
export STANDUP_OS_ROOT=/opt/standup-os
export DATABASE_URL=postgresql://user:pass@host:5432/standup_os
export STANDUP_API_KEY=...          # API authentication
export GITHUB_TOKEN=...             # GitHub API access
```

## Database

Run migrations in `migrations/` before first start.

## Key endpoints

| Category | Endpoints |
|----------|-----------|
| Sprints | `GET/POST /api/v1/sprints`, `GET /api/v1/sprints/{id}`, `PATCH /api/v1/sprints/{id}` |
| Prep | `POST /api/v1/sprints/{id}/prep/{done,working_on,messages,domain_assessment}` |
| Entities | `GET/POST /api/v1/entities`, `PATCH /api/v1/entities/{id}`, `POST /api/v1/entities/{id}/opinions` |
| Initiatives | `GET/POST /api/v1/initiatives`, signal-status endpoints |
| Topics | `GET/POST /api/v1/topics`, `PATCH /api/v1/topics/{id}` |
| Protocol | `POST /api/v1/protocol`, `GET /api/v1/protocol` |

## Auth

`X-API-Key` header via `STANDUP_API_KEY` env var. Public paths: `/`, `/health`, `/docs`, `/redoc`.

## Related repos

- [standup-os-core](https://github.com/drrozen-med/standup-os-core) — AI agent system
- [standup-os-infra](https://github.com/drrozen-med/standup-os-infra) — tmux/systemd deployment
