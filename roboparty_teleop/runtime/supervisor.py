"""Transport-neutral supervision for raw retargeting references."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Callable

from ..contract import STOP_HELD
from ..processors.base import RobotReference


class ReferenceState(str, Enum):
    """Externally visible state of the raw-reference stream."""

    STARTING = "starting"
    LIVE = "live"
    DELAYED = "delayed"
    STALE = "stale"
    WAIT_REARM = "wait_rearm"
    MANUAL_STOP = "manual_stop"


class StaleAction(str, Enum):
    """Output policy while no usable live reference is available."""

    HOLD_LAST = "hold_last"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class ReferenceHealthSnapshot:
    """Small immutable status object suitable for a viewer or status sink."""

    state: ReferenceState
    age_ms: float | None
    rate_hz: float
    sequence: int | None


class ReferenceSupervisor:
    """Validate freshness and gate raw GMR references before final output.

    ``observe()`` is called by the GMR producer whenever it finishes a new raw
    reference. ``tick()`` is called by an independent fixed-rate control loop.
    The class deliberately knows nothing about ROS 2, ZMQ, or output encoding.

    Once the raw stream becomes stale, live output remains disabled until both
    a genuinely new reference exists and a post-loss right-A release/rising
    edge has been observed. A held/cached button therefore cannot re-arm output.
    """

    def __init__(
        self,
        *,
        delayed_after_ms: float = 100.0,
        stale_after_ms: float = 200.0,
        stale_action: StaleAction | str = StaleAction.HOLD_LAST,
        rate_window_s: float = 1.0,
        clock_ns: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        if delayed_after_ms <= 0:
            raise ValueError("delayed_after_ms must be positive")
        if stale_after_ms <= delayed_after_ms:
            raise ValueError("stale_after_ms must be greater than delayed_after_ms")
        if rate_window_s <= 0:
            raise ValueError("rate_window_s must be positive")

        self.delayed_after_ms = float(delayed_after_ms)
        self.stale_after_ms = float(stale_after_ms)
        self.stale_action = StaleAction(stale_action)
        self.rate_window_s = float(rate_window_s)
        self._rate_window_ns = int(rate_window_s * 1_000_000_000)
        self._clock_ns = clock_ns

        self._lock = threading.RLock()
        self._latest_reference: RobotReference | None = None
        self._last_output_reference: RobotReference | None = None
        self._last_identity: tuple[object, int, int, object] | None = None
        self._last_receive_ns: int | None = None
        self._receive_times_ns: deque[int] = deque()

        self._recovery_pending = False
        self._release_observed = False
        self._resume_requested = False
        self._manual_stop = False
        self._left_primary_previous = False

    @staticmethod
    def _identity(reference: RobotReference) -> tuple[object, int, int, object]:
        metadata = reference.metadata
        return (
            metadata.get("stream_id"),
            reference.sequence_id,
            reference.source_timestamp_ns,
            metadata.get("body_revision"),
        )

    def _age_ms(self, now_ns: int) -> float | None:
        if self._last_receive_ns is None:
            return None
        return max(0.0, (now_ns - self._last_receive_ns) / 1_000_000.0)

    def _enter_stale(self) -> None:
        if self._recovery_pending:
            return
        self._recovery_pending = True
        self._release_observed = False
        self._resume_requested = False

    def _refresh_stale_state(self, now_ns: int) -> None:
        age_ms = self._age_ms(now_ns)
        if age_ms is not None and age_ms >= self.stale_after_ms:
            self._enter_stale()

    def _has_fresh_reference(self, now_ns: int) -> bool:
        age_ms = self._age_ms(now_ns)
        return age_ms is not None and age_ms < self.stale_after_ms

    def _try_resume(self, now_ns: int) -> None:
        if (
            self._recovery_pending
            and self._resume_requested
            and self._has_fresh_reference(now_ns)
        ):
            self._recovery_pending = False
            self._release_observed = False
            self._resume_requested = False
            self._manual_stop = False

    def _prune_rate_samples(self, now_ns: int) -> None:
        cutoff = now_ns - self._rate_window_ns
        while self._receive_times_ns and self._receive_times_ns[0] < cutoff:
            self._receive_times_ns.popleft()

    def _rate_hz(self, now_ns: int) -> float:
        self._prune_rate_samples(now_ns)
        if len(self._receive_times_ns) < 2:
            return 0.0
        elapsed_ns = self._receive_times_ns[-1] - self._receive_times_ns[0]
        if elapsed_ns <= 0:
            return 0.0
        return (len(self._receive_times_ns) - 1) * 1_000_000_000.0 / elapsed_ns

    def mark_stale(self) -> None:
        """Force output into the post-loss recovery gate."""

        with self._lock:
            self._enter_stale()

    def latest_reference(self) -> RobotReference | None:
        """Return the newest raw reference without applying the output gate."""

        with self._lock:
            return self._latest_reference

    def observe(
        self,
        reference: RobotReference,
        *,
        input_observed_monotonic_ns: int | None = None,
    ) -> bool:
        """Store a new raw reference, returning ``False`` for a duplicate.

        Staleness is evaluated before replacing the previous receive time. This
        catches a producer that resumes after a long gap even if no control tick
        happened during that gap.
        """

        if not isinstance(reference, RobotReference):
            raise TypeError("reference must be a RobotReference")
        with self._lock:
            now_ns = self._clock_ns()
            self._refresh_stale_state(now_ns)
            reference_time_ns = (
                now_ns
                if input_observed_monotonic_ns is None
                else int(input_observed_monotonic_ns)
            )
            if reference_time_ns < 0:
                raise ValueError("input_observed_monotonic_ns cannot be negative")
            if reference_time_ns > now_ns:
                reference_time_ns = now_ns
            if (now_ns - reference_time_ns) / 1_000_000.0 >= self.stale_after_ms:
                # Completing a solve does not make its old input fresh again.
                self._enter_stale()
                return False
            identity = self._identity(reference)
            if identity == self._last_identity:
                return False

            self._latest_reference = deepcopy(reference)
            self._last_identity = identity
            self._last_receive_ns = reference_time_ns
            self._receive_times_ns.append(now_ns)
            self._prune_rate_samples(now_ns)
            self._try_resume(now_ns)
            return True

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None = False,
        left_primary: bool | None = False,
        allow_resume: bool = True,
    ) -> bool:
        """Observe PICO buttons and return whether final output is active.

        ``allow_resume=False`` consumes a right-A press without arming a
        resume; left-X stop is never masked.
        """

        with self._lock:
            now_ns = self._clock_ns()
            self._refresh_stale_state(now_ns)
            left_rise = False
            if left_primary is not None:
                left_primary = bool(left_primary)
                left_rise = left_primary and not self._left_primary_previous
                self._left_primary_previous = left_primary
            if left_rise:
                self._recovery_pending = True
                self._manual_stop = True
                self._release_observed = False
                self._resume_requested = False
                return False
            if self._manual_stop and self._left_primary_previous:
                # A held stop button has priority over a simultaneous resume.
                self._release_observed = False
                self._resume_requested = False
                return False
            if not self._recovery_pending:
                return True

            if right_secondary is True:
                self._release_observed = False
                self._resume_requested = False
                return False
            if right_primary is False:
                self._release_observed = True
            elif right_primary is True and self._release_observed:
                self._resume_requested = allow_resume
                self._release_observed = False

            self._try_resume(now_ns)
            return not self._recovery_pending

    def cancel_pending_start(self) -> None:
        with self._lock:
            self._resume_requested = False

    def force_manual_stop(self) -> None:
        """Enter MANUAL_STOP as if left X had been pressed (control API restore)."""

        with self._lock:
            self._recovery_pending = True
            self._manual_stop = True
            self._release_observed = False
            self._resume_requested = False

    def request_resume(self) -> str | None:
        """Resume live output on behalf of a control client.

        Returns ``None`` on success or a reason string. Unlike a button press
        this does not wait: without a fresh reference it fails immediately.
        """

        with self._lock:
            now_ns = self._clock_ns()
            self._refresh_stale_state(now_ns)
            if self._left_primary_previous:
                return STOP_HELD
            if not self._has_fresh_reference(now_ns):
                return "No fresh XR/GMR reference frame is available"
            if not self._recovery_pending:
                return None
            self._resume_requested = True
            self._try_resume(now_ns)
            return None if not self._recovery_pending else "resume did not complete"

    def _state(self, now_ns: int) -> ReferenceState:
        self._refresh_stale_state(now_ns)
        if self._last_receive_ns is None:
            if self._manual_stop:
                return ReferenceState.MANUAL_STOP
            return (
                ReferenceState.STALE
                if self._recovery_pending
                else ReferenceState.STARTING
            )
        age_ms = self._age_ms(now_ns)
        assert age_ms is not None
        if self._recovery_pending:
            if self._manual_stop:
                return ReferenceState.MANUAL_STOP
            if age_ms >= self.stale_after_ms:
                return ReferenceState.STALE
            return ReferenceState.WAIT_REARM
        if age_ms >= self.stale_after_ms:
            return ReferenceState.STALE
        if age_ms >= self.delayed_after_ms:
            return ReferenceState.DELAYED
        return ReferenceState.LIVE

    def health_snapshot(self) -> ReferenceHealthSnapshot:
        with self._lock:
            now_ns = self._clock_ns()
            state = self._state(now_ns)
            return ReferenceHealthSnapshot(
                state=state,
                age_ms=self._age_ms(now_ns),
                rate_hz=self._rate_hz(now_ns),
                sequence=(
                    None
                    if self._latest_reference is None
                    else self._latest_reference.sequence_id
                ),
            )

    @property
    def state(self) -> ReferenceState:
        return self.health_snapshot().state

    def tick(self) -> RobotReference | None:
        """Return the final reference for one fixed-rate output cycle."""

        with self._lock:
            now_ns = self._clock_ns()
            state = self._state(now_ns)
            if state in {ReferenceState.LIVE, ReferenceState.DELAYED}:
                self._last_output_reference = self._latest_reference
                return self._latest_reference
            if state is ReferenceState.MANUAL_STOP:
                return None
            if self.stale_action is StaleAction.HOLD_LAST:
                return self._last_output_reference
            return None
