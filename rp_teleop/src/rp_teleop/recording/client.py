"""Nonblocking RP1 recording control with correlated requests and final status."""

from collections import deque
import threading
import time
import uuid

from ..control.console import colored


class RecordingClient:
    def __init__(self, config, *, clock=time.monotonic):
        self.config, self.clock = config, clock
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.thread = None
        self.commands = deque()
        self.state = "unknown"
        self.request_id = self.session_id = self.path = self.result = self.error = ""
        self.elapsed = 0.0
        self.missing = []
        self.pending = None
        self.last_status = None
        self.status_stamp = -1
        self._active = False
        self._start_pending = False
        self._start_confirmed = False
        self._stop_requested = False
        self._last_report = None

    def snapshot(self):
        with self.lock:
            connected = self.last_status is not None and self.clock() - self.last_status < self.config["status_timeout_s"]
            return dict(state=self.state if connected else "unknown", connected=connected,
                        pending="stop-after-start" if self._stop_requested and self._start_pending else self.pending,
                        request_id=self.request_id, session_id=self.session_id, path=self.path,
                        result=self.result, error=self.error, elapsed=self.elapsed, missing=tuple(self.missing),
                        can_start=connected and self.state in ("idle", "error") and not self._active and not self.pending,
                        can_stop=self._active and bool(self.request_id) and not self._stop_requested)

    def start_recording(self):
        with self.lock:
            if self.closed.is_set() or not self.snapshot()["can_start"]:
                return False
            self.request_id = uuid.uuid4().hex
            self.session_id = self.path = self.result = self.error = ""
            self.elapsed, self.missing = 0.0, []
            self.state, self.pending = "starting", "start"
            self._active = self._start_pending = True
            self._start_confirmed = self._stop_requested = False
            self.commands.append(("start", self.request_id, "", self.config["task"]))
            return True

    def _queue_stop(self):
        if self.pending != "stop":
            self.pending = "stop"
            self.commands.append(("stop", self.request_id, self.session_id, ""))

    def stop_recording(self):
        with self.lock:
            if self.closed.is_set() or not self.snapshot()["can_stop"]:
                return False
            self._stop_requested = True
            if not self._start_pending:
                self._queue_stop()
            return True

    def receive_status(self, message):
        stamp = message.stamp.sec * 1_000_000_000 + message.stamp.nanosec
        with self.lock:
            if stamp < self.status_stamp:
                return
            matches = bool(self.request_id and message.request_id == self.request_id)
            if self._active and not matches:
                return
            self.last_status, self.status_stamp = self.clock(), stamp
            self.state, self.result = message.state, message.result
            self.error, self.elapsed = message.error, message.elapsed_seconds
            self.missing = list(message.missing_topics) if message.counts_final else []
            if not matches:
                # Another client's active recording can be displayed, but never stopped here.
                self.session_id, self.path = message.session_id, message.path
                return
            self.session_id, self.path = message.session_id, message.path
            if message.state in ("idle", "error"):
                self.pending = None
                self._active = self._start_pending = self._stop_requested = False
                self.commands.clear()
            elif message.state == "recording":
                first_confirmation = not self._start_confirmed
                self._start_confirmed = True
                self._start_pending = False
                if self.pending == "start":
                    self.pending = None
                if self._stop_requested and first_confirmation:
                    self._queue_stop()

    def receive_response(self, kind, request_id, response):
        with self.lock:
            if (request_id != self.request_id or not self._active
                    or response.request_id != request_id):
                return
            self.session_id = response.session_id or self.session_id
            self.path = response.path or self.path
            if kind == "start":
                if self._start_confirmed:
                    return
                self._start_pending = False
                if self.pending == "start":
                    self.pending = None
                if response.success:
                    self._start_confirmed = True
                    if self.state == "starting":
                        self.state = "recording"
                    if self._stop_requested:
                        self._queue_stop()
                else:
                    self.error = response.error
                    self.state = "error"
                    self._active = self._stop_requested = False
                    self.commands.clear()
            elif self.pending == "stop":
                self.pending = None
                if response.success:
                    self.state = "saving"
                else:
                    self.error = response.error
                    self._stop_requested = False

    def request_failed(self, kind, request_id, message, *, uncertain=True):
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
                    self._active = self._stop_requested = False
                elif self._stop_requested:
                    self._queue_stop()
            else:
                self._stop_requested = False

    def diagnostics(self):
        state = self.snapshot()
        detail = state["state"]
        if state["result"] in ("saved", "incomplete") and state["state"] in ("idle", "error"):
            detail = state["result"]
        lines = [f"recording: {detail}; pending={state['pending'] or '-'}; elapsed={state['elapsed']:.1f}s"]
        if state["session_id"]:
            lines.append(f"recording session: {state['session_id']}")
        if state["path"]:
            lines.append(f"recording path: {state['path']}")
        if state["error"]:
            lines.append(f"recording error: {state['error']}")
        if state["missing"]:
            lines.append("recording missing topics: " + ", ".join(state["missing"]))
        return tuple(lines)

    def _report(self):
        state = self.snapshot()
        key = tuple((name, value) for name, value in state.items() if name != "elapsed")
        if key != self._last_report:
            self._last_report = key
            color = "1;31" if state["error"] else "1;32" if state["result"] == "saved" else "1;35"
            print(colored("[recording] " + " | ".join(self.diagnostics()), color), flush=True)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="rp-recording", daemon=True)
        self.thread.start()

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)
            if self.thread.is_alive():
                raise TimeoutError("Recording client did not stop")
        if self._active:
            print(colored(f"[recording] teleop exited; robot recording may still be active; "
                          f"request_id={self.request_id} session_id={self.session_id or '-'}", "1;33"), flush=True)

    def _run(self):
        context = node = executor = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
            from capture_recorder.srv import StartRecording, StopRecording
            from capture_recorder.msg import RecordingStatus

            context = Context()
            rclpy.init(context=context)
            node = rclpy.create_node("rp_teleop_recording_" + uuid.uuid4().hex[:8], context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            types = {"start": StartRecording, "stop": StopRecording}
            clients = {kind: node.create_client(kind_type, self.config[kind + "_service"])
                       for kind, kind_type in types.items()}
            node.create_subscription(RecordingStatus, self.config["status_topic"], self.receive_status,
                                     QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                                durability=DurabilityPolicy.TRANSIENT_LOCAL))
            inflight = {}
            while not self.closed.is_set():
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
                    client = clients[kind]
                    if not client.service_is_ready():
                        self.request_failed(kind, rid, f"{kind} service unavailable; request not sent", uncertain=False)
                        continue
                    request = types[kind].Request()
                    request.request_id = rid
                    if kind == "start":
                        request.task = task
                    else:
                        request.session_id = sid
                    try:
                        inflight[kind, rid] = (client.call_async(request), self.clock())
                    except Exception as exc:
                        self.request_failed(kind, rid, f"{kind}: {exc}; remote outcome unknown")
                for (kind, rid), (future, sent) in list(inflight.items()):
                    if future.done():
                        del inflight[kind, rid]
                        try:
                            self.receive_response(kind, rid, future.result())
                        except Exception as exc:
                            self.request_failed(kind, rid, f"{kind}: {exc}; remote outcome unknown")
                    elif self.clock() - sent > self.config["request_timeout_s"]:
                        del inflight[kind, rid]
                        clients[kind].remove_pending_request(future)
                        self.request_failed(kind, rid, f"{kind} response timeout; remote outcome unknown")
                self._report()
        except Exception as exc:
            with self.lock:
                self.error = f"Recording unavailable: {exc}; check ROS and CAPTURE_SETUP"
                self.last_status = None
        finally:
            self._report()
            if executor is not None:
                executor.shutdown()
            if node is not None:
                node.destroy_node()
            if context is not None and context.ok():
                context.shutdown()
