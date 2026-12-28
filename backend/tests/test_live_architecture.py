"""Tests covering the corrected real-client architecture (Live vs Demo, RBAC, data coverage, verification, human review)."""

import time
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.chat import answer_question
from app.services.sample_data import SAMPLE_CLIENTS
from app.services.verifier import build_data_coverage_matrix, verify_and_reason

FAKE_SITE_HTML = """
<!doctype html>
<html>
  <head>
    <title>Acme Robotics — Industrial Automation</title>
    <meta name="description" content="Industrial pick-and-place robots for mid-size factories.">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="canonical" href="https://acme-robots.example/">
  </head>
  <body>
    <nav>
      <a href="/products">Products</a>
      <a href="/pricing">Pricing</a>
      <a href="/contact">Contact Us</a>
    </nav>
    <h1>Automate warehouse packing faster</h1>
    <p>Reliable robotic arms built for mid-size logistics teams.</p>
    <a href="/contact">Get started</a>
    <a href="/about">Learn more</a>
    <a href="/docs">Learn more</a>
    <img src="/hero.png">
    <form action="/lead"><input name="email"></form>
  </body>
</html>
"""

FAKE_COMP_HTML = """
<!doctype html>
<html>
  <head>
    <title>RivalBot — Factory Robotics</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
  </head>
  <body>
    <h1>Factory robotics platform</h1>
    <a href="/demo">Book demo</a>
    <a href="/pricing">Pricing</a>
    <form action="/demo"><input name="email"></form>
  </body>
</html>
"""


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, email: str, password: str) -> dict:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _wait_for_run(client: TestClient, run_id: str, headers: dict, target_statuses: set[str]):
    for _ in range(40):
        r = client.get(f"/api/runs/{run_id}", headers=headers)
        assert r.status_code == 200
        data = r.json()
        if data["status"] in target_statuses:
            return data
        time.sleep(0.2)
    raise AssertionError(f"Run {run_id} did not reach {target_statuses}")


def test_data_coverage_matrix_computes_real_metrics_and_flags_unavailable():
    rows, metric = build_data_coverage_matrix(
        audit_mode="live",
        authorized_sources={
            "ga4_sessions": 2000,
            "ga4_conversions": 80,
            "conversion_label": "demo requests",
            "gsc_clicks": 500,
            "gsc_impressions": 10000,
            "revenue_amount": None,
            "ad_spend": None,
            "social_reach": None,
        },
        tasks_by_spec={
            "website": {"status": "succeeded"},
            "seo": {"status": "succeeded"},
            "social": {"status": "succeeded"},
            "competitors": {"status": "succeeded"},
        },
    )
    by_name = {r["metric"]: r for r in rows}
    assert metric is not None
    assert metric["headline_pct"] == "4.0%"
    assert metric["headline_formula"] == "80 / 2,000"
    assert by_name["Conversion rate"]["status"] == "client_provided"
    assert "5.0% CTR" in by_name["Search performance (GSC)"]["value"]
    assert by_name["Revenue"]["status"] == "unavailable"
    assert by_name["Advertising performance"]["status"] == "unavailable"
    assert by_name["Social reach"]["status"] == "unavailable"


def test_reviewer_role_blocked_from_write_endpoints(client: TestClient):
    reviewer_headers = _login(client, "mentor@fieldwork.demo", "MentorView!2026")
    intake = dict(SAMPLE_CLIENTS["A"]["intake"])
    intake["audit_mode"] = "demo"
    r = client.post("/api/intake", json=intake, headers=reviewer_headers)
    assert r.status_code == 403


def test_plan_request_changes_increments_version_on_same_client(client: TestClient):
    headers = _login(client, "manager@fieldwork.demo", "FieldworkDemo!2026")
    intake = {
        "name": "Acme Robotics",
        "audit_mode": "live",
        "target_url": "https://acme-robots.example/",
        "objective": "Increase qualified demo requests from operations managers.",
        "audience": "Warehouse operations managers on desktop and mobile.",
        "market": "Germany",
        "comparison_url": "https://rivalbot.example/",
        "social_posts": ["Cut packing bottlenecks with Acme Robotics. See pricing."],
        "social_destination": "https://acme-robots.example/pricing",
        "notes": "Focus on lead form friction.",
        "scope_confirmed": True,
    }
    r1 = client.post("/api/intake", json=intake, headers=headers)
    assert r1.status_code == 201
    p1 = r1.json()
    assert p1["version"] == 1
    assert p1["audit_mode"] == "live"
    assert "Germany" in p1["objective_summary"]

    r2 = client.post(
        f"/api/plans/{p1['id']}/request-changes",
        json={"feedback": "Also emphasize mobile form usability and pricing clarity."},
        headers=headers,
    )
    assert r2.status_code == 201
    p2 = r2.json()
    assert p2["client_id"] == p1["client_id"]
    assert p2["version"] == 2
    assert "pricing clarity" in (p2["revision_feedback"] or "").lower()


def test_live_custom_business_runs_without_sample_leakage(client: TestClient):
    headers = _login(client, "manager@fieldwork.demo", "FieldworkDemo!2026")

    async def fake_fetch(url: str, allowed_hosts: list[str], timeout_sec: float | None = None):
        if "rivalbot.example" in url:
            return FAKE_COMP_HTML, url
        return FAKE_SITE_HTML, url

    intake = {
        "name": "Acme Robotics",
        "audit_mode": "live",
        "target_url": "https://acme-robots.example/",
        "objective": "Increase qualified demo requests.",
        "audience": "Factory ops managers",
        "market": "United Kingdom",
        "comparison_url": "https://rivalbot.example/",
        "social_posts": ["Automate warehouse packing with Acme Robotics today."],
        "social_destination": "https://acme-robots.example/contact",
        "notes": "Evaluate CTAs and canonical tags.",
        "scope_confirmed": True,
        "authorized_sources": {
            "ga4_sessions": 1000,
            "ga4_conversions": 25,
            "conversion_label": "demo requests",
        },
    }
    p = client.post("/api/intake", json=intake, headers=headers).json()
    with patch("app.services.specialists.safe_fetch_html", new=AsyncMock(side_effect=fake_fetch)):
        ap = client.post(
            f"/api/plans/{p['id']}/approve",
            json={"scenario": "live", "speed": 4.0, "idempotency_key": f"live-{p['id']}"},
            headers=headers,
        )
        assert ap.status_code == 202
        run_id = ap.json()["run_id"]
        state = _wait_for_run(client, run_id, headers, {"completed", "partial", "failed", "needs_review"})

    assert state["status"] == "completed"
    rep = client.get(f"/api/runs/{run_id}/report", headers=headers).json()
    assert rep["audit_mode"] == "live"
    assert rep["completion_count"] == 4
    assert rep["metric"]["headline_pct"] == "2.5%"
    assert "E1" not in rep["evidence"]
    assert "W1" in rep["evidence"]
    assert "SE1" in rep["evidence"]
    assert "SO1" in rep["evidence"]
    assert "C1" in rep["evidence"]

    # Zero sample leakage in chat
    chat_res = client.post(f"/api/runs/{run_id}/chat", json={"question": "What is our revenue?"}, headers=headers)
    assert chat_res.status_code == 200
    assert "unavailable" in chat_res.json()["reply"]["content"].lower()

    parking_reply, _ = answer_question("Is parking confirmed?", run_id, "Acme Robotics", "live", "completed")
    assert "third wave" not in parking_reply.lower()
    assert "verify with store" not in parking_reply.lower()


def test_failed_live_tools_report_honest_failure_no_samples(client: TestClient):
    headers = _login(client, "manager@fieldwork.demo", "FieldworkDemo!2026")

    async def always_timeout(url: str, allowed_hosts: list[str], timeout_sec: float | None = None):
        raise httpx.ConnectTimeout("Simulated upstream timeout")

    intake = {
        "name": "Offline Co",
        "audit_mode": "live",
        "target_url": "https://offline-co.example/",
        "objective": "Audit homepage availability.",
        "audience": "Buyers",
        "market": "Canada",
        "social_posts": [],
        "scope_confirmed": True,
    }
    p = client.post("/api/intake", json=intake, headers=headers).json()
    with patch("app.services.specialists.safe_fetch_html", new=AsyncMock(side_effect=always_timeout)):
        ap = client.post(
            f"/api/plans/{p['id']}/approve",
            json={"scenario": "live", "speed": 4.0, "idempotency_key": f"fail-{p['id']}"},
            headers=headers,
        )
        run_id = ap.json()["run_id"]
        state = _wait_for_run(client, run_id, headers, {"completed", "partial", "failed", "needs_review"})

    assert state["status"] == "failed"
    rep = client.get(f"/api/runs/{run_id}/report", headers=headers).json()
    assert rep["coverage_status"] == "failed"
    assert rep["completion_count"] == 0
    assert rep["action_count"] == 0
    assert rep["metric"] is None


def test_demo_all_fail_scenario_locks_failed_report(client: TestClient):
    headers = _login(client, "manager@fieldwork.demo", "FieldworkDemo!2026")
    intake = dict(SAMPLE_CLIENTS["A"]["intake"])
    intake["audit_mode"] = "demo"
    p = client.post("/api/intake", json=intake, headers=headers).json()
    ap = client.post(
        f"/api/plans/{p['id']}/approve",
        json={"scenario": "all_fail", "speed": 4.0, "idempotency_key": f"allfail-{p['id']}"},
        headers=headers,
    )
    assert ap.status_code == 202
    run_id = ap.json()["run_id"]
    state = _wait_for_run(client, run_id, headers, {"failed", "completed", "partial"})
    assert state["status"] == "failed"
    rep = client.get(f"/api/runs/{run_id}/report", headers=headers).json()
    assert rep["coverage_status"] == "failed"
    assert rep["completion_count"] == 0
    assert rep["action_count"] == 0


@pytest.mark.asyncio
async def test_verifier_triggers_human_review_on_disagreement():
    ver = await verify_and_reason(
        client_name="Acme Robotics",
        objective="Increase demo requests",
        audit_mode="live",
        merged={
            "coverage_status": "completed",
            "completion_count": 4,
            "total_count": 4,
            "action_count": 1,
            "actions": [
                {
                    "issue_code": "CTA_GAP",
                    "title": "Weak CTA wording",
                    "priority": "P1",
                    "observed_fact": "Repeated 'Learn more' links",
                    "evidence_codes": ["W1"],
                    "has_disagreement": True,
                    "disagreement_note": "priorities=['P1', 'P2']",
                }
            ],
            "quarantined_claims": [],
        },
        tasks_list=[{"specialist": "website", "status": "succeeded"}],
        peer_request=None,
        data_coverage=[{"metric": "Revenue", "status": "unavailable"}],
    )
    assert ver["decision_needed"] is True
    assert len(ver["decision_prompts"]) == 1
    assert ver["decision_prompts"][0]["id"] == "DEC-CONFLICT-CTA_GAP"
