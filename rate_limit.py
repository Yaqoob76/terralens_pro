"""
rate_limit.py : sliding-window rate limiter and daily Earth Engine quota tracker.
Protects expensive compute and export endpoints from abuse or runaway traffic.
"""
from __future__ import annotations

from collections import deque
from datetime import date
import threading
import time

import config


class RateLimiter:
    def __init__(self, general_rpm: int | None = None, compute_rpm: int | None = None, ee_daily: int | None = None):
        self.general_rpm = general_rpm or config.RATE_LIMIT_RPM
        self.compute_rpm = compute_rpm or config.RATE_LIMIT_COMPUTE_RPM
        self.ee_daily = ee_daily or config.EE_DAILY_QUOTA
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._usage_day = date.today().isoformat()
        self._usage: dict[str, int] = {"compute_jobs": 0, "exports": 0, "geocode": 0, "blocked": 0}
        self._by_tool: dict[str, int] = {}

    def _roll_day(self) -> None:
        today = date.today().isoformat()
        if today != self._usage_day:
            self._usage_day = today
            self._usage = {"compute_jobs": 0, "exports": 0, "geocode": 0, "blocked": 0}
            self._by_tool = {}

    def check(self, key: str, compute: bool = False) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.time()
        limit = self.compute_rpm if compute else self.general_rpm
        bucket_key = f"{'c' if compute else 'g'}:{key}"
        with self._lock:
            self._roll_day()
            if compute and self._usage["compute_jobs"] >= self.ee_daily:
                self._usage["blocked"] += 1
                return False, 3600
            q = self._hits.setdefault(bucket_key, deque())
            cutoff = now - 60.0
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                self._usage["blocked"] += 1
                wait = max(1, int(60.0 - (now - q[0])) + 1)
                return False, wait
            q.append(now)
            if len(self._hits) > 4096:
                stale = [k for k, v in self._hits.items() if not v or v[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            return True, 0

    def record(self, kind: str, tool: str | None = None) -> None:
        with self._lock:
            self._roll_day()
            self._usage[kind] = self._usage.get(kind, 0) + 1
            if tool:
                self._by_tool[tool] = self._by_tool.get(tool, 0) + 1

    def snapshot(self) -> dict:
        with self._lock:
            self._roll_day()
            return {
                "date": self._usage_day,
                "limits": {
                    "general_rpm": self.general_rpm,
                    "compute_rpm": self.compute_rpm,
                    "ee_daily_quota": self.ee_daily,
                },
                "usage": dict(self._usage),
                "by_tool": dict(self._by_tool),
                "remaining_ee_daily": max(0, self.ee_daily - self._usage.get("compute_jobs", 0)),
            }
