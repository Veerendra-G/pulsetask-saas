"""Thread-safe in-memory sliding-window rate limiter for FastAPI endpoints."""

from collections import defaultdict, deque
import os
import threading
import time
from typing import Callable, Deque, Dict

from fastapi import HTTPException, Request


class SlidingWindowRateLimiter:
    """Simple sliding-window rate limiter keyed by client IP or user ID."""

    def __init__(self) -> None:
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        """Raise HTTP 429 if `key` exceeds `max_requests` within `window_seconds`."""
        if os.getenv("DISABLE_RATE_LIMIT") == "1":
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please wait a moment and try again.",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)

    def clear(self) -> None:
        """Reset all tracked rate-limit buckets (useful in unit tests)."""
        with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(scope: str, max_requests: int, window_seconds: int = 60) -> Callable[[Request], None]:
    """Return a FastAPI dependency enforcing `max_requests` per `window_seconds` for `scope`."""

    def _dependency(request: Request) -> None:
        key = f"{scope}:{_client_ip(request)}"
        rate_limiter.check(key, max_requests=max_requests, window_seconds=window_seconds)

    return _dependency
