"""公开 demo 的轻量限流：按 IP 的滑动窗口 + 全局每日计数。"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from datetime import date


class SlidingWindowLimiter:
    """单进程内的按 key 滑动窗口限流；demo 只跑一个 worker。"""

    def __init__(self, limit: int, window_seconds: float):
        self.limit = max(0, int(limit))
        self.window_seconds = max(1.0, float(window_seconds))
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


class DailyCounter:
    """按自然日计数的全局上限；进程重启会重置，demo 可以接受。"""

    def __init__(self, limit: int):
        self.limit = max(0, int(limit))
        self._day = date.today()
        self._count = 0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        if self.limit <= 0:
            return True
        today = date.today()
        with self._lock:
            if today != self._day:
                self._day = today
                self._count = 0
            if self._count >= self.limit:
                return False
            self._count += 1
            return True

    def snapshot(self) -> dict:
        with self._lock:
            return {"day": self._day.isoformat(), "count": self._count, "limit": self.limit}
