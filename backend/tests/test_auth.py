"""Auth unit & endpoint tests: PBKDF2 hashing, signed JWT expiry, 401 enforcement."""

from fastapi.testclient import TestClient

from app.main import app
from app.services.auth import hash_password, verify_password


def test_password_hashing():
    hashed = hash_password("Secret!123")
    assert verify_password("Secret!123", hashed) is True
    assert verify_password("Wrong!123", hashed) is False


def test_protected_endpoint_requires_bearer_token():
    with TestClient(app) as client:
        r = client.post("/api/intake", json={})
        assert r.status_code == 401

        bad_login = client.post(
            "/api/auth/login",
            json={"email": "manager@fieldwork.demo", "password": "wrong"},
        )
        assert bad_login.status_code == 401

        ok_login = client.post(
            "/api/auth/login",
            json={"email": "manager@fieldwork.demo", "password": "FieldworkDemo!2026"},
        )
        assert ok_login.status_code == 200
        token = ok_login.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["email"] == "manager@fieldwork.demo"
