"""Application configuration and explicit anti-loop / concurrency / timeout limits."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Fieldwork — Client Onboarding Orchestrator"
    environment: str = "development"
    database_url: str = "sqlite:///./fieldwork.db"
    redis_url: str = ""
    task_queue_mode: str = "redis"  # "redis" (lightweight BLPOP worker) | "celery" (Celery + Redis broker)
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Optional server-side model API (never exposed to browser; deterministic fallback when blank)
    llm_provider: str = "none"  # "none" | "openai" | "gemini"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-lite-latest"

    # --- Mentor Review Guardrails: explicit loop & concurrency caps ---
    # 1. Anti-loop limits (stops specialist <-> orchestrator escalation loops)
    max_retries_per_task: int = 1
    max_peer_questions_per_run: int = 1
    max_peer_hops: int = 1
    max_orchestrator_loops: int = 1
    max_escalation_attempts: int = 1

    # 2. Concurrency & rate limits
    max_concurrent_workers: int = 4
    max_concurrent_runs: int = 3
    max_requests_per_minute: int = 60

    # 3. Nested time limits (seconds) — always enforces smallest remaining budget
    tool_timeout_sec: float = 10.0
    model_timeout_sec: float = 20.0
    peer_timeout_sec: float = 5.0
    attempt_timeout_sec: float = 45.0
    run_timeout_sec: float = 120.0

    # 4. Budget guardrails (USD)
    default_budget_cap_usd: float = 0.50
    max_cost_usd_per_run: float = 2.00
    retry_reserve_usd: float = 0.12

    # Optional Website Audit MCP server (read-only tools only; never widens URL scope!)
    mcp_server_url: str = ""
    mcp_allowed_tools: str = "audit_page_structure,check_links,inspect_faqs"

    # Live audit mode always runs real read-only SSRF-safe HTTP checks against approved hosts.
    # Demo mode uses curated public reference observations for instant deterministic walkthroughs.
    live_fetch_enabled: bool = False
    demo_speed_multiplier: float = 1.0

    # Authentication (set strong AUTH_SECRET_KEY in Railway environment variables)
    auth_secret_key: str = "change-me-in-production-use-32-random-bytes"
    auth_token_ttl_hours: int = 12
    demo_manager_email: str = "manager@fieldwork.demo"
    demo_manager_password: str = "FieldworkDemo!2026"
    demo_mentor_email: str = "mentor@fieldwork.demo"
    demo_mentor_password: str = "MentorView!2026"


settings = Settings()
