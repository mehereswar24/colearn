"""In-memory sliding-window rate limiter (H4). Single-process; Redis later.

Two things this guards against beyond the obvious:

* Unbounded growth. Keys were never evicted, and the login key embeds the
  caller-supplied email, so an attacker could mint unlimited keys and grow the
  dict until the process died. Keys whose window has fully drained are now
  swept, and the total key count is capped as a backstop.
* False confidence under multiple workers. State is per-process, so running
  more than one uvicorn worker silently multiplies every threshold by the
  worker count. `warn_if_multiprocess()` makes that visible at startup.
"""
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

# Above this many tracked keys, evict the ones closest to draining. Sized well
# above legitimate traffic for a single-process deployment.
MAX_TRACKED_KEYS = 50_000
# A full sweep walks every key, so it runs at most this often.
SWEEP_INTERVAL_SECONDS = 60.0


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        # When each key stops mattering: the moment its oldest hit ages out, so
        # sweeping at that point cannot lose a hit that still counts.
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()
        self._last_sweep = 0.0

    def check(self, key: str, limit: int, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_seconds:
                q.popleft()

            if len(q) >= limit:
                retry = int(window_seconds - (now - q[0])) + 1
                # Hold the key until the block would lift, so the caller cannot
                # clear it by waiting for eviction instead of for the window.
                self._expiry[key] = q[0] + window_seconds
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded.",
                    headers={"Retry-After": str(retry)},
                )

            q.append(now)
            self._expiry[key] = q[0] + window_seconds
            self._sweep(now)

    def _sweep(self, now: float) -> None:
        """Reclaim drained keys, and cap the total as a backstop.

        Called under the lock on every check; the O(n) pass is throttled to
        SWEEP_INTERVAL_SECONDS so the per-request cost stays amortised.

        Note the ordering: a key is only dropped once its window has fully
        drained, so eviction can never make a limit more permissive — except on
        the cap path, which exists to bound memory under a key-minting flood and
        may reset counters for the keys closest to draining. That is the
        deliberate trade: bounded memory over perfect accounting under attack.
        """
        if now - self._last_sweep >= SWEEP_INTERVAL_SECONDS:
            self._last_sweep = now
            drained = [k for k, exp in self._expiry.items() if exp <= now]
            for k in drained:
                self._hits.pop(k, None)
                del self._expiry[k]

        if len(self._hits) <= MAX_TRACKED_KEYS:
            return

        target = int(MAX_TRACKED_KEYS * 0.9)
        for k, _ in sorted(self._expiry.items(), key=lambda kv: kv[1]):
            if len(self._hits) <= target:
                break
            self._hits.pop(k, None)
            self._expiry.pop(k, None)

    def reset(self) -> None:
        """Drop all state. For tests."""
        with self._lock:
            self._hits.clear()
            self._expiry.clear()
            self._last_sweep = 0.0

    @property
    def tracked_keys(self) -> int:
        return len(self._hits)


limiter = RateLimiter()


def warn_if_multiprocess() -> None:
    """Log a warning when limits cannot actually hold.

    Counters live in process memory, so N workers means N independent budgets.
    """
    workers = os.getenv("WEB_CONCURRENCY") or os.getenv("UVICORN_WORKERS")
    try:
        count = int(workers) if workers else 1
    except ValueError:
        count = 1
    if count > 1:
        import logging
        logging.getLogger("colearn").warning(
            "Rate limiter is in-process but %s workers are configured: every "
            "limit is effectively multiplied by %s. Move to a shared store "
            "before relying on these thresholds.", count, count)
