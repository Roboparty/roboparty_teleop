"""Thread-safe recording model and a dedicated ROS executor.

Only the worker touches ROS; controller buttons enqueue intent under a
short lock. Status loss never implies that the remote recorder has stopped.
"""
from __future__ import annotations

from collections import deque
import sys
import threading
import time
import uuid


class RecordingController:
    def __init__(self, config, *, clock=time.monotonic):
        self.config = config
        self.clock = clock
        self.lock = threading.RLock()
        self.task = config['task']
        self.state = 'unknown'
        self.result = self.error = self.request_id = self.session_id = self.path = ''
        self.elapsed = 0.0
        self.missing = []
        self.last_status = None
        self.status_stamp = -1
        self.pending = None
        self.stop_intent = False
        self.commands = deque()
        self.previous = {'b': None, 'y': None}
        self.closed = threading.Event()
        self.thread = None
        self._last_report = None

    def snapshot(self):
        with self.lock:
            connected = self.last_status is not None and self.clock() - self.last_status < self.config['status_timeout_s']
            return dict(state=self.state if connected else 'unknown', connected=connected,
                        result=self.result, error=self.error, task=self.task,
                        request_id=self.request_id, session_id=self.session_id, path=self.path,
                        elapsed=self.elapsed, missing=list(self.missing), pending=self.pending,
                        can_start=connected and self.state in ('idle', 'error') and not self.pending,
                        can_stop=bool(self.request_id or self.session_id) and
                        (self.state in ('starting', 'recording', 'saving', 'unknown') or not connected or bool(self.pending)))

    def start_recording(self, task=None):
        with self.lock:
            if self.closed.is_set() or not self.snapshot()['can_start']:
                return False
            if task is not None:
                self.task = str(task)
            self.request_id = uuid.uuid4().hex
            self.session_id = self.path = self.result = self.error = ''
            self.elapsed, self.missing = 0.0, []
            self.pending = 'start'
            self.stop_intent = False
            self.state = 'starting'
            self.commands.append(('start', self.request_id, '', self.task))
            return True

    def stop_recording(self):
        with self.lock:
            if self.closed.is_set() or not (self.request_id or self.session_id):
                return False
            if self.pending == 'stop':
                return False
            self.stop_intent = True
            self.pending = 'stop'
            self.commands.append(('stop', self.request_id, self.session_id, ''))
            return True

    def observe_buttons(self, b, y):
        with self.lock:
            rises = {}
            for name, value in (('b', b), ('y', y)):
                rises[name] = value is not None and bool(value) and self.previous[name] is False
                # Lost tracking requires a new release before accepting a press.
                self.previous[name] = None if value is None else bool(value)
            if rises['y']:
                self.stop_recording()
            elif rises['b'] and y is not True:
                self.start_recording()

    def receive_status(self, msg):
        stamp = msg.stamp.sec * 1_000_000_000 + msg.stamp.nanosec
        with self.lock:
            if stamp < self.status_stamp:
                return
            self.last_status = self.clock()
            if self.pending and msg.request_id != self.request_id and not (
                self.session_id and msg.session_id == self.session_id
            ):
                return
            self.status_stamp = stamp
            self.state, self.result = msg.state, msg.result
            self.request_id, self.session_id, self.path = msg.request_id, msg.session_id, msg.path
            self.elapsed, self.error = msg.elapsed_seconds, msg.error
            self.missing = list(msg.missing_topics) if msg.counts_final else []
            if msg.state == 'recording' and self.pending == 'start':
                self.pending = None
            if msg.state in ('idle', 'error'):
                self.pending = None
                self.stop_intent = False

    def receive_response(self, kind, request_id, response):
        with self.lock:
            if request_id != self.request_id:
                return
            self.session_id = response.session_id or self.session_id
            self.path = response.path or self.path
            if kind == 'start' and self.stop_intent:
                # A Y request can race ahead of start on the server. Reissue
                # the same targeted stop once start has definitely completed.
                self.pending = 'stop'
                self.commands.append(('stop', request_id, self.session_id, ''))
                return
            if self.pending != kind:
                return
            if response.success:
                self.error = ''
                # Status topic remains authoritative, including saved vs incomplete.
                if kind == 'start':
                    self.state = 'recording'
                else:
                    self.state = 'saving'
                    self.stop_intent = False
                self.pending = None
            else:
                self.error = response.error
                self.pending = None

    def _report_status(self):
        snapshot = self.snapshot()
        report = tuple(snapshot[key] for key in (
            'state', 'connected', 'pending', 'result', 'session_id', 'path', 'error'
        )) + (tuple(snapshot['missing']),)
        if report == self._last_report:
            return
        self._last_report = report
        print(
            f"[recording] state={snapshot['state']} pending={snapshot['pending'] or '-'} "
            f"result={snapshot['result'] or '-'} session={snapshot['session_id'] or '-'} "
            f"path={snapshot['path'] or '-'} error={snapshot['error'] or '-'} "
            f"missing={snapshot['missing']}",
            file=sys.stderr, flush=True,
        )

    def start(self):
        self.thread = threading.Thread(target=self._run, name='recording-ros', daemon=True)
        self.thread.start()

    def close(self):
        # Explicit Y owns remote recording lifetime; exiting teleop must not
        # issue an unqualified stop against another session.
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=2.0)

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
            node = rclpy.create_node('teleop_recording_' + uuid.uuid4().hex[:8], context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            clients = {'start': node.create_client(StartRecording, self.config['start_service']),
                       'stop': node.create_client(StopRecording, self.config['stop_service'])}
            types = {'start': StartRecording, 'stop': StopRecording}
            node.create_subscription(RecordingStatus, self.config['status_topic'], self.receive_status,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                           durability=DurabilityPolicy.TRANSIENT_LOCAL))
            inflight = {}
            while not self.closed.is_set():
                self._report_status()
                executor.spin_once(timeout_sec=0.05)
                if self.closed.is_set():
                    break
                with self.lock:
                    commands = list(self.commands)
                    self.commands.clear()
                for kind, rid, sid, task in commands:
                    if (kind, rid) in inflight:
                        continue
                    client = clients[kind]
                    if not client.service_is_ready():
                        with self.lock:
                            self.error = f'{kind} service unavailable; retry when connected'
                            if self.pending == kind:
                                self.pending = None
                            if kind == 'start':
                                self.state = 'unknown'
                        continue
                    request = types[kind].Request()
                    request.request_id = rid
                    if kind == 'start':
                        request.task = task
                    else:
                        request.session_id = sid
                    inflight[kind, rid] = (client.call_async(request), self.clock())
                for (kind, rid), (future, sent) in list(inflight.items()):
                    if future.done():
                        del inflight[kind, rid]
                        try:
                            self.receive_response(kind, rid, future.result())
                        except Exception as exc:
                            with self.lock:
                                self.error = f'{kind}: {exc}; remote state unknown'
                                if kind == 'stop' and rid == self.request_id:
                                    self.pending = None
                    elif self.clock() - sent > self.config['request_timeout_s']:
                        del inflight[kind, rid]
                        clients[kind].remove_pending_request(future)
                        with self.lock:
                            if rid == self.request_id and self.pending == kind:
                                self.error = f'{kind} response timeout; remote outcome unknown'
                                if kind == 'stop':
                                    # The user can resend this same targeted stop.
                                    self.pending = None
                        # A timed-out start never creates a new UUID. Matching
                        # status can resolve it, or the user can stop by request ID.

        except Exception as exc:
            with self.lock:
                self.error = f'Recording unavailable: {exc}'
                self.last_status = None
        finally:
            self._report_status()
            if executor is not None:
                executor.shutdown()
            if node is not None:
                node.destroy_node()
            if context is not None and context.ok():
                context.shutdown()
