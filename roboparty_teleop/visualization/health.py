"""Thread-safe health state for the latest GMR reference stream."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
import math
import threading
import time
from typing import Callable

from ..runtime.component_delta import body_freshness_key
from .config import GMRHealthConfig


class GMRStreamState(str, Enum):
    STARTING = "STARTING"
    LIVE = "LIVE"
    DELAYED = "DELAYED"
    STALE = "STALE"
    ERROR = "ERROR"


STATE_COLORS: dict[GMRStreamState, str] = {
    GMRStreamState.STARTING: "#94a3b8",
    GMRStreamState.LIVE: "#22c55e",
    GMRStreamState.DELAYED: "#f59e0b",
    GMRStreamState.STALE: "#ef4444",
    GMRStreamState.ERROR: "#dc2626",
}


@dataclass(frozen=True, slots=True)
class GMRHealthSnapshot:
    state: GMRStreamState
    age_ms: float | None
    rate_hz: float
    sequence_id: int | None
    source_timestamp_ns: int | None
    status_color: str
    latency_color: str
    error_message: str | None = None
    # Completed, non-overlapping one-second window; UI-only statistics.
    age_max_1s_ms: float | None = None
    age_max_1s_color: str = STATE_COLORS[GMRStreamState.STARTING]
    pico_age_max_1s_ms: float | None = None
    gmr_duration_max_1s_ms: float | None = None


class GMRHealthMonitor:
    """Observe successful GMR results and derive health from local monotonic time."""

    def __init__(
        self,
        config: GMRHealthConfig | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config or GMRHealthConfig()
        self._clock = clock
        self._lock = threading.Lock()
        self._last_update_s: float | None = None
        self._sequence_id: int | None = None
        self._source_timestamp_ns: int | None = None
        self._last_identity: tuple[int, int] | None = None
        self._samples: deque[float] = deque()
        self._error_message: str | None = None
        self._age_window_end_s = self._clock() + 1.0
        self._age_window_max_ms: float | None = None
        self._completed_age_max_ms: float | None = None
        self._timing_max_ms: dict[str, float] = {}
        self._completed_timing_max_ms: dict[str, float] = {}
        self._last_pico_identity: tuple[object, ...] | None = None
        self._last_pico_update_s: float | None = None

    def _accumulate_age(self, at_s: float) -> None:
        if self._last_update_s is not None:
            age = max(0.0, (at_s - self._last_update_s) * 1000.0)
            self._age_window_max_ms = max(self._age_window_max_ms or 0.0, age)
        if self._last_pico_update_s is not None:
            self._record_timing(
                "pico_age", max(0.0, (at_s - self._last_pico_update_s) * 1000.0)
            )

    def _advance_age_window(self, now: float) -> None:
        """Called under the lock, including before a new result resets age.

        Split gaps at window boundaries so a late UI tick cannot put a peak
        from the next second into the previous second's maximum.
        """
        while now >= self._age_window_end_s:
            self._accumulate_age(self._age_window_end_s)
            self._completed_age_max_ms = self._age_window_max_ms
            self._completed_timing_max_ms = self._timing_max_ms
            self._timing_max_ms = {}
            self._age_window_max_ms = None
            self._age_window_end_s += 1.0
        self._accumulate_age(now)

    def observe_pico_frame(self, frame: object) -> None:
        """Reset host-side input age only when a new Body is observed.

        The device Body/IMU clocks and payload identify changes; they are
        never subtracted from the host clock. Missing Body and repeated cache
        reads leave age growing, even when auxiliary components update.
        """
        identity = body_freshness_key(frame)
        with self._lock:
            now = self._clock()
            self._advance_age_window(now)
            if identity is None or identity == self._last_pico_identity:
                return
            self._last_pico_identity = identity
            self._last_pico_update_s = now

    def _record_timing(self, name: str, duration_ms: float) -> None:
        if math.isfinite(duration_ms) and duration_ms >= 0:
            self._timing_max_ms[name] = max(
                self._timing_max_ms.get(name, 0.0), duration_ms
            )

    def observe_gmr_duration(self, duration_ms: float) -> None:
        with self._lock:
            self._advance_age_window(self._clock())
            self._record_timing("gmr", duration_ms)

    def observe(self, *, sequence_id: int, source_timestamp_ns: int) -> bool:
        """Record one successfully generated, newly submitted GMR reference."""

        now = self._clock()
        identity = (int(sequence_id), int(source_timestamp_ns))
        with self._lock:
            self._advance_age_window(now)
            if identity == self._last_identity:
                return False
            self._last_update_s = now
            self._sequence_id, self._source_timestamp_ns = identity
            self._last_identity = identity
            self._samples.append(now)
            self._error_message = None
            self._prune_samples(now)
            return True

    def set_error(self, message: str) -> None:
        with self._lock:
            self._error_message = str(message)

    def _prune_samples(self, now: float) -> None:
        cutoff = now - self.config.rate_window_s
        while self._samples and self._samples[0] < cutoff:
            self._samples.popleft()

    def snapshot(self) -> GMRHealthSnapshot:
        now = self._clock()
        with self._lock:
            self._advance_age_window(now)
            self._prune_samples(now)
            last_update = self._last_update_s
            error_message = self._error_message
            sequence_id = self._sequence_id
            source_timestamp_ns = self._source_timestamp_ns
            samples = tuple(self._samples)
            age_max_ms = self._completed_age_max_ms
            pico_age_ms = self._completed_timing_max_ms.get("pico_age")
            gmr_duration_ms = self._completed_timing_max_ms.get("gmr")

        age_ms = None if last_update is None else max(0.0, (now - last_update) * 1000.0)
        if error_message is not None:
            state = GMRStreamState.ERROR
        elif age_ms is None:
            state = GMRStreamState.STARTING
        elif age_ms < self.config.delayed_after_ms:
            state = GMRStreamState.LIVE
        elif age_ms < self.config.stale_after_ms:
            state = GMRStreamState.DELAYED
        else:
            state = GMRStreamState.STALE

        rate_hz = 0.0
        if (
            state in (GMRStreamState.LIVE, GMRStreamState.DELAYED)
            and len(samples) >= 2
            and samples[-1] > samples[0]
        ):
            rate_hz = (len(samples) - 1) / (samples[-1] - samples[0])
        latency_state = state
        if latency_state is GMRStreamState.ERROR:
            latency_state = GMRStreamState.STALE
        if age_max_ms is None:
            peak_state = GMRStreamState.STARTING
        elif age_max_ms < self.config.delayed_after_ms:
            peak_state = GMRStreamState.LIVE
        elif age_max_ms < self.config.stale_after_ms:
            peak_state = GMRStreamState.DELAYED
        else:
            peak_state = GMRStreamState.STALE
        return GMRHealthSnapshot(
            state=state,
            age_ms=age_ms,
            rate_hz=rate_hz,
            sequence_id=sequence_id,
            source_timestamp_ns=source_timestamp_ns,
            status_color=STATE_COLORS[state],
            latency_color=STATE_COLORS[latency_state],
            error_message=error_message,
            age_max_1s_ms=age_max_ms,
            age_max_1s_color=STATE_COLORS[peak_state],
            pico_age_max_1s_ms=pico_age_ms,
            gmr_duration_max_1s_ms=gmr_duration_ms,
        )
