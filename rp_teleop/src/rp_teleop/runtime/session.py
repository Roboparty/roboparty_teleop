"""Shared preview/live entry point and resource lifecycle."""

from pathlib import Path
import threading
import time

from ..config import PreviewConfig, _document
from ..contracts.targets import TargetSnapshot
from ..visualization.observer import ViserObserver


class TeleopSession:
    def __init__(self, config: PreviewConfig, *, live_config=None):
        self.config = config
        self.live = None
        if live_config is not None:
            from .live import LiveRuntime
            self.live = LiveRuntime(live_config)
        self.observer = ViserObserver(config)
        self._stop = threading.Event()
        self._started = False
        self._closed = False
        hand_open = config.hand_presets["open"] if self.live is None else self.live.policy.defaults["left"]
        self.initial_snapshot = TargetSnapshot(
            config.stand, hand_open, hand_open if self.live is None else self.live.policy.defaults["right"],
            sequence=0, created_monotonic_ns=time.monotonic_ns(),
        )
        self.observer.submit(self.initial_snapshot)

    @classmethod
    def from_config(cls, path: str | Path) -> "TeleopSession":
        mode = _document(Path(path).expanduser().resolve()).get("mode", "preview")
        if mode == "pico":
            from ..live_config import LiveConfig
            config = LiveConfig.load(path)
            return cls(config.preview, live_config=config)
        if mode != "preview":
            raise ValueError(f"Unsupported session mode: {mode}")
        return cls(PreviewConfig.load(path))

    def start(self) -> None:
        if self._closed:
            raise RuntimeError("A closed session cannot restart")
        if self._started:
            return
        try:
            self.observer.start()
            if self.live is not None:
                self.live.start()
            self._started = True
        except BaseException:
            self.close()
            raise

    @property
    def server(self):
        """Viser server for development-only inspection panels."""
        if not self._started:
            raise RuntimeError("Start the session before accessing the server")
        return self.observer.backend.server

    def submit(self, snapshot: TargetSnapshot) -> None:
        if self._closed:
            raise RuntimeError("Session is closed")
        self.observer.raise_if_failed()
        self.observer.submit(snapshot)

    def request_stop(self) -> None:
        if self.live is not None:
            self.live.request_stop()
        self._stop.set()

    def run(self) -> None:
        try:
            self.start()
            print(f"RP1 preview: http://{self.config.host}:{self.server.get_port()}", flush=True)
            while not self._stop.wait(1.0 / self.live.config.tick_hz if self.live is not None else 0.1):
                self.observer.raise_if_failed()
                if self.live is not None:
                    self.observer.submit(self.live.tick())
                    if self.live.stop.is_set():
                        break
        finally:
            self.close()

    def close(self) -> None:
        self.request_stop()
        try:
            if self.live is not None:
                self.live.close()
        finally:
            try:
                self.observer.close()
            finally:
                self._closed = True

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.close()
