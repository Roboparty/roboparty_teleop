"""Turn source frames into references; sending them is the output worker's job."""

from dataclasses import asdict
import json
import sys
import time
from typing import Any, Callable

from .health import FreshnessWatchdog


class TeleopPipeline:
    def __init__(
        self,
        normalizer: Any,
        selector: Any,
        processors: list[Any],
        *,
        freshness_timeout_ms: float = 200.0,
        encoder: Callable[[Any], dict] | None = None,
        observers: list[Any] | None = None,
        frame_snapshot_factory: Callable[..., Any] | None = None,
        visualization_required: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.normalizer, self.selector = normalizer, selector
        self.processors = processors
        self.watchdog = FreshnessWatchdog(freshness_timeout_ms)
        self._freshness_timeout_s = freshness_timeout_ms / 1000.0
        self._component_freshness: dict[tuple[str, str], tuple[int, float]] = {}
        self.encoder = encoder or self._encode_reference
        self.observers = list(observers or ())
        self.frame_snapshot_factory = frame_snapshot_factory
        self.visualization_required = bool(visualization_required)
        self._clock = clock
        self._last_worker_runtime_errors: list[dict[str, Any]] = []
        self._processor_last_success_s: dict[int, float] = {}
        self._processor_failure_since_s: dict[int, float] = {}
        self._processor_failure_reset: set[int] = set()
        self._input_stale = False

    @property
    def last_worker_runtime_errors(self) -> tuple[dict[str, Any], ...]:
        """Structured recoverable errors from the most recently handled frame."""

        return tuple(dict(event) for event in self._last_worker_runtime_errors)

    def _set_observer_status(self, status: str) -> None:
        for observer in self.observers:
            setter = getattr(observer, "set_status", None)
            if setter is not None:
                setter(status)

    def _report_worker_runtime_error(
        self,
        frame: Any,
        *,
        processor: str,
        stage: str,
        error: Exception,
    ) -> None:
        cause = getattr(error, "cause", error)
        event = {
            "type": "worker_runtime_error",
            "processor": str(getattr(error, "processor", processor)),
            "stage": str(getattr(error, "stage", stage)),
            "sequence_id": int(getattr(frame, "sequence_id", 0)),
            "source_timestamp_ns": int(
                getattr(frame, "source_timestamp_ns", 0)
            ),
            "error": f"{type(cause).__name__}: {cause}",
        }
        self._last_worker_runtime_errors.append(event)
        print(json.dumps(event, sort_keys=True), file=sys.stderr, flush=True)
        health_message = (
            f"{event['processor']} {event['stage']}: {event['error']}"
        )
        for observer in self.observers:
            callback = getattr(observer, "on_worker_runtime_error", None)
            if callback is not None:
                try:
                    callback(dict(event))
                except Exception as report_error:
                    print(
                        "worker_runtime_error observer callback failed: "
                        f"{type(report_error).__name__}: {report_error}",
                        file=sys.stderr,
                        flush=True,
                    )
            setter = getattr(observer, "set_health_error", None)
            if setter is not None:
                try:
                    setter(health_message)
                except Exception as report_error:
                    print(
                        "worker_runtime_error health update failed: "
                        f"{type(report_error).__name__}: {report_error}",
                        file=sys.stderr,
                        flush=True,
                    )

    def _report_processor_runtime_errors(self, processor: Any, frame: Any) -> None:
        drain = getattr(processor, "drain_runtime_errors", None)
        if drain is None:
            return
        for error in drain():
            if (
                self.visualization_required
                and getattr(error, "stage", None) == "producer_visualization"
            ):
                raise error
            self._report_worker_runtime_error(
                frame,
                processor=getattr(processor, "name", type(processor).__name__),
                stage=getattr(error, "stage", "process"),
                error=error,
            )

    def _mark_processor_success(self, processor: Any, now: float) -> None:
        key = id(processor)
        self._processor_last_success_s[key] = now
        self._processor_failure_since_s.pop(key, None)
        self._processor_failure_reset.discard(key)

    def _mark_processor_failure(
        self,
        processor: Any,
        frame: Any,
        now: float,
    ) -> None:
        key = id(processor)
        self._processor_failure_since_s.setdefault(
            key, self._processor_last_success_s.get(key, now)
        )
        self._reset_processor_after_failure_timeout(processor, frame, now)

    def _reset_processor_after_failure_timeout(
        self,
        processor: Any,
        frame: Any,
        now: float,
    ) -> None:
        key = id(processor)
        failure_since = self._processor_failure_since_s.get(key)
        if (
            failure_since is None
            or key in self._processor_failure_reset
            or now - failure_since < self._freshness_timeout_s
        ):
            return
        self._processor_failure_reset.add(key)
        callback = getattr(processor, "on_tracking_lost", None)
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:
            self._report_worker_runtime_error(
                frame,
                processor=getattr(processor, "name", type(processor).__name__),
                stage="failure_recovery",
                error=exc,
            )

    def _clear_processor_failure_tracking(self) -> None:
        self._processor_last_success_s.clear()
        self._processor_failure_since_s.clear()
        self._processor_failure_reset.clear()

    def _restore_worker_runtime_error_health(self) -> None:
        if not self._last_worker_runtime_errors:
            return
        event = self._last_worker_runtime_errors[-1]
        message = f"{event['processor']} {event['stage']}: {event['error']}"
        for observer in self.observers:
            setter = getattr(observer, "set_health_error", None)
            if setter is None:
                continue
            try:
                setter(message)
            except Exception as report_error:
                print(
                    "worker_runtime_error health update failed: "
                    f"{type(report_error).__name__}: {report_error}",
                    file=sys.stderr,
                    flush=True,
                )

    def _submit_visualization_snapshot(
        self,
        frame: Any,
        snapshot: Any,
        *,
        processor: str,
    ) -> None:
        for observer in self.observers:
            try:
                observer.submit(snapshot)
                observer.raise_if_failed()
            except Exception as exc:
                # Observers without an explicit required contract retain the
                # historical strict behavior.
                if bool(getattr(observer, "required", True)):
                    raise
                self._report_worker_runtime_error(
                    frame,
                    processor=processor,
                    stage="observer_visualization",
                    error=exc,
                )

    def handle_input_stale(self) -> None:
        """Reset producer continuity; the Supervisor decides about output."""

        self._input_stale = True
        self.watchdog.reset()
        self._component_freshness.clear()
        self._clear_processor_failure_tracking()
        body_selected = "body" in self.selector.components
        for processor in self.processors:
            # Only the body is stale. A hand solver that restarts while the hand
            # still follows can jump across its whole range.
            if body_selected and "body" not in self._processor_update_components(processor):
                continue
            callback = getattr(processor, "on_tracking_lost", None)
            if callback is not None:
                callback()
        self._set_observer_status("input stale; waiting for new data")

    @staticmethod
    def _encode_reference(reference: Any) -> dict:
        def json_value(value: Any) -> Any:
            if hasattr(value, "tolist"):
                return json_value(value.tolist())
            if isinstance(value, dict):
                return {key: json_value(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [json_value(item) for item in value]
            return value
        return json_value(asdict(reference))

    @staticmethod
    def _processor_update_components(processor: Any) -> frozenset[str]:
        declared = getattr(processor, "update_components", None)
        if declared is not None:
            return frozenset(declared)
        source_components = {
            "body",
            "hands",
            "controllers",
            "head",
            "motion_trackers",
        }
        required = set(getattr(processor, "required_components", ()))
        direct = required & source_components
        return frozenset(direct or source_components)

    @staticmethod
    def _processor_inputs_available(processor: Any, frame: Any) -> bool:
        checker = getattr(processor, "inputs_available", None)
        if checker is not None:
            return bool(checker(frame))
        required = set(getattr(processor, "required_components", ()))
        return required <= set(frame.available_components)

    def _notify_selected_frame(
        self, frame: Any, changed_components: frozenset[str] | None
    ) -> None:
        for observer in self.observers:
            if changed_components is not None:
                notify_components = getattr(observer, "on_component_frame", None)
                if notify_components is not None:
                    notify_components(frame, changed_components)
                    continue
            notify = getattr(observer, "on_selected_frame", None)
            if notify is not None:
                notify(frame)

    def handle_source_frame(
        self,
        source_frame: Any,
        *,
        changed_components: frozenset[str] | set[str] | None = None,
    ) -> list[Any]:
        changes = (
            None
            if changed_components is None
            else frozenset(changed_components)
        )
        self._last_worker_runtime_errors = []
        frame = self.selector.select(self.normalizer.normalize(source_frame))
        self._notify_selected_frame(frame, changes)
        body_selected = "body" in self.selector.components
        primary_fresh = (
            (changes is None or "body" in changes) and frame.body is not None
            if body_selected
            else changes is None or bool(changes)
        )
        if primary_fresh:
            self.watchdog.observe()
            if self._input_stale:
                self._input_stale = False
                self._set_observer_status("live")
        now = self._clock()
        processor_references = []
        for processor in self.processors:
            if changes is not None:
                dependencies = self._processor_update_components(processor)
                if not dependencies.intersection(changes):
                    continue
                if not self._processor_inputs_available(processor, frame):
                    continue
            getter = getattr(processor, "component_timestamps", None)
            timestamps = getter(frame) if getter is not None else {}
            for component, source_timestamp in timestamps.items():
                key = (processor.name, component)
                previous = self._component_freshness.get(key)
                if changes is not None:
                    # Component deltas are the freshness authority in routed
                    # operation. Some XRobot builds freeze a component timestamp
                    # while its payload continues to change.
                    self._component_freshness[key] = (source_timestamp, now)
                elif previous is None or previous[0] != source_timestamp:
                    self._component_freshness[key] = (source_timestamp, now)
                elif now - previous[1] > self._freshness_timeout_s:
                    raise RuntimeError(f"{processor.name} required component {component} became stale")
            # The first attempt after the failure window can succeed. Reset
            # continuity before processing that frame instead of clearing the
            # failure state as a success first.
            self._reset_processor_after_failure_timeout(processor, frame, now)
            try:
                reference = processor.process(frame)
            except Exception as exc:
                stage = str(getattr(exc, "stage", "process"))
                if self.visualization_required and stage == "producer_visualization":
                    raise
                self._report_worker_runtime_error(
                    frame,
                    processor=getattr(processor, "name", type(processor).__name__),
                    stage=stage,
                    error=exc,
                )
                self._mark_processor_failure(processor, frame, now)
                continue
            finally:
                # Report the solve even if FK/visualization fails afterwards,
                # or if the solver raised after spending time on this frame.
                duration_ms = getattr(processor, "last_gmr_duration_ms", None)
                if duration_ms is not None:
                    for observer in self.observers:
                        callback = getattr(observer, "on_gmr_timing", None)
                        if callback is not None:
                            callback(duration_ms)
            self._mark_processor_success(processor, now)
            self._report_processor_runtime_errors(processor, frame)
            if reference is not None:
                processor_references.append((processor, reference))
        references = [reference for _, reference in processor_references]
        submitted = False
        for processor, reference in processor_references:
            snapshot_factory = getattr(processor, "visualization_snapshot", None)
            if snapshot_factory is None:
                continue
            try:
                snapshot = snapshot_factory(frame, reference)
            except Exception as exc:
                if self.visualization_required:
                    raise
                self._report_worker_runtime_error(
                    frame,
                    processor=getattr(processor, "name", type(processor).__name__),
                    stage="processor_visualization",
                    error=exc,
                )
                continue
            if snapshot is None:
                continue
            submitted = True
            self._submit_visualization_snapshot(
                frame,
                snapshot,
                processor=getattr(processor, "name", type(processor).__name__),
            )
        if not submitted and self.frame_snapshot_factory is not None:
            try:
                snapshot = self.frame_snapshot_factory(frame)
            except Exception as exc:
                if self.visualization_required:
                    raise
                self._report_worker_runtime_error(
                    frame,
                    processor="pipeline",
                    stage="frame_visualization",
                    error=exc,
                )
                snapshot = None
            if snapshot is not None:
                self._submit_visualization_snapshot(
                    frame,
                    snapshot,
                    processor="pipeline",
                )
        # A raw Pico fallback snapshot is not a successful retarget result and
        # must not clear a failure reported earlier in this same frame.
        self._restore_worker_runtime_error_health()
        return references
