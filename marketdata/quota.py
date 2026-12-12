"""Credit ledger: per-minute sliding window + per-UTC-day persistent counter. Never silently exceeds quota."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

from .errors import DailyQuotaExceeded


class CreditLedger:
    def __init__(self, path=None, per_minute=8, per_day=800, daily_budget=None, clock=time.time, sleep=time.sleep):
        self.path, self.per_minute, self.per_day = path, per_minute, per_day
        self.budget = min(daily_budget or per_day, per_day)
        self.clock, self.sleep = clock, sleep
        self._win: list[tuple[float, int]] = []
        self._load()

    def _day(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%d")   # TD resets 00:00 UTC

    def _load(self):
        self.day, self.used = self._day(), 0
        if self.path and os.path.exists(self.path):
            try:
                d = json.load(open(self.path))
                if d.get("day") == self.day:
                    self.used = int(d.get("used", 0))
            except (ValueError, OSError):
                pass            # corrupt ledger: start at 0 (api_usage sync can correct it)

    def _save(self):
        if self.path:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            json.dump({"day": self.day, "used": self.used, "budget": self.budget, "per_day": self.per_day}, open(self.path, "w"))

    @property
    def remaining(self) -> int:
        if self._day() != self.day:
            self._load()
        return max(self.budget - self.used, 0)

    def acquire(self, cost: int):
        """Block until `cost` credits fit in the minute window; raise if the daily budget would be exceeded."""
        if cost <= 0:
            return
        if cost > self.per_minute:
            raise ValueError(f"request cost {cost} exceeds per-minute limit {self.per_minute}; split the batch")
        if cost > self.remaining:
            raise DailyQuotaExceeded(f"daily budget {self.budget} would be exceeded (used {self.used}, need {cost})")
        while True:
            now = self.clock()
            self._win = [(t, c) for t, c in self._win if now - t < 60]
            if sum(c for _, c in self._win) + cost <= self.per_minute:
                return
            self.sleep(max(60 - (now - self._win[0][0]), 0) + 0.25)

    def record(self, cost: int):
        if self._day() != self.day:
            self._load()
        self._win.append((self.clock(), cost))
        self.used += cost
        self._save()

    def block_minute(self):
        """After a server-side 429: assume the minute window is full."""
        self._win.append((self.clock(), self.per_minute))

    def exhaust_day(self):
        self.used = max(self.used, self.budget)
        self._save()

    def sync(self, current_usage: int):
        """Reconcile with the server's own count (api_usage). Only ever raises our estimate."""
        self.used = max(self.used, int(current_usage))
        self._save()
