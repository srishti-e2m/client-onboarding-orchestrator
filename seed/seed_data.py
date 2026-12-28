"""Idempotent seed loader for Third Wave Coffee & Blue Tokai Coffee Roasters."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT / "backend", Path("/app"), Path.cwd()):
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models.db_models import Client, Plan  # noqa: E402
from app.services.auth import ensure_demo_users  # noqa: E402
from app.services.planner import build_plan_spec  # noqa: E402
from app.services.sample_data import SAMPLE_CLIENTS  # noqa: E402


def seed() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_demo_users(db)
        print("Ensured demo user accounts (manager@fieldwork.demo, mentor@fieldwork.demo)")
        for key, sample in SAMPLE_CLIENTS.items():
            cid = f"SEED-{key}"
            if db.get(Client, cid):
                print(f"Already seeded: {sample['name']} ({cid})")
                continue
            intake = sample["intake"]
            spec = build_plan_spec(intake, key)
            client = Client(
                id=cid,
                name=intake["name"],
                sample_key=key,
                audit_mode="demo",
                target_url=intake["target_url"],
                objective=intake["objective"],
                audience=intake["audience"],
                market=intake["market"],
                comparison_url=intake["comparison_url"],
                social_post=intake["social_post"],
                social_destination=intake["social_destination"],
                notes=intake["notes"],
                scope_confirmed=True,
                approved_hosts_json=spec["approved_hosts"],
            )
            db.add(client)
            db.flush()
            db.add(
                Plan(
                    id=f"SEED-PLN-{key}-V1",
                    client_id=cid,
                    version=1,
                    client_mode="sample",
                    status="pending_approval",
                    planner_engine="deterministic",
                    objective_summary=spec["objective_summary"],
                    specialists_json=spec["specialists"],
                    approved_urls_json=spec["approved_urls"],
                    benchmark_missing=False,
                    estimated_cost_usd=0.45,
                    budget_cap_usd=0.50,
                )
            )
            print(f"Seeded: {sample['name']} ({cid})")
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    seed()
