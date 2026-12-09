import json
import math
import sys
import types

import pytest

from roboparty_teleop.processors import RobotReference
from roboparty_teleop.sinks import (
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
        ({"body_position": [[0.0, 0.0, 0.8]]}, r"body_position must have shape \[2, 3\]"),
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


def test_ufo_controls_retain_edges_without_body_and_reject_cached_input(monkeypatch):
    from dataclasses import replace
    from roboparty_teleop.sources import SourceFrame
    from roboparty_teleop.sinks import ros2

    clock = [1_000_000_000]
    monkeypatch.setattr(ros2.time, "monotonic_ns", lambda: clock[0])
    sink = ros2.Ros2UFOLatentSink('/z', control_topic='/buttons', model='m', robot_xml='r', checkpoint_id='05')
    messages = []
    sink._controls = types.SimpleNamespace(publish=messages.append)
    sink._control_type = lambda: types.SimpleNamespace(layout=types.SimpleNamespace(dim=[]))
    sink._dimension_type = types.SimpleNamespace
    def frame(stamp, pressed):
        return SourceFrame(timestamp_ns=stamp, received_monotonic_ns=clock[0],
            component_timestamps={"controllers": stamp}, controllers={
                "left": {"primary_button": False, "secondary_button": False},
                "right": {"primary_button": False, "secondary_button": pressed}})
    sink.on_source_sample(frame(1, False))
    sink.on_source_sample(frame(2, True))
    sink.on_source_sample(frame(3, False))
    assert [m.data[1] for m in messages] == [0, 2, 0]
    clock[0] += 50_000_000
    sink.on_source_sample(frame(3, False))
    assert len(messages) == 3  # Re-reading SDK cache cannot extend the deadline.
    sink.on_source_sample(replace(frame(4, False), controllers={}))
    stale_frame = frame(5, True)
    clock[0] += 201_000_000
    sink.on_source_sample(stale_frame)
    assert len(messages) == 3


@pytest.fixture
def ufo_ros2_sink(monkeypatch):
    import time
    import numpy as np
    from roboparty_teleop.sinks import ros2
    from roboparty_teleop.processors import ufo_encoder

    class Message:
        def __init__(self):
            self.data = []
            self.layout = types.SimpleNamespace(dim=[], data_offset=0)
    class Encoder:
        def __init__(self, *args): self.calls = 0; self.last_stamp = None
        def encode(self, payload):
            self.calls += 1
            self.last_stamp = self.calls
            return np.ones(256, dtype=np.float32)
        def reset(self): self.calls = 0; self.last_stamp = None
    class Node:
        def __init__(self):
            self.sent = {}; self.destroyed = []; self.qos = {}; self.acks = []; self.acknowledged = True
        def create_publisher(self, msg, topic, qos):
            self.sent[topic] = []
            self.qos[topic] = qos
            return types.SimpleNamespace(publish=self.sent[topic].append, wait_for_all_acked=self.ack)
        def ack(self, duration):
            self.acks.append(duration.seconds)
            return self.acknowledged
        def destroy_publisher(self, publisher): self.destroyed.append(publisher)

    monkeypatch.setitem(sys.modules, 'rclpy', types.SimpleNamespace(ok=lambda: True))
    monkeypatch.setitem(sys.modules, 'rclpy.duration', types.SimpleNamespace(Duration=types.SimpleNamespace))
    monkeypatch.setitem(sys.modules, 'std_msgs.msg', types.SimpleNamespace(
        Float32MultiArray=Message, UInt64MultiArray=Message, MultiArrayDimension=types.SimpleNamespace))
    monkeypatch.setattr(ros2, 'resolve_ros2_qos', lambda qos: types.SimpleNamespace(depth=1))
    monkeypatch.setattr(ufo_encoder, 'UFOReferenceEncoder', Encoder)
    now = [1_000_000_000]
    monkeypatch.setattr(time, 'monotonic_ns', lambda: now[0])
    monkeypatch.setattr(time, 'time_ns', lambda: now[0]+100_000_000_000)
    node = Node()
    sink = ros2.Ros2UFOLatentSink('/z', control_topic='/buttons', model='m', robot_xml='r', checkpoint_id='05', node=node)
    return node, sink, now


def test_ufo_ros2_keeps_controls_live_when_reference_stops(ufo_ros2_sink):
    node, sink, now = ufo_ros2_sink
    with sink:
        assert node.qos['/buttons'] == 10  # rclpy's reliable KEEP_LAST depth shorthand.
        payload = {'metadata': {'input_observed_monotonic_ns': now[0]-20_000_000}}
        sink.publish(payload)
        z = node.sent['/z'][0]
        assert z.data == [1.]*256
        assert z.layout.dim[0].label == 'ufo/05/100980000000'
        frame = types.SimpleNamespace(received_monotonic_ns=now[0], timestamp_ns=1,
            component_timestamps={'controllers':1}, controllers={
                'right': {'primary': True, 'secondary': True},
                'left': {'primary': False, 'secondary': False}})
        sink.on_source_sample(frame)
        sink.on_source_sample(frame)  # A conflated repeat must not invent a second edge.
        assert node.sent['/buttons'][0].data == [101_000_000_000, 3]
        assert node.sent['/buttons'][0].layout.dim[0].label == 'ufo/05'
        now[0] += 300_000_000
        sink.publish(payload)
        assert len(node.sent['/z']) == 1 and sink.encoder.calls == 0
        frame.received_monotonic_ns = now[0]
        frame.component_timestamps['controllers'] = 2
        frame.controllers['right'] = {'primary': False, 'secondary': True}
        sink.on_source_sample(frame)
        assert node.sent['/buttons'][-1].data[1] == 2
        assert len(node.sent['/buttons']) == 2
        frame.component_timestamps['controllers'] = 3
        now[0] += 300_000_000
        sink.on_source_sample(frame)
        assert len(node.sent['/buttons']) == 2
    assert len(node.destroyed) == 2
    assert node.acks == [0.2]
    assert node.sent['/buttons'][-1].data == []
    assert vars(node.sent['/buttons'][-1].layout.dim[0]) == dict(label='ufo/05/stop', size=0, stride=0)
    sink.close()
    assert len(node.sent['/buttons']) == 3  # Repeated close is a no-op.


def test_ufo_owns_ros_shutdown_so_ctrl_c_can_publish_stop(ufo_ros2_sink, monkeypatch):
    node, sink, _ = ufo_ros2_sink
    initialized = []
    shutdown = []
    monkeypatch.setitem(sys.modules, 'rclpy', types.SimpleNamespace(
        ok=lambda: bool(initialized), init=lambda **kwargs: initialized.append(kwargs),
        create_node=lambda name: node, shutdown=lambda: shutdown.append(True)))
    monkeypatch.setitem(sys.modules, 'rclpy.signals', types.SimpleNamespace(
        SignalHandlerOptions=types.SimpleNamespace(NO='no_handlers')))
    sink.node = sink._external_node = None
    with sink:
        assert initialized == [{'signal_handler_options': 'no_handlers'}]
    assert node.sent['/buttons'][-1].data == []
    assert shutdown == [True]


@pytest.mark.parametrize('failure', ['publish', 'ack'])
def test_ufo_close_releases_resources_even_if_stop_notification_fails(ufo_ros2_sink, monkeypatch, failure):
    node, sink, now = ufo_ros2_sink
    sink.open()
    sink.publish({'metadata': {'input_observed_monotonic_ns': now[0]}})
    if failure == 'publish':
        def fail(message):
            raise RuntimeError('DDS unavailable')
        monkeypatch.setattr(sink._controls, 'publish', fail)
    else:
        node.acknowledged = False
    with pytest.raises((RuntimeError, TimeoutError)):
        sink.close()
    assert len(node.destroyed) == 2
    assert sink.encoder.last_stamp is None


def test_ufo_encoder_failure_sends_stop_after_b_ingress(ufo_ros2_sink, monkeypatch):
    import threading
    from roboparty_teleop.runtime import ReferenceSupervisor, SupervisedOutputWorker

    node, sink, now = ufo_ros2_sink
    closed = threading.Event()
    destroy = node.destroy_publisher
    def destroyed(publisher):
        destroy(publisher)
        if len(node.destroyed) == 2:
            closed.set()
    monkeypatch.setattr(node, 'destroy_publisher', destroyed)
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=100, stale_after_ms=200, stale_action='stop'),
        {'rp1_gmr': [sink]},
        lambda reference: {'metadata': {'input_observed_monotonic_ns': now[0]}},
        output_rate_hz=50,
    )
    worker.start()
    error = ValueError('encoder invalid output')
    def fail(payload):
        sink.on_source_sample(types.SimpleNamespace(
            received_monotonic_ns=now[0], timestamp_ns=1, component_timestamps={},
            controllers={'right': {'primary': False, 'secondary': True},
                         'left': {'primary': False, 'secondary': False}}))
        raise error
    monkeypatch.setattr(sink.encoder, 'encode', fail)
    try:
        worker.observe(RobotReference(sequence_id=1, source_timestamp_ns=1, processor='rp1_gmr'))
        assert closed.wait(1.0)
        assert worker.error is error
        assert node.sent['/buttons'][0].data[1] == 2
        assert node.sent['/buttons'][-1].data == []
        assert node.sent['/buttons'][-1].layout.dim[0].label == 'ufo/05/stop'
    finally:
        with pytest.raises(RuntimeError, match='output worker failed'):
            worker.stop()


@pytest.mark.parametrize('acknowledged', [True, False])
def test_ufo_stop_precedes_join_timeout_without_closing_encoder(ufo_ros2_sink, monkeypatch, acknowledged):
    import threading
    from roboparty_teleop.runtime import ReferenceSupervisor, SupervisedOutputWorker

    node, sink, now = ufo_ros2_sink
    node.acknowledged = acknowledged
    entered, release = threading.Event(), threading.Event()
    resets = []
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=100, stale_after_ms=200, stale_action='stop'),
        {'rp1_gmr': [sink]},
        lambda reference: {'metadata': {'input_observed_monotonic_ns': now[0]}}, output_rate_hz=50)
    worker.start()
    encode, reset = sink.encoder.encode, sink.encoder.reset
    def blocked(payload):
        entered.set()
        assert release.wait(2)
        return encode(payload)
    def record_reset():
        resets.append(True)
        reset()
    monkeypatch.setattr(sink.encoder, 'encode', blocked)
    monkeypatch.setattr(sink.encoder, 'reset', record_reset)
    try:
        worker.observe(RobotReference(sequence_id=1, source_timestamp_ns=1, processor='rp1_gmr'))
        assert entered.wait(1)
        with pytest.raises(TimeoutError, match='worker did not stop'):
            worker.stop(timeout_s=.01)
        assert [m.data for m in node.sent['/buttons']] == [[]]
        assert sink._controls is None
        assert sink.state is SinkState.OPEN
        assert len(node.destroyed) == 1 and not resets
        assert worker._thread.is_alive()
        assert (worker.error is None) == acknowledged
        sink.on_source_sample(types.SimpleNamespace(
            received_monotonic_ns=now[0], timestamp_ns=1, component_timestamps={},
            controllers={'right': {'primary': True, 'secondary': True},
                         'left': {'primary': False, 'secondary': False}}))
    finally:
        release.set()
        if acknowledged:
            worker.stop()
        else:
            with pytest.raises(RuntimeError, match='output worker failed'):
                worker.stop()
    assert [m.data for m in node.sent['/buttons']] == [[]]
    assert node.acks == [0.2]
    assert len(node.destroyed) == 2 and resets == [True]


def test_ufo_buttons_reach_consumer_while_encoder_is_blocked(ufo_ros2_sink, monkeypatch):
    import threading
    from roboparty_teleop.config import TeleopConfig
    from roboparty_teleop.runner import UnifiedTeleopRunner
    from roboparty_teleop.sources import SourceFrame

    node, sink, now = ufo_ros2_sink
    runner = UnifiedTeleopRunner(TeleopConfig(
        source_mode='callback', components=('body', 'controllers'), processors=('rp1_gmr',),
        processor_options={'rp1_gmr': {'robot_xml': '/tmp/unused.xml', 'ik_config': '/tmp/unused.json'}},
        outputs=({'type': 'ros2_ufo_latent', 'processor': 'rp1_gmr', 'topic': '/z',
                  'control_topic': '/buttons', 'model': 'm', 'robot_xml': 'r', 'checkpoint_id': '05'},),
        command_gate='always', supervision={'enabled': True, 'controller_stop': False,
            'output_rate_hz': 50, 'delayed_after_ms': 100, 'stale_after_ms': 200, 'stale_action': 'stop'}))
    runner._source_sinks = [sink]
    worker = runner._supervisor_worker
    worker.routes = {'rp1_gmr': [sink]}
    worker.encoder = lambda reference: {'metadata': {'input_observed_monotonic_ns': now[0]}}
    encoding, release, sampled = threading.Event(), threading.Event(), threading.Event()
    errors = []
    worker.start()
    encode = sink.encoder.encode
    def blocked(payload):
        encoding.set()
        assert release.wait(2)
        return encode(payload)
    monkeypatch.setattr(sink.encoder, 'encode', blocked)
    def ingress():
        try:
            # First a normal frame, then B. Neither callback may wait for encoding.
            for sequence, pressed in enumerate((False, True, False), 1):
                runner._buffer_supervised_callback_frame(SourceFrame(
                    timestamp_ns=sequence, received_monotonic_ns=now[0], controllers={
                        'right': {'primary': False, 'secondary': pressed},
                        'left': {'primary': False, 'secondary': False}}))
        except BaseException as exc:
            errors.append(exc)
        finally:
            sampled.set()
    thread = threading.Thread(target=ingress)
    try:
        worker.observe(RobotReference(sequence_id=1, source_timestamp_ns=1, processor='rp1_gmr'))
        assert encoding.wait(1)
        thread.start()
        assert sampled.wait(.3), 'SDK callback waited for the encoder'
        assert not errors
        assert [m.data[1] for m in node.sent['/buttons']] == [0, 2, 0]
        now[0] += 300_000_000
        assert not node.sent['/z']
    finally:
        release.set()
        if thread.ident is not None:
            thread.join(1)
        worker.stop()
    assert node.sent['/buttons'][-1].data == []


def test_ufo_shutdown_serializes_with_control_ingress(ufo_ros2_sink, monkeypatch):
    import threading
    node, sink, now = ufo_ros2_sink
    sink.open()
    publishing, release, closing = threading.Event(), threading.Event(), threading.Event()
    errors = []
    publish = sink._controls.publish
    def blocked(message):
        if message.data:
            publishing.set()
            assert release.wait(2)
        publish(message)
    monkeypatch.setattr(sink._controls, 'publish', blocked)
    frame = types.SimpleNamespace(received_monotonic_ns=now[0], timestamp_ns=1,
        component_timestamps={}, controllers={'right': {'primary': False, 'secondary': True},
                                             'left': {'primary': False, 'secondary': False}})
    def run(callback):
        try:
            callback()
        except BaseException as exc:
            errors.append(exc)
    def close():
        closing.set()
        sink.close()
    source = threading.Thread(target=lambda: run(lambda: sink.on_source_sample(frame)))
    closer = threading.Thread(target=lambda: run(close))
    source.start()
    try:
        assert publishing.wait(1)
        closer.start()
        assert closing.wait(1)
        assert not node.destroyed
    finally:
        release.set()
        source.join(1)
        if closer.ident is not None:
            closer.join(1)
    assert not errors
    assert not source.is_alive() and not closer.is_alive()
    frame.timestamp_ns = 2
    sink.on_source_sample(frame)
    assert [m.data for m in node.sent['/buttons']] == [[101_000_000_000, 2], []]
    assert len(node.destroyed) == 2
