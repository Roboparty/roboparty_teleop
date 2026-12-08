"""Turn a pull source into a callback source without requiring SDK callbacks."""

from __future__ import annotations

import threading
from collections.abc import Callable
from collections.abc import Mapping
from typing import Optional

from .base import Source, SourceFrame


class PollingCallbackAdapter:
    """Poll a :class:`Source` in a daemon thread and emit only new timestamps."""

    def __init__(
        self,
        source: Source,
        callback: Callable[[SourceFrame], None],
        *,
        period_s: float = 0.02,
        sample_callback: Callable[[SourceFrame], None] | None = None,
    ) -> None:
        if period_s <= 0:
            raise ValueError("period_s must be positive")
        self.source = source
        self.callback = callback
        self.sample_callback = sample_callback
        self.period_s = period_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_frame_identity: object | None = None
        self._error: BaseException | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self.source.start()
        self._stop.clear()
        self._error = None
        self._last_frame_identity = None
        self._thread = threading.Thread(target=self._run, name="source-poller", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self._thread = None
            self.source.close()
            raise

    def stop(self, *, join_timeout_s: float = 1.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(join_timeout_s)
            if self._thread.is_alive():
                raise TimeoutError(
                    "source polling thread did not stop; SDK left open to avoid "
                    "closing it while poll() is still running"
                )
            self._thread = None
        self.source.close()

    close = stop

    def raise_if_failed(self) -> None:
        """Raise a worker failure on the thread which owns this adapter."""
        if self._error is not None:
            raise RuntimeError("source polling thread failed") from self._error

    def _run(self) -> None:
        try:
            while not self._stop.wait(self.period_s):
                frame = self.source.poll()
                if frame is None:
                    # A restarted SDK may reuse the last timestamp. Treat an
                    # explicit source gap as a new stream so its first frame is
                    # delivered and downstream continuity can be re-anchored.
                    self._last_frame_identity = None
                    continue
                if self.sample_callback is not None:
                    self.sample_callback(frame)
                identity = self._frame_identity(frame)
                if self._last_frame_identity == identity:
                    continue
                self._last_frame_identity = identity
                self.callback(frame)
        except BaseException as exc:
            self._error = exc
            self._stop.set()

    @classmethod
    def _frame_identity(cls, frame: SourceFrame) -> object:
        """Compare all source fields, not only the device-wide timestamp."""

        def freeze(value: object) -> object:
            if hasattr(value, "tolist"):
                value = value.tolist()
            if isinstance(value, Mapping):
                return tuple(
                    sorted((str(key), freeze(item)) for key, item in value.items())
                )
            if isinstance(value, (list, tuple)):
                return tuple(freeze(item) for item in value)
            return value

        values = dict(frame.__dict__)
        # Host receipt time necessarily changes on every poll and is deadline
        # metadata, not part of the SDK frame identity.
        values.pop("received_monotonic_ns", None)
        values.pop("received_wall_time_ns", None)
        return freeze(values)
