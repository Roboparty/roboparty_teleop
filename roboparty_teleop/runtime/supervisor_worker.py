"""Fixed-rate same-process owner for supervised final reference outputs."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Mapping

from .supervisor import ReferenceHealthSnapshot, ReferenceState, ReferenceSupervisor


VALID_PUBLISH_MODES = frozenset({"fixed_rate", "event_driven"})
PUBLISH_DISABLED = "publish permission (E) is off"
PN_BUSY = "PN-Link command in progress"
_AUXILIARY_HAND_PROCESSORS = frozenset({"rp_hand_left", "rp_hand_right"})


@dataclass(frozen=True, slots=True)
class ControlSnapshot:
    mode: str
    in_stand: bool
    publish: str
    input_lock: bool
    health: ReferenceHealthSnapshot


class SupervisedOutputWorker:
    """Run supervision independently from GMR and own all final sinks."""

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
        publish_enabled: bool = True,
    ) -> None:
        if output_rate_hz <= 0:
            raise ValueError("output_rate_hz must be positive")
        if publish_mode not in VALID_PUBLISH_MODES:
            raise ValueError(
                f"publish_mode must be one of {sorted(VALID_PUBLISH_MODES)}, got {publish_mode!r}"
            )
        if publish_mode == "event_driven" and deploy_policy is not None:
            raise ValueError("event_driven publish_mode is not allowed with deploy_policy")
        self.supervisor = supervisor
        self.routes = routes
        self.encoder = encoder
        self.output_rate_hz = float(output_rate_hz)
        self.publish_mode = str(publish_mode)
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
        self._aux_lock = threading.Lock()
        self._aux_references: dict[str, Any] = {}
        self._aux_dirty: list[str] = []
        self._stop = threading.Event()
        self._wakeup = threading.Event()
        self._ready = threading.Event()
        self._output_lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._last_reported_state: ReferenceState | None = None
        # Publish permission (E). While off, no final sink receives anything and
        # every start path is refused; turning it off while following first
        # blends back to the stand (deploy) and only then closes the gate.
        self._publish_enabled = bool(publish_enabled)
        self._publish_off_pending = False
        self._input_lock = False
        self._pn_busy = False
        # With zero transition steps policy.mode can change before a sink tick.
        self._stand_sent = True
        if not self._publish_enabled and self.deploy_policy is not None:
            self.deploy_policy.set_start_block(PUBLISH_DISABLED)

    # ----------------------------------------------------------- control API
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
        """Mask local follow inputs (PICO right A, keyboard A); stop stays live."""

        with self._output_lock:
            self._input_lock = bool(locked)
            if locked:
                (self.deploy_policy or self.supervisor).cancel_pending_start()

    def set_publish_enabled(self, enabled: bool) -> str:
        """Switch publish permission E. Returns the resulting gate state.

        ``"on"``/``"off"`` take effect immediately; ``"off_pending"`` means the
        deploy policy is blending back to the stand and the gate will close
        once it settles there.
        """

        with self._output_lock:
            policy = self.deploy_policy
            if enabled:
                if self._publish_enabled and not self._publish_off_pending:
                    return "on"
                self._publish_off_pending = False
                if policy is None:
                    # Without a stand policy the first frames after E would be
                    # live retarget output; require an explicit follow instead.
                    self.supervisor.force_manual_stop()
                else:
                    policy.set_start_block(PN_BUSY if self._pn_busy else None)
                self._publish_enabled = True
                return "on"
            if not self._publish_enabled:
                return "off"
            if self._publish_off_pending:
                return "off_pending"
            if policy is None:
                self.supervisor.force_manual_stop()
                self._publish_enabled = False
                return "off"
            policy.set_start_block(PUBLISH_DISABLED)
            if policy.in_stand and self._stand_sent:
                self._publish_enabled = False
                self._publish_off_pending = False
                return "off"
            policy.request_stop()
            self._publish_off_pending = True
            return "off_pending"

    def request_follow(self) -> str | None:
        """Start following on behalf of a control client; ``None`` on success."""

        with self._output_lock:
            if not self._publish_enabled or self._publish_off_pending:
                return PUBLISH_DISABLED
            if self._pn_busy:
                return PN_BUSY
            if self.deploy_policy is not None:
                return self.deploy_policy.request_start(wait=False)
            return self.supervisor.request_resume()

    def request_restore(self) -> None:
        """Return to the stand (deploy) or stop final output (supervisor only)."""

        with self._output_lock:
            if self.deploy_policy is not None:
                self.deploy_policy.request_stop()
            else:
                self.supervisor.force_manual_stop()

    def control_snapshot(self) -> ControlSnapshot:
        """Read the gate, motion and reference state from a single output cycle."""

        with self._output_lock:
            health = self.supervisor.health_snapshot()
            publish = "off_pending" if self._publish_off_pending else (
                "on" if self._publish_enabled else "off"
            )
            policy = self.deploy_policy
            if policy is not None:
                mode = policy.mode
                mode = {"idle": "stand", "live": "follow"}.get(mode, mode)
                if policy.waiting_for_live:
                    mode = "waiting"
                elif mode == "stand" and not self._stand_sent:
                    mode = "transition"
                in_stand = mode == "stand"
            else:
                live = self._publish_enabled and health.state in {
                    ReferenceState.LIVE, ReferenceState.DELAYED,
                }
                mode = "follow" if live else "stopped"
                in_stand = not live
            return ControlSnapshot(mode, in_stand, publish, self._input_lock, health)

    def in_stand(self) -> bool:
        return self.control_snapshot().in_stand

    def mode(self) -> str:
        return self.control_snapshot().mode

    def run_in_stand(self, command: Callable[[str], bool], key: str) -> bool | None:
        """Serialize the stand check and PN dispatch with local and ROS starts."""

        with self._output_lock:
            if self._pn_busy or not self.in_stand():
                return None
            self._pn_busy = True
            if self.deploy_policy is not None:
                if self._publish_enabled:
                    self.deploy_policy.set_start_block(PN_BUSY)
            elif self._publish_enabled:
                # Do not let a queued resume or the first sample rearm mid-command.
                self.supervisor.force_manual_stop()
        # The SDK may wait for a poll. Keep publishing stand and servicing X.
        try:
            return command(key)
        finally:
            with self._output_lock:
                self._pn_busy = False
                if self.deploy_policy is not None and self._publish_enabled:
                    self.deploy_policy.set_start_block(None)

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
        self._thread = threading.Thread(
            target=self._run,
            name="teleop-reference-supervisor",
            daemon=True,
        )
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
            with self._aux_lock:
                self._aux_references[processor] = deepcopy(reference)
                if processor not in self._aux_dirty:
                    self._aux_dirty.append(processor)
            if self.publish_mode == "event_driven" and self.deploy_policy is None:
                self._wakeup.set()
            return True
        accepted = self.supervisor.observe(
            reference,
            input_observed_monotonic_ns=input_observed_monotonic_ns,
        )
        if accepted and self.publish_mode == "event_driven" and self.deploy_policy is None:
            self._wakeup.set()
        return accepted

    def mark_stale(self) -> None:
        with self._output_lock:
            self.supervisor.mark_stale()
            with self._aux_lock:
                self._aux_dirty.clear()

    def _drain_aux_references(self) -> list[Any]:
        with self._aux_lock:
            if not self._aux_dirty:
                return []
            refs = [
                self._aux_references[name]
                for name in self._aux_dirty
                if name in self._aux_references
            ]
            self._aux_dirty.clear()
            return refs

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None,
        left_primary: bool | None = False,
    ) -> bool:
        with self._output_lock:
            allow_start = self.local_start_allowed_locked()
            if self.deploy_policy is not None:
                return self.deploy_policy.observe_buttons(
                    right_primary=right_primary,
                    right_secondary=right_secondary,
                    left_primary=left_primary,
                    allow_start=allow_start,
                )
            return self.supervisor.observe_buttons(
                right_primary=right_primary,
                right_secondary=right_secondary,
                left_primary=left_primary,
                allow_resume=allow_start,
            )

    def local_start_allowed(self) -> bool:
        with self._output_lock:
            return self.local_start_allowed_locked()

    def local_start_allowed_locked(self) -> bool:
        return (
            self._publish_enabled
            and not self._publish_off_pending
            and not self._input_lock
            and not self._pn_busy
        )

    def health_snapshot(self) -> ReferenceHealthSnapshot:
        return self.supervisor.health_snapshot()

    def raise_if_failed(self) -> None:
        if self._error is not None:
            raise RuntimeError("reference supervisor output worker failed") from self._error

    def _report_state(self, health: ReferenceHealthSnapshot) -> None:
        if health.state is self._last_reported_state:
            return
        self._last_reported_state = health.state
        output = (
            "active"
            if health.state in {ReferenceState.LIVE, ReferenceState.DELAYED}
            else "blocked"
            if health.state is ReferenceState.MANUAL_STOP
            else "held"
            if self.supervisor.stale_action.value == "hold_last" and health.sequence is not None
            else "blocked"
        )
        age = "waiting" if health.age_ms is None else f"{health.age_ms:.1f} ms"
        message = (
            f"Supervisor {health.state.value.upper()}; final output {output}; "
            f"raw age {age}"
        )
        color = {
            ReferenceState.STARTING: "#94a3b8",
            ReferenceState.LIVE: "#22c55e",
            ReferenceState.DELAYED: "#f59e0b",
            ReferenceState.STALE: "#ef4444",
            ReferenceState.WAIT_REARM: "#ef4444",
            ReferenceState.MANUAL_STOP: "#ef4444",
        }[health.state]
        for observer in self.observers:
            setter = getattr(observer, "set_supervisor_status", None)
            if setter is not None:
                setter(message, color=color)
                continue
            setter = getattr(observer, "set_status", None)
            if setter is not None:
                setter(message)

    def _run(self) -> None:
        period_s = 1.0 / self.output_rate_hz
        event_driven = (
            self.publish_mode == "event_driven" and self.deploy_policy is None
        )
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
                if event_driven:
                    # Clear before reading supervisor state so any concurrent observe()
                    # during encode/publish immediately schedules another pass.
                    self._wakeup.clear()
                for observer in self.observers:
                    checker = getattr(observer, "raise_if_failed", None)
                    if checker is not None:
                        checker()
                with self._output_lock:
                    health = self.supervisor.health_snapshot()
                    publishing = self._publish_enabled
                    if self.deploy_policy is not None:
                        live_reference = self.supervisor.latest_reference()
                        live_payload = (
                            None if live_reference is None else self.encoder(live_reference)
                        )
                        payload = self.deploy_policy.tick(
                            live_payload=live_payload,
                            live_age_ms=health.age_ms,
                        )
                        processor = payload.get("processor")
                        sinks = self.routes.get(processor, ())
                        if not sinks and self.routes:
                            sinks = next(iter(self.routes.values()))
                        if publishing:
                            for sink in sinks:
                                sink.publish(payload)
                            self._stand_sent = self.deploy_policy.mode == "idle"
                            if self._publish_off_pending and self._stand_sent:
                                self._publish_enabled = False
                                self._publish_off_pending = False
                        # Start/stop bypass the Supervisor here, so its state never
                        # leaves WAIT_REARM after a stall. Gate on age instead.
                        publish_aux = (
                            publishing
                            and self.deploy_policy.live_requested
                            and health.age_ms is not None
                            and health.age_ms < self.supervisor.stale_after_ms
                        )
                    else:
                        reference = self.supervisor.tick() if publishing else None
                        if reference is not None:
                            payload = self.encoder(reference)
                            for sink in self.routes.get(reference.processor, ()):
                                sink.publish(payload)
                        publish_aux = publishing and health.state in {
                            ReferenceState.LIVE,
                            ReferenceState.DELAYED,
                        }
                    aux_references = self._drain_aux_references()
                    if publish_aux:
                        for aux_reference in aux_references:
                            aux_sinks = self.routes.get(aux_reference.processor, ())
                            if aux_sinks:
                                aux_payload = self.encoder(aux_reference)
                                for sink in aux_sinks:
                                    sink.publish(aux_payload)
                    if self.deploy_services is not None:
                        self.deploy_services.spin_once()
                self._report_state(health)
                if event_driven:
                    if self._stop.is_set():
                        break
                    self._wakeup.wait(period_s)
                else:
                    deadline += period_s
                    delay = deadline - time.monotonic()
                    if delay <= 0:
                        deadline = time.monotonic()
                        continue
                    self._stop.wait(delay)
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
        self.raise_if_failed()
