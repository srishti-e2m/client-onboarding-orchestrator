# Fieldwork — Client Onboarding Orchestrator

An agency-ready multi-agent client onboarding audit platform. When a new client signs, an account manager submits a brief, reviews and approves a tailored 4-specialist plan, watches **Website, SEO, Social, and Competitors run in parallel** inside strict **anti-loop and concurrency limits**, sees failures reported honestly as **unknown**, and receives one **deduplicated, prioritised, proof-backed report with grounded follow-up chat**.

---

## Live Deployment

| Service | Host | URL |
| --- | --- | --- |
| **Frontend (Next.js 14)** | Vercel | https://client-onboarding-orchestrator.vercel.app |
| **Backend API (FastAPI)** | Railway | https://client-onboarding-orchestrator-production.up.railway.app |
| **API Docs (Swagger)** | Railway | https://client-onboarding-orchestrator-production.up.railway.app/docs |
| **Health & Live Limits** | Railway | https://client-onboarding-orchestrator-production.up.railway.app/health |
| **Connector Status** | Railway | https://client-onboarding-orchestrator-production.up.railway.app/api/connectors/status |
| **Worker + PostgreSQL + Redis** | Railway | Internal managed services (4/4 Online) |

---

## Demo Login Credentials

All `/api/*` audit routes require a signed Bearer token from `POST /api/auth/login` (`PBKDF2-SHA256` hashed passwords stored in the `users` table):

| Role | Email | Password |
| --- | --- | --- |
| **Account Manager** | `manager@fieldwork.demo` | `FieldworkDemo!2026` |
| **Mentor Reviewer** | `mentor@fieldwork.demo` | `MentorView!2026` |

*(You can override these via `DEMO_MANAGER_EMAIL`, `DEMO_MANAGER_PASSWORD`, `DEMO_MENTOR_EMAIL`, `DEMO_MENTOR_PASSWORD`.)*

---

## Architecture Overview

```mermaid
flowchart LR
  UI["Next.js on Vercel<br/>(polls every 2s)"] -->|"HTTPS + Bearer JWT"| API["FastAPI on Railway<br/>(HTTP 202 + run_id)"]
  API -->|"TASK_QUEUE_MODE=celery"| Redis["Redis 7 Broker / Queue"]
  Redis -->|"acks_late · prefetch=1"| Worker["Celery / Async Worker<br/>(max 4 slots)"]
  Worker --> Tools["Read-only Tools / MCP<br/>& Optional LLM API"]
  API --> PG["PostgreSQL 16<br/>(durable record book)"]
  Worker --> PG
```

- **Frontend (`frontend/`):** Warm editorial studio UI (*Fieldwork* — linen canvas, serif display headings, botanical teal & terracotta accents). Features Login, **Live vs Demo** Intake (with optional authorized GA4/GSC/Revenue/Ads/Social/PageSpeed fields), Plan Approval with **`Request changes` (v1 → v2)** loop, Live Progress (with connection-blip recovery banner & Recent Audits), inline **Human Review gate (`needs_review`)**, dedicated **Failed Audit** screen (`0/4`), Chaptered Report (`01 Overall` + 10-row Business Data Coverage matrix + Reasoning & Verification → `02 Specialist sections` → `03 Deduplication` → `04 Prioritised suggestions` → `05 Guardrails & log`), Evidence Drawer, Architecture & Limits Drawer, Follow-up Chat, `.md` export, and print CSS.
- **Backend (`backend/`):** FastAPI with strict Pydantic v2 validation, `PBKDF2-SHA256` + signed `HS256` Bearer auth, **client-level RBAC** (`account_manager` writes vs read-only `reviewer` `403` guard), idempotent plan approval (`HTTP 202`), SSRF domain allowlist with redirect checks, independent **Live mode** (`run_live_specialist()` — fresh evidence, measured wall-clock durations, retries on transient errors only, zero sample fallback) vs **Demo mode**, deterministic code deduplication/quarantine/ranking (`P1 → P2 → P3`), **Reasoning & Verification** (`verifier.py`), stale-run crash recovery (`recover_stale_runs()`), and grounded per-client report chat.
- **Queue & Worker (two modes via `TASK_QUEUE_MODE`):**
  - `TASK_QUEUE_MODE=redis` *(default, zero overhead)*: Lightweight **Redis queue + bounded `asyncio.Semaphore` worker** (`backend/app/services/worker.py`).
  - `TASK_QUEUE_MODE=celery` *(crash-safe broker)*: **Celery 5.4 + Redis broker** (`backend/app/services/celery_app.py`) with `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, and hard/soft time limits. Start worker with: `celery -A app.services.celery_app worker --loglevel=info --concurrency=4`.
  - Falls back gracefully to an in-process daemon-thread pool when `REDIS_URL` is blank (e.g. unit tests & CI).
- **Seed Data (`seed/seed_data.py`):** Idempotently loads **Third Wave Coffee** (`Sample A`) and **Blue Tokai Coffee Roasters** (`Sample B`) plus both demo user accounts on startup.

See [`DECISIONS.md`](./DECISIONS.md) for the full 9-section architectural trade-offs write-up.

---

## Database Schema

```mermaid
erDiagram
  users ||--o{ reviews : writes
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

Key constraints: `UNIQUE(idempotency_key)` on `runs`, `UNIQUE(run_id)` on `reports` (prevents duplicate reports), `UNIQUE(run_id, specialist)` on `tasks`, and strict `client_id` / `run_id` scoping on `evidence`.

---

## Explicit Anti-Loop, Concurrency & Timeout Limits

Enforced in code (`backend/app/services/limits.py`) and exposed live at `GET /api/limits`:

| Limit | Default | Purpose |
| --- | --- | --- |
| `MAX_RETRIES_PER_TASK` | `1` | Stops infinite retry loops (temporary errors only) |
| `MAX_PEER_QUESTIONS_PER_RUN` | `1` | Stops endless specialist ↔ orchestrator chatter |
| `MAX_PEER_HOPS` | `1` | Blocks recursive agent-to-agent calls |
| `MAX_ORCHESTRATOR_LOOPS` | `1` | Guarantees termination with a partial report |
| `MAX_ESCALATION_ATTEMPTS` | `1` | Caps human escalations per run |
| `MAX_CONCURRENT_WORKERS` | `4` | Caps parallel specialist execution per audit |
| `MAX_CONCURRENT_RUNS` | `3` | Backpressure protection across simultaneous clients |
| `TOOL_TIMEOUT_SEC` | `10 s` | Hard cap on each read-only page/API/MCP call |
| `MODEL_TIMEOUT_SEC` | `20 s` | Hard cap on each optional LLM call |
| `PEER_TIMEOUT_SEC` | `5 s` | Hard cap on peer cross-checks |
| `ATTEMPT_TIMEOUT_SEC` | `45 s` | Hard cap per specialist attempt |
| `RUN_TIMEOUT_SEC` | `120 s` | Hard total deadline (smallest remaining limit always wins) |
| `DEFAULT_BUDGET_CAP_USD` | `$0.50` | Requires explicit overage approval when estimated `$0.45` exceeds cap |

---

## API Endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Service health + live limits snapshot |
| `GET` | `/api/limits` | Public | Anti-loop, concurrency, timeout & budget caps |
| `GET` | `/api/connectors/status` | Public | Live readiness for DB, Redis, HTTP tools, MCP, LLM & Ads |
| `GET` | `/api/samples` | Public | Seeded demo client briefs (`A` & `B`) |
| `POST` | `/api/auth/login` | Public | Returns signed Bearer token + user profile |
| `GET` | `/api/auth/me` | Bearer | Current signed-in user |
| `POST` | `/api/intake` | Manager | Validate brief, persist client & generate dynamic Plan v1 (supports `live` & `demo`) |
| `POST` | `/api/plans/{id}/request-changes` | Manager | Human review loop: regenerate Plan `v(N+1)` using reviewer feedback |
| `POST` | `/api/plans/{id}/resolve-benchmark` | Manager | Explicitly resolve missing benchmark URL (sample or custom HTTPS URL) |
| `POST` | `/api/plans/{id}/approve` | Manager | Idempotently enqueue audit (`202 Accepted` + `run_id`) |
| `GET` | `/api/runs` | Bearer | List recent audit runs accessible to the signed-in user |
| `GET` | `/api/runs/{id}` | Bearer | Live progress, lane segments, measured durations, relay & guardrail counters |
| `POST` | `/api/runs/{id}/human-review` | Manager | Resolve paused `needs_review` decisions & lock final verified report |
| `GET` | `/api/runs/{id}/report` | Bearer | Locked report (or explicit `failed` report), `data_coverage`, `verification`, evidence & chat |
| `POST` | `/api/runs/{id}/findings/{fid}/review` | Bearer | Mark reviewed, flag for follow-up, or resolve flag |
| `POST` | `/api/runs/{id}/notes` | Bearer | Save a timestamped reviewer note |
| `POST` | `/api/runs/{id}/chat` | Bearer | Evidence-grounded per-client follow-up question responder |

---

## Connectors, Live Fetching, LLM & MCP

- **Live Audit Mode (`audit_mode="live"`, default for custom businesses):** Completely independent of `sample_data.py`. Every specialist (`Website`, `SEO`, `Social`, `Competitors`) runs SSRF-allowlisted `httpx` + `BeautifulSoup4` / multi-post analysis with its own timeout, transient-only retry policy, measured wall-clock duration, and fresh client-scoped evidence (`W1`, `SE1`, `SO1`, `C1`, `C2`, optional `P1CTX`). Failed tools are reported honestly as unavailable — never replaced with sample data.
- **Demo Mode (`audit_mode="demo"`):** Transparently labeled curated showcase (`Third Wave Coffee` & `Blue Tokai`) supporting `timeout` (`3/4`), `success` (`4/4`), and `all_fail` (`0/4` failed report screen) scenarios.
- **Genuine Business Data Coverage (`data_coverage`):** 10-row matrix covering Website structure, Technical SEO, PageSpeed, GA4 sessions, GSC clicks/impressions, Revenue, Social reach, Ads, Competitor positioning, and Conversion rate. Calculations run strictly from client-provided/authorized inputs; missing numbers are reported honestly as `unavailable` with the source required.
- **Website Audit MCP Adapter (`MCP_SERVER_URL`):** Optional JSON-RPC 2.0 HTTP adapter (`backend/app/services/mcp_adapter.py`) restricted strictly to `MCP_ALLOWED_TOOLS` (`audit_page_structure,check_links,inspect_faqs`).
- **Server-side Model API (`LLM_PROVIDER=openai|gemini` + key):** Drives dynamic planning (`planner_v1.txt`), reasoning & verification (`verifier_v1.txt`), executive summaries (`specialist_summary_v1.txt`), and grounded report chat (`report_chat_v1.txt`) with a `20s` timeout and clean deterministic fallbacks.
- **Paid Ads & Revenue:** Never fabricated — reported as unavailable/out of scope unless authorized numbers are supplied.

---

## Local Quick Start (One Command)

**Windows Command Prompt:**
```cmd
copy .env.example .env
docker compose up --build
```
**macOS / Linux:**
```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:3000
- Backend Swagger Docs: http://localhost:8000/docs
- Health Check: http://localhost:8000/health

---

## Environment Variables & API Keys

Copy `.env.example` → `.env` (never commit `.env`!). Generate a strong `AUTH_SECRET_KEY`:
```cmd
node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"
```

| Variable | Required? | Where to set | Notes |
| --- | --- | --- | --- |
| `AUTH_SECRET_KEY` | Yes (prod) | `.env` / Railway | Random 64-char hex string |
| `DATABASE_URL` | Yes | `.env` (auto) / Railway | `${{Postgres.DATABASE_URL}}` on Railway |
| `REDIS_URL` | Optional | `.env` (auto) / Railway | `${{Redis.REDIS_URL}}` on Railway; omit to run in-process |
| `TASK_QUEUE_MODE` | Optional | `.env` / Railway | `celery` (live prod) or `redis` (lightweight worker) |
| `CORS_ORIGINS` | Yes (prod) | `.env` / Railway | Exact Vercel URL (`https://client-onboarding-orchestrator.vercel.app`) |
| `NEXT_PUBLIC_API_URL` | Yes | Vercel | Exact Railway backend URL (no trailing slash) |
| `LLM_PROVIDER` | Optional | `.env` / Railway | `none` (default), `gemini`, or `openai` |
| `GEMINI_API_KEY` | Optional | `.env` / Railway | Get free key at https://aistudio.google.com/apikey |
| `OPENAI_API_KEY` | Optional | `.env` / Railway | Get key at https://platform.openai.com/api-keys |
| `LIVE_FETCH_ENABLED` | Optional | `.env` / Railway | `true` for live `httpx` checks; `false` for deterministic demo |
| `MCP_SERVER_URL` | Optional | `.env` / Railway | HTTP URL of a read-only Website Audit MCP server |

---

## 2-Minute Demo Walkthrough

1. Open **https://client-onboarding-orchestrator.vercel.app** and sign in (`manager@fieldwork.demo` / `FieldworkDemo!2026`).
2. Click **Architecture & limits** → confirm **PostgreSQL** and **Redis Queue + Worker** show green **`connected`** and inspect all anti-loop caps.
3. Keep **Third Wave Coffee** selected → click **Generate plan →** (zero tasks start yet; optionally click **Try $0.30 cap** to test the budget gate).
4. Leave **Force Social timeout twice** active → click **Approve & run**.
5. Watch all 4 specialist lanes overlap, `SEO → Orchestrator → Website` share `E2`, and Social exhaust its 1-retry cap and close as **unknown**.
6. On the **Partial report (`3/4`)**: click **Why merged?**, open **E1 Parking FAQ**, **Flag** P1, save a note, ask **`Is parking confirmed?`** (`E1`) and **`What was our ad spend?`** (honest missing-source refusal).
7. Click **Reset** → choose **Blue Tokai Coffee Roasters** → select **All succeed** → verify **`4/4`**, **`4 → 3`** actions, **`32%`** headline, and **`50%`** step loss.

---

## Testing & Verification

```cmd
docker compose exec backend pytest -q
```
Or locally without Docker:
```bash
cd backend
pip install -r requirements.txt
DATABASE_URL=sqlite:///./test.db REDIS_URL="" pytest -q
ruff check app tests

cd ../frontend
npm install && npm run typecheck && npm run build
```

- **Backend test suite:** `22` unit & integration tests (including Celery safety config, anti-loop caps, auth, merger, MCP adapter & API lifecycle)
- **GitHub Actions CI (PR #1, #2, #3):** `4/4 checks passed` (`ruff`, `pytest`, `tsc --noEmit`, `next build`)
- **Live production smoke tests (Vercel + Railway + Celery + Redis + Postgres):**
  - Core end-to-end (`15/15 passed`): HTTP 200, 401 guard, JWT login, idempotent replay, partial `3/4` merge, `E6/E7` exclusion, `E2` peer context, grounded chat refusals.
  - Live Celery broker (`4/4 passed`): `execution_mode=celery_redis_worker`, `dispatch_mode=celery_redis`, Client B `4/4 → 3` actions locked cleanly.

---

## Repo Layout

```text
client-onboarding-orchestrator/
├── frontend/                  # Next.js 14 (TypeScript) + Dockerfile
│   └── src/
│       ├── app/               # layout.tsx, globals.css, page.tsx
│       ├── components/        # LoginScreen, ReportView, ArchitectureDrawer, EvidenceDrawer
│       └── lib/               # api.ts (Bearer client), types.ts
├── backend/                   # FastAPI (Python 3.11) + Dockerfile + railway.json
│   ├── app/
│   │   ├── api/               # routes.py (REST endpoints + auth + connector status)
│   │   ├── models/            # db_models.py (SQLAlchemy), schemas.py (Pydantic v2)
│   │   ├── services/          # orchestrator, celery_app, worker, limits, merger, verifier, specialists, mcp_adapter, llm, auth, chat, planner, url_utils, sample_data
│   │   └── prompts/           # planner_v1.txt, verifier_v1.txt, specialist_summary_v1.txt, report_chat_v1.txt
│   ├── migrations/            # Alembic 0001_initial_schema.py, 0002_corrected_architecture.py
│   ├── pytest.ini             # asyncio fixture loop scope config
│   └── tests/                 # test_api, test_auth, test_connectors, test_limits, test_merger, test_live_architecture
├── seed/seed_data.py          # Idempotent client + demo user loader
├── .github/workflows/ci.yml   # GitHub Actions (ruff + pytest + typecheck + build)
├── docker-compose.yml         # frontend + backend + worker + redis + postgres
├── vercel.json                # Vercel framework config
├── .env.example               # Safe placeholder template
├── README.md                  # This file
└── DECISIONS.md               # 9-section engineering decisions write-up
```

## Known Limitations & What's Next
- `MAX_REQUESTS_PER_MINUTE = 60` is declared in config and exposed at `/api/limits`, not yet enforced with an HTTP `429` rate-limiter middleware.
- Paid Ads specialist is intentionally out of scope until real read-only Meta/Google Ads OAuth credentials are supplied.
- Next additions: 30-day re-audit diff comparison, multi-tenant team RBAC, and connecting a live Website Audit MCP server.
