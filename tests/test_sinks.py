import json
import math
import sys
import types

import pytest

from unified_teleop.processors import RobotReference
from unified_teleop.sinks import (
    Ros2FloatArraySink,
    Ros2JointStateSink,
    Sim2RealMotionZmqSink,
    Sink,
    SinkError,
    SinkState,
    ZmqSink,
    build_sim2real_motion_payload,
)


class MemorySink(Sink):
    def __init__(self):
        super().__init__()
        self.items = []

    def _open(self):
        pass

    def _publish(self, payload):
        self.items.append(payload)


def test_sink_lifecycle_and_context_manager():
    sink = MemorySink()
    with sink as active:
        assert active is sink
        sink.publish("opaque-payload")
        assert sink.state is SinkState.OPEN
    assert sink.items == ["opaque-payload"]
    assert sink.state is SinkState.CLOSED
    with pytest.raises(SinkError):
        sink.publish({})


def test_zmq_sink_uses_lazy_dependency_and_encodes_payload():
    class FakeSocket:
        def __init__(self):
            self.connected = None
            self.sent = []
            self.closed = False

        def connect(self, endpoint):
            self.connected = endpoint

        def send(self, data):
            self.sent.append(data)

        def close(self, linger):
            self.closed = True

    class FakeContext:
        def __init__(self):
            self.socket_instance = FakeSocket()

        def socket(self, socket_type):
            return self.socket_instance

    context = FakeContext()
    sink = ZmqSink("tcp://example:1", topic="motion", context=context, socket_type=1)
    sink.open()
    sink.publish({"x": 1})
    assert context.socket_instance.connected == "tcp://example:1"
    assert context.socket_instance.sent == [b'motion {"x":1}']
    sink.close()
    assert context.socket_instance.closed


def _sim2real_reference(**overrides):
    values = {
        "sequence_id": 4,
        "source_timestamp_ns": 123,
        "processor": "rp1_gmr",
        "joint_position": [0.1, -0.2],
        "body_position": [[0.0, 0.0, 0.8], [0.1, 0.0, 0.9]],
        "body_orientation": [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
        "metadata": {
            "joint_names": ["joint_a", "joint_b"],
            "body_names": ["pelvis", "torso"],
            "pico_recv_time_ns": 150,
            "publish_t_ns": 175,
            "motion_first_frame": True,
        },
    }
    values.update(overrides)
    return RobotReference(**values)


def test_sim2real_motion_sink_uses_port_28701_and_plain_json_frame():
    class FakeSocket:
        def __init__(self): self.bound = None; self.sent = []
        def bind(self, endpoint): self.bound = endpoint
        def send(self, data): self.sent.append(data)
        def close(self, linger): pass
    class FakeContext:
        def __init__(self): self.instance = FakeSocket()
        def socket(self, socket_type): return self.instance

    context = FakeContext()
    sink = Sim2RealMotionZmqSink(context=context, socket_type=1)
    sink.open()
    sink.publish(_sim2real_reference())
    raw = context.instance.sent[0]
    assert context.instance.bound == "tcp://*:28701"
    assert raw.startswith(b"{")
    payload = json.loads(raw)
    assert payload == {
        "seq": 4,
        "publish_t_ns": 175,
        "smplx_t_ns": 123,
        "pico_recv_time_ns": 150,
        "motion_first_frame": True,
        "joint_names": ["joint_a", "joint_b"],
        "body_names": ["pelvis", "torso"],
        "joint_pos": [0.1, -0.2],
        "body_pos_w": [[0.0, 0.0, 0.8], [0.1, 0.0, 0.9]],
        "body_quat_w": [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
    }


def test_sim2real_motion_payload_reads_layout_and_timestamps_from_metadata():
    reference = _sim2real_reference(source_timestamp_ns=999)
    payload = build_sim2real_motion_payload(reference)
    assert payload["joint_names"] == ["joint_a", "joint_b"]
    assert payload["body_names"] == ["pelvis", "torso"]
    assert payload["smplx_t_ns"] == 999
    assert payload["pico_recv_time_ns"] == 150


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"body_position": None}, "MuJoCo FK is not implemented"),
        ({"body_orientation": None}, "MuJoCo FK is not implemented"),
        ({"joint_position": [0.1]}, "joint_position must contain exactly 2"),
        ({"body_position": [[0.0, 0.0, 0.8]]}, "body_position must have shape \[2, 3\]"),
        ({"body_orientation": [[1.0, 0.0, 0.0, math.nan], [1.0, 0.0, 0.0, 0.0]]}, "non-finite"),
    ],
)
def test_sim2real_motion_payload_rejects_missing_mismatched_or_nonfinite_data(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_sim2real_motion_payload(_sim2real_reference(**overrides))


def test_ros2_sink_maps_joint_state_without_importing_real_ros():
    class Message:
        def __init__(self):
            self.name = []
            self.position = []
            self.velocity = []
            self.effort = []

    class Publisher:
        def __init__(self):
            self.messages = []

        def publish(self, message):
            self.messages.append(message)

    class Node:
        def __init__(self):
            self.publisher = Publisher()
            self.destroyed = False

        def create_publisher(self, message_type, topic, qos):
            assert topic == "/joint_ref_states"
            return self.publisher

        def destroy_node(self):
            self.destroyed = True

    fake_rclpy = types.SimpleNamespace(ok=lambda: True)
    fake_sensor = types.ModuleType("sensor_msgs.msg")
    fake_sensor.JointState = Message
    old_rclpy = sys.modules.get("rclpy")
    old_sensor = sys.modules.get("sensor_msgs.msg")
    sys.modules["rclpy"] = fake_rclpy
    sys.modules["sensor_msgs.msg"] = fake_sensor
    try:
        node = Node()
        sink = Ros2JointStateSink("/joint_ref_states", node=node)
        sink.open()
        sink.publish({"joint_names": ["j0"], "position": [0.2], "effort": [0.0]})
        message = node.publisher.messages[0]
        assert message.name == ["j0"]
        assert message.position == [0.2]
        assert message.effort == [0.0]
        sink.close()
        assert not node.destroyed
    finally:
        if old_rclpy is None:
            sys.modules.pop("rclpy", None)
        else:
            sys.modules["rclpy"] = old_rclpy
        if old_sensor is None:
            sys.modules.pop("sensor_msgs.msg", None)
        else:
            sys.modules["sensor_msgs.msg"] = old_sensor


def test_rp1_float_array_sink_publishes_exactly_31_values():
    class Message:
        def __init__(self): self.data = []
    class Publisher:
        def __init__(self): self.messages = []
        def publish(self, message): self.messages.append(message)
    class Node:
        def __init__(self): self.publisher = Publisher()
        def create_publisher(self, message_type, topic, qos): return self.publisher
    fake_rclpy = types.SimpleNamespace(ok=lambda: True)
    fake_std = types.ModuleType("std_msgs.msg"); fake_std.Float32MultiArray = Message
    old_rclpy, old_std = sys.modules.get("rclpy"), sys.modules.get("std_msgs.msg")
    sys.modules["rclpy"], sys.modules["std_msgs.msg"] = fake_rclpy, fake_std
    try:
        node = Node(); sink = Ros2FloatArraySink("/tracking/current_reference", node=node)
        sink.open(); sink.publish({"root_position": [0]*3, "root_orientation": [1,0,0,0], "joint_position": [0]*24})
        assert len(node.publisher.messages[0].data) == 31
    finally:
        if old_rclpy is None: sys.modules.pop("rclpy", None)
        else: sys.modules["rclpy"] = old_rclpy
        if old_std is None: sys.modules.pop("std_msgs.msg", None)
        else: sys.modules["std_msgs.msg"] = old_std


def test_ros2_sink_resolves_reliable_history_21_qos():
    captured = {}

    class Publisher:
        def publish(self, message):
            del message

    class Node:
        def create_publisher(self, message_type, topic, qos):
            captured["qos"] = qos
            return Publisher()

    class QoSProfile:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class Policy:
        KEEP_LAST = "keep_last"
        RELIABLE = "reliable"
        VOLATILE = "volatile"

    fake_rclpy = types.SimpleNamespace(ok=lambda: True)
    fake_std = types.ModuleType("std_msgs.msg")
    fake_std.Float32MultiArray = type("Message", (), {"__init__": lambda self: setattr(self, "data", [])})
    fake_qos = types.ModuleType("rclpy.qos")
    fake_qos.DurabilityPolicy = Policy
    fake_qos.HistoryPolicy = Policy
    fake_qos.ReliabilityPolicy = Policy
    fake_qos.QoSProfile = QoSProfile
    old_rclpy = sys.modules.get("rclpy")
    old_qos = sys.modules.get("rclpy.qos")
    old_std = sys.modules.get("std_msgs.msg")
    sys.modules["rclpy"] = fake_rclpy
    sys.modules["rclpy.qos"] = fake_qos
    sys.modules["std_msgs.msg"] = fake_std
    try:
        node = Node()
        sink = Ros2FloatArraySink(
            "/tracking/current_reference",
            node=node,
            qos="reliable_history_21",
        )
        sink.open()
        assert captured["qos"].kwargs == {
            "history": "keep_last",
            "depth": 21,
            "reliability": "reliable",
            "durability": "volatile",
        }
    finally:
        if old_rclpy is None:
            sys.modules.pop("rclpy", None)
        else:
            sys.modules["rclpy"] = old_rclpy
        if old_qos is None:
            sys.modules.pop("rclpy.qos", None)
        else:
            sys.modules["rclpy.qos"] = old_qos
        if old_std is None:
            sys.modules.pop("std_msgs.msg", None)
        else:
            sys.modules["std_msgs.msg"] = old_std


def test_reference_control_channel_retains_edges_without_body_and_rejects_cached_input(monkeypatch):
    from dataclasses import replace
    from unified_teleop.sources import SourceFrame
    from unified_teleop.sinks import sim2real

    clock = [1_000_000_000]
    monkeypatch.setattr(sim2real.time, "monotonic_ns", lambda: clock[0])
    sink = Sim2RealMotionZmqSink(control_endpoint="tcp://127.0.0.1:28703")
    messages = []
    sink.controls.publish = messages.append
    def frame(stamp, pressed):
        return SourceFrame(timestamp_ns=stamp, received_monotonic_ns=clock[0],
            component_timestamps={"controllers": stamp}, controllers={
                "left": {"primary_button": False, "secondary_button": False},
                "right": {"primary_button": False, "secondary_button": pressed}})
    sink.on_source_sample(frame(1, False))
    sink.on_source_sample(frame(2, True))
    sink.on_source_sample(frame(3, False))
    sink.tick()
    assert [m["controller_buttons"]["right_key_two"] for m in messages] == [False, True, False]
    clock[0] += 50_000_000
    sink.on_source_sample(frame(3, False))
    sink.tick()
    assert len(messages) == 3  # Re-reading SDK cache cannot extend the deadline.
    sink.on_source_sample(replace(frame(4, False), controllers={}))
    sink.on_source_sample(frame(5, True))
    clock[0] += 201_000_000
    sink.tick()
    assert len(messages) == 3


def test_reference_source_age_survives_republication(monkeypatch):
    from unified_teleop.sinks import sim2real
    reference = _sim2real_reference()
    reference.metadata["input_observed_monotonic_ns"] = 1_000_000_000
    sink = Sim2RealMotionZmqSink(control_endpoint="tcp://127.0.0.1:28703")
    monkeypatch.setattr(sim2real.time, "monotonic_ns", lambda: 1_075_000_000)
    assert json.loads(sink._encode_reference(reference))["source_age_ms"] == 75
    monkeypatch.setattr(sim2real.time, "monotonic_ns", lambda: 1_201_000_000)
    assert json.loads(sink._encode_reference(reference))["source_age_ms"] == 201
    del reference.metadata["input_observed_monotonic_ns"]
    with pytest.raises(ValueError, match="input_observed"):
        sink._encode_reference(reference)
