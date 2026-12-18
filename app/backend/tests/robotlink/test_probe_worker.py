"""Exercise the probe worker against the recorder's session identity contract."""

from __future__ import annotations

from concurrent.futures import Future
import queue
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest

from rp_app.robotlink import probe_worker


def run_takeover(monkeypatch, *, session_id="session-1", request_id="request-1",
                 state="recording", service_ready=True, replacement_request_id=None):
    stopped = threading.Event()
    commands = queue.Queue()
    commands.put({"cmd": "takeover_stop", "id": "rpc-1",
                  "session_id": session_id, "request_id": request_id})
    emitted, requests, cleanup = [], [], []
    callbacks = []
    spins = 0

    def emit(message):
        emitted.append(message)
        if message["type"] == "takeover_result":
            stopped.set()

    def spin_once(**_):
        nonlocal spins
        spins += 1
        current_request_id = replacement_request_id if spins > 1 and replacement_request_id else "request-1"
        callbacks[0](SimpleNamespace(
            stamp=SimpleNamespace(sec=1, nanosec=0), state=state, result="", error="",
            elapsed_seconds=1.0, session_id="session-1", request_id=current_request_id,
            path="/recordings/session-1", missing_topics=[], counts_final=False,
        ))

    def call_async(request):
        requests.append(request)
        success = (request.session_id, request.request_id) == ("session-1", "request-1")
        future = Future()
        future.set_result(SimpleNamespace(success=success, session_id="session-1",
                                          error="" if success else "Session ID does not match"))
        return future

    client = SimpleNamespace(wait_for_service=lambda **_: service_ready, call_async=call_async)
    node = SimpleNamespace(
        create_client=lambda *_: client,
        create_subscription=lambda _kind, _topic, callback, _qos: callbacks.append(callback),
        destroy_node=lambda: cleanup.append("node"),
    )
    executor = SimpleNamespace(
        add_node=lambda _: None, remove_node=lambda _: cleanup.append("executor"),
        spin_once=spin_once,
    )
    modules = {
        "rclpy": dict(init=lambda **_: None, create_node=lambda *_, **__: node,
                      shutdown=lambda **_: cleanup.append("context")),
        "rclpy.context": dict(Context=lambda: object()),
        "rclpy.executors": dict(SingleThreadedExecutor=lambda **_: executor),
        "rclpy.qos": dict(QoSProfile=lambda **_: None,
                          ReliabilityPolicy=SimpleNamespace(RELIABLE=1),
                          DurabilityPolicy=SimpleNamespace(TRANSIENT_LOCAL=1)),
        "capture_recorder": {},
        "capture_recorder.msg": dict(RecordingStatus=object),
        "capture_recorder.srv": dict(StopRecording=SimpleNamespace(Request=SimpleNamespace)),
    }
    for name, attributes in modules.items():
        module = ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(probe_worker, "queue", SimpleNamespace(Queue=lambda: commands, Empty=queue.Empty))
    monkeypatch.setattr(probe_worker, "threading", SimpleNamespace(
        Event=lambda: stopped, Thread=lambda **_: SimpleNamespace(start=lambda: None),
    ))
    monkeypatch.setattr(probe_worker, "_emit", emit)
    assert probe_worker.main() == 0
    assert cleanup == ["executor", "node", "context"]
    return [message for message in emitted if message["type"] == "takeover_result"], requests


@pytest.mark.parametrize("state", ["starting", "recording"])
def test_takeover_stop_preserves_recording_request_identity(monkeypatch, state):
    results, requests = run_takeover(monkeypatch, state=state)
    assert len(requests) == 1
    assert requests[0].session_id == "session-1"
    assert requests[0].request_id == "request-1"
    assert results == [{"type": "takeover_result", "id": "rpc-1", "ok": True,
                        "error": "", "session_id": "session-1"}]


@pytest.mark.parametrize("options", [
    {"session_id": "different-session"}, {"session_id": ""},
    {"request_id": "different-request"}, {"request_id": ""},
    {"state": "idle"}, {"state": "saving"}, {"state": "error"},
    {"replacement_request_id": "request-2"},
])
def test_takeover_stop_rejects_stale_or_inactive_session(monkeypatch, options):
    results, requests = run_takeover(monkeypatch, **options)
    assert requests == []
    assert len(results) == 1 and results[0]["ok"] is False
    assert results[0]["error"] == "板端录制会话已变化"


def test_takeover_stop_unavailable_service_sends_no_request(monkeypatch):
    results, requests = run_takeover(monkeypatch, service_ready=False)
    assert requests == []
    assert len(results) == 1 and results[0]["ok"] is False
    assert results[0]["error"] == "/recording/stop 服务不可用"
