"""Condition polling that replaces fixed sleeps in timing-sensitive tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import time


async def eventually(predicate: Callable[[], object], *, timeout_s: float = 3.0, interval_s: float = 0.01) -> None:
    """Yield to the event loop until ``predicate()`` is truthy or fail after ``timeout_s``."""
    deadline = time.monotonic() + timeout_s
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(f"Condition not met within {timeout_s}s")
        await asyncio.sleep(interval_s)
