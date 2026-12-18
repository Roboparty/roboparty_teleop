import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

pytest.importorskip("mcap_ros2")
from mcap_ros2.writer import Writer

spec = importlib.util.spec_from_file_location(
    "smooth_recording", Path(__file__).parents[1] / "scripts/smooth_recording.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_filter_reduces_jitter_without_crossing_gap_or_overshoot():
    t = np.r_[np.arange(100) * 20_000_000, 5_000_000_000 + np.arange(100) * 20_000_000]
    x = np.r_[np.arange(100) % 2, 10 + np.arange(100) % 2][:, None]
    y = module.smooth(t, x)
    assert np.std(y[:100]) < np.std(x[:100]) / 10
    assert np.all((y[:100] >= 0) & (y[:100] <= 1))
    assert np.all((y[100:] >= 10) & (y[100:] <= 11))
    np.testing.assert_allclose(module.smooth(t, np.ones((200, 3))), 1)


@pytest.mark.parametrize("t,x", [([0, 0], [[0], [1]]), ([1, 0], [[0], [1]]),
                                  ([0, 1], [[0], [float('nan')]])])
def test_invalid_input_rejected(t, x):
    with pytest.raises(ValueError):
        module.smooth(t, x)


def test_session_rewrite_preserves_other_fields_and_source(tmp_path):
    source = tmp_path / "source"
    (source / "bag").mkdir(parents=True)
    definition = """std_msgs/MultiArrayLayout layout
float32[] data
================================================================================
MSG: std_msgs/MultiArrayLayout
std_msgs/MultiArrayDimension[] dim
uint32 data_offset
================================================================================
MSG: std_msgs/MultiArrayDimension
string label
uint32 size
uint32 stride
"""
    with (source / "bag/bag_0.mcap").open("wb") as f:
        writer = Writer(f)
        schema = writer.register_msgdef("std_msgs/msg/Float32MultiArray", definition)
        for i in range(30):
            msg = {"layout": {"dim": [{"label": "reference", "size": 35, "stride": 35}],
                              "data_offset": 0}, "data": list(range(19)) + [i % 2] * 16}
            for topic in (module.TOPIC, "/unchanged"):
                writer.write_message(topic, schema, msg, log_time=1_000_000_000 + i * 20_000_000,
                                     publish_time=900_000_000 + i * 20_000_000, sequence=i)
        writer.finish()
    (source / "session.json").write_text(json.dumps({"schema_version": 6, "status": "saved"}))
    (source / "bag/metadata.yaml").write_text(yaml.safe_dump({
        "rosbag2_bagfile_information": {"topics_with_message_count": [
            {"topic_metadata": {"name": t}, "message_count": 30}
            for t in (module.TOPIC, "/unchanged")]}}))
    before = module.sha256(source / "bag/bag_0.mcap")
    output = tmp_path / "smoothed"
    report = module.process(source, output)
    assert report["status"] == "complete"
    assert report["message_counts"] == {module.TOPIC: 30, "/unchanged": 30}
    assert module.sha256(source / "bag/bag_0.mcap") == before
    data = np.load(output / "comparison.npz")
    np.testing.assert_array_equal(data["reference_raw"][:, :19], data["reference_smoothed"][:, :19])
    assert np.max(np.abs(np.diff(data["reference_smoothed"][:, 19]))) < 0.1
    with pytest.raises(ValueError, match="new directory"):
        module.process(source, output)


@pytest.mark.parametrize("value", [True, False, float("inf"), float("nan"), 1e-323, 10**400])
def test_smooth_rejects_values_outside_representable_seconds(value):
    with pytest.raises((ValueError, OverflowError)):
        module.smooth([0, 20_000_000], np.array([[0.0], [1.0]]), value, value)


def test_smooth_accepts_large_finite_physical_time_window():
    values = np.array([[0.0], [1.0]])
    result = module.smooth([0, 20_000_000], values, 1e100, 1e100)
    assert result.shape == values.shape
    assert np.isfinite(result).all()


@pytest.mark.parametrize("sigma_ms", [5e-321, 1e-20, 0.001])
def test_smooth_tiny_window_keeps_each_sample(sigma_ms):
    values = np.array([[1.0], [2.0], [3.0]])
    result = module.smooth([0, 20_000_000, 40_000_000], values, sigma_ms, 100.0)
    np.testing.assert_array_equal(result, values)
