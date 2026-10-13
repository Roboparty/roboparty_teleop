"""Publish acquisition frames independently of retarget processing."""

import sys
import threading

from ..normalizer import XRobotFrameNormalizer
from ..selector import FrameSelector
from ..tools.pico_topics import PicoTopicObserver
from .component_delta import SourceComponentTracker
from .latest_frame import LatestFrameBuffer


class AcquisitionPicoPublisher:
    """Single-slot input; source callbacks never execute ROS publication."""

    def __init__(self, config, *, observer=None):
        self.required = bool(config.pico_topics.get("required", False))
        self._observer = observer or PicoTopicObserver(
            required=True, topics=config.pico_topics.get("topics"), components=config.components,
        )
        self._selector = FrameSelector(set(config.components), config.acquisition_plan)
        self._normalizer = XRobotFrameNormalizer()
        self._tracker = SourceComponentTracker(config.components, acquisition_plan=config.acquisition_plan)
        self._buffer = LatestFrameBuffer()
        self._stop = threading.Event()
        self._thread = None
        self._error = None

    def start(self):
        try:
            self._observer.start()
            self._thread = threading.Thread(target=self._run, name="pico-publisher", daemon=True)
            self._thread.start()
        except BaseException as exc:
            self._error = exc
            if self.required:
                raise
            print(f"PICO publisher unavailable: {exc}", file=sys.stderr)

    def submit_source(self, frame):
        if not self._stop.is_set() and self._error is None:
            self._buffer.put(frame)

    def _run(self):
        generation = 0
        try:
            while not self._stop.is_set():
                raw, latest = self._buffer.wait_next(generation, 0.05)
                if self._stop.is_set():
                    break
                if raw is None or generation == latest:
                    continue
                generation = latest
                changes = self._tracker.observe(raw)
                if changes:
                    frame = self._selector.select(self._normalizer.normalize(raw))
                    self._observer.on_component_frame(frame, changes)
                    self._observer.raise_if_failed()
        except BaseException as exc:
            self._error = exc
            print(f"PICO publisher failed: {exc}", file=sys.stderr)

    def on_component_frame(self, *_args):
        # Only the acquisition branch publishes; pipeline hooks are observers.
        self.raise_if_failed()

    def on_selected_frame(self, *_args):
        self.raise_if_failed()

    def submit(self, *_args):
        pass

    def raise_if_failed(self):
        if self.required and self._error is not None:
            raise RuntimeError("acquisition PICO publisher failed") from self._error

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2.0)
            if self._thread.is_alive():
                raise TimeoutError("PICO publisher did not stop; ROS node left open")
        self._observer.close()
