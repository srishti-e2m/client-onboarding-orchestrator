# DECISIONS.md — Fieldwork Client Onboarding Orchestrator

## 1. What I built
Fieldwork is a human-in-the-loop multi-agent onboarding audit tool. An account manager submits a client brief, approves a tailored 4-specialist plan (`Website`, `SEO`, `Social`, `Competitors`), watches parallel execution with strict anti-loop and concurrency limits, and reviews one merged, evidence-backed report with follow-up chat.

## 2. Why this approach
- **FastAPI + HTTP `202` + 2s polling** instead of long synchronous `POST` calls or WebSockets: approvals return instantly, page refreshes lose nothing, and stateless polling avoids WebSocket reconnect complexity on 10–120s runs.
- **Lightweight Redis queue worker (`asyncio.Semaphore`) instead of Celery:** During mentor review we prioritized shipping a clean, reliable, testable full stack in one day without Celery broker/result-backend bloat. The standalone `worker` container still separates background execution from FastAPI and gracefully falls back to a bounded in-process pool when `REDIS_URL` is absent.
- **Deterministic code merge before AI:** Exact URL normalization, tracking-param stripping (`utm_*`), evidence validation, quarantine, and `P1 → P2 → P3` ranking run in pure Python (`app/services/merger.py`). No LLM hallucinates priorities or duplicate merges.
- **Warm editorial UI (Fieldwork):** Replaced generic dark/purple AI dashboard chrome with linen canvas, serif display headings, deep botanical teal, and terracotta accents so it feels like a bespoke boutique agency tool.

## 3. Data model
PostgreSQL (SQLAlchemy 2.0 + Alembic migrations):
- `clients` — brief, scope confirmation, `approved_hosts_json` SSRF allowlist
- `plans` — versioned plan (`version`), cost estimate, budget cap, approval metadata
- `runs` — unique `idempotency_key`, guardrail usage counters (`peer_questions_used`, `peer_hops_used`, `orchestrator_loops_used`, `max_workers_cap`, `late_writes_rejected`)
- `tasks` — 4 parallel specialist lanes per run, unique `(run_id, specialist)`, attempts & timestamps
- `evidence` — immutable client/run-scoped proof records (`E1`–`E7`, `M1`)
- `peer_requests` — bounded 1-hop relay log (`REQ-001`)
- `findings` — deduplicated, ranked `P1–P3` actions with review status
- `reports` — **one locked report per run** (`UNIQUE(run_id)`)
- `messages` & `reviews` — grounded chat history, flags, decisions, and reviewer notes

## 4. Where AI is used and how
- **Plain code handles:** intake validation, SSRF allowlist, plan structure, retry/loop/concurrency limits, URL normalization, deduplication, evidence ID validation, ranking, and funnel math.
- **Optional server-side LLM (`app/services/llm.py`):** versioned prompt files (`app/prompts/*.txt`) optionally polish executive prose with a hard `20s` timeout and automatic fallback to deterministic templates when no API key is set or the provider fails.
- **Validation:** Every specialist observation matches Pydantic `SpecialistObservation`; invalid or cross-client evidence codes are quarantined into Limitations.

## 5. How I handled messy input
- **Missing fields / invalid URLs:** Pydantic rejects non-HTTPS, loopback (`127.0.0.1`), and link-local (`169.254.x.x`) URLs (`422`).
- **Blank benchmark URL:** Blocks approval until user explicitly picks the matching sample benchmark or edits intake.
- **Custom unrelated brief:** Preview-only mode — never attaches sample findings to an unrelated client.
- **Duplicate approval clicks:** Disabled button + `idempotency_key` + `UNIQUE(run_id)` returns the exact existing run.
- **Timeouts / partial failures:** Social retries once (`MAX_RETRIES_PER_TASK=1`), then closes as **unknown** (never zero reach or poor score). Peer relay closes at deadline and omits `E2` cleanly.
- **Late writes:** Locked runs reject late writes and increment `late_writes_rejected`.

## 6. Architecture and deployment
- **Services in `docker-compose.yml`:** `frontend` (Next.js 14 standalone), `backend` (FastAPI + Alembic + seed loader), `worker` (lightweight Redis queue worker), `redis` (Redis 7), `postgres` (PostgreSQL 16).
- **Production hosting:** Frontend on **Vercel** (`NEXT_PUBLIC_API_URL` env var); Backend, Worker, PostgreSQL, and Redis on **Railway**.
- **CI:** `.github/workflows/ci.yml` runs `ruff` + `pytest` on backend and `tsc --noEmit` + `next build` on frontend.

## 7. Cost and limits
- Illustrative run cost: `$0.05` planning + `$0.30` specialists + `$0.10` review = `$0.45` (plus optional `+$0.12` retry reserve). Setting a `$0.30` cap blocks approval until explicitly overridden.
- Hard anti-loop & concurrency caps prevent runaway costs:
  - `MAX_RETRIES_PER_TASK = 1`
  - `MAX_PEER_QUESTIONS_PER_RUN = 1`
  - `MAX_PEER_HOPS = 1`
  - `MAX_ORCHESTRATOR_LOOPS = 1`
  - `MAX_CONCURRENT_WORKERS = 4`, `MAX_CONCURRENT_RUNS = 3`
  - Nested timeouts: `10s` tool, `20s` model, `5s` peer, `45s` attempt, `120s` total run.

## 8. What I skipped and what I'd add next
- **Skipped for v1:** Heavy Celery broker (replaced with lightweight Redis queue worker) and paid Ads agent (no private credentials supplied).
- **Wired optional adapters:** Real SSRF-safe read-only `httpx` + `BeautifulSoup4` specialist checks (`LIVE_FETCH_ENABLED=true`), server-side OpenAI/Gemini summary polishing (`LLM_PROVIDER`), and read-only Website Audit MCP JSON-RPC 2.0 adapter (`MCP_SERVER_URL`). All default safely to deterministic offline fallbacks so demos never fail on missing keys or bot-blocks.
- **Add next:** 30-day re-audit diff view, multi-tenant team RBAC, and optional 5th Ads agent once read-only Meta/Google Ads credentials exist.

## 9. Demo steps and what happened in each
1. Load Third Wave Coffee → Generate plan → confirms `0` tasks start and anti-loop caps are visible.
2. Test blank benchmark / `$0.30` cap → approval is blocked until resolved.
3. Approve with **Force Social timeout twice** → HTTP `202`, 4 overlapping lanes, `REQ-001` returns `E2`, Social exhausts 1 retry cap and closes as unknown.
4. Report shows **Partial (`3/4`)**, chaptered `01–05` layout, `3 → 2` merged proof, `E1` drawer, and grounded chat refusing ad spend.
5. Reset → Blue Tokai → **All succeed** → `4/4`, `4 → 3` actions (`32%` headline, `50%` step loss).

## 10. Corrected real-client architecture (PR #4)
- **Live vs Demo separation:** `audit_mode="live"` runs independently for any public HTTPS business with zero `sample_data.py` inheritance, fresh captured evidence (`W1`/`SE1`/`SO1`/`C1`/`C2`), measured wall-clock durations, and transient-only retries. `audit_mode="demo"` stays transparently labeled for curated walkthroughs and adds an `all_fail` (`0/4`) scenario.
- **Database-only settlement:** `settle_run()` reads strictly from persisted `Task.raw_observation_json` — failed live tools never substitute sample observations, and `0/4` failure locks an explicit `Report(coverage_status="failed")` rendered on a dedicated Failed Audit screen (never "Complete Report").
- **Human loops & RBAC:** Added `POST /api/plans/{id}/request-changes` (`Plan v1 → v2` on the same client), Reasoning & Verification (`app/services/verifier.py`) triggering `needs_review` + `POST /api/runs/{id}/human-review` when disagreements or partial live decisions arise, `recover_stale_runs()` on boot, and client-level access checks (`owner_user_id` + `403` for read-only `reviewer` on writes).
- **Genuine business data matrix:** 10-row `data_coverage` table computes rates strictly from client-provided/authorized metrics (GA4, GSC, Revenue, Ad spend, Social reach, PageSpeed) and explicitly reports blank fields as `unavailable` with the required source.
- **Additive schema migration:** `backend/migrations/versions/0002_corrected_architecture.py` adds all new columns idempotently and widens evidence code columns to `VARCHAR(24)` on PostgreSQL.
