"""FastAPI entrypoint with CORS, /health check, and automatic table creation fallback."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import settings
from app.database import Base, SessionLocal, engine
from app.services.auth import ensure_demo_users
from app.services.limits import public_limits_snapshot
from app.services.orchestrator import recover_stale_runs


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.environment.lower() == "production" and (
        settings.auth_secret_key.startswith("change-me") or len(settings.auth_secret_key) < 32
    ):
        raise RuntimeError("AUTH_SECRET_KEY must be set to a random 32+ character secret in production.")
    # Safe no-op when Alembic already applied migrations; keeps local dev & tests effortless
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_demo_users(db)
    finally:
        db.close()
    await recover_stale_runs()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Multi-agent client onboarding audit orchestrator with bounded retries, concurrency caps, and evidence-backed reporting.",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {
        "status": "ok",
        "service": "fieldwork-backend",
        "environment": settings.environment,
        "limits": public_limits_snapshot(),
    }
