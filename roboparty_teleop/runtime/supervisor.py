"""The single decision about whether references may leave for the robot."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
import math
import threading
import time
from typing import Any, Callable

from ..processors.base import RobotReference

NO_FRESH_REFERENCE = "No fresh XR/GMR reference frame is available"
STOP_HELD = "Stop (X) is still held; release it first"
B_HELD = "B is still held; release it first"
_VALUE_FIELDS = (
    "joint_position",
    "root_position",
    "root_orientation",
    "body_position",
    "body_orientation",
    "velocity",
    "effort",
)


def _all_finite(value: Any) -> bool:
    if value is None:
        return True
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        return all(_all_finite(item) for item in value)
    return math.isfinite(value)


def reference_is_finite(reference: RobotReference) -> bool:
    """Whether every numeric output field can be sent to a robot."""

    human = reference.human_pose or {}
    return all(
        _all_finite(getattr(reference, name)) for name in _VALUE_FIELDS
    ) and all(_all_finite(human.get(name)) for name in ("position", "orientation"))


class ReferenceState(str, Enum):
    """Externally visible state of the raw-reference stream."""

    STARTING = "starting"
    WAIT_START = "wait_start"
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


class _Block(Enum):
    """Why output is withheld until the operator presses A."""

    START = "start"
    LOSS = "loss"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class OutputDecision:
    """One consistent answer for one output cycle."""

    health: ReferenceHealthSnapshot
    released: bool
    release_id: int
    latest: RobotReference | None
    output: RobotReference | None
    lost: bool = False


class ReferenceSupervisor:
    """Own freshness, start, stop, and re-arm for every robot-bound output.

    ``observe()`` receives each new reference from the producer. ``decide()``
    is called by the output thread. The class knows nothing about ROS 2, ZMQ,
    or stand poses: it only answers whether live data may be sent.

    Output starts locked and is released by A (pad edge, or ``request_start``
    from the keyboard, web button, or service). X, ``request_stop``, or data
    older than ``stale_after_ms`` lock it again. A only counts while fresh data
    exists; it is never remembered for data that arrives later. ``release_id``
    grows with every release, so an output layer can notice a stop and restart
    that both happened between two of its cycles.
    """

    def __init__(
        self,
        *,
        delayed_after_ms: float = 100.0,
        stale_after_ms: float = 200.0,
        stale_action: StaleAction | str = StaleAction.HOLD_LAST,
        rate_window_s: float = 1.0,
        start_locked: bool = True,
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

        self._block: _Block | None = _Block.START if start_locked else None
        self._release_id = 0 if start_locked else 1
        self._release_observed = False
        self._stop_held = False
        self._notice: str | None = None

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
        if self._block is not None:
            return
        self._block = _Block.LOSS
        self._release_observed = False

    def _refresh_stale_state(self, now_ns: int) -> None:
        age_ms = self._age_ms(now_ns)
        if age_ms is not None and age_ms >= self.stale_after_ms:
            self._enter_stale()

    def _has_fresh_reference(self, now_ns: int) -> bool:
        age_ms = self._age_ms(now_ns)
        return age_ms is not None and age_ms < self.stale_after_ms

    def _release(self, now_ns: int) -> str | None:
        """Unlock output, or return why this start request does not count."""

        if self._block is None:
            return None
        if self._stop_held:
            return STOP_HELD
        if not self._has_fresh_reference(now_ns):
            return NO_FRESH_REFERENCE
        self._block = None
        self._release_id += 1
        # hold_last may only repeat something sent since this release.
        self._last_output_reference = None
        return None

    def _stop(self) -> None:
        self._block = _Block.STOP
        self._release_observed = False

    def request_start(self) -> str | None:
        """Deliberate start from a keyboard, web button, or service.

        Return ``None`` when output is released, else the reason it is not.
        """

        with self._lock:
            now_ns = self._clock_ns()
            self._refresh_stale_state(now_ns)
            return self._release(now_ns)

    def request_stop(self) -> None:
        with self._lock:
            self._stop()

    def pop_notice(self) -> str | None:
        """Return the latest reason a pad A press was ignored, once."""

        with self._lock:
            notice, self._notice = self._notice, None
            return notice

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
        """Lock output after the input loop detected a loss."""

        with self._lock:
            self._enter_stale()

    def mark_lost(self) -> None:
        """Lock output because the newest sample is unusable.

        The older data stops counting as fresh, so A needs a new good sample.
        """

        with self._lock:
            self._enter_stale()
            self._last_receive_ns = None

    @property
    def released(self) -> bool:
        """Whether live references may currently be sent."""

        return self.decide().released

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
        """Store a new raw reference, returning ``False`` if it was not accepted.

        Duplicates, late solver results, and non-finite values are dropped.

        Staleness is evaluated before replacing the previous receive time. This
        catches a producer that resumes after a long gap even if no control tick
        happened during that gap.
        """

        if not isinstance(reference, RobotReference):
            raise TypeError("reference must be a RobotReference")
        if not reference_is_finite(reference):
            return False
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
            return True

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None = False,
        left_primary: bool | None = False,
        start_allowed: bool = True,
    ) -> bool:
        """Observe pad button levels and return whether output is released.

        ``None`` means unknown: for A it is neither a press nor a release. An
        unknown X is not held, so a pad that dies with X pressed cannot block
        every later start; if it returns with X pressed, that stops again.

        With ``start_allowed=False`` an A press is used up without starting, so
        holding it cannot start output later.
        """

        with self._lock:
            now_ns = self._clock_ns()
            self._refresh_stale_state(now_ns)
            a_pressed = right_primary is True and self._release_observed
            if right_primary is not None:
                self._release_observed = right_primary is False
            stop_pressed = left_primary is True and not self._stop_held
            self._stop_held = left_primary is True
            if stop_pressed:
                self._stop()
                return False
            if self._block is not None and a_pressed and start_allowed:
                refusal = B_HELD if right_secondary is True else self._release(now_ns)
                if refusal is not None:
                    self._notice = f"A ignored: {refusal}"
            return self._block is None

    def _state(self, now_ns: int) -> ReferenceState:
        self._refresh_stale_state(now_ns)
        if self._block is _Block.STOP:
            return ReferenceState.MANUAL_STOP
        age_ms = self._age_ms(now_ns)
        if age_ms is None:
            return (
                ReferenceState.STALE
                if self._block is _Block.LOSS
                else ReferenceState.STARTING
            )
        if age_ms >= self.stale_after_ms:
            return ReferenceState.STALE
        if self._block is _Block.START:
            return ReferenceState.WAIT_START
        if self._block is _Block.LOSS:
            return ReferenceState.WAIT_REARM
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

    def decide(self) -> OutputDecision:
        """Return the release decision and references for one output cycle."""

        with self._lock:
            health = self.health_snapshot()
            released = health.state in {ReferenceState.LIVE, ReferenceState.DELAYED}
            if released:
                self._last_output_reference = self._latest_reference
            hold = (
                self.stale_action is StaleAction.HOLD_LAST
                and self._block is _Block.LOSS
            )
            return OutputDecision(
                health=health,
                released=released,
                release_id=self._release_id,
                latest=self._latest_reference,
                output=(
                    self._last_output_reference if released or hold else None
                ),
                lost=self._block is _Block.LOSS,
            )

    def tick(self) -> RobotReference | None:
        """Return the reference a config without a stand pose may send now."""

        return self.decide().output
