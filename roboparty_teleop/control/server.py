"""ZeroMQ REQ/REP + PUB server for the local control/status API."""

from __future__ import annotations

import json
import math
import sys
import threading
import time
from typing import Any

from . import protocol as P
from .controller import TeleopController


def _status_key(snapshot: dict[str, Any]) -> tuple[Any, ...]:
    return (
        tuple((side, h["fresh"]) for side, h in snapshot.get("hands", {}).items()),
        snapshot.get("mode"),
        snapshot.get("released"),
        snapshot.get("in_stand"),
        snapshot.get("publish"),
        snapshot.get("input_lock"),
        (snapshot.get("reference") or {}).get("state"),
        (snapshot.get("lease") or {}).get("active"),
    )


class ControlServer:
    """Own the ZMQ sockets on one thread (ZMQ sockets are not thread-safe).

    The loop serves commands as they arrive, publishes queued events right
    away, publishes a status snapshot whenever its key fields change, and
    otherwise republishes it at ``status_rate_hz`` as a heartbeat.
    """

    def __init__(
        self,
        controller: TeleopController,
        *,
        command_endpoint: str = P.DEFAULT_COMMAND_ENDPOINT,
        status_endpoint: str = P.DEFAULT_STATUS_ENDPOINT,
        status_rate_hz: float = 10.0,
        poll_interval_s: float = 0.02,
    ) -> None:
        if not math.isfinite(status_rate_hz) or status_rate_hz <= 0:
            raise ValueError("status_rate_hz must be positive")
        self.controller = controller
        self.command_endpoint = str(command_endpoint)
        self.status_endpoint = str(status_endpoint)
        self.status_period_s = 1.0 / float(status_rate_hz)
        self.poll_interval_s = float(poll_interval_s)
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._seq = 0

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self, *, timeout_s: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        try:
            import zmq  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("control.enabled requires pyzmq (uv sync --extra zmq)") from exc
        self._stop.clear()
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="teleop-control-api", daemon=True)
        self._thread.start()
        if not self._ready.wait(max(0.0, timeout_s)):
            raise TimeoutError("control API server did not start")
        self.raise_if_failed()

    def raise_if_failed(self) -> None:
        if self._error is not None:
            raise RuntimeError("control API server failed") from self._error

    def stop(self, *, timeout_s: float = 1.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(max(0.0, timeout_s))
            if thread.is_alive():
                raise TimeoutError("control API server did not stop")
        self._thread = None

    close = stop

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _send(self, pub: Any, topic: bytes, payload: dict[str, Any]) -> None:
        payload = {"monotonic_s": time.monotonic(), **payload, "seq": self._next_seq()}
        pub.send_multipart([topic, json.dumps(payload, sort_keys=True).encode("utf-8")])

    def _run(self) -> None:
        import zmq

        # inproc:// peers (including ControlClient) must share the same context.
        context = zmq.Context.instance()
        rep = context.socket(zmq.REP)
        pub = context.socket(zmq.PUB)
        try:
            for sock in (rep, pub):
                sock.setsockopt(zmq.LINGER, 0)
            rep.bind(self.command_endpoint)
            pub.bind(self.status_endpoint)
            poller = zmq.Poller()
            poller.register(rep, zmq.POLLIN)
            self._ready.set()
            print(
                f"Control API: commands {self.command_endpoint}, status {self.status_endpoint}",
                file=sys.stderr,
            )
            last_status_s = 0.0
            last_key: tuple[Any, ...] | None = None
            while not self._stop.is_set():
                until_heartbeat = last_status_s + self.status_period_s - time.monotonic()
                timeout_ms = math.ceil(min(self.poll_interval_s, until_heartbeat) * 1000)
                events = dict(poller.poll(max(0, timeout_ms)))
                if rep in events:
                    frames = rep.recv_multipart()
                    try:
                        if len(frames) != 1:
                            raise ValueError("expected one JSON frame")
                        request = json.loads(frames[0].decode("utf-8"))
                    except (ValueError, RecursionError) as exc:
                        reply = {
                            "v": P.PROTOCOL_VERSION,
                            "id": None,
                            "ok": False,
                            "code": P.BAD_REQUEST,
                            "message": f"invalid JSON: {exc}",
                            "result": {},
                        }
                    else:
                        reply = self.controller.handle(request)
                    rep.send(json.dumps(reply, sort_keys=True).encode("utf-8"))
                # Checked every loop pass (<= poll_interval_s), independent of traffic.
                self.controller.tick_lease()
                for event in self.controller.drain_events():
                    self._send(pub, P.TOPIC_EVENT, event)
                now = time.monotonic()
                snapshot = self.controller.snapshot()
                key = _status_key(snapshot)
                if (
                    self.controller.status_changed()
                    or key != last_key
                    or now - last_status_s >= self.status_period_s
                ):
                    self._send(pub, P.TOPIC_STATUS, snapshot)
                    last_status_s = now
                    last_key = key
        except BaseException as exc:
            self._error = exc
        finally:
            self._ready.set()
            rep.close(0)
            pub.close(0)
