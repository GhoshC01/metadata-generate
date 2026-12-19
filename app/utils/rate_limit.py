"""Simple in-process upload rate limiter."""

from __future__ import annotations

import threading
import time


class UploadRateLimiter:
    """Allow at most one accepted upload per interval (default 1 second)."""

    def __init__(self, min_interval_seconds: float = 1.0):
        self.min_interval = max(0.0, float(min_interval_seconds))
        self._lock = threading.Lock()
        self._last_accept = 0.0

    def check_or_raise(self) -> None:
        now = time.monotonic()
        with self._lock:
            elapsed = now - self._last_accept
            if self._last_accept > 0 and elapsed < self.min_interval:
                wait = self.min_interval - elapsed
                raise RateLimitError(
                    f"Only 1 PDF upload per second allowed. Retry in {wait:.1f}s"
                )
            self._last_accept = now


class RateLimitError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


_upload_limiter: UploadRateLimiter | None = None
_limiter_lock = threading.Lock()


def get_upload_limiter(min_interval_seconds: float = 1.0) -> UploadRateLimiter:
    global _upload_limiter
    with _limiter_lock:
        if _upload_limiter is None:
            _upload_limiter = UploadRateLimiter(min_interval_seconds)
        else:
            _upload_limiter.min_interval = max(0.0, float(min_interval_seconds))
        return _upload_limiter


def reset_upload_limiter() -> None:
    global _upload_limiter
    with _limiter_lock:
        _upload_limiter = None
