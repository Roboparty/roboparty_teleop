"""Opt-in localhost ROS integration using the installed capture_recorder interfaces."""

from dataclasses import replace
import os
import time
import uuid

import pytest

from rp_teleop.contracts.frames import ControlEvent
from rp_teleop.live_config import LiveConfig
from rp_teleop.runtime.live import LiveRuntime


@pytest.mark.skipif(os.environ.get("RP_TELEOP_TEST_ROS") != "1", reason="requires isolated localhost ROS environment")
def test_robot_recording_ros_roundtrip_without_target_publication(monkeypatch):
    assert os.environ.get("ROS_LOCALHOST_ONLY") == "1"
    assert os.environ.get("ROS_DOMAIN_ID") == "166"
    import rclpy
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from capture_recorder.msg import RecordingStatus
    from capture_recorder.srv import StartRecording, StopRecording
    from std_msgs.msg import Float32MultiArray, Int32MultiArray

    namespace = "/rp_teleop_test_" + uuid.uuid4().hex[:8]
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    config = replace(config, performance_log=False,
                     ros_topics={c: f"{namespace}/{c}" for c in ("body", "left", "right")}, recording={
        **config.recording, "enabled": True,
        "start_service": namespace + "/start", "stop_service": namespace + "/stop",
        "status_topic": namespace + "/status", "request_timeout_s": 3.0,
    })
    context = Context()
    rclpy.init(context=context)
    node = rclpy.create_node("test_robot_recorder", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    targets = []
    subscriptions = [node.create_subscription(kind, topic, targets.append, 10)
                     for topic, kind in zip(config.ros_topics.values(),
                                            (Float32MultiArray, Int32MultiArray, Int32MultiArray))]
    publisher = node.create_publisher(RecordingStatus, config.recording["status_topic"],
                                     QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                                durability=DurabilityPolicy.TRANSIENT_LOCAL))
    state = dict(state="idle", request_id="", session_id="", path="", result="")
    calls = []

    def send_status():
        message = RecordingStatus()
        message.stamp = node.get_clock().now().to_msg()
        for key, value in state.items():
            setattr(message, key, value)
        message.counts_final = state["result"] == "saved"
        publisher.publish(message)

    def start(request, response):
        calls.append(("start", request.request_id, request.task))
        state.update(state="recording", request_id=request.request_id,
                     session_id="test-session", path="/test/robot/test-session", result="recording")
        response.success = True
        response.request_id, response.session_id, response.path = request.request_id, state["session_id"], state["path"]
        return response

    def stop(request, response):
        calls.append(("stop", request.request_id, request.session_id))
        assert request.request_id == state["request_id"] and request.session_id == state["session_id"]
        state.update(state="saving", result="saving")
        response.success = True
        response.request_id, response.session_id, response.path = request.request_id, state["session_id"], state["path"]
        return response

    node.create_service(StartRecording, config.recording["start_service"], start)
    node.create_service(StopRecording, config.recording["stop_service"], stop)
    node.create_timer(0.05, send_status)
    runtime = LiveRuntime(config, keyboard=False)
    monkeypatch.setattr(runtime, "_health", lambda _: None)

    def wait_for(predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.02)
            runtime.tick()
            if predicate():
                return
        pytest.fail(f"ROS recording did not converge: {runtime.recording.snapshot()}")

    try:
        assert runtime.ros is not None and not runtime.config.initial_e
        runtime.ros.start()
        runtime.recording.start()
        wait_for(lambda: runtime.recording.snapshot()["can_start"])
        runtime.keys.put(ControlEvent("RECORD_START", "keyboard", 1, time.monotonic_ns()))
        runtime.keys.put(ControlEvent("RECORD_START", "keyboard", 2, time.monotonic_ns()))
        wait_for(lambda: runtime.recording.snapshot()["state"] == "recording")
        assert len(calls) == 1 and calls[0][0] == "start"
        assert runtime.policy.mode == "stand" and not runtime.policy.enabled
        runtime.keys.put(ControlEvent("RECORD_STOP", "dj06", 1, time.monotonic_ns()))
        runtime.keys.put(ControlEvent("RECORD_STOP", "dj06", 2, time.monotonic_ns()))
        wait_for(lambda: runtime.recording.snapshot()["state"] == "saving")
        assert len(calls) == 2 and calls[1][0] == "stop"
        assert not runtime.recording.snapshot()["can_start"]
        state.update(state="idle", result="saved")
        wait_for(lambda: runtime.recording.snapshot()["result"] == "saved")
        assert "recording path: /test/robot/test-session" in runtime.tick().status
        assert runtime.ros.sent == {"body": 0, "left": 0, "right": 0}
        assert not targets
        assert node.count_publishers("/tracking/current_reference") == 0
        assert node.count_publishers("/dexhand_left/cmd") == 0
        assert node.count_publishers("/dexhand_right/cmd") == 0
    finally:
        runtime.close()
        executor.shutdown()
        node.destroy_node()
        context.shutdown()
    assert not runtime.recording.thread.is_alive()
