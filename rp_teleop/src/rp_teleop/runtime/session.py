"""Stage-one session: target observation only; no device or ROS resources."""

from pathlib import Path
import threading
import time

from ..config import PreviewConfig
from ..contracts.targets import TargetSnapshot
from ..visualization.observer import ViserObserver


class TeleopSession:
    def __init__(self, config: PreviewConfig):
        self.config = config
        self.observer = ViserObserver(config)
        self._stop = threading.Event()
        self._started = False
        self._closed = False
        self.initial_snapshot = TargetSnapshot(
            config.stand, config.hand_presets["open"], config.hand_presets["open"],
            sequence=0, created_monotonic_ns=time.monotonic_ns(),
        )
        self.observer.submit(self.initial_snapshot)

    @classmethod
    def from_config(cls, path: str | Path) -> "TeleopSession":
        return cls(PreviewConfig.load(path))

    def start(self) -> None:
        if self._closed:
            raise RuntimeError("A closed session cannot restart")
        if self._started:
            return
        try:
            self.observer.start()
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
        self._stop.set()

    def run(self) -> None:
        try:
            self.start()
            print(f"RP1 preview: http://{self.config.host}:{self.server.get_port()}", flush=True)
            while not self._stop.wait(0.1):
                self.observer.raise_if_failed()
        finally:
            self.close()

    def close(self) -> None:
        self._stop.set()
        self.observer.close()
        self._closed = True

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.close()
