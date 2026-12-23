from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException, Request

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
UI_COOKIE = "ytd_ui"

load_dotenv(ENV_FILE)

SECRET_KEY = os.getenv("API_SECRET_KEY", "").strip()
UI_SESSION = secrets.token_urlsafe(32)


def keys_match(presented: str, expected: str) -> bool:
    if not presented or not expected:
        return False
    presented_bytes = presented.encode()
    expected_bytes = expected.encode()
    if len(presented_bytes) != len(expected_bytes):
        return False
    return hmac.compare_digest(presented_bytes, expected_bytes)


def presented_secret(request: Request) -> str:
    api_key = request.headers.get("x-api-key", "").strip()
    if api_key:
        return api_key
    authorization = request.headers.get("authorization", "").strip()
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def require_access(request: Request) -> None:
    """Allow the built-in page via its cookie, or another app via the secret key."""
    if not SECRET_KEY:
        raise HTTPException(status_code=503, detail="API key is not configured")

    if keys_match(request.cookies.get(UI_COOKIE, ""), UI_SESSION):
        return

    if keys_match(presented_secret(request), SECRET_KEY):
        return

    raise HTTPException(status_code=401, detail="API key is required")
