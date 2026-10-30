"""Golden results produced by the tuned original body and hand demos."""

import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from rp_teleop.contracts.frames import PNFrame
from rp_teleop.live_config import LiveConfig
from rp_teleop.outputs.ros2 import body_values
from rp_teleop.processors.human import prepare_pn
from rp_teleop.processors.pn_geometry import hand_geometry
from rp_teleop.sources.pnlink import capture_joints

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = json.loads((Path(__file__).parent / 'fixtures/pn_legacy_reference.json').read_text())


@pytest.fixture
def config():
    return LiveConfig.load(ROOT / 'configs/teleop/pnlink.yaml')


@pytest.fixture
def processor(config):
    pytest.importorskip('mujoco')
    pytest.importorskip('mink')
    from rp_teleop.processors.body import create_body_processor
    return create_body_processor(config)


def prepared(config, poses, sequence, now_ns, *, generation=1, source_ns=None):
    frame = PNFrame('body', sequence, generation, now_ns,
                    now_ns if source_ns is None else source_ns, capture_joints(poses, 'body'))
    return prepare_pn(frame)


def test_body_matches_old_demo_consecutive_outputs_and_fk(config, processor):
    sequence = 0
    for case in REFERENCE['body']:
        for step in case['steps']:
            sequence += 1
            now = 1_000_000_000 + round(step['source_time_s'] * 1e9)
            frame = prepared(config, case['poses'], sequence, now)
            candidate = processor.process(frame, now_ns=now)
            target = candidate.target
            expected = np.asarray(step['qpos']).copy()
            np.testing.assert_allclose(processor.solver.configuration.q, expected, atol=1e-7, rtol=0)
            expected[2] -= .04
            np.testing.assert_allclose(body_values(target), expected, atol=1e-7, rtol=0)
            for name, pose in case['targets'].items():
                np.testing.assert_allclose(processor.solver.last_targets[name][0], pose[0], atol=1e-12)
                np.testing.assert_allclose(processor.solver.last_targets[name][1], pose[1], atol=1e-12)
            assert processor.solver.last_stats['qp_solves'] == 1
            assert not processor.solver.last_stats['pre_ik_support_enabled']
            assert min(processor.solver.sole_min_height().values()) >= .002 - 1e-5
            # Candidate FK uses the exact post-offset qpos shown/published.
            for name, point in zip(candidate.robot_fk.names, candidate.robot_fk.positions):
                raw = processor.solver.data.body(name).xpos.copy()
                raw[2] -= .04
                np.testing.assert_allclose(point, raw, atol=1e-8)
    assert processor.minimum_period_ns == 20_000_000
    assert 'base_link' in candidate.scaled.names
    assert 'Hips' not in candidate.scaled.names
    assert config.preview.stand.root_position[2] != target.root_position[2]


@pytest.mark.parametrize('discontinuity', ('generation', 'timeout', 'source_clock'))
def test_body_discontinuities_restart_from_old_idle(config, processor, discontinuity):
    poses = REFERENCE['body'][0]['poses']
    first = processor.process(prepared(config, poses, 1, 1_000_000_000), now_ns=1_000_000_000)
    processor.process(prepared(config, poses, 2, 1_020_000_000), now_ns=1_020_000_000)
    now = 2_000_000_000 if discontinuity == 'timeout' else 1_040_000_000
    frame = prepared(config, poses, 3, now, generation=2 if discontinuity == 'generation' else 1,
                     source_ns=1 if discontinuity == 'source_clock' else now)
    recovered = processor.process(frame, now_ns=now)
    np.testing.assert_allclose(body_values(recovered.target), body_values(first.target), atol=1e-9, rtol=0)


def test_pn_dt_is_dispatch_interval_with_old_bounds(config, processor, monkeypatch):
    calls = []
    original = processor.solver.retarget

    def record(poses, **kwargs):
        calls.append(kwargs)
        # Exercise the actual solver; the cold first frame initializes its targets.
        return original(poses, **kwargs)

    monkeypatch.setattr(processor.solver, 'retarget', record)
    for seq, now in enumerate((1_000_000_000, 1_000_100_000, 1_150_000_000), 1):
        processor.process(prepared(config, REFERENCE['body'][0]['poses'], seq, now), now_ns=now)
    assert [item['dt'] for item in calls] == [.02, .001, .1]


@pytest.mark.parametrize('side', ('left', 'right'))
def test_native_hand_geometry_and_legacy_model_counts_match_hand_demo(config, side, tmp_path):
    pytest.importorskip('pinocchio')
    pytest.importorskip('nlopt')
    from rp_teleop.processors.hands import RPHandRetargeter
    # Keep the old golden sequence as a legacy-model regression. The new profile
    # intentionally changes FK and counts and is checked in test_hand_model.py.
    document = yaml.safe_load(config.hand_dexpilot_config.read_text())
    document.pop("hand_model_profile", None)
    for values in (document["left"], document["right"]):
        values["urdf_path"] = str((config.hand_dexpilot_config.parent / values["urdf_path"]).resolve())
    legacy_path = tmp_path / "legacy.yaml"
    legacy_path.write_text(yaml.safe_dump(document))
    solver = RPHandRetargeter(side, legacy_path)
    observed = []
    for case in REFERENCE['hands'][side]:
        values, skeleton = hand_geometry(capture_joints(case['joints'], side).pose_map(), side, config.pn['hands'])
        points = np.asarray(values).reshape(6, 3)
        np.testing.assert_allclose(points, case['points'], atol=1e-12)
        assert len(skeleton.names) == 25
        for step in case['steps']:
            angles = solver.solve(points)
            counts = solver.mapping.to_counts(angles)
            np.testing.assert_allclose(angles, step['angles'], atol=2e-5, rtol=0)
            np.testing.assert_allclose(counts, step['counts'], atol=1, rtol=0)
        observed.append(counts)
    # All six robot channels must respond across open/count/pinch/release.
    assert np.all(np.ptp(observed, axis=0) > 1000)
    solver.reset()
    first = REFERENCE['hands'][side][0]
    np.testing.assert_allclose(solver.mapping.to_counts(solver.solve(first['points'])),
                               first['steps'][0]['counts'], atol=1, rtol=0)
