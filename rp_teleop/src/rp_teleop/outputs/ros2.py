"""ROS command conversion and a leased, non-queued output worker."""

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
    def __init__(self, config, mailbox, stop):
        self.config, self.mailbox, self.stop = config, mailbox, stop
        self.ready = threading.Event()
        self.error = None
        self.sent = dict.fromkeys(CHANNELS, 0)
        self.measurements = dict.fromkeys(CHANNELS, (0, 0, None))
        self.thread = threading.Thread(target=self._run, name="rp-ros-output", daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        context = node = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy
            from std_msgs.msg import Float32MultiArray, Int32MultiArray
            context = Context()
            rclpy.init(context=context)
            node = rclpy.create_node("rp_teleop_commands", context=context)
            def qos(depth):
                return QoSProfile(depth=depth, reliability=ReliabilityPolicy.RELIABLE,
                                  history=HistoryPolicy.KEEP_LAST, durability=DurabilityPolicy.VOLATILE)
            types = (Float32MultiArray, Int32MultiArray, Int32MultiArray)
            publishers = [node.create_publisher(t, self.config.ros_topics[c], qos(21 if c == "body" else 1))
                          for c, t in zip(CHANNELS, types)]
            self.ready.set()
            period_ns = round(1e9 / self.config.output_hz)
            deadline_ns = time.monotonic_ns()
            while not self.stop.is_set():
                for index, channel in enumerate(CHANNELS):
                    decision = self.mailbox.get()
                    if self.stop.is_set() or not eligible(decision, index, time.monotonic_ns()):
                        continue
                    snapshot = decision.snapshot
                    target = (snapshot.body, snapshot.left_hand, snapshot.right_hand)[index]
                    message = types[index]()
                    message.data = body_values(target) if index == 0 else hand_values(target)
                    if (self.stop.is_set() or self.mailbox.get() is not decision
                            or not eligible(decision, index, time.monotonic_ns())):
                        continue
                    published_ns = time.monotonic_ns()
                    publishers[index].publish(message)
                    self.sent[channel] += 1
                    self.measurements[channel] = (self.sent[channel], published_ns, decision.input_stamps[index])
                deadline_ns += period_ns
                now_ns = time.monotonic_ns()
                # Skip missed slots instead of bursting old commands to catch up.
                if deadline_ns < now_ns:
                    deadline_ns += ((now_ns-deadline_ns+period_ns-1) // period_ns) * period_ns
                self.stop.wait(max(0, deadline_ns-time.monotonic_ns()) / 1e9)
        except BaseException as exc:
            self.error = exc
        finally:
            try:
                if node is not None:
                    node.destroy_node()
                if context is not None and context.ok():
                    context.shutdown()
            finally:
                self.ready.set()

    def close(self):
        if self.thread.ident is not None:
            self.thread.join(self.config.shutdown_timeout_s)
            if self.thread.is_alive():
                raise TimeoutError("ROS output did not stop; a DDS publish may be in flight")
