"""Lightweight thread-safe sliding-window rate limiter for single-process deployments.

For multi-worker/distributed production deployments, enforce rate limiting at the
API gateway/reverse proxy or back this limiter with Redis.
"""

import math
import threading
import time
from collections import deque


class SlidingWindowLimiter:
    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}
        self._last_cleanup = time.monotonic()
        self._max_keys = 10000

    def check(self, *keys: str) -> tuple[bool, int]:
        """Record a request against independent IP/account limits atomically."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if now - self._last_cleanup >= min(self.window_seconds, 30):
                self._events = {
                    key: bucket
                    for key, bucket in self._events.items()
                    if bucket and bucket[-1] > cutoff
                }
                self._last_cleanup = now
            distinct = set(keys)
            if len(self._events) + len(distinct - self._events.keys()) > self._max_keys:
                return False, self.window_seconds
            for key in distinct:
                bucket = self._events.get(key)
                if bucket is None:
                    continue
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if len(bucket) >= self.max_attempts:
                    retry = max(1, math.ceil(bucket[0] + self.window_seconds - now))
                    return False, retry
            for key in distinct:
                self._events.setdefault(key, deque()).append(now)
            return True, 0
