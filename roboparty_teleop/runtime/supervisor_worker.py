"""Fixed-rate same-process owner for supervised final reference outputs."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Mapping

from .supervisor import ReferenceHealthSnapshot, ReferenceState, ReferenceSupervisor


class SupervisedOutputWorker:
    """Run supervision independently from GMR and own all final sinks."""

    def __init__(
        self,
        supervisor: ReferenceSupervisor,
        routes: Mapping[str, list[Any]],
        encoder: Callable[[Any], dict[str, Any]],
        *,
        output_rate_hz: float,
        observers: list[Any] | None = None,
        deploy_policy: Any | None = None,
        deploy_services: Any | None = None,
    ) -> None:
        if output_rate_hz <= 0:
            raise ValueError("output_rate_hz must be positive")
        self.supervisor = supervisor
        self.routes = routes
        self.encoder = encoder
        self.output_rate_hz = float(output_rate_hz)
        self.observers = list(observers or ())
        self.deploy_policy = deploy_policy
        self.deploy_services = deploy_services
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._output_lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._last_reported_state: ReferenceState | None = None

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self, *, timeout_s: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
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
        return self.supervisor.observe(
            reference,
            input_observed_monotonic_ns=input_observed_monotonic_ns,
        )

    def mark_stale(self) -> None:
        with self._output_lock:
            self.supervisor.mark_stale()

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None,
        left_primary: bool | None = False,
    ) -> bool:
        with self._output_lock:
            if self.deploy_policy is not None:
                return self.deploy_policy.observe_buttons(
                    right_primary=right_primary,
                    right_secondary=right_secondary,
                    left_primary=left_primary,
                )
            return self.supervisor.observe_buttons(
                right_primary=right_primary,
                right_secondary=right_secondary,
                left_primary=left_primary,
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
                for observer in self.observers:
                    checker = getattr(observer, "raise_if_failed", None)
                    if checker is not None:
                        checker()
                health = self.supervisor.health_snapshot()
                self._report_state(health)
                with self._output_lock:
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
                        for sink in sinks:
                            sink.publish(payload)
                    else:
                        reference = self.supervisor.tick()
                        if reference is not None:
                            payload = self.encoder(reference)
                            for sink in self.routes.get(reference.processor, ()):
                                sink.publish(payload)
                    if self.deploy_services is not None:
                        self.deploy_services.spin_once()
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
