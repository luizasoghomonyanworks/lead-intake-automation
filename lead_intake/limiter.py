"""Sliding-window rate limit, kept in memory."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

MAX_TRACKED_CLIENTS = 10_000


class RateLimiter:
    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._times: dict[str, deque[float]] = {}

    def allow(self, client: str) -> bool:
        now = self._clock()
        if len(self._times) >= MAX_TRACKED_CLIENTS:
            self._times = {c: t for c, t in self._times.items() if now - t[-1] < self._window}
        times = self._times.setdefault(client, deque(maxlen=self._limit))
        if len(times) == self._limit and now - times[0] < self._window:
            return False
        times.append(now)  # drops the oldest entry when the deque is full
        return True
