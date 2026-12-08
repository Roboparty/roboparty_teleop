from __future__ import annotations

from pathlib import Path
import threading
import time

import numpy as np
import pytest

from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.processors.pico_motion import CANONICAL_JOINT_ORDER, wxyz_to_xyzw
from roboparty_teleop.sources import XRobotPollingSource
from roboparty_teleop.tools.pico_npz import (
    RecordedPicoClip,
    estimate_framerate,
    load_raw_pico_clip,
    pico_clip_to_hhtools_arrays,
    save_hhtools_npz,
    save_raw_pico_clip,
)
from roboparty_teleop.tools.record_pico import (
    close_source,
    main,
    record_pico_body,
    resolve_output_paths,
    wait_before_record,
)


def _clip(frames: int = 5, *, name: str = "calib_stand") -> RecordedPicoClip:
    positions = np.zeros((frames, 24, 3), dtype=np.float64)
    quaternions = np.zeros((frames, 24, 4), dtype=np.float64)
    quaternions[..., 0] = 1.0
    for index in range(frames):
        positions[index, :, 0] = np.arange(24, dtype=np.float64)
        positions[index, 0, 2] = 0.9 + 0.001 * index
        positions[index, 16, 1] = 0.2
    timestamps = 1_000_000_000 + np.arange(frames, dtype=np.int64) * 20_000_000
    return RecordedPicoClip(
        name=name,
        positions=positions,
        quaternions_wxyz=quaternions,
        timestamps_ns=timestamps,
        poll_rate_hz=50.0,
        operator="tester",
    )


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += float(seconds)


class RecordingFakeSdk:
    def __init__(self, frames: int = 8) -> None:
        self.frames = frames
        self.frame = 0
        self._in_poll = False
        self.init_calls = 0
        self.close_calls = 0

    def init(self) -> None:
        self.init_calls += 1

    def close(self) -> None:
        self.close_calls += 1

    def is_body_data_available(self) -> bool:
        if self._in_poll:
            self.frame = min(self.frame + 1, self.frames - 1)
        self._in_poll = True
        return True

    def _timestamp(self) -> int:
        return 1_000_000_000 + self.frame * 20_000_000

    def get_body_timestamp_ns(self) -> int:
        return self._timestamp()

    def get_body_joints_pose(self) -> list[list[float]]:
        poses = []
        for joint in range(24):
            poses.append([0.01 * joint, 0.0, 0.9 + 0.001 * self.frame, 0.0, 0.0, 0.0, 1.0])
        return poses

    def get_body_joints_velocity(self) -> list[list[float]]:
        return [[0.0] * 6 for _ in range(24)]

    def get_body_joints_acceleration(self) -> list[list[float]]:
        return [[0.0] * 6 for _ in range(24)]

    def get_body_joints_timestamp(self) -> list[int]:
        return [self._timestamp()] * 24


def test_estimate_framerate_uses_median_positive_delta():
    timestamps = np.asarray([0, 20_000_000, 40_000_000, 40_000_000, 80_000_000], dtype=np.int64)
    assert estimate_framerate(timestamps) == pytest.approx(50.0)
    assert estimate_framerate([0]) == pytest.approx(50.0)


def test_pico_clip_to_hhtools_uses_upper_arm_and_xyzw(tmp_path: Path):
    clip = _clip()
    names, positions, quaternions, parents = pico_clip_to_hhtools_arrays(
        clip.positions, clip.quaternions_wxyz
    )
    assert names == CANONICAL_JOINT_ORDER
    assert positions.shape == (5, len(CANONICAL_JOINT_ORDER), 3)
    assert quaternions.shape == (5, len(CANONICAL_JOINT_ORDER), 4)
    np.testing.assert_allclose(positions[:, 0], clip.positions[:, 0])
    np.testing.assert_allclose(quaternions[0, 0], wxyz_to_xyzw(clip.quaternions_wxyz[0, 0]))
    left_shoulder = names.index("left_shoulder")
    pico_left_shoulder = BODY_JOINT_NAMES.index("Left_Shoulder")
    np.testing.assert_allclose(positions[:, left_shoulder], clip.positions[:, pico_left_shoulder])
    assert parents[0] == -1
    assert parents[names.index("chest")] == names.index("spine")
    assert "left_collar" not in names

    path = save_hhtools_npz(tmp_path / "calib_stand.npz", clip)
    with np.load(path, allow_pickle=False) as data:
        assert str(data["schema_version"].item()) == "1"
        assert str(data["source_format"].item()) == "pico_xrobot"
        assert str(data["up_axis"].item()) == "Z"
        assert data["positions"].shape == (5, 19, 3)
        assert data["quaternions"].dtype == np.float32
        assert tuple(str(name) for name in data["bone_names"].tolist()) == CANONICAL_JOINT_ORDER
        meta = str(data["meta_json"].item())
        assert "smpl" in meta


def test_raw_round_trip_preserves_pico_contract(tmp_path: Path):
    clip = _clip()
    raw_path = save_raw_pico_clip(tmp_path / "raw.npz", clip)
    loaded = load_raw_pico_clip(raw_path)
    assert loaded.name == clip.name
    assert loaded.operator == "tester"
    np.testing.assert_allclose(loaded.positions, clip.positions)
    np.testing.assert_allclose(loaded.quaternions_wxyz, clip.quaternions_wxyz)
    np.testing.assert_array_equal(loaded.timestamps_ns, clip.timestamps_ns)


def test_wait_before_record_counts_down_on_fake_clock():
    clock = FakeClock()
    wait_before_record(1.0, clock=clock)
    assert clock.t == pytest.approx(1.0)
    wait_before_record(0.0, clock=clock)
    assert clock.t == pytest.approx(1.0)


def test_record_pico_body_dedups_body_timestamps():
    sdk = RecordingFakeSdk(frames=6)
    source = XRobotPollingSource(sdk)
    source.start()
    clock = FakeClock()
    clip = record_pico_body(
        source,
        name="walk_001",
        rate_hz=50.0,
        duration_s=0.08,
        wait_timeout_s=1.0,
        clock=clock,
    )
    source.close()
    assert clip.frame_count >= 2
    assert np.all(np.diff(clip.timestamps_ns) > 0)
    assert clip.positions.shape[1:] == (24, 3)
    assert sdk.init_calls == 1
    assert sdk.close_calls == 1


def test_cli_from_raw_writes_hhtools_npz(tmp_path: Path):
    clip = _clip(name="calib_stand")
    raw_path = save_raw_pico_clip(tmp_path / "calib_stand.npz", clip)
    code = main(
        [
            "--from-raw",
            str(raw_path),
            "--out",
            str(tmp_path / "out.npz"),
            "--no-raw",
            "--operator",
            "alice",
        ],
        install_signals=False,
    )
    assert code == 0
    with np.load(tmp_path / "out.npz", allow_pickle=False) as data:
        assert str(data["name"].item()) == "calib_stand"
        assert data["positions"].shape == (5, 19, 3)
        assert "alice" in str(data["meta_json"].item())


def test_cli_records_with_injected_sdk(tmp_path: Path):
    sdk = RecordingFakeSdk(frames=10)
    code = main(
        [
            "--name",
            "calib_stand",
            "--delay",
            "0",
            "--duration",
            "0.06",
            "--wait-timeout",
            "1",
            "--out",
            str(tmp_path / "npz" / "calib_stand.npz"),
            "--raw",
            str(tmp_path / "raw" / "calib_stand.npz"),
        ],
        sdk=sdk,
        install_signals=False,
    )
    assert code == 0
    assert (tmp_path / "npz" / "calib_stand.npz").is_file()
    assert (tmp_path / "raw" / "calib_stand.npz").is_file()
    loaded = load_raw_pico_clip(tmp_path / "raw" / "calib_stand.npz")
    assert loaded.frame_count >= 2


def test_close_source_gives_up_when_sdk_blocks():
    class BlockingCloseSdk(RecordingFakeSdk):
        def close(self) -> None:
            threading.Event().wait()

    source = XRobotPollingSource(BlockingCloseSdk(frames=2))
    source.start()
    started = time.monotonic()
    assert close_source(source, timeout_s=0.2) is False
    assert time.monotonic() - started < 1.0


def test_cli_writes_files_even_if_sdk_close_blocks(tmp_path: Path):
    class BlockingCloseSdk(RecordingFakeSdk):
        def close(self) -> None:
            threading.Event().wait()

    code = main(
        [
            "--name",
            "calib_stand",
            "--delay",
            "0",
            "--duration",
            "0.06",
            "--wait-timeout",
            "1",
            "--out",
            str(tmp_path / "npz" / "calib_stand.npz"),
            "--raw",
            str(tmp_path / "raw" / "calib_stand.npz"),
        ],
        sdk=BlockingCloseSdk(frames=10),
        install_signals=False,
        close_timeout_s=0.2,
    )
    assert code == 0
    assert (tmp_path / "npz" / "calib_stand.npz").is_file()


def test_resolve_output_paths_defaults_under_data_pico(tmp_path: Path):
    hhtools, raw = resolve_output_paths(name="calib_stand", out=None, raw=None, no_raw=False, data_root=tmp_path)
    assert hhtools == tmp_path / "npz" / "calib_stand.npz"
    assert raw == tmp_path / "raw" / "calib_stand.npz"
    hhtools_only, raw_only = resolve_output_paths(
        name="calib_stand", out=None, raw=None, no_raw=True, data_root=tmp_path
    )
    assert raw_only is None
    assert hhtools_only.name == "calib_stand.npz"
