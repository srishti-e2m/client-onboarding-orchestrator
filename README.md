# Fieldwork — Client Onboarding Orchestrator

An agency-ready multi-agent client onboarding audit system. A new client signs, a human approves a tailored plan, **4 specialists run in parallel** (`Website`, `SEO`, `Social`, `Competitors`) inside strict **anti-loop and concurrency limits**, failures are handled honestly as **unknown**, findings are **deduplicated with deterministic code**, and account managers get one **proof-backed report with follow-up chat**.

## Live Deployment

- **Frontend (Vercel):** https://client-onboarding-orchestrator.vercel.app
- **Backend API (Railway):** https://client-onboarding-orchestrator-production.up.railway.app
- **API Docs (Swagger):** https://client-onboarding-orchestrator-production.up.railway.app/docs
- **Health & Live Limits:** https://client-onboarding-orchestrator-production.up.railway.app/health

## Quick Start (One Command)

```bash
cp .env.example .env
docker compose up --build
```

- **Frontend (Next.js):** http://localhost:3000
- **Backend API (FastAPI):** http://localhost:8000/docs
- **Health + Live Guardrails:** http://localhost:8000/health
- **Seeded clients loaded automatically:** Third Wave Coffee (`Sample A`), Blue Tokai Coffee Roasters (`Sample B`)

> Note: We replaced heavy Celery setup with a **lightweight Redis queue + bounded async worker container** (`worker` in `docker-compose.yml`). It starts in seconds, still isolates background work from FastAPI, and enforces hard concurrency caps (`MAX_CONCURRENT_WORKERS=4`, `MAX_CONCURRENT_RUNS=3`). If Redis is absent (e.g., unit tests), FastAPI cleanly falls back to an in-process bounded semaphore pool.

## Database Schema

```mermaid
erDiagram
  clients ||--o{ plans : has
  plans ||--o{ runs : launches
  runs ||--|{ tasks : executes
  runs ||--o{ evidence : stores
  runs ||--o{ peer_requests : routes
  runs ||--o{ findings : merges_into
  runs ||--|| reports : locks_one
  runs ||--o{ messages : records
  runs ||--o{ reviews : tracks
```

## Explicit Safety & Anti-Loop Limits

All limits are enforced in `backend/app/services/limits.py` and exposed live at `GET /api/limits`:

| Limit | Default | Purpose |
| --- | --- | --- |
| `MAX_RETRIES_PER_TASK` | `1` | Stops infinite retry loops (temporary errors only) |
| `MAX_PEER_QUESTIONS_PER_RUN` | `1` | Prevents open-ended specialist ↔ orchestrator loops |
| `MAX_PEER_HOPS` | `1` | Blocks recursive agent-to-agent calls |
| `MAX_ORCHESTRATOR_LOOPS` | `1` | Guarantees termination with partial report |
| `MAX_CONCURRENT_WORKERS` | `4` | Caps parallel specialist execution per audit |
| `MAX_CONCURRENT_RUNS` | `3` | Protects worker memory under simultaneous clients |
| `TOOL / MODEL / PEER / ATTEMPT / RUN` | `10s / 20s / 5s / 45s / 120s` | Smallest remaining budget always wins |

## 2-Minute Demo Walkthrough

1. Open http://localhost:3000 (Third Wave Coffee pre-selected).
2. Click **Generate plan →** (zero tasks start yet; review the 4 specialists and anti-loop caps).
3. Keep **Force Social timeout twice** selected (optionally test **Try $0.30 cap** over-budget gate) and click **Approve & run**.
4. Watch all 4 lanes overlap while Social retries alone (1 retry cap) and **SEO → Orchestrator → Website** exchanges `E2`.
5. Inspect the chaptered **Partial report (`3/4`)**: click **Why merged?**, open **E1 Parking FAQ**, **Flag** P1, save a note, ask **`Is parking confirmed?`** and **`What was our ad spend?`**.
6. Click **Reset**, switch to **Blue Tokai Coffee Roasters**, select **All succeed**, and verify `4/4` → `3` actions (`32%`, `50%` step loss).

## Demo Login Credentials

All `/api/*` audit routes require a signed Bearer token from `POST /api/auth/login` (PBKDF2-SHA256 hashed passwords stored in the `users` table):

| Role | Email | Password |
| --- | --- | --- |
| Account Manager | `manager@fieldwork.demo` | `FieldworkDemo!2026` |
| Mentor Reviewer | `mentor@fieldwork.demo` | `MentorView!2026` |

## Deployment (Vercel + Railway)

- **Backend + Worker + PostgreSQL + Redis → Railway:** Deploy `backend/` as API service (`alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`), optionally add a second service with `python -m app.services.worker`, attach Railway PostgreSQL and Redis.
- **Frontend → Vercel:** Point project root to `frontend/`, set `NEXT_PUBLIC_API_URL` to your Railway backend URL.
- **Live URL:** Add your deployed Vercel URL here after Railway + Vercel provisioning (`https://<your-app>.vercel.app`).

## Connectors, Live Scraping, LLM & Website MCP

Inspect live connector readiness anytime inside the app (**Architecture & limits**) or at `GET /api/connectors/status`:

- **Default demo mode (`LIVE_FETCH_ENABLED=false`, `LLM_PROVIDER=none`):** Deterministic curated observations + template summary so demos never break if a public café site changes or no API key is set.
- **Live HTTP scraping (`LIVE_FETCH_ENABLED=true`):** Runs SSRF-allowlisted `httpx` + `BeautifulSoup4` read-only checks (`backend/app/services/specialists.py`, 10s timeout).
- **Social tool:** Always runs real copy/destination alignment analysis (`compare_social_post`) — no private API needed.
- **Website Audit MCP (`MCP_SERVER_URL=https://...`):** Optional JSON-RPC 2.0 read-only adapter (`backend/app/services/mcp_adapter.py`) restricted strictly to `MCP_ALLOWED_TOOLS`.
- **Server-side Model API (`LLM_PROVIDER=openai|gemini` + key):** Polishes executive summaries (`backend/app/services/llm.py`, 20s timeout) with automatic deterministic fallback.

## Running Tests Locally

```bash
cd backend
pip install -r requirements.txt
DATABASE_URL=sqlite:///./test.db REDIS_URL="" pytest -q
ruff check app tests
```

```bash
cd frontend
npm install
npm run typecheck
npm run build
```

## Repo Layout

Matches the standard template: `frontend/`, `backend/app/{api,services,models,prompts}`, `backend/migrations/`, `backend/tests/`, `seed/`, `docker-compose.yml`, `.github/workflows/ci.yml`, `.env.example`, `README.md`, `DECISIONS.md`.
