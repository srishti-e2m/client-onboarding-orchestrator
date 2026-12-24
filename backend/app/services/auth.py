"""Zero-dependency PBKDF2-SHA256 password hashing + HMAC-SHA256 signed bearer tokens."""

import base64
import hashlib
import hmac
import json
import secrets
import time

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.db_models import User


def hash_password(password: str, salt: str | None = None) -> str:
    salt_val = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_val.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt_val}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_val, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt=salt_val)
        return hmac.compare_digest(candidate, f"{algo}${salt_val}${expected_hex}")
    except ValueError:
        return False


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(encoded: str) -> bytes:
    pad = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + pad)


def create_access_token(user_id: str, email: str, role: str) -> str:
    exp = int(time.time()) + (settings.auth_token_ttl_hours * 3600)
    header = _b64e(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = _b64e(json.dumps({"sub": user_id, "email": email, "role": role, "exp": exp}).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(settings.auth_secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64e(sig)}"


def decode_access_token(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed authentication token.")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected = hmac.new(settings.auth_secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(_b64e(expected), sig_b64):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication signature.")
    try:
        payload = json.loads(_b64d(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload.")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired. Please sign in again.")
    return payload


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    user = db.get(User, payload.get("sub"))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account no longer exists.")
    return user


def ensure_demo_users(db: Session) -> None:
    """Idempotently seed demo accounts on startup / seed script."""
    accounts = [
        ("USR-MGR", settings.demo_manager_email, settings.demo_manager_password, "Priya · Account Manager", "account_manager"),
        ("USR-MNT", settings.demo_mentor_email, settings.demo_mentor_password, "Mentor Reviewer", "reviewer"),
    ]
    changed = False
    for uid, email, pw, full_name, role in accounts:
        if not db.query(User).filter(User.email == email).first():
            db.add(User(id=uid, email=email, password_hash=hash_password(pw), full_name=full_name, role=role))
            changed = True
    if changed:
        db.commit()
