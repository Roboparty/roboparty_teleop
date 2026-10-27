"""Bounded latest-snapshot delivery; rendering never holds the producer lock."""

import threading

from ..config import PreviewConfig
from ..contracts.targets import TargetSnapshot


class ViserObserver:
    def __init__(self, config: PreviewConfig):
        self.config = config
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._latest: TargetSnapshot | None = None
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self.backend = None

    def submit(self, snapshot: TargetSnapshot) -> None:
        with self._lock:
            if self._latest is not None and snapshot.sequence <= self._latest.sequence:
                raise ValueError("Snapshot sequence must increase")
            self._latest = snapshot

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("Observer has already started")
        self._thread = threading.Thread(target=self._run, name="rp-teleop-viewer", daemon=True)
        self._thread.start()
        if not self._ready.wait(30):
            self._stop.set()
            raise TimeoutError("Viewer startup timed out")
        self.raise_if_failed()

    def _run(self) -> None:
        try:
            from .viser import ViserBackend
            self.backend = ViserBackend(self.config)
            with self._lock:
                previous = self._latest
            if previous is not None:
                self.backend.render(previous)
            self._ready.set()
            while not self._stop.wait(1.0 / self.config.render_hz):
                with self._lock:
                    snapshot = self._latest
                if snapshot is not None and snapshot is not previous:
                    self.backend.render(snapshot)
                    previous = snapshot
                elif snapshot is not None:
                    self.backend.refresh_status(snapshot)
        except BaseException as exc:
            self._error = exc
        finally:
            try:
                if self.backend is not None:
                    self.backend.close()
            finally:
                self._ready.set()

    def raise_if_failed(self) -> None:
        if self._error is not None:
            raise RuntimeError("Teleop viewer failed") from self._error

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            if self._thread.is_alive():
                raise RuntimeError("Viewer did not stop within 10 seconds")
