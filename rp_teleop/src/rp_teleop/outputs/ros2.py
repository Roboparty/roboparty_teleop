"""ROS conversion and leased publication on the runtime's control thread."""

import threading
import time

from ..contracts.frames import CHANNELS

RP1_JOINT_NAMES = (
    "left_hip_pitch_joint", "left_hip_roll_joint", "left_hip_yaw_joint", "left_knee_joint",
    "left_ankle_pitch_joint", "left_ankle_roll_joint", "right_hip_pitch_joint", "right_hip_roll_joint",
    "right_hip_yaw_joint", "right_knee_joint", "right_ankle_pitch_joint", "right_ankle_roll_joint",
    "waist_roll_joint", "waist_yaw_joint", "left_shoulder_pitch_joint", "left_shoulder_roll_joint",
    "left_shoulder_yaw_joint", "left_elbow_joint", "left_wrist_roll_joint", "left_wrist_yaw_joint",
    "left_wrist_pitch_joint", "right_shoulder_pitch_joint", "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint", "right_elbow_joint", "right_wrist_roll_joint",
    "right_wrist_yaw_joint", "right_wrist_pitch_joint",
)


def body_values(target):
    if set(target.joint_names) != set(RP1_JOINT_NAMES):
        raise ValueError("ROS body output requires the RP1 28-DoF layout")
    by_name = dict(zip(target.joint_names, target.positions))
    return [*target.root_position, *target.root_wxyz, *(by_name[n] for n in RP1_JOINT_NAMES)]


def hand_values(target):
    if any(not 0 <= v <= 10000 for v in target.counts):
        raise ValueError("Hand command outside [0, 10000]")
    return [round(v) for v in target.counts]


def eligible(decision, index, now_ns):
    return bool(decision is not None and decision.allowed[index]
                and now_ns < min(decision.lease_ns, decision.deadlines_ns[index]))


class RosOutput:
    def __init__(self, config, stop):
        self.config, self.stop = config, stop
        self.ready = threading.Event()
        self.error = None
        self.sent = dict.fromkeys(CHANNELS, 0)
        self.measurements = dict.fromkeys(CHANNELS, (0, 0, None))
        self.node = self.context = None
        self.publishers = ()
        self.types = ()
        self.closed = False

    def start(self):
        if self.closed:
            raise RuntimeError("A closed ROS output cannot restart")
        if self.ready.is_set():
            return
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy
            from std_msgs.msg import Float32MultiArray, Int32MultiArray
            self.context = Context()
            rclpy.init(context=self.context)
            self.node = rclpy.create_node("rp_teleop_commands", context=self.context)
            def qos(depth):
                return QoSProfile(depth=depth, reliability=ReliabilityPolicy.RELIABLE,
                                  history=HistoryPolicy.KEEP_LAST, durability=DurabilityPolicy.VOLATILE)
            self.types = (Float32MultiArray, Int32MultiArray, Int32MultiArray)
            self.publishers = [self.node.create_publisher(t, self.config.ros_topics[c], qos(21 if c == "body" else 1))
                               for c, t in zip(CHANNELS, self.types)]
            self.ready.set()
        except BaseException as exc:
            self.error = exc
            self.close()
            raise

    def publish_once(self, decision):
        if self.closed or not self.ready.is_set():
            raise RuntimeError("ROS output is not running")
        try:
            for index, channel in enumerate(CHANNELS):
                if self.stop.is_set() or not eligible(decision, index, time.monotonic_ns()):
                    continue
                snapshot = decision.snapshot
                target = (snapshot.body, snapshot.left_hand, snapshot.right_hand)[index]
                message = self.types[index]()
                message.data = body_values(target) if index == 0 else hand_values(target)
                # Policy changes share this thread; STOP may arrive independently.
                if self.stop.is_set() or not eligible(decision, index, time.monotonic_ns()):
                    continue
                published_ns = time.monotonic_ns()
                self.publishers[index].publish(message)
                self.sent[channel] += 1
                self.measurements[channel] = (self.sent[channel], published_ns, decision.input_stamps[index])
        except BaseException as exc:
            self.error = exc
            raise

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.node is not None:
                self.node.destroy_node()
        finally:
            if self.context is not None and self.context.ok():
                self.context.shutdown()
