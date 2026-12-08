"""Single-writer multi-channel safety and gating policy."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading
import time
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence


class ChannelState(str, Enum):
    """Lifecycle state of one independent teleop channel."""

    WAITING = "waiting"
    LIVE = "live"
    STALE = "stale"
    FAULTED = "faulted"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True)
class ChannelConfig:
    """Configuration for one supervised channel."""

    name: str
    timeout_ms: float = 200.0
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError("channel name must be a non-empty string")
        if self.timeout_ms <= 0:
            raise ValueError(f"channel {self.name!r} timeout_ms must be positive")


@dataclass(frozen=True, slots=True)
class ChannelHealth:
    """Immutable health snapshot for one channel."""

    name: str
    state: ChannelState
    age_ms: float | None
    sequence: int | None
    recovery_pending: bool
    fault_reason: str | None
    allowed: bool


@dataclass(frozen=True, slots=True)
class ControlEvent:
    """Operator control or emergency-stop edge delivered to fast callbacks."""

    kind: str
    timestamp_ns: int
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Immutable evaluation result from :class:`MultiChannelPolicy`."""

    allowed: Mapping[str, bool]
    payloads: Mapping[str, Any]
    lease_ns: int
    health: Mapping[str, ChannelHealth]
    publish_enabled: bool
    manual_stop: bool
    timestamp_ns: int


@dataclass(slots=True)
class _ChannelRecord:
    config: ChannelConfig
    latest_payload: Any = None
    sequence: int | None = None
    last_observe_ns: int | None = None
    recovery_pending: bool = False
    recovery_cause: ChannelState | None = None
    fault_active: bool = False
    fault_reason: str | None = None


def _normalize_channels(
    channels: Mapping[str, float | ChannelConfig] | Sequence[ChannelConfig],
) -> dict[str, ChannelConfig]:
    normalized: dict[str, ChannelConfig] = {}
    if isinstance(channels, Mapping):
        for name, spec in channels.items():
            if isinstance(spec, ChannelConfig):
                cfg = (
                    spec
                    if spec.name == name
                    else ChannelConfig(
                        name=name,
                        timeout_ms=spec.timeout_ms,
                        enabled=spec.enabled,
                    )
                )
            else:
                cfg = ChannelConfig(name=str(name), timeout_ms=float(spec))
            normalized[cfg.name] = cfg
    else:
        for spec in channels:
            if not isinstance(spec, ChannelConfig):
                raise TypeError("channel sequence entries must be ChannelConfig")
            normalized[spec.name] = spec
    if not normalized:
        raise ValueError("MultiChannelPolicy requires at least one channel")
    return normalized


class MultiChannelPolicy:
    """Independent per-channel liveness, fault isolation, and A/X/E gating.

    Channels (such as ``body``, ``left_hand``, ``right_hand``) track their own
    freshness timeouts, fault latches, and recovery gates independently so a
    timeout or fault on one channel does not interrupt healthy channels.
    """

    def __init__(
        self,
        channels: Mapping[str, float | ChannelConfig] | Sequence[ChannelConfig],
        *,
        initial_publish_enabled: bool = True,
        fast_control_callback: Callable[[ControlEvent], None] | None = None,
        clock_ns: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        configs = _normalize_channels(channels)
        self._records: dict[str, _ChannelRecord] = {
            name: _ChannelRecord(config=cfg) for name, cfg in configs.items()
        }
        self._publish_enabled = bool(initial_publish_enabled)
        self._manual_stop = False
        self._fast_control_callback = fast_control_callback
        self._clock_ns = clock_ns
        self._lock = threading.RLock()
        self._prev_a = False
        self._prev_x = False
        self._prev_e = False

    @property
    def channel_names(self) -> tuple[str, ...]:
        return tuple(self._records.keys())

    @property
    def publish_enabled(self) -> bool:
        with self._lock:
            return self._publish_enabled

    @property
    def manual_stop(self) -> bool:
        with self._lock:
            return self._manual_stop

    def _get_record(self, channel: str) -> _ChannelRecord:
        record = self._records.get(channel)
        if record is None:
            raise KeyError(f"unknown channel: {channel!r}")
        return record

    def _dispatch_events(self, events: list[ControlEvent]) -> None:
        callback = self._fast_control_callback
        if callback is None or not events:
            return
        for event in events:
            callback(event)

    @staticmethod
    def _age_ms(record: _ChannelRecord, now_ns: int) -> float | None:
        if record.last_observe_ns is None:
            return None
        return max(0.0, (now_ns - record.last_observe_ns) / 1_000_000.0)

    def _refresh_staleness_locked(self, record: _ChannelRecord, now_ns: int) -> float | None:
        age_ms = self._age_ms(record, now_ns)
        if (
            record.config.enabled
            and age_ms is not None
            and age_ms >= record.config.timeout_ms
        ):
            if not record.recovery_pending:
                record.recovery_pending = True
                record.recovery_cause = ChannelState.STALE
            elif record.recovery_cause is None:
                record.recovery_cause = ChannelState.STALE
        return age_ms

    def observe(
        self,
        channel: str,
        payload: Any,
        *,
        sequence: int | None = None,
        now_ns: int | None = None,
    ) -> None:
        """Record a new payload for ``channel``.

        Fresh data clears an active fault flag, but a channel whose recovery
        latch was set by a prior timeout or fault remains latched until the
        operator re-arms with ``A``.
        """
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        with self._lock:
            record = self._get_record(channel)
            # Check if the channel had already gone stale before this new sample.
            self._refresh_staleness_locked(record, ts)
            record.latest_payload = payload
            record.last_observe_ns = ts
            if sequence is not None:
                record.sequence = int(sequence)
            else:
                record.sequence = 1 if record.sequence is None else record.sequence + 1
            record.fault_active = False

    def report_fault(
        self,
        channel: str,
        reason: str = "fault",
        *,
        now_ns: int | None = None,
    ) -> None:
        """Mark ``channel`` faulted and latched without affecting other channels."""
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        events: list[ControlEvent] = []
        with self._lock:
            record = self._get_record(channel)
            record.fault_active = True
            record.fault_reason = str(reason)
            record.recovery_pending = True
            record.recovery_cause = ChannelState.FAULTED
            events.append(
                ControlEvent(
                    kind="channel_fault",
                    timestamp_ns=ts,
                    detail=f"{channel}:{reason}",
                )
            )
        self._dispatch_events(events)

    def _apply_arm_locked(self, now_ns: int) -> None:
        self._manual_stop = False
        for record in self._records.values():
            if not record.config.enabled:
                continue
            age_ms = self._refresh_staleness_locked(record, now_ns)
            is_fresh = age_ms is not None and age_ms < record.config.timeout_ms
            if is_fresh and not record.fault_active:
                record.recovery_pending = False
                record.recovery_cause = None
                record.fault_reason = None

    def observe_controls(
        self,
        *,
        arm_a: bool | None = None,
        stop_x: bool | None = None,
        toggle_e: bool | None = None,
        now_ns: int | None = None,
    ) -> list[ControlEvent]:
        """Process sampled A (arm), X (manual stop), and E (toggle publish) inputs.

        Edge detection ensures held buttons do not repeatedly toggle or re-arm.
        Any ``fast_control_callback`` is invoked immediately outside the state lock.
        """
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        events: list[ControlEvent] = []
        with self._lock:
            x_pressed = self._prev_x if stop_x is None else bool(stop_x)
            e_pressed = self._prev_e if toggle_e is None else bool(toggle_e)
            a_pressed = self._prev_a if arm_a is None else bool(arm_a)

            x_rising = x_pressed and not self._prev_x
            e_rising = e_pressed and not self._prev_e
            a_rising = a_pressed and not self._prev_a

            self._prev_x = x_pressed
            self._prev_e = e_pressed
            self._prev_a = a_pressed

            if x_rising or (x_pressed and not self._manual_stop):
                self._manual_stop = True
                events.append(ControlEvent(kind="manual_stop", timestamp_ns=ts))

            if e_rising:
                self._publish_enabled = not self._publish_enabled
                events.append(
                    ControlEvent(
                        kind="toggle_publish",
                        timestamp_ns=ts,
                        detail="enabled" if self._publish_enabled else "disabled",
                    )
                )

            if a_rising and not x_pressed:
                self._apply_arm_locked(ts)
                events.append(ControlEvent(kind="arm", timestamp_ns=ts))

        self._dispatch_events(events)
        return events

    def press_a(self, *, now_ns: int | None = None) -> list[ControlEvent]:
        """Trigger a rising-edge A (arm / resume healthy channels) event."""
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        events: list[ControlEvent] = []
        with self._lock:
            self._apply_arm_locked(ts)
            self._prev_a = False
            events.append(ControlEvent(kind="arm", timestamp_ns=ts))
        self._dispatch_events(events)
        return events

    def press_x(self, *, now_ns: int | None = None) -> list[ControlEvent]:
        """Trigger a rising-edge X (manual stop / return to stand) event."""
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        events: list[ControlEvent] = []
        with self._lock:
            self._manual_stop = True
            self._prev_x = False
            events.append(ControlEvent(kind="manual_stop", timestamp_ns=ts))
        self._dispatch_events(events)
        return events

    def press_e(self, *, now_ns: int | None = None) -> list[ControlEvent]:
        """Trigger a rising-edge E (toggle publish_enabled) event."""
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        events: list[ControlEvent] = []
        with self._lock:
            self._publish_enabled = not self._publish_enabled
            self._prev_e = False
            events.append(
                ControlEvent(
                    kind="toggle_publish",
                    timestamp_ns=ts,
                    detail="enabled" if self._publish_enabled else "disabled",
                )
            )
        self._dispatch_events(events)
        return events

    def evaluate(self, *, now_ns: int | None = None) -> PolicyDecision:
        """Evaluate all channels and return an immutable :class:`PolicyDecision`."""
        ts = self._clock_ns() if now_ns is None else int(now_ns)
        allowed: dict[str, bool] = {}
        payloads: dict[str, Any] = {}
        health: dict[str, ChannelHealth] = {}
        lease_expiries: list[int] = []

        with self._lock:
            publish_enabled = self._publish_enabled
            manual_stop = self._manual_stop
            for name, record in self._records.items():
                if not record.config.enabled:
                    state = ChannelState.STOPPED
                    age_ms = self._age_ms(record, ts)
                    ch_allowed = False
                    payloads[name] = None
                else:
                    age_ms = self._refresh_staleness_locked(record, ts)
                    if manual_stop:
                        state = ChannelState.STOPPED
                    elif record.fault_active:
                        state = ChannelState.FAULTED
                    elif record.last_observe_ns is None:
                        state = ChannelState.WAITING
                    elif age_ms is not None and age_ms >= record.config.timeout_ms:
                        state = ChannelState.STALE
                    elif record.recovery_pending:
                        state = record.recovery_cause or ChannelState.STALE
                    else:
                        state = ChannelState.LIVE

                    ch_allowed = (state is ChannelState.LIVE) and publish_enabled
                    payloads[name] = record.latest_payload if ch_allowed else None
                    if ch_allowed and record.last_observe_ns is not None:
                        lease_expiries.append(
                            record.last_observe_ns
                            + int(record.config.timeout_ms * 1_000_000)
                        )

                allowed[name] = ch_allowed
                health[name] = ChannelHealth(
                    name=name,
                    state=state,
                    age_ms=age_ms,
                    sequence=record.sequence,
                    recovery_pending=record.recovery_pending,
                    fault_reason=record.fault_reason,
                    allowed=ch_allowed,
                )

        lease_ns = min(lease_expiries) if lease_expiries else 0
        return PolicyDecision(
            allowed=MappingProxyType(allowed),
            payloads=MappingProxyType(payloads),
            lease_ns=lease_ns,
            health=MappingProxyType(health),
            publish_enabled=publish_enabled,
            manual_stop=manual_stop,
            timestamp_ns=ts,
        )
