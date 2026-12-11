"""Thread-safe remote recording state machine and dedicated ROS 2 executor.

Only the background worker touches ROS 2 (with lazy ``rclpy`` and
``capture_recorder`` imports); controller/keyboard inputs enqueue intent under
a short lock. Status loss never assumes that the remote recorder has stopped.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
import sys
import threading
import time
from typing import Any
import uuid


class RecordingController:
    """Manage correlated StartRecording/StopRecording calls and status heartbeats."""

    def __init__(
        self,
        config: Mapping[str, Any],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = dict(config)
        self.clock = clock
        self.lock = threading.RLock()
        self.task = str(self.config.get("task", ""))
        self.state = "unknown"
        self.result = ""
        self.error = ""
        self.request_id = ""
        self.session_id = ""
        self.path = ""
        self.elapsed = 0.0
        self.missing: list[str] = []
        self.last_status: float | None = None
        self.status_stamp = -1
        self.pending: str | None = None
        self._active = False
        self._start_pending = False
        self._start_confirmed = False
        self._stop_requested = False
        self.commands: deque[tuple[str, str, str, str]] = deque()
        self.previous: dict[str, bool | None] = {"b": None, "y": None}
        self.closed = threading.Event()
        self.thread: threading.Thread | None = None
        self._last_report: tuple[Any, ...] | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            connected = (
                self.last_status is not None
                and self.clock() - self.last_status < self.config["status_timeout_s"]
            )
            pending = (
                "stop-after-start"
                if self._stop_requested and self._start_pending
                else self.pending
            )
            return {
                "state": self.state if connected else "unknown",
                "connected": connected,
                "result": self.result,
                "error": self.error,
                "task": self.task,
                "request_id": self.request_id,
                "session_id": self.session_id,
                "path": self.path,
                "elapsed": self.elapsed,
                "missing": list(self.missing),
                "pending": pending,
                "can_start": (
                    connected
                    and self.state in ("idle", "error")
                    and not self._active
                    and not self.pending
                ),
                "can_stop": (
                    self._active
                    and bool(self.request_id)
                    and not self._stop_requested
                ),
            }

    def start_recording(self, task: str | None = None) -> bool:
        with self.lock:
            if self.closed.is_set() or not self.snapshot()["can_start"]:
                return False
            if task is not None:
                self.task = str(task)
            self.request_id = uuid.uuid4().hex
            self.session_id = ""
            self.path = ""
            self.result = ""
            self.error = ""
            self.elapsed = 0.0
            self.missing = []
            self.state = "starting"
            self.pending = "start"
            self._active = True
            self._start_pending = True
            self._start_confirmed = False
            self._stop_requested = False
            self.commands.append(("start", self.request_id, "", self.task))
            return True

    def _queue_stop(self) -> None:
        if self.pending != "stop":
            self.pending = "stop"
            self.commands.append(("stop", self.request_id, self.session_id, ""))

    def stop_recording(self) -> bool:
        with self.lock:
            if self.closed.is_set() or not self.snapshot()["can_stop"]:
                return False
            self._stop_requested = True
            if not self._start_pending:
                self._queue_stop()
            return True

    def observe_buttons(self, b: bool | None, y: bool | None) -> None:
        """Detect rising edges on right B (start) and left Y (stop); Y wins."""

        with self.lock:
            rises: dict[str, bool] = {}
            for name, value in (("b", b), ("y", y)):
                rises[name] = value is not None and bool(value) and self.previous[name] is False
                # Lost tracking requires a new release before accepting a press.
                self.previous[name] = None if value is None else bool(value)
            if rises["y"]:
                self.stop_recording()
            elif rises["b"] and y is not True:
                self.start_recording()

    def receive_status(self, msg: Any) -> None:
        stamp = int(msg.stamp.sec) * 1_000_000_000 + int(msg.stamp.nanosec)
        with self.lock:
            if stamp < self.status_stamp:
                return
            matches = bool(self.request_id and msg.request_id == self.request_id)
            if self._active and not matches:
                return
            self.last_status = self.clock()
            self.status_stamp = stamp
            self.state = str(msg.state)
            self.result = str(msg.result)
            self.error = str(msg.error)
            self.elapsed = float(msg.elapsed_seconds)
            self.missing = list(msg.missing_topics) if msg.counts_final else []
            self.session_id = str(msg.session_id)
            self.path = str(msg.path)
            if not matches:
                # Another client's active recording can be displayed, but never stopped here.
                return
            if msg.state in ("idle", "error"):
                self.pending = None
                self._active = False
                self._start_pending = False
                self._stop_requested = False
                self.commands.clear()
            elif msg.state == "recording":
                first_confirmation = not self._start_confirmed
                self._start_confirmed = True
                self._start_pending = False
                if self.pending == "start":
                    self.pending = None
                if self._stop_requested and first_confirmation:
                    self._queue_stop()

    def receive_response(self, kind: str, request_id: str, response: Any) -> None:
        with self.lock:
            if request_id != self.request_id or not self._active:
                return
            resp_rid = getattr(response, "request_id", "")
            if resp_rid and resp_rid != request_id:
                return
            self.session_id = getattr(response, "session_id", "") or self.session_id
            self.path = getattr(response, "path", "") or self.path
            if kind == "start":
                if self._start_confirmed:
                    return
                self._start_pending = False
                if self.pending == "start":
                    self.pending = None
                if response.success:
                    self.error = ""
                    self._start_confirmed = True
                    if self.state == "starting":
                        self.state = "recording"
                    if self._stop_requested:
                        self._queue_stop()
                else:
                    self.error = str(getattr(response, "error", ""))
                    self.state = "error"
                    self._active = False
                    self._stop_requested = False
                    self.commands.clear()
            elif kind == "stop" and self.pending == "stop":
                self.pending = None
                if response.success:
                    self.error = ""
                    # Status topic remains authoritative, including saved vs incomplete.
                    self.state = "saving"
                else:
                    self.error = str(getattr(response, "error", ""))
                    # Allow retrying targeted stop on failure.
                    self._stop_requested = False

    def request_failed(
        self,
        kind: str,
        request_id: str,
        message: str,
        *,
        uncertain: bool = True,
    ) -> None:
        with self.lock:
            if request_id != self.request_id or not self._active:
                return
            if kind == "start" and self._start_confirmed:
                return
            self.error = message
            self.state = "unknown"
            if self.pending == kind:
                self.pending = None
            if kind == "start":
                self._start_pending = False
                if not uncertain:
                    self._active = False
                    self._stop_requested = False
                elif self._stop_requested:
                    self._queue_stop()
            else:
                self._stop_requested = False

    def _report_status(self) -> None:
        snapshot = self.snapshot()
        report = tuple(
            snapshot[key]
            for key in (
                "state",
                "connected",
                "pending",
                "result",
                "session_id",
                "path",
                "error",
            )
        ) + (tuple(snapshot["missing"]),)
        if report == self._last_report:
            return
        self._last_report = report
        print(
            f"[recording] state={snapshot['state']} pending={snapshot['pending'] or '-'} "
            f"result={snapshot['result'] or '-'} session={snapshot['session_id'] or '-'} "
            f"path={snapshot['path'] or '-'} error={snapshot['error'] or '-'} "
            f"missing={snapshot['missing']}",
            file=sys.stderr,
            flush=True,
        )

    def start(self) -> None:
        if self.closed.is_set():
            return
        if self.thread is not None and self.thread.is_alive():
            return
        self.thread = threading.Thread(
            target=self._run,
            name="recording-ros",
            daemon=True,
        )
        self.thread.start()

    def close(self) -> None:
        # Explicit Y owns remote recording lifetime; exiting teleop must not
        # issue an unqualified stop against a remote session.
        if self.closed.is_set():
            return
        self.closed.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)
        with self.lock:
            active = self._active
            rid = self.request_id
            sid = self.session_id
        if active:
            print(
                f"[recording] teleop exited; remote recording may still be active; "
                f"request_id={rid} session_id={sid or '-'}",
                file=sys.stderr,
                flush=True,
            )

    def _run(self) -> None:
        context = node = executor = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
            from capture_recorder.msg import RecordingStatus
            from capture_recorder.srv import StartRecording, StopRecording

            context = Context()
            rclpy.init(context=context)
            node = rclpy.create_node(
                "teleop_recording_" + uuid.uuid4().hex[:8],
                context=context,
            )
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            types = {"start": StartRecording, "stop": StopRecording}
            clients = {
                "start": node.create_client(StartRecording, self.config["start_service"]),
                "stop": node.create_client(StopRecording, self.config["stop_service"]),
            }
            node.create_subscription(
                RecordingStatus,
                self.config["status_topic"],
                self.receive_status,
                QoSProfile(
                    depth=1,
                    reliability=ReliabilityPolicy.RELIABLE,
                    durability=DurabilityPolicy.TRANSIENT_LOCAL,
                ),
            )
            inflight: dict[tuple[str, str], tuple[Any, float]] = {}
            while not self.closed.is_set():
                self._report_status()
                executor.spin_once(timeout_sec=0.05)
                if self.closed.is_set():
                    break
                with self.lock:
                    commands = list(self.commands)
                    self.commands.clear()
                for kind, rid, sid, task in commands:
                    with self.lock:
                        if rid != self.request_id or not self._active:
                            continue
                    if (kind, rid) in inflight:
                        continue
                    client = clients[kind]
                    if not client.service_is_ready():
                        self.request_failed(
                            kind,
                            rid,
                            f"{kind} service unavailable; retry when connected",
                            uncertain=False,
                        )
                        continue
                    request = types[kind].Request()
                    request.request_id = rid
                    if kind == "start":
                        request.task = task
                    else:
                        request.session_id = sid
                    try:
                        inflight[(kind, rid)] = (client.call_async(request), self.clock())
                    except Exception as exc:
                        self.request_failed(
                            kind,
                            rid,
                            f"{kind}: {exc}; remote state unknown",
                            uncertain=True,
                        )
                for (kind, rid), (future, sent) in list(inflight.items()):
                    if future.done():
                        del inflight[(kind, rid)]
                        try:
                            self.receive_response(kind, rid, future.result())
                        except Exception as exc:
                            self.request_failed(
                                kind,
                                rid,
                                f"{kind}: {exc}; remote state unknown",
                                uncertain=True,
                            )
                    elif self.clock() - sent > self.config["request_timeout_s"]:
                        del inflight[(kind, rid)]
                        clients[kind].remove_pending_request(future)
                        # A timed-out start keeps its request_id so matching status
                        # can resolve it or the operator can stop it explicitly.
                        self.request_failed(
                            kind,
                            rid,
                            f"{kind} response timeout; remote outcome unknown",
                            uncertain=True,
                        )
        except Exception as exc:
            with self.lock:
                self.error = f"Recording unavailable: {exc}; check ROS 2 and CAPTURE_SETUP"
                self.last_status = None
        finally:
            self._report_status()
            if executor is not None:
                executor.shutdown()
            if node is not None:
                node.destroy_node()
            if context is not None and context.ok():
                context.shutdown()
