"""The only thread that sends references to robot-bound sinks."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
import queue
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping

from ..processors.base import RobotReference
from .supervisor import (
    OutputDecision,
    ReferenceHealthSnapshot,
    ReferenceState,
    ReferenceSupervisor,
)

if TYPE_CHECKING:
    from ..deploy.hands import HandOutputPolicy


VALID_PUBLISH_MODES = frozenset({"fixed_rate", "event_driven"})
_AUXILIARY_HAND_PROCESSORS = frozenset({"rp_hand_left", "rp_hand_right"})
_STATE_COLORS = {
    ReferenceState.STARTING: "#94a3b8",
    ReferenceState.WAIT_START: "#3b82f6",
    ReferenceState.LIVE: "#22c55e",
    ReferenceState.DELAYED: "#f59e0b",
    ReferenceState.STALE: "#ef4444",
    ReferenceState.WAIT_REARM: "#ef4444",
    ReferenceState.MANUAL_STOP: "#ef4444",
}
_STATE_HINTS = {
    ReferenceState.STARTING: "waiting for the first data",
    ReferenceState.WAIT_START: "ready, press A to start",
    ReferenceState.STALE: "waiting for data",
    ReferenceState.WAIT_REARM: "data is back, press A to resume",
    ReferenceState.MANUAL_STOP: "stopped, press A to resume",
}


PUBLISH_DISABLED = "publish permission is off"
PN_BUSY = "PN-Link: wait for capture data or the running command"


@dataclass(frozen=True, slots=True)
class ControlSnapshot:
    mode: str
    in_stand: bool
    publish: str
    input_lock: bool
    health: ReferenceHealthSnapshot
    fresh: bool
    released: bool
    hands: dict[str, dict[str, Any]]


class SupervisedOutputWorker:
    """Apply the Supervisor's decision to every sink, apart from the solvers.

    With ``deploy_policy`` the body is sent at ``output_rate_hz`` without gaps,
    as a stand pose while blocked. ``event_driven`` then only means that hand
    commands go out as soon as they are produced. Without ``deploy_policy``
    blocked output is simply not sent.

    ``hand_supervisors`` holds one more Supervisor per hand. A, X, and the
    services reach all of them, but each hand is stopped by its own data only.
    ``hand_policies`` adds the open pose and the blend; a hand without one is
    sent only while released, once per new command.
    """

    def __init__(
        self,
        supervisor: ReferenceSupervisor,
        routes: Mapping[str, list[Any]],
        encoder: Callable[[Any], dict[str, Any]],
        *,
        output_rate_hz: float,
        publish_mode: str = "fixed_rate",
        observers: list[Any] | None = None,
        deploy_policy: Any | None = None,
        deploy_services: Any | None = None,
        primary_processor: str | None = None,
        hand_supervisors: Mapping[str, ReferenceSupervisor] | None = None,
        hand_policies: Mapping[str, HandOutputPolicy] | None = None,
        publish_enabled: bool = True,
        managed: bool = False,
    ) -> None:
        if output_rate_hz <= 0:
            raise ValueError("output_rate_hz must be positive")
        if publish_mode not in VALID_PUBLISH_MODES:
            raise ValueError(
                f"publish_mode must be one of {sorted(VALID_PUBLISH_MODES)}, got {publish_mode!r}"
            )
        self.supervisor = supervisor
        self.routes = routes
        self.encoder = encoder
        self.output_rate_hz = float(output_rate_hz)
        self.publish_mode = str(publish_mode)
        self._hands_on_arrival = publish_mode == "event_driven"
        self._body_on_arrival = self._hands_on_arrival and deploy_policy is None
        self.observers = list(observers or ())
        self.deploy_policy = deploy_policy
        self.deploy_services = deploy_services
        if primary_processor is None:
            if deploy_policy is not None:
                primary_processor = getattr(deploy_policy, "processor", None)
            elif len(routes) > 1:
                non_hand = [p for p in routes if p not in _AUXILIARY_HAND_PROCESSORS]
                primary_processor = non_hand[0] if non_hand else next(iter(routes))
        self.primary_processor = primary_processor
        self.hand_supervisors = dict(hand_supervisors or {})
        self.hand_policies = dict(hand_policies or {})
        self._hand_sent: dict[str, RobotReference | None] = {}
        self._hand_reported: dict[str, str] = {}
        self._stop = threading.Event()
        self._wakeup = threading.Event()
        self._ready = threading.Event()
        self._output_lock = threading.RLock()
        self._managed = managed
        self.check_lease: Callable[[], bool] | None = None
        # Source gate shared by every follow path (A/terminal/service and the
        # control API): PN-Link withholds poses while capture is stopped or a
        # N/F/C/R command such as calibration is running. Must not block.
        self.follow_allowed: Callable[[], bool] | None = None
        self._input_lock = managed
        self._publish_enabled = publish_enabled
        self._publish_off_pending = False
        self._stand_sent = False
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._last_reported_state: ReferenceState | None = None
        self._last_printed: str | None = None
        self._messages: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._printer: threading.Thread | None = None

    @property
    def publish_enabled(self) -> bool:
        with self._output_lock:
            return self._publish_enabled

    @property
    def publish_off_pending(self) -> bool:
        with self._output_lock:
            return self._publish_off_pending

    @property
    def input_lock(self) -> bool:
        with self._output_lock:
            return self._input_lock

    def set_input_lock(self, locked: bool) -> None:
        with self._output_lock:
            self._input_lock = locked

    def _gate(self) -> str:
        if self._publish_off_pending:
            return "off_pending"
        return "on" if self._publish_enabled else "off"

    def set_publish_enabled(self, enabled: bool) -> str:
        with self._output_lock:
            if enabled:
                if self._publish_off_pending:
                    return self._gate()  # never cancel a safety blend with a new grant
                if not self._publish_enabled:
                    self._stand_sent = False
                self._publish_enabled = True
                self._publish_off_pending = False
            elif self._gate() == "on":
                self.request_stop()
                if self.deploy_policy is None or self._settled():
                    self._publish_enabled = False
                else:
                    self._publish_off_pending = True
            return self._gate()

    def _settled(self) -> bool:
        return self._stand_sent and all(p.stopped for p in self.hand_policies.values())

    def mode(self) -> str:
        with self._output_lock:
            if self.deploy_policy is None:
                return "follow" if self.supervisor.decide().released else "stopped"
            mode = self.deploy_policy.mode
            return {"idle": "stand", "live": "follow"}.get(mode, mode)

    def control_snapshot(self) -> ControlSnapshot:
        with self._output_lock:
            health = self.supervisor.health_snapshot()
            mode = self.mode()
            hands = {}
            for name, hand in self.hand_supervisors.items():
                h = hand.health_snapshot()
                hands[name.removeprefix("rp_hand_")] = {
                    "state": h.state.value, "age_ms": h.age_ms, "rate_hz": h.rate_hz,
                    "fresh": h.age_ms is not None and h.age_ms < hand.stale_after_ms,
                }
            return ControlSnapshot(
                mode, mode in {"stand", "stopped"}, self._gate(), self._input_lock, health,
                health.age_ms is not None and health.age_ms < self.supervisor.stale_after_ms,
                self.supervisor.released, hands,
            )

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self, *, timeout_s: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._wakeup.clear()
        self._ready.clear()
        self._error = None
        self._last_reported_state = None
        self._last_printed = None
        self._thread = threading.Thread(
            target=self._run,
            name="teleop-reference-supervisor",
            daemon=True,
        )
        self._messages = queue.SimpleQueue()
        self._printer = threading.Thread(
            target=self._print_messages,
            args=(self._messages,),
            name="teleop-status-printer",
            daemon=True,
        )
        self._printer.start()
        self._thread.start()
        if not self._ready.wait(max(0.0, timeout_s)):
            raise TimeoutError("reference supervisor worker did not start")
        self.raise_if_failed()

    def observe(
        self,
        reference: Any,
        *,
        input_observed_monotonic_ns: int | None = None,
    ) -> bool:
        processor = getattr(reference, "processor", None)
        if self.primary_processor is not None and processor != self.primary_processor:
            hand = self.hand_supervisors.get(processor)
            if hand is None or not hand.observe(
                reference, input_observed_monotonic_ns=input_observed_monotonic_ns
            ):
                return False
            if self._hands_on_arrival:
                self._wakeup.set()
            return True
        accepted = self.supervisor.observe(
            reference,
            input_observed_monotonic_ns=input_observed_monotonic_ns,
        )
        if accepted and self._body_on_arrival:
            self._wakeup.set()
        return accepted

    def mark_stale(self) -> None:
        with self._output_lock:
            if self._managed:
                # An explicit loss invalidates even a recently received body frame.
                self.supervisor.mark_lost()
            else:
                self.supervisor.mark_stale()

    def mark_hand_lost(self, processor: str) -> None:
        """Stop one hand after a sample that gave no usable command."""

        hand = self.hand_supervisors.get(processor)
        if hand is not None:
            with self._output_lock:
                hand.mark_lost()

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None,
        left_primary: bool | None = False,
        wait_for_output: bool = True,
    ) -> bool:
        """Pass pad levels to the body and the hands.

        By default no live reference is sent after an X returns.
        ``wait_for_output=False`` gives that up, for callers that must not wait
        for a running encode or publish.
        """

        with self._output_lock if wait_for_output else nullcontext():
            # A is a raw button event in managed mode. Only the lease holder
            # can turn it into a follow. X still reaches every supervisor here.
            allow_start = not self._managed and not self._input_lock and self._gate() == "on"
            released = self.supervisor.observe_buttons(
                start_allowed=allow_start,
                right_primary=right_primary,
                right_secondary=right_secondary,
                left_primary=left_primary,
            )
            for hand in self.hand_supervisors.values():
                hand.observe_buttons(
                    right_primary=right_primary,
                    right_secondary=right_secondary,
                    left_primary=left_primary,
                    # An A that the body refused must not start the hands.
                    start_allowed=allow_start and released,
                )
            return released

    def request_start(self) -> str | None:
        with self._output_lock:
            if self._managed or self._input_lock:
                return "local start is locked"
            return self.request_follow()

    def request_follow(self) -> str | None:
        with self._output_lock:
            if self._gate() != "on":
                return PUBLISH_DISABLED
            if self.follow_allowed is not None and not self.follow_allowed():
                return PN_BUSY
            if self._managed and self.deploy_policy is not None and not self._stand_sent and not self.supervisor.released:
                return "waiting for the stand"
            if self._managed:
                for hand in self.hand_supervisors.values():
                    age = hand.health_snapshot().age_ms
                    if age is None or age >= hand.stale_after_ms:
                        return "hand input is not fresh"
            refusal = self.supervisor.request_start()
            if refusal is None:
                # A channel that already follows is left alone, so A resumes a
                # stopped hand without disturbing the others.
                for name, hand in self.hand_supervisors.items():
                    hand_refusal = hand.request_start()
                    if hand_refusal is not None:
                        self._messages.put(f"{name}: A ignored: {hand_refusal}")
            return refusal

    def request_restore(self) -> None:
        self.request_stop()

    def request_stop(self) -> None:
        """Stop; no live reference is sent after this returns."""

        with self._output_lock:
            self.supervisor.request_stop()
            for hand in self.hand_supervisors.values():
                hand.request_stop()

    def health_snapshot(self) -> ReferenceHealthSnapshot:
        return self.supervisor.health_snapshot()

    def raise_if_failed(self) -> None:
        if self._error is not None:
            raise RuntimeError("reference supervisor output worker failed") from self._error

    @staticmethod
    def _print_messages(messages: queue.SimpleQueue[str | None]) -> None:
        """A blocked terminal must never delay the output thread."""

        while (message := messages.get()) is not None:
            print(message, flush=True)

    def _output_text(self, decision: OutputDecision) -> str:
        if self.deploy_policy is not None:
            return "following" if self.deploy_policy.live_requested else "stand pose"
        if decision.released:
            return "active"
        return "blocked" if decision.output is None else "held"

    def _report_state(self, decision: OutputDecision) -> None:
        notice = self.supervisor.pop_notice()
        if notice is not None:
            self._messages.put(notice)
        health = decision.health
        if health.state is self._last_reported_state:
            return
        self._last_reported_state = health.state
        output = self._output_text(decision)
        hint = _STATE_HINTS.get(health.state)
        age = "waiting" if health.age_ms is None else f"{health.age_ms:.1f} ms"
        message = f"Supervisor {health.state.value.upper()}; final output {output}; " + (
            f"raw age {age}" if hint is None else f"{hint}; raw age {age}"
        )
        # LIVE <-> DELAYED changes with network jitter; do not flood the terminal.
        printed = "live" if decision.released else health.state.value
        if printed != self._last_printed:
            self._last_printed = printed
            self._messages.put(message)
        for observer in self.observers:
            setter = getattr(observer, "set_supervisor_status", None)
            if setter is not None:
                setter(message, color=_STATE_COLORS[health.state])
                continue
            setter = getattr(observer, "set_status", None)
            if setter is not None:
                setter(message)

    def _publish_body(self, decision: OutputDecision) -> None:
        if self.deploy_policy is not None:
            payload = self.deploy_policy.tick(
                None if decision.latest is None else self.encoder(decision.latest),
                released=decision.released,
                release_id=decision.release_id,
            )
            processor = payload["processor"]
        elif decision.output is not None:
            payload = self.encoder(decision.output)
            processor = decision.output.processor
        else:
            return
        for sink in self.routes.get(processor, ()):
            sink.publish(payload)

    def _report_hand(
        self, name: str, supervisor: ReferenceSupervisor, decision: OutputDecision
    ) -> None:
        notice = supervisor.pop_notice()
        if notice is not None:
            self._messages.put(f"{name}: {notice}")
        state = "live" if decision.released else decision.health.state.value
        if state == self._hand_reported.get(name):
            return
        self._hand_reported[name] = state
        policy = self.hand_policies.get(name)
        if decision.released:
            output = "following"
        elif policy is not None and policy.open_on_stop and not decision.lost:
            output = "open"
        else:
            output = "not sent"
        hint = _STATE_HINTS.get(decision.health.state)
        self._messages.put(
            f"{name} {state.upper()}; output {output}" + ("" if hint is None else f"; {hint}")
        )

    def _publish_hands(self, *, arrived_only: bool = False) -> None:
        if not self._publish_enabled:
            return
        for name, supervisor in self.hand_supervisors.items():
            if self._managed and not self.supervisor.released and supervisor.released:
                supervisor.request_stop()
            decision = supervisor.decide()
            self._report_hand(name, supervisor, decision)
            reference = decision.latest
            new = decision.released and reference is not self._hand_sent.get(name)
            policy = self.hand_policies.get(name)
            # The open pose and the blends run on the clock; only a hand that
            # has finished blending is sent on arrival.
            follows = policy is None or (
                decision.released and policy.is_settled(decision.release_id)
            )
            repeats = policy is not None and not self._hands_on_arrival
            due = new and follows if arrived_only else new or repeats or not follows
            if not due:
                continue
            if policy is not None:
                counts = policy.tick(
                    None if reference is None else reference.joint_position,
                    released=decision.released,
                    lost=decision.lost,
                    release_id=decision.release_id,
                    now_s=time.monotonic(),
                )
                if counts is None:
                    continue
                if reference is None:
                    reference = RobotReference(0, 0, name)
                reference = replace(
                    reference,
                    joint_position=counts,
                    metadata={**reference.metadata, "counts": counts},
                )
            if decision.released:
                self._hand_sent[name] = decision.latest
            payload = self.encoder(reference)
            for sink in self.routes.get(name, ()):
                sink.publish(payload)

    def _publish_cycle(self) -> None:
        # Expiry cannot rely solely on the ZMQ thread. Always take the lease
        # lock before (never inside) the output lock, like the command handlers.
        if self.check_lease is not None:
            self.check_lease()
        for observer in self.observers:
            checker = getattr(observer, "raise_if_failed", None)
            if checker is not None:
                checker()
        with self._output_lock:
            decision = self.supervisor.decide()
            if self._publish_enabled:
                self._publish_body(decision)
                self._stand_sent = self.deploy_policy is not None and self.deploy_policy.mode == "idle"
                self._publish_hands()
                if self._publish_off_pending and self._settled():
                    self._publish_enabled = self._publish_off_pending = False
            if self.deploy_services is not None:
                self.deploy_services.spin_once()
        self._report_state(decision)

    def _wait_until(self, deadline: float) -> None:
        """Sleep until the next body tick, sending hands that arrive meanwhile."""

        while not self._stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if not self._hands_on_arrival:
                self._stop.wait(remaining)
            elif self._wakeup.wait(remaining):
                self._wakeup.clear()
                with self._output_lock:
                    self._publish_hands(arrived_only=True)

    def _run(self) -> None:
        period_s = 1.0 / self.output_rate_hz
        deadline = time.monotonic()
        opened: list[Any] = []
        try:
            seen: set[int] = set()
            for sinks in self.routes.values():
                for sink in sinks:
                    if id(sink) in seen:
                        continue
                    seen.add(id(sink))
                    sink.open()
                    opened.append(sink)
            if self.deploy_services is not None:
                for sink in opened:
                    node = getattr(sink, "node", None)
                    if node is not None:
                        self.deploy_services.attach(node)
                        break
            self._ready.set()
            while not self._stop.is_set():
                # Clear before reading supervisor state so any concurrent observe()
                # during encode/publish immediately schedules another pass.
                self._wakeup.clear()
                self._publish_cycle()
                if self._body_on_arrival:
                    if not self._stop.is_set():
                        self._wakeup.wait(period_s)
                    continue
                deadline += period_s
                if deadline <= time.monotonic():
                    # A sink is slower than the period. Pause so that X, waiting
                    # for the output lock, gets it.
                    self._stop.wait(0.001)
                    deadline = time.monotonic()
                    continue
                self._wait_until(deadline)
        except BaseException as exc:
            self._error = exc
            self._stop.set()
        finally:
            self._ready.set()
            if self.deploy_services is not None:
                try:
                    self.deploy_services.close()
                except BaseException as exc:
                    if self._error is None:
                        self._error = exc
            for sink in reversed(opened):
                try:
                    sink.close()
                except BaseException as exc:
                    if self._error is None:
                        self._error = exc

    def stop(self, *, timeout_s: float = 1.0) -> None:
        self._stop.set()
        self._wakeup.set()
        # Control shutdown must not wait for encoding or the output lock.
        for sinks in self.routes.values():
            for sink in sinks:
                stop_controls = getattr(sink, "stop_controls", None)
                if stop_controls is not None:
                    try:
                        stop_controls()
                    except BaseException as exc:
                        if self._error is None:
                            self._error = exc
        thread = self._thread
        if thread is not None:
            thread.join(max(0.0, timeout_s))
            if thread.is_alive():
                raise TimeoutError("reference supervisor worker did not stop")
        self._thread = None
        if self._printer is not None:
            self._messages.put(None)
            self._printer.join(0.2)
            self._printer = None
        self.raise_if_failed()
