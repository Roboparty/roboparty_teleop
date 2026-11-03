"""Offline replay boundaries: decoding, clocks, gaps, layouts and cache integrity."""

from fractions import Fraction
import json
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("rerun")
av = pytest.importorskip("av")
from mcap_ros2.writer import Writer

from rp_teleop.outputs.ros2 import RP1_JOINT_NAMES
from rp_teleop.recording.replay import (
    VideoDecoder, availability, build_replay, gap_series, joint_order, numeric_fields,
)


def packets():
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width = encoder.height = 64
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 30)
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency"}
    result = []
    for i in range(3):
        frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), 40 + i * 60, dtype=np.uint8), format="rgb24")
        frame.pts = i
        result.extend(encoder.encode(frame))
    result.extend(encoder.encode(None))
    return result


def make_session(tmp_path, unknown=False):
    session = tmp_path / "source"
    (session / "bag").mkdir(parents=True)
    start = 1_793_675_338_000_000_000
    stamps = [start, start + 33_333_333, start + 220_000_000]
    with (session / "bag/bag_0.mcap").open("wb") as stream:
        writer = Writer(stream)
        video = writer.register_msgdef("capture_recorder/msg/VideoPacket", "uint64 device_time_us\nint64 receipt_time_ns\nuint64 sequence\nbool keyframe\nuint8[] data\n")
        vector = writer.register_msgdef("capture_recorder/msg/VectorSample", "uint64 device_time_us\nint64 receipt_time_ns\nuint64 sequence\nfloat64 x\nfloat64 y\nfloat64 z\n")
        for i, (stamp, packet) in enumerate(zip(stamps, packets())):
            message = dict(device_time_us=i*33333, receipt_time_ns=stamp,
                           sequence=i if i < 2 else 4, keyframe=packet.is_keyframe, data=bytes(packet))
            writer.write_message("/ego/left/video", video, message, log_time=stamp, publish_time=stamp)
            writer.write_message("/unknown" if unknown else "/ego/accel", vector,
                                 dict(device_time_us=i*33333, receipt_time_ns=stamp, sequence=i,
                                      x=i+0.25, y=0.0, z=9.81), log_time=stamp, publish_time=stamp)
        writer.finish()
    (session / "session.json").write_text(json.dumps(dict(
        schema_version=6, session_id="synthetic", status="saved", task="test", ego_enabled=True,
        topics=["/ego/left/video", "/ego/right/video", "/ego/accel"],
        message_counts={"/ego/left/video": 3, "/ego/accel": 3})))
    return session, stamps


def test_joint_mapping_reorders_names_and_rejects_unknown():
    names = list(reversed(RP1_JOINT_NAMES))
    assert joint_order(names, "actual") == list(reversed(range(28)))
    msg = SimpleNamespace(name=names, position=list(range(28)), velocity=[], effort=[])
    values = numeric_fields("/joint_states", msg)
    assert values["body/left_hip_pitch/actual"] == 27
    assert "velocity/left_hip_pitch/actual" not in values
    with pytest.raises(ValueError, match="mapping"):
        joint_order(["unknown"] * 28, "actual")
    with pytest.raises(ValueError, match="35"):
        numeric_fields("/tracking/current_reference", SimpleNamespace(data=[0]*28))


def test_gaps_and_absent_sources_are_not_zero_filled():
    times, values = gap_series([10, 20, 200], [1, 2, 3], 50, 400)
    assert times == [10, 20, 70, 200, 250]
    assert np.isnan(values[2]) and np.isnan(values[-1])
    assert availability([10, 20, 200], 50, 0, 400) == ([0, 10, 70, 200, 250, 400], [0, 1, 0, 1, 0, 0])
    assert availability([], 50, 0, 400) == ([0, 400], [0, 0])
    assert availability([0], 50, 0, 10) == ([0, 10], [1, 1])


def test_video_keeps_exact_receive_timestamps():
    received = []
    decoder = VideoDecoder(lambda frame, stamp: received.append((stamp, frame.width, frame.height)))
    stamps = [1_793_675_338_000_000_001 + i*33_333_333 for i in range(3)]
    for packet, stamp in zip(packets(), stamps):
        decoder.push(SimpleNamespace(keyframe=packet.is_keyframe, data=bytes(packet)), stamp)
    decoder.finish()
    assert received == [(stamp, 64, 64) for stamp in stamps]


def test_video_rejects_missing_first_keyframe():
    decoder = VideoDecoder(lambda *_: None)
    with pytest.raises(ValueError, match="keyframe"):
        decoder.push(SimpleNamespace(keyframe=False, data=b""), 100)


def test_imu_unavailable_fields_are_not_valid_zeroes():
    vector = SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0)
    msg = SimpleNamespace(orientation=vector, orientation_covariance=[-1]+[0]*8,
                          angular_velocity=vector, angular_velocity_covariance=[0]*9,
                          linear_acceleration=vector, linear_acceleration_covariance=[0]*9)
    fields = numeric_fields("/imu", msg)
    assert np.isnan(fields["robot_imu/orientation/w"])
    assert fields["robot_imu/angular_velocity/x"] == 0


def test_real_mcap_export_report_and_cache(tmp_path):
    session, stamps = make_session(tmp_path)
    rrd, report = build_replay(session, tmp_path / "cache", preview_width=64)
    assert report["status"] == "complete" and rrd.stat().st_size > 0
    assert report["start_time_ns"] == stamps[0]
    assert report["message_count"] == 6
    assert report["videos"]["/ego/left/video"]["frames"] == 3
    assert report["topics"]["/ego/left/video"]["sequence_missing"] == 2
    assert report["topics"]["/ego/left/video"]["gaps_over_threshold"] == 1
    assert report["topics"]["/ego/right/video"]["count"] == 0
    assert any("Missing recorded topic: /ego/right/video" in w for w in report["warnings"])
    before = rrd.stat().st_mtime_ns
    build_replay(session, tmp_path / "cache", preview_width=64)
    assert rrd.stat().st_mtime_ns == before
    with pytest.raises(ValueError, match="different inputs/options"):
        build_replay(session, tmp_path / "cache", preview_width=128)
    # Same-size corruption must not be accepted as an intact cache.
    with rrd.open("r+b") as stream:
        stream.write(b"BAD!")
    with pytest.raises(ValueError, match="incomplete"):
        build_replay(session, tmp_path / "cache", preview_width=64)


def test_manifest_count_discrepancy_is_reported_not_used(tmp_path):
    session, _ = make_session(tmp_path)
    (session / "bag/metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n  message_count: 6\n  files:\n    - message_count: 12\n")
    _, report = build_replay(session, tmp_path / "cache", preview_width=64)
    assert report["message_count"] == 6
    assert any("metadata.yaml counts differ" in item for item in report["warnings"])


@pytest.mark.parametrize("contents", ["", "[", "[]", "rosbag2_bagfile_information:\n  files: wrong\n"])
def test_empty_or_invalid_manifest_keeps_valid_mcap_replay(tmp_path, contents):
    session, _ = make_session(tmp_path)
    (session / "bag/metadata.yaml").write_text(contents)
    _, report = build_replay(session, tmp_path / "cache", preview_width=64)
    assert report["status"] == "complete" and report["message_count"] == 6
    assert any("metadata.yaml" in warning and "MCAP summaries" in warning for warning in report["warnings"])


def test_unknown_topics_fail_without_silently_dropping_data(tmp_path):
    session, _ = make_session(tmp_path, unknown=True)
    with pytest.raises(ValueError, match="Unsupported topic"):
        build_replay(session, tmp_path / "cache")
    report = json.loads((tmp_path / "cache/report.json").read_text())
    assert report["status"] == "failed"
