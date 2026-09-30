"""Dataset semantics: causality, missing observations, and source field identity."""
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.datasets.ros_to_lerobot import (
    Sample, TOPICS, all_features, complete_specs, feature, frames,
    joint_values, select_sample,
)


def test_alignment_never_uses_future_and_expires_old_samples():
    assert select_sample([100, 200], 99, 50) == (None, -1, False)
    assert select_sample([100, 200], 150, 50) == (0, 50, True)
    assert select_sample([100, 200], 199, 50) == (0, 99, False)
    assert select_sample([100, 100, 200], 100, 50) == (1, 0, True)


def test_joint_order_and_empty_fields_are_not_fabricated():
    msg = SimpleNamespace(name=['b', 'a'], position=[2., 1.], velocity=[], effort=[])
    result = joint_values(msg, ['a', 'b'])
    np.testing.assert_array_equal(result['position'], [1., 2.])
    assert result['velocity'] is None and result['effort'] is None
    with pytest.raises(ValueError, match='names'):
        joint_values(msg, ['a', 'c'])
    msg.velocity = [1.]
    with pytest.raises(ValueError, match='length'):
        joint_values(msg, ['a', 'b'])


def test_all_topics_are_observations_even_when_hands_absent():
    specs = {'observation.' + alias + '.data': feature('float32', 2)
             for topic, (alias, _) in TOPICS.items() if '/dexhand_' not in topic}
    specs = complete_specs(specs, 6)
    assert specs['observation.dexhand_right_cmd.data']['shape'] == (6,)
    assert all(key.startswith('observation.') for key in all_features(specs))
    with pytest.raises(ValueError, match='absent topic'):
        complete_specs({}, 6)


def test_missing_stale_and_imu_unavailable_are_distinct():
    samples = {t: [] for t in TOPICS}
    samples['/imu'] = [Sample(1_000_000_000, 990_000_000, 980_000_000, {
        'orientation': np.array([0., 0., 0., 1.]),
        'orientation_covariance': np.array([-1.] + [0.] * 8),
    })]
    samples['/dexhand_left/cmd'] = [Sample(1_150_000_000, 1_140_000_000, -1, {'data': np.array([8000], dtype=np.int32)})]
    specs = {
        'observation.imu.orientation': feature('float64', 4),
        'observation.imu.orientation_covariance': feature('float64', 9),
        'observation.dexhand_left_cmd.data': feature('int32', 1),
        'observation.dexhand_right_cmd.data': feature('int32', 1),
    }
    result = list(frames(samples, specs, fps=10, max_age_ms=100, hand_max_age_ms=250))
    assert len(result) == 3  # Last grid point includes the late command.
    first, middle, last = result
    assert first['observation.imu.fresh'][0]
    assert not first['observation.imu.orientation.valid'][0]  # IMU sentinel.
    assert not first['observation.dexhand_left_cmd.present'][0]
    assert not middle['observation.dexhand_left_cmd.present'][0]  # No future leakage.
    assert last['observation.dexhand_left_cmd.data.valid'][0]
    assert last['observation.dexhand_left_cmd.data'][0] == 8000
    assert last['observation.imu.present'][0] and not last['observation.imu.fresh'][0]
    for frame in result:
        assert not frame['observation.dexhand_right_cmd.data.valid'][0]
        assert frame['observation.dexhand_right_cmd.log_time_ns'][0] == -1
        assert frame['observation.dexhand_right_cmd.data'][0] == 0


def test_official_writer_two_episodes_with_camera_masks(tmp_path):
    pytest.importorskip('lerobot.datasets')
    from lerobot.datasets import LeRobotDataset
    from lerobot.configs.video import RGBEncoderConfig

    specs = {'observation.images.ego_left': {
        'dtype': 'video', 'shape': (16, 16, 3), 'names': ['height', 'width', 'channels'],
    }}
    features = all_features(specs)
    assert 'observation.cameras.ego_left.valid' in features
    assert all('image' not in k for k, v in features.items() if v['dtype'] != 'video')
    output = tmp_path / 'dataset'
    dataset = LeRobotDataset.create(
        'local/test_observations', root=output, fps=10, features=features,
        video_backend='pyav', rgb_encoder=RGBEncoderConfig(vcodec='h264'),
        encoder_threads=1,
    )
    try:
        for _ in range(2):
            for _ in range(2):
                frame = {k: np.zeros(v['shape'], dtype='uint8' if v['dtype'] == 'video' else v['dtype'])
                         for k, v in features.items() if k.startswith('observation.')}
                dataset.add_frame({**frame, 'task': 'test'})
            dataset.save_episode(parallel_encoding=False)
    finally:
        dataset.finalize()
    reader = LeRobotDataset('local/test_observations', root=output, video_backend='pyav')
    assert reader.num_episodes == 2 and len(reader) == 4
    assert reader[3]['observation.images.ego_left'].shape == (3, 16, 16)
    assert not reader[3]['observation.cameras.ego_left.valid'].item()
