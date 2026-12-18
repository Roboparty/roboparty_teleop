"""Independent ROS 2 Humble probe subprocess for /recording/status and takeover_stop.

Runs under system /usr/bin/python3 with ROS 2 Humble + CAPTURE_SETUP sourced,
communicating with the main backend via JSON Lines over stdin/stdout so the
backend's uv virtualenv stays completely isolated from system ROS packages.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
import uuid


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    try:
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from capture_recorder.msg import RecordingStatus
        from capture_recorder.srv import StopRecording
    except Exception as exc:
        _emit({"type": "unavailable", "reason": f"无法导入 ROS/capture_recorder 接口: {type(exc).__name__}: {exc}"})
        return 2

    cmd_queue: queue.Queue[dict] = queue.Queue()
    stop_event = threading.Event()

    def _stdin_reader() -> None:
        try:
            for raw in sys.stdin:
                text = raw.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    cmd_queue.put(msg)
                    if msg.get("cmd") == "shutdown":
                        stop_event.set()
                        return
        finally:
            stop_event.set()

    threading.Thread(target=_stdin_reader, name="probe-stdin", daemon=True).start()

    context = Context()
    rclpy.init(context=context)
    node = rclpy.create_node("rp_app_ros_probe_" + uuid.uuid4().hex[:8], context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)

    stop_client = node.create_client(StopRecording, "/recording/stop")
    active_recording: tuple[str, str] | None = None

    def _on_status(msg) -> None:
        nonlocal active_recording
        active_recording = (str(msg.session_id), str(msg.request_id)) if msg.state in ("starting", "recording") else None
        stamp_ns = int(msg.stamp.sec) * 1_000_000_000 + int(msg.stamp.nanosec)
        _emit(
            {
                "type": "status",
                "state": str(msg.state),
                "result": str(msg.result),
                "error": str(msg.error),
                "elapsed_seconds": float(msg.elapsed_seconds),
                "session_id": str(msg.session_id),
                "path": str(msg.path),
                "request_id": str(msg.request_id),
                "missing_topics": [str(t) for t in msg.missing_topics],
                "counts_final": bool(msg.counts_final),
                "stamp_ns": stamp_ns,
            }
        )

    qos = QoSProfile(
        depth=1,
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.TRANSIENT_LOCAL,
    )
    node.create_subscription(RecordingStatus, "/recording/status", _on_status, qos)
    _emit({"type": "ready"})

    try:
        while not stop_event.is_set():
            executor.spin_once(timeout_sec=0.05)
            while True:
                try:
                    cmd = cmd_queue.get_nowait()
                except queue.Empty:
                    break
                if cmd.get("cmd") == "takeover_stop":
                    req_id = str(cmd.get("id") or uuid.uuid4().hex)
                    session_id = str(cmd.get("session_id") or "")
                    request_id = str(cmd.get("request_id") or "")
                    if not stop_client.wait_for_service(timeout_sec=5.0):
                        _emit(
                            {
                                "type": "takeover_result",
                                "id": req_id,
                                "ok": False,
                                "error": "/recording/stop 服务不可用",
                            }
                        )
                        continue
                    # Process any status queued while waiting for the service.
                    executor.spin_once(timeout_sec=0.0)
                    if not session_id or active_recording != (session_id, request_id):
                        _emit({"type": "takeover_result", "id": req_id, "ok": False, "error": "板端录制会话已变化"})
                        continue
                    request = StopRecording.Request()
                    # The recorder validates both IDs against the active recording.
                    request.request_id = request_id
                    request.session_id = session_id
                    future = stop_client.call_async(request)
                    deadline = time.monotonic() + 15.0
                    while not future.done() and time.monotonic() < deadline and not stop_event.is_set():
                        executor.spin_once(timeout_sec=0.05)
                    if not future.done():
                        _emit(
                            {
                                "type": "takeover_result",
                                "id": req_id,
                                "ok": False,
                                "unknown": True,
                                "error": "接管停止请求超时, 结果未知",
                            }
                        )
                    else:
                        resp = future.result()
                        _emit(
                            {
                                "type": "takeover_result",
                                "id": req_id,
                                "ok": bool(resp.success),
                                "error": str(getattr(resp, "error", "") or ""),
                                "session_id": str(getattr(resp, "session_id", "") or session_id),
                            }
                        )
    finally:
        try:
            executor.remove_node(node)
            node.destroy_node()
            rclpy.shutdown(context=context)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
