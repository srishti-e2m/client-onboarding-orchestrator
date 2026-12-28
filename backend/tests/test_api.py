"""End-to-end FastAPI endpoint tests using SQLite database + authenticated bearer token."""

import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.sample_data import SAMPLE_CLIENTS


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth_headers(client: TestClient) -> dict:
    res = client.post(
        "/api/auth/login",
        json={"email": "manager@fieldwork.demo", "password": "FieldworkDemo!2026"},
    )
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_health_and_limits_endpoints(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["limits"]["anti_loop"]["max_retries_per_task"] == 1
    assert body["limits"]["anti_loop"]["max_peer_hops"] == 1
    assert body["limits"]["concurrency"]["max_concurrent_workers"] == 4


def test_intake_validation_blocks_ssrf_and_unchecked_scope(client: TestClient, auth_headers: dict):
    bad = dict(SAMPLE_CLIENTS["A"]["intake"])
    bad["target_url"] = "https://127.0.0.1/secret"
    r = client.post("/api/intake", json=bad, headers=auth_headers)
    assert r.status_code == 422

    unchecked = dict(SAMPLE_CLIENTS["A"]["intake"])
    unchecked["scope_confirmed"] = False
    r2 = client.post("/api/intake", json=unchecked, headers=auth_headers)
    assert r2.status_code == 400


def test_full_audit_lifecycle_idempotent_approval_and_chat(client: TestClient, auth_headers: dict):
    intake = dict(SAMPLE_CLIENTS["A"]["intake"])
    intake["audit_mode"] = "demo"
    r_in = client.post("/api/intake", json=intake, headers=auth_headers)
    assert r_in.status_code == 201
    plan = r_in.json()
    assert plan["approved"] is False

    r_ap1 = client.post(
        f"/api/plans/{plan['id']}/approve",
        json={"scenario": "timeout", "no_peer_reply": False, "speed": 4.0, "idempotency_key": f"test-{plan['id']}"},
        headers=auth_headers,
    )
    assert r_ap1.status_code == 202
    run_id = r_ap1.json()["run_id"]

    r_ap2 = client.post(
        f"/api/plans/{plan['id']}/approve",
        json={"scenario": "timeout", "no_peer_reply": False, "speed": 4.0, "idempotency_key": f"test-{plan['id']}"},
        headers=auth_headers,
    )
    assert r_ap2.status_code == 202
    assert r_ap2.json()["run_id"] == run_id
    assert r_ap2.json()["idempotent_replay"] is True

    report = None
    for _ in range(30):
        rr = client.get(f"/api/runs/{run_id}/report", headers=auth_headers)
        if rr.status_code == 200:
            report = rr.json()
            break
        time.sleep(0.25)

    assert report is not None
    assert report["coverage_status"] == "partial"
    assert report["completion_count"] == 3
    assert report["action_count"] == 2

    c1 = client.post(f"/api/runs/{run_id}/chat", json={"question": "Is parking confirmed?"}, headers=auth_headers)
    assert c1.status_code == 200
    assert "NOT confirmed" in c1.json()["reply"]["content"]

    c2 = client.post(f"/api/runs/{run_id}/chat", json={"question": "What was our ad spend?"}, headers=auth_headers)
    assert c2.status_code == 200
    assert "missing" in c2.json()["reply"]["content"].lower()
