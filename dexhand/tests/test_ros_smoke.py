"""Opt-in ROS transport test with synthetic input and isolated command topics."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("DEXHAND_ROS_TESTS") != "1", reason="set DEXHAND_ROS_TESTS=1 for isolated ROS checks")


def test_controller_skeleton_timeout_and_process_isolation(monkeypatch):
    rclpy = pytest.importorskip("rclpy")
    from geometry_msgs.msg import Pose, PoseArray
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import Joy
    from std_msgs.msg import Int32MultiArray, String

    monkeypatch.setenv("ROS_DOMAIN_ID", "219")
    monkeypatch.setenv("ROS_LOCALHOST_ONLY", "1")
    prefix = f"/dexhand_test_{uuid.uuid4().hex}"
    context = Context()
    rclpy.init(context=context)
    node = rclpy.create_node("dexhand_test", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    children, inputs, received = {}, {}, {"left": [], "right": []}
    subscriptions = []
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    environment = dict(os.environ)
    project = Path(__file__).resolve().parents[2]
    environment["PYTHONPATH"] = os.pathsep.join([str(project), environment.get("PYTHONPATH", "")])

    def pump(publish, complete, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            publish()
            executor.spin_once(timeout_sec=0.02)
            if complete():
                return
        raise AssertionError({side: values[-2:] for side, values in received.items()})

    def controller(sides, amount):
        for side in sides:
            msg = Joy()
            msg.header.frame_id = "xrobot_right_handed"
            msg.header.stamp = node.get_clock().now().to_msg()
            msg.axes = [amount, 0.0]
            inputs[side].publish(msg)

    try:
        for side in received:
            command = [sys.executable, "-m", "dexhand", "--side", side, "--mode", "controller", "--ros-args"]
            for source, target in (
                (f"/pico/controller/{side}/joy", f"{prefix}/{side}/joy"),
                (f"/pico/hand/{side}/poses", f"{prefix}/{side}/poses"),
                (f"/pico/hand/{side}/active", f"{prefix}/{side}/active"),
                (f"/dexhand_{side}/cmd", f"{prefix}/{side}/cmd"),
                ("/teleop/hand_mode", f"{prefix}/mode"),
            ):
                command.extend(["-r", f"{source}:={target}"])
            children[side] = subprocess.Popen(command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            inputs[side] = node.create_publisher(Joy, f"{prefix}/{side}/joy", qos)
            subscriptions.append(node.create_subscription(Int32MultiArray, f"{prefix}/{side}/cmd", lambda msg, s=side: received[s].append(list(msg.data)), 10))
        pump(lambda: controller(("left", "right"), 0.3),
             lambda: all(values and values[-1] == [8000, 3000, 3000, 3000, 3000, 3000] for values in received.values()))
        children["left"].kill()
        children["left"].wait(timeout=2)
        pump(lambda: controller(("right",), 0.6), lambda: received["right"][-1] == [8000, 6000, 6000, 6000, 6000, 6000])

        mode = node.create_publisher(String, f"{prefix}/mode", 10)
        skeleton = node.create_publisher(PoseArray, f"{prefix}/right/poses", qos)
        started = time.monotonic()

        def publish_skeleton():
            request = String()
            request.data = "skeleton"
            mode.publish(request)
            msg = PoseArray()
            msg.header.frame_id = "xrobot_right_handed"
            msg.header.stamp = node.get_clock().now().to_msg()
            for index in range(26):
                pose = Pose()
                pose.orientation.w = 1.0
                pose.position.x = index * 0.003
                pose.position.y = (index % 5) * 0.01
                msg.poses.append(pose)
            skeleton.publish(msg)

        pump(publish_skeleton, lambda: time.monotonic() - started > 0.7 and received["right"][-1] != [8000, 6000, 6000, 6000, 6000, 6000])
        assert all(0 <= value <= 10000 for value in received["right"][-1])
        deadline = time.monotonic() + 0.7
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.02)
        count = len(received["right"])
        deadline = time.monotonic() + 0.2
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.02)
        assert len(received["right"]) == count
        assert children["right"].poll() is None
    finally:
        for child in children.values():
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown(context=context)
