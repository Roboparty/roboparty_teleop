"""Tests for the PN-Link recorder and the old/new PN retargeter A/B script."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from roboparty_teleop.paths import DEFAULT_PN_CALIBRATION
from roboparty_teleop.sources import PNJointRecord, PNLinkPollingSource

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = PROJECT_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_script_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ab = _load_script("compare_pn_retargeters")
recorder = _load_script("record_pnlink_jsonl")


def _write_clip(path: Path, frames: list[dict]) -> Path:
    path.write_text("".join(json.dumps(f) + "\n" for f in frames), encoding="utf-8")
    return path


def _replay_world(path: Path) -> list[dict]:
    source = PNLinkPollingSource(provider="jsonl", replay_path=path)
    source.start()
    frames = []
    while (frame := source.poll()) is not None:
        frames.append(frame.body)
    source.close()
    return frames


def test_synth_clip_replays_through_jsonl_source_with_fixed_bone_lengths(tmp_path):
    clip = _write_clip(tmp_path / "clip.jsonl", ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.5, 100.0))
    bodies = _replay_world(clip)
    assert len(bodies) == 50

    tpose = json.loads(DEFAULT_PN_CALIBRATION.read_text())["source_calibration"]["source_tpose_world"]
    for name, parent in ab.PN_PARENTS.items():
        if parent is None:
            continue
        expected = np.linalg.norm(np.subtract(tpose[name][0], tpose[parent][0]))
        for body in bodies:
            assert np.linalg.norm(body[name][0] - body[parent][0]) == pytest.approx(expected, abs=1e-6)
    # The clip really moves: the left hand travels.
    travel = np.linalg.norm(bodies[-1]["LeftHand"][0] - bodies[0]["LeftHand"][0])
    assert travel > 0.02


def test_new_side_replays_deterministically_and_compare_reports_zero(tmp_path):
    clip = _write_clip(tmp_path / "clip.jsonl", ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.8, 100.0))
    for name in ("a", "b"):
        summary = ab.run_side("new", clip, tmp_path / f"{name}.npz", None, None)
        assert summary == {"side": "new", "frames": 80, "failed": 0}

    report = ab.compare(tmp_path / "a.npz", tmp_path / "b.npz", warmup_s=0.5)
    assert report["warmup_frames"] == 50
    assert report["compared_frames"] == 30
    assert report["fk"]["position_max_mm"] == 0.0
    assert report["joints_deg"]["max"] == 0.0
    assert report["root"]["published_z_offset_difference_m"] == 0.0


def test_compare_rejects_runs_of_different_clips(tmp_path):
    short = _write_clip(tmp_path / "short.jsonl", ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.1, 100.0))
    longer = _write_clip(tmp_path / "long.jsonl", ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.2, 100.0))
    ab.run_side("new", short, tmp_path / "a.npz", None, None)
    ab.run_side("new", longer, tmp_path / "b.npz", None, None)
    with pytest.raises(ValueError, match="same clip"):
        ab.compare(tmp_path / "a.npz", tmp_path / "b.npz")


def test_new_side_uses_the_launch_config_root_height_offset(tmp_path):
    assert ab.new_publish_root_height_offset() == -0.02
    bare = tmp_path / "bare.yaml"
    bare.write_text("deploy:\n  enabled: true\n", encoding="utf-8")
    assert ab.new_publish_root_height_offset(bare) == 0.0


def test_world_pose_clips_skip_fk(tmp_path):
    tpose = json.loads(DEFAULT_PN_CALIBRATION.read_text())["source_calibration"]["source_tpose_world"]
    frames = [{"timestamp_ns": 1 + i * 10_000_000, "world_poses": tpose} for i in range(3)]
    clip = _write_clip(tmp_path / "world.jsonl", frames)
    assert ab.run_side("new", clip, tmp_path / "w.npz", None, None)["failed"] == 0


class _FakeSDKSource:
    def __init__(self, updates):
        self.updates = list(updates)

    def poll_local_joints(self):
        return self.updates.pop(0) if self.updates else None


def test_recorder_writes_replayable_local_joint_frames(tmp_path):
    clip = ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.03, 100.0)
    updates = [
        [PNJointRecord(r["name"], tuple(r["position"]), tuple(r["quaternion_wxyz"]), r["parent"])
         for r in frame["local_joints"]]
        for frame in clip
    ]
    source = _FakeSDKSource([updates[0], None, updates[1], updates[2]])
    now = iter(range(0, 10_000_000_000, 10_000_000))
    stream = io.StringIO()

    count = recorder.record(source, stream, seconds=0.2, clock=lambda: next(now), sleep=lambda _: None)

    assert count == 3
    path = tmp_path / "rec.jsonl"
    path.write_text(stream.getvalue(), encoding="utf-8")
    replayed = _replay_world(path)
    expected = _replay_world(_write_clip(tmp_path / "src.jsonl", clip))
    assert len(replayed) == 3
    for got, want in zip(replayed, expected):
        for name in ab.PN_PARENTS:
            np.testing.assert_allclose(got[name][0], want[name][0], atol=1e-12)
            np.testing.assert_allclose(got[name][1], want[name][1], atol=1e-12)


def test_poll_local_joints_requires_a_started_sdk_provider(tmp_path):
    source = PNLinkPollingSource(provider="sdk")
    with pytest.raises(RuntimeError, match="started"):
        source.poll_local_joints()
    clip = _write_clip(tmp_path / "c.jsonl", ab.synth_clip(DEFAULT_PN_CALIBRATION, 0.02, 100.0))
    replay = PNLinkPollingSource(provider="jsonl", replay_path=clip)
    replay.start()
    with pytest.raises(RuntimeError, match="provider='sdk'"):
        replay.poll_local_joints()
    replay.close()
