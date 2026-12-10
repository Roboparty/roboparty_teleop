"""Shared preview/live entry point and resource lifecycle."""

from pathlib import Path
from dataclasses import replace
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
    def from_config(cls, path: str | Path, *, dj06_enabled: bool = False,
                    gamepad_enabled: bool = False,
                    initial_e: bool = False, recording_enabled: bool = False,
                    hardware_gate: bool = False) -> "TeleopSession":
        mode = _document(Path(path).expanduser().resolve()).get("mode", "preview")
        if mode == "live":
            from ..live_config import LiveConfig
            config = LiveConfig.load(path)
            if recording_enabled and not config.ros_enabled:
                raise ValueError("--recording requires at least one enabled ROS output")
            if gamepad_enabled and not config.gamepad["name"].strip():
                raise ValueError("--gamepad requires gamepad.name")
            config = replace(config, dj06={**config.dj06, "enabled": dj06_enabled},
                             gamepad={**config.gamepad, "enabled": gamepad_enabled},
                             initial_e=initial_e,
                             recording={**config.recording, "enabled": recording_enabled},
                             hardware_gate=hardware_gate)
            return cls(config.preview, live_config=config)
        if mode != "preview":
            raise ValueError(f"Unsupported session mode: {mode}")
        if dj06_enabled or gamepad_enabled or initial_e or recording_enabled or hardware_gate:
            raise ValueError("DJ06, gamepad, publishing, recording and hardware gate require a live teleoperation configuration")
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
            period_ns = round(1e9 / self.live.config.tick_hz) if self.live is not None else 100_000_000
            deadline_ns = time.monotonic_ns() + period_ns
            while not self._stop.wait(max(0, deadline_ns-time.monotonic_ns()) / 1e9):
                self.observer.raise_if_failed()
                if self.live is not None:
                    # Selection and ROS publication complete before handing off the preview.
                    self.observer.submit(self.live.tick())
                    if self.live.stop.is_set():
                        break
                deadline_ns += period_ns
                now_ns = time.monotonic_ns()
                # Keep the original cadence, skipping missed slots instead of
                # replaying overdue ticks in a burst after a slow iteration.
                if deadline_ns < now_ns:
                    deadline_ns += ((now_ns-deadline_ns+period_ns-1) // period_ns) * period_ns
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
