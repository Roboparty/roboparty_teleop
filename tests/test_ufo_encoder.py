import hashlib
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from roboparty_teleop.paths import DEFAULT_RP1_ROBOT_XML
from roboparty_teleop.processors.rp1_fk import RP1_24DOF_JOINT_NAMES, RP1_24DOF_BODY_NAMES
from roboparty_teleop.processors.ufo_encoder import UFOReferenceEncoder


@pytest.fixture
def encoder(tmp_path, monkeypatch):
    pytest.importorskip('mujoco')
    model = tmp_path / 'encoder.onnx'
    model.write_bytes(b'test graph')
    meta = {
        'onnx_sha256': hashlib.sha256(model.read_bytes()).hexdigest(), 'checkpoint_id': '05',
        'deployment': {'policy_joint_names': RP1_24DOF_JOINT_NAMES,
                       'default_joint_pos': {n: 0. for n in RP1_24DOF_JOINT_NAMES}},
        'reference_body_names': [n for n in RP1_24DOF_BODY_NAMES if 'toe' not in n],
        'root_height_obs': True,
        'reference_observation_scales': dict.fromkeys(
            ['max_local_self', 'dof_pos', 'dof_vel', 'projected_gravity', 'base_ang_vel'], 1.),
    }
    model.with_suffix('.meta.json').write_text(json.dumps(meta))
    class Session:
        def __init__(self, *args, **kwargs): self.feeds = []; self.z = np.ones((1,256), np.float32)
        def get_inputs(self): return [SimpleNamespace(name=n) for n in ['state','privileged_state']]
        def get_outputs(self): return [SimpleNamespace(name='z')]
        def run(self, names, feed): self.feeds.append(feed); return [self.z]
    monkeypatch.setitem(sys.modules, 'onnxruntime', SimpleNamespace(
        SessionOptions=SimpleNamespace, InferenceSession=Session))
    return UFOReferenceEncoder(model, DEFAULT_RP1_ROBOT_XML, '05'), model


def reference(stamp, **overrides):
    return {'source_timestamp_ns': stamp, 'root_position': [0,0,.8],
            'root_orientation': [1,0,0,0], 'joint_position': [0.]*24,
            'metadata': {'joint_names': RP1_24DOF_JOINT_NAMES}, **overrides}


def test_source_time_derivatives_and_gap_reset(encoder):
    enc, _ = encoder
    assert enc.encode(reference(1_000_000_000)) is None
    joints = [0.]*24; joints[0] = .02
    frame = reference(9_000_000_000, joint_position=joints, metadata={
        'joint_names': RP1_24DOF_JOINT_NAMES, 'body_timestamp_ns': 1_020_000_000})
    assert enc.encode(frame).shape == (256,)
    obs = enc.session.feeds[-1]
    assert obs['state'].shape == (1,54)
    assert obs['privileged_state'].shape == (1,373)
    assert obs['state'][0,24] == pytest.approx(1.)
    assert enc.encode(frame) is None
    assert enc.encode(reference(1_010_000_000)) is None
    assert len(enc.session.feeds) == 1
    assert enc.encode(reference(1_500_000_000)) is None
    enc.encode(reference(1_520_000_000, root_orientation=[-1,0,0,0]))
    np.testing.assert_array_equal(enc.session.feeds[-1]['state'][0,24:48], 0.)
    np.testing.assert_array_equal(enc.session.feeds[-1]['state'][0,51:], 0.)
    assert np.isfinite(enc.session.feeds[-1]['privileged_state']).all()


def test_bunched_source_timestamps_are_dropped_without_poisoning_velocity(encoder):
    enc, _ = encoder
    assert enc.encode(reference(1_000_000_000)) is None
    for delta in (0, 1, 50_000, 99_999):
        assert enc.encode(reference(1_000_000_000 + delta, joint_position=[1.]*24)) is None
    assert enc.last_stamp == 1_000_000_000
    assert not enc.session.feeds

    joints = [0.]*24; joints[0] = .02
    assert enc.encode(reference(1_020_000_000, joint_position=joints)).shape == (256,)
    assert enc.session.feeds[-1]['state'][0, 24] == pytest.approx(1.)


def test_reject_wrong_model_order_and_invalid_outputs(encoder):
    enc, path = encoder
    with pytest.raises(ValueError, match='checkpoint'):
        UFOReferenceEncoder(path, DEFAULT_RP1_ROBOT_XML, '06')
    with pytest.raises(ValueError, match='joint order'):
        enc.encode(reference(1, metadata={'joint_names': list(reversed(RP1_24DOF_JOINT_NAMES))}))
    with pytest.raises(ValueError, match='qpos'):
        enc.encode(reference(1, root_orientation=[0,0,0,0]))
    enc.encode(reference(1_000_000_000))
    enc.session.z[:] = np.nan
    with pytest.raises(ValueError, match='latent'):
        enc.encode(reference(1_020_000_000))
    assert enc.previous is None
    path.write_bytes(b'wrong graph')
    with pytest.raises(ValueError, match='metadata'):
        UFOReferenceEncoder(path, DEFAULT_RP1_ROBOT_XML, '05')


def test_ufo_pipeline_shares_float64_fk_without_changing_encoder_or_preview(encoder):
    from roboparty_teleop.config import TeleopConfig
    from roboparty_teleop.runner import build_processors
    from roboparty_teleop.processors.rp1_fk import MuJoCoFKReferenceBuilder

    enc, _ = encoder
    config = TeleopConfig(processors=('rp1_body',), processor_options={'rp1_body': {
        'robot_xml': str(DEFAULT_RP1_ROBOT_XML), 'ik_config': 'unused.json',
        'build_fk_reference': True}}, outputs=({'type': 'ros2_ufo_latent', 'processor': 'rp1_body'},))
    builder = build_processors(config)[0]._reference_builder
    preview = MuJoCoFKReferenceBuilder(DEFAULT_RP1_ROBOT_XML)
    frames = [reference(1_000_000_000), reference(1_020_000_000,
              joint_position=np.linspace(.01, .2, 24).tolist())]
    for frame in frames: enc.encode(frame)
    expected = enc.session.feeds[-1]
    enc.reset()
    enc.fk = lambda *args, **kwargs: pytest.fail('encoder repeated FK')
    for frame in frames:
        qpos = np.r_[frame['root_position'], frame['root_orientation'], frame['joint_position']]
        body = builder(qpos, None)
        assert body['body_position'].dtype == np.float64
        np.testing.assert_array_equal(body['metadata']['qpos'], qpos.astype(np.float32))
        original = preview(qpos.astype(np.float32))
        for name in ('body_position', 'body_orientation'):
            np.testing.assert_array_equal(body[name].astype(np.float32), original[name])
        enc.encode({**frame, **body, 'metadata': {**frame['metadata'], **body['metadata']}})
    for name in expected:
        np.testing.assert_array_equal(enc.session.feeds[-1][name], expected[name])


@pytest.mark.parametrize('corruption', ['nan', 'missing_body', 'duplicate_body', 'qpos', 'partial', 'quaternion'])
def test_reject_invalid_or_stale_shared_fk(encoder, corruption):
    enc, _ = encoder
    frame = reference(1_000_000_000)
    qpos = np.r_[frame['root_position'], frame['root_orientation'], frame['joint_position']].astype(np.float32)
    body = enc.fk(qpos, dtype=np.float64)
    frame.update(body)
    if corruption == 'nan': frame['body_position'][0, 0] = np.nan
    if corruption == 'missing_body': frame['metadata']['body_names'] = frame['metadata']['body_names'][1:]
    if corruption == 'duplicate_body': frame['metadata']['body_names'] = ('base_link',)*25
    if corruption == 'qpos': frame['metadata']['qpos'][-1] += .1
    if corruption == 'partial': del frame['body_orientation']
    if corruption == 'quaternion': frame['body_orientation'][0] = 0
    with pytest.raises(ValueError, match='FK reference'):
        enc.encode(frame)
    assert enc.last_stamp is None


@pytest.mark.parametrize('resumed_body_ns', [1_000_000_000, 100_040_000_000])
def test_ros_encoder_reseeds_after_supervisor_pause(encoder, monkeypatch, resumed_body_ns):
    import time
    from roboparty_teleop.sinks.ros2 import Ros2UFOLatentSink

    enc, path = encoder
    now = [1_000_000_000]
    monkeypatch.setattr(time, 'monotonic_ns', lambda: now[0])
    monkeypatch.setattr(time, 'time_ns', lambda: now[0] + 1_000_000_000_000)
    sink = Ros2UFOLatentSink('/z', control_topic='/buttons', model=path,
                            robot_xml=DEFAULT_RP1_ROBOT_XML, checkpoint_id='05')
    sink.encoder = enc
    sent = []
    sink._publisher = SimpleNamespace(publish=sent.append)
    sink._message_type = lambda: SimpleNamespace(layout=SimpleNamespace(dim=[]))
    sink._dimension_type = SimpleNamespace

    def publish(stamp):
        payload = reference(stamp)
        payload['metadata']['input_observed_monotonic_ns'] = now[0]
        sink._publish(payload)

    publish(100_000_000_000)
    now[0] += 20_000_000
    publish(100_020_000_000)
    assert len(sent) == 1
    now[0] += 20_000_000
    publish(100_010_000_000)  # Short reordering must not reset differentiation.
    assert enc.last_stamp == 100_020_000_000 and len(sent) == 1

    now[0] += 500_000_000  # Supervisor publishes nothing while paused.
    publish(resumed_body_ns)
    assert enc.last_stamp == resumed_body_ns
    assert len(sent) == 1  # First resumed frame seeds history, even if device time advanced.
    now[0] += 20_000_000
    publish(resumed_body_ns + 20_000_000)
    assert len(sent) == 2
    np.testing.assert_array_equal(enc.session.feeds[-1]['state'][0, 24:48], 0.)

    # A fast reconnect can keep host samples flowing while device time restarts.
    for i in range(1, 12):
        now[0] += 20_000_000
        publish(resumed_body_ns - 500_000_000 + i * 20_000_000)
        assert len(sent) == 2
    now[0] += 20_000_000
    publish(resumed_body_ns - 500_000_000 + 12 * 20_000_000)
    assert len(sent) == 3
