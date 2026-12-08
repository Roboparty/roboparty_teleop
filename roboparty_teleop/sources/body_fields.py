"""Best-effort handling and diagnostics for optional XRobot fields."""

from __future__ import annotations

import math
import sys
import threading
import time
from collections.abc import Callable
from typing import Any


_BODY_VECTOR_ROWS = 24
_BODY_VECTOR_WIDTH = 6


def _spatial_rows_error(value: Any) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes)):
        return "not an array"
    try:
        if len(value) != _BODY_VECTOR_ROWS:
            return f"expected {_BODY_VECTOR_ROWS} rows"
        for row in value:
            if isinstance(row, (str, bytes)) or len(row) != _BODY_VECTOR_WIDTH:
                return f"expected {_BODY_VECTOR_WIDTH} values per row"
            if not all(math.isfinite(float(item)) for item in row):
                return "contains a non-finite value"
    except (TypeError, ValueError, OverflowError):
        return "contains malformed values"
    return None


class OptionalBodyFieldFilter:
    """Drop unavailable optional channels and rate-limit their diagnostics."""

    def __init__(
        self,
        *,
        velocity: bool,
        acceleration: bool,
        warning_interval_s: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._enabled = {
            "velocity": bool(velocity),
            "acceleration": bool(acceleration),
        }
        self._warning_interval_s = float(warning_interval_s)
        self._clock = clock
        self._last_warning: dict[str, float] = {}
        self._lock = threading.Lock()

    def enabled(self, field: str) -> bool:
        return self._enabled[field]

    def unavailable(self, field: str, reason: str) -> None:
        if not self.enabled(field):
            return
        now = self._clock()
        with self._lock:
            previous = self._last_warning.get(field)
            if (
                previous is not None
                and now - previous < self._warning_interval_s
            ):
                return
            self._last_warning[field] = now
        print(
            f"[XRobot] Body {field} data missing or invalid ({reason}); "
            f"continuing with {field}=None",
            file=sys.stderr,
            flush=True,
        )

    def select(self, field: str, value: Any) -> Any:
        if not self.enabled(field):
            return None
        error = _spatial_rows_error(value)
        if error is not None:
            self.unavailable(field, error)
            return None
        return value


class SourceFieldDiagnostics:
    """Rate-limit warnings for requested SDK fields that cannot be acquired."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        warning_interval_s: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._enabled = bool(enabled)
        self._warning_interval_s = float(warning_interval_s)
        self._clock = clock
        self._last_warning: dict[str, float] = {}
        self._lock = threading.Lock()

    def unavailable(
        self,
        field: str,
        reason: str,
        *,
        action: str = "omitting that field",
    ) -> None:
        if not self._enabled:
            return
        now = self._clock()
        with self._lock:
            previous = self._last_warning.get(field)
            if (
                previous is not None
                and now - previous < self._warning_interval_s
            ):
                return
            self._last_warning[field] = now
        print(
            f"[XRobot] {field} data missing or invalid ({reason}); {action}",
            file=sys.stderr,
            flush=True,
        )
