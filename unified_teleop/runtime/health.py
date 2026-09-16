"""Freshness watchdog shared by polling and native callback sources."""

from dataclasses import dataclass
from enum import Enum
import time


class HealthState(str, Enum):
    STARTING = "starting"
    ACTIVE = "active"
    STALE = "stale"


@dataclass(slots=True)
class FreshnessWatchdog:
    timeout_ms: float
    last_receive_monotonic_ns: int | None = None

    def observe(self) -> None:
        self.last_receive_monotonic_ns = time.monotonic_ns()

    def reset(self) -> None:
        self.last_receive_monotonic_ns = None

    @property
    def state(self) -> HealthState:
        if self.last_receive_monotonic_ns is None:
            return HealthState.STARTING
        elapsed_ms = (time.monotonic_ns() - self.last_receive_monotonic_ns) / 1_000_000
        return HealthState.STALE if elapsed_ms > self.timeout_ms else HealthState.ACTIVE
