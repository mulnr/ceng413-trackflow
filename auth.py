"""Authentication, password hashing, signed session cookies, and CSRF helpers."""

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Optional

_EPHEMERAL_FALLBACK = secrets.token_hex(32)
SESSION_COOKIE_NAME = "trackflow_session"
PBKDF2_ITERATIONS = 120_000


def get_secret_key() -> bytes:
    """Return signing key from SECRET_KEY env var (ephemeral fallback in dev)."""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    return (env_key or _EPHEMERAL_FALLBACK).encode("utf-8")


def hash_password(plain_text: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        plain_text.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(plain_text: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash."""
    try:
        algo, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
    except ValueError:
        return False

    actual_hex = hashlib.pbkdf2_hmac(
        "sha256",
        plain_text.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return hmac.compare_digest(actual_hex, expected_hex)


def encode_session(payload: dict) -> str:
    """Sign and encode a session dictionary into a tamper-evident token."""
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(get_secret_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_session(token: Optional[str]) -> Optional[dict]:
    """Verify signature and decode session token, returning None if invalid."""
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        get_secret_key(), b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        raw = base64.urlsafe_b64decode(b64.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def make_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def verify_csrf(session_data: Optional[dict], submitted_token: str) -> bool:
    if not session_data:
        return False
    expected = session_data.get("csrf", "")
    if not expected or not submitted_token:
        return False
    return hmac.compare_digest(str(expected), str(submitted_token))
