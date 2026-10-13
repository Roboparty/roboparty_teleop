"""Display body references and hand commands without publishing anything."""

import argparse
from collections import deque
import math
import sys
import time


class HandDisplay:
    def __init__(self):
        self.values = None
        self.received_at = None
        self.arrivals = deque(maxlen=1000)
        self.count = 0

    def receive(self, message):
        now = time.monotonic()
        self.values = list(message.data)
        self.received_at = now
        self.arrivals.append(now)
        self.count += 1

    def status(self, now, dimensions):
        while self.arrivals and now - self.arrivals[0] > 1.0:
            self.arrivals.popleft()
        hz = 0.0
        if len(self.arrivals) >= 2:
            hz = (len(self.arrivals) - 1) / max(now - self.arrivals[0], 1e-6)
        if self.received_at is None:
            age, status = "-", "WAITING"
        else:
            elapsed = now - self.received_at
            age = f"{elapsed:.2f}s"
            status = "STALE" if elapsed > 1.0 else "LIVE"
            if len(self.values) not in dimensions:
                status = f"INVALID({len(self.values)})"
        return f"{hz:5.1f}  {age:>7}  {status}  n={self.count}"

    def row(self, side, now):
        values = " ".join(f"{value:8d}" for value in self.values[:6]) if self.values is not None else " ".join(f"{'-':>8}" for _ in range(6))
        return f"{side:5} {values}  {self.status(now, (6,))}"


class BodyDisplay(HandDisplay):
    def lines(self, now):
        lines = [f"BODY  Hz / Age / State: {self.status(now, (31, 35))}"]
        if self.values is None or len(self.values) not in (31, 35):
            return lines
        arm_size = (len(self.values) - 21) // 2
        groups = [
            ("Root position (m): x y z", self.values[:3]),
            ("Root orientation: w x y z", self.values[3:7]),
            ("Left leg (rad): hip_pitch hip_roll hip_yaw knee ankle_pitch ankle_roll", self.values[7:13]),
            ("Right leg (rad): hip_pitch hip_roll hip_yaw knee ankle_pitch ankle_roll", self.values[13:19]),
            ("Waist (rad): roll yaw", self.values[19:21]),
        ]
        arm_labels = "shoulder_pitch shoulder_roll shoulder_yaw elbow wrist_roll"
        if arm_size == 7:
            arm_labels += " wrist_yaw wrist_pitch"
        groups.extend([
            (f"Left arm (rad): {arm_labels}", self.values[21:21 + arm_size]),
            (f"Right arm (rad): {arm_labels}", self.values[21 + arm_size:]),
        ])
        for label, values in groups:
            lines.extend([label, "  " + " ".join(f"{value:9.4f}" for value in values)])
        return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left-topic", default="/dexhand_left/cmd")
    parser.add_argument("--right-topic", default="/dexhand_right/cmd")
    parser.add_argument("--body-topic", default="/tracking/current_reference")
    parser.add_argument("--rate", type=float, default=5.0, help="display refresh rate in Hz (default: 5)")
    args = parser.parse_args()
    if not math.isfinite(args.rate) or args.rate <= 0:
        parser.error("--rate must be positive and finite")

    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from std_msgs.msg import Float32MultiArray, Int32MultiArray

    rclpy.init(args=[])
    node = rclpy.create_node("teleop_topic_monitor")
    left, right = HandDisplay(), HandDisplay()
    qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)
    node.create_subscription(Int32MultiArray, args.left_topic, left.receive, qos)
    node.create_subscription(Int32MultiArray, args.right_topic, right.receive, qos)
    body = BodyDisplay()
    node.create_subscription(Float32MultiArray, args.body_topic, body.receive, qos)
    interactive = sys.stdout.isatty()
    try:
        next_display = time.monotonic()
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=max(0.0, next_display - time.monotonic()))
            now = time.monotonic()
            if now < next_display:
                continue
            lines = [
                "DexHand commands | encoder counts 0-10000 | not hardware feedback",
                f"Left:  {args.left_topic}",
                f"Right: {args.right_topic}",
                "Side  finger11 finger12 finger21 finger31 finger41 finger51     Hz      Age  State",
                left.row("LEFT", now),
                right.row("RIGHT", now),
            ]
            lines.extend(["", f"Body reference: {args.body_topic} | not hardware feedback"])
            lines.extend(body.lines(now))
            text = "\n".join(lines)
            print(("\033[2J\033[H" if interactive else "") + text, flush=True)
            next_display = now + 1.0 / args.rate
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
