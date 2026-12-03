"""Rate limits, admin sign-in (one secret code from the environment) and API-key checks."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Deque, Dict, Optional

from fastapi import HTTPException, Request

from src.errors import ErrorCode, HINDI_MESSAGES

ADMIN_COOKIE = "kp_admin"
ADMIN_SESSION_SECONDS = 8 * 3600


def http_error(status: int, code: str, message_hi: Optional[str] = None, **extra: object) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "messageHi": message_hi or HINDI_MESSAGES.get(code, ""), **extra})


class SlidingWindowLimiter:
    """In-memory per-key limiter. One instance of the service is assumed (Render single instance)."""

    def __init__(self) -> None:
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str, max_requests: int, window_seconds: int, record: bool = True) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window_seconds:
                q.popleft()
            if len(q) >= max_requests:
                return False
            if record:
                q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() if fwd else ""
    return ip or (request.client.host if request.client else "unknown")


def owner_id(ip: str) -> str:
    """Hashed client id: lets us rate-limit without keeping raw IP addresses in the database."""
    salt = os.environ.get("OWNER_SALT", "kaamo-posters")
    return hashlib.sha256((salt + ip).encode()).hexdigest()[:32]


# ---- admin sign-in ----------------------------------------------------------
def _admin_code() -> str:
    return os.environ.get("ADMIN_CODE", "")


def _sign(exp: int) -> str:
    key = hashlib.sha256(("kp-session|" + os.environ.get("SESSION_SECRET", "") + "|" + _admin_code()).encode()).digest()
    return hmac.new(key, str(exp).encode(), hashlib.sha256).hexdigest()


def make_admin_token() -> str:
    exp = int(time.time()) + ADMIN_SESSION_SECONDS
    return f"{exp}.{_sign(exp)}"


def admin_code_ok(candidate: str) -> bool:
    code = _admin_code()
    return bool(code) and hmac.compare_digest(candidate.encode(), code.encode())


def require_admin(request: Request) -> None:
    if not _admin_code():
        raise http_error(503, "ADMIN_DISABLED", "एडमिन अभी चालू नहीं है (ADMIN_CODE सेट नहीं है)।")
    token = request.cookies.get(ADMIN_COOKIE, "")
    try:
        exp_s, sig = token.split(".", 1)
        exp = int(exp_s)
    except ValueError:
        raise http_error(401, ErrorCode.UNAUTHORIZED)
    if exp < time.time() or not hmac.compare_digest(sig, _sign(exp)):
        raise http_error(401, ErrorCode.UNAUTHORIZED)
    if request.method not in ("GET", "HEAD") and request.headers.get("x-admin-request") != "1":
        raise http_error(403, ErrorCode.UNAUTHORIZED)   # extra guard against cross-site form posts


def extract_api_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key", "").strip()
