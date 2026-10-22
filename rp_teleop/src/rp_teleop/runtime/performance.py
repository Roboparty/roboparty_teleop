"""Bounded, monotonic-clock performance summaries for each process."""

import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading
import time


class PerformanceLog:
    def __init__(self, owner, enabled=False, *, directory="logs/performance", clock=time.monotonic_ns):
        self.owner, self.enabled, self.clock = owner, enabled, clock
        self.started = clock()
        self.last = {}
        self.stats = {}
        self.lock = threading.Lock()
        self.directory = Path(directory)
        self.logger = None

    @classmethod
    def from_config(cls, owner, config):
        return cls(owner, getattr(config, "performance_log", False),
                   directory=getattr(config, "performance_log_dir", "logs/performance"))

    def _write(self, payload):
        try:
            if self.logger is None:
                self.directory.mkdir(parents=True, exist_ok=True)
                self.logger = logging.Logger(f"performance.{self.owner}")
                handler = RotatingFileHandler(self.directory / f"{self.owner}.log",
                                              maxBytes=5*1024*1024, backupCount=2,
                                              encoding="utf-8")
                handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
                self.logger.addHandler(handler)
            self.logger.info(json.dumps(payload))
        except OSError:
            # Diagnostics must not stop teleoperation if disk access fails.
            self.enabled = False

    def sample(self, name, *, now=None, duration_ns=None):
        if not self.enabled:
            return
        now = self.clock() if now is None else now
        with self.lock:
            row = self.stats.setdefault(name, [0, 0, 0, 0, 0])
            row[0] += 1
            previous = self.last.get(name)
            if previous is not None:
                row[1] = max(row[1], now - previous)
            self.last[name] = now
            if duration_ns is not None:
                row[2] += duration_ns
                row[3] = max(row[3], duration_ns)
                row[4] += 1

    def report(self):
        if not self.enabled:
            return
        now = self.clock()
        with self.lock:
            elapsed = now - self.started
            if elapsed < 1_000_000_000:
                return
            streams = {}
            for name in self.last:
                count, gap, total, maximum, timed = self.stats.get(name, [0]*5)
                streams[name] = dict(
                    hz=round(count * 1e9 / elapsed, 1),
                    max_gap_ms=round(gap / 1e6, 1),
                    age_ms=round((now-self.last[name]) / 1e6, 1),
                    mean_ms=round(total / timed / 1e6, 2) if timed else None,
                    max_ms=round(maximum / 1e6, 2) if timed else None,
                )
            self.stats.clear()
            self.started = now
        self._write(dict(owner=self.owner, monotonic_ns=now,
                         window_s=round(elapsed/1e9, 3), streams=streams))
