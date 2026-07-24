"""Token-bucket rate limiting for agent telemetry.

The control plane sheds excess events loudly (audit record), never
silently: callers must emit a `telemetry_throttled` event when allow()
returns False for the first time in a window.
"""

from __future__ import annotations

import time


class TokenBucket:
    def __init__(self, rate_per_min: float = 60.0, burst: float = 120.0):
        self.rate = rate_per_min / 60.0
        self.burst = burst
        self.tokens = burst
        self.updated = time.monotonic()

    def allow(self, cost: float = 1.0, now: float | None = None) -> bool:
        now = now if now is not None else time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= cost:
            self.tokens -= cost
            return True
        return False


class HostRateLimiters:
    def __init__(self, rate_per_min: float = 60.0, burst: float = 120.0):
        self.rate = rate_per_min
        self.burst = burst
        self._buckets: dict[str, TokenBucket] = {}
        self._throttled: set[str] = set()

    def allow(self, host_id: str, cost: float = 1.0) -> tuple[bool, bool]:
        """Return (allowed, first_throttle_of_window)."""
        bucket = self._buckets.setdefault(host_id, TokenBucket(self.rate, self.burst))
        ok = bucket.allow(cost)
        first = False
        if not ok and host_id not in self._throttled:
            self._throttled.add(host_id)
            first = True
        if ok:
            self._throttled.discard(host_id)
        return ok, first
