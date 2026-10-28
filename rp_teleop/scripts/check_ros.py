"""Isolated ROS wire-format/expiry check; never uses production command topics."""

from dataclasses import replace
import os
from pathlib import Path
import threading
import time
import uuid


def main():
    os.environ["ROS_DOMAIN_ID"] = "167"
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    import rclpy
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from std_msgs.msg import Float32MultiArray, Int32MultiArray
    from rp_teleop.live_config import LiveConfig
    from rp_teleop.runtime.policy import Decision
    from rp_teleop.contracts.targets import BodyPoints, TargetSnapshot, HandTarget, PreviewLayers
    from rp_teleop.outputs.ros2 import RosOutput, body_values

    config = LiveConfig.load(Path(__file__).resolve().parents[1] / "configs/teleop/pico.yaml")
    prefix = "/rp_teleop_check_" + uuid.uuid4().hex
    config = replace(config, ros_enabled=True, ros_topics={c: f"{prefix}/{c}" for c in ("body", "left", "right")})
    context = Context()
    rclpy.init(context=context)
    node = rclpy.create_node("rp_teleop_wire_check", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    received = {c: [] for c in config.ros_topics}
    subscriptions = [node.create_subscription(t, topic, lambda msg, c=c: received[c].append(list(msg.data)), 21)
                     for (c, topic), t in zip(config.ros_topics.items(), (Float32MultiArray, Int32MultiArray, Int32MultiArray))]
    stop = threading.Event()
    output = RosOutput(config, stop)
    try:
        output.start()
        if not output.ready.wait(10) or output.error:
            raise RuntimeError(f"ROS startup failed: {output.error}")
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            now = time.monotonic_ns()
            snapshot = TargetSnapshot(config.preview.stand, HandTarget((8000, 1000, 2000, 3000, 4000, 5000)),
                                      HandTarget((8000, 0, 0, 0, 0, 0)), 1, now,
                                      preview=PreviewLayers(human=BodyPoints(("Pelvis",), ((9, 9, 9),)),
                                                            scaled=BodyPoints(("Pelvis",), ((8, 8, 8),))))
            decision = Decision(snapshot, (True, True, True), (now+100_000_000,)*3, now+100_000_000)
            output.publish_once(decision)
            executor.spin_once(timeout_sec=0.02)
            if all(received.values()):
                break
        if not all(received.values()):
            raise AssertionError("Missing ROS messages")
        assert len(received["body"][-1]) == 35
        assert max(abs(a-b) for a, b in zip(received["body"][-1], body_values(config.preview.stand))) < 1e-6
        assert received["left"][-1] == [8000, 1000, 2000, 3000, 4000, 5000]
        assert received["right"][-1] == [8000, 0, 0, 0, 0, 0]
        # Stop renewing the lease. Drain in-flight DDS messages, then verify silence.
        deadline = time.monotonic()+0.4
        while time.monotonic() < deadline:
            output.publish_once(decision)
            executor.spin_once(timeout_sec=0.02)
        counts = {c: len(v) for c, v in received.items()}
        deadline = time.monotonic()+0.3
        while time.monotonic() < deadline:
            output.publish_once(decision)
            executor.spin_once(timeout_sec=0.02)
        assert counts == {c: len(v) for c, v in received.items()}
        print("ROS check passed: final targets only, 35-float body, two 6-int hands, expired lease stops publication")
    finally:
        stop.set()
        output.close()
        for subscription in subscriptions:
            node.destroy_subscription(subscription)
        executor.shutdown()
        node.destroy_node()
        context.shutdown()


if __name__ == "__main__":
    main()
