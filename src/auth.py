"""Bearer secret verification and per-provider hourly rate limiting."""

from __future__ import annotations

import hmac
import os
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Deque, Dict, Optional

from fastapi import Header, HTTPException

from src.config import RATE_LIMIT_MAX_PER_HOUR
from src.errors import ErrorCode, HINDI_MESSAGES


def get_api_secret() -> str:
    secret = os.environ.get("POSTER_API_SECRET", "")
    if not secret:
        raise RuntimeError("POSTER_API_SECRET environment variable must be set")
    return secret


def require_bearer_auth(authorization: Optional[str] = Header(default=None)) -> None:
    expected = get_api_secret()
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail={"error": ErrorCode.UNAUTHORIZED, "messageHi": HINDI_MESSAGES[ErrorCode.UNAUTHORIZED]},
        )
    provided = authorization[len("Bearer ") :].strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail={"error": ErrorCode.UNAUTHORIZED, "messageHi": HINDI_MESSAGES[ErrorCode.UNAUTHORIZED]},
        )


class SlidingWindowRateLimiter:
    """Thread-safe per-provider sliding-window hourly rate limiter (default 5/hr)."""

    def __init__(self, max_requests: int = RATE_LIMIT_MAX_PER_HOUR, window_seconds: int = 3600) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check_and_record(self, provider_id: str, now: Optional[float] = None) -> None:
        ts = now if now is not None else time.time()
        cutoff = ts - self.window_seconds
        with self._lock:
            q = self._hits[provider_id]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                raise HTTPException(
                    status_code=429,
                    detail={
                        "error": ErrorCode.RATE_LIMITED,
                        "messageHi": HINDI_MESSAGES[ErrorCode.RATE_LIMITED],
                    },
                )
            q.append(ts)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
