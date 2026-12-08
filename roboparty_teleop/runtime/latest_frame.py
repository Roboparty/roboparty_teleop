"""Thread-safe single-slot buffer for low-latency teleoperation."""

import threading
from typing import Generic, TypeVar

T = TypeVar("T")


class LatestFrameBuffer(Generic[T]):
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._value: T | None = None
        self._generation = 0

    def put(self, value: T) -> None:
        with self._condition:
            self._value = value
            self._generation += 1
            self._condition.notify_all()

    def wait_next(self, generation: int, timeout_s: float | None = None) -> tuple[T | None, int]:
        with self._condition:
            self._condition.wait_for(lambda: self._generation > generation, timeout_s)
            return self._value, self._generation
