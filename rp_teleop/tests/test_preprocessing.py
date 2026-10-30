"""Raw dispatch, worker ownership and preview before a blocked solver."""

from dataclasses import replace
import multiprocessing as mp
import threading
import time
from types import SimpleNamespace

import pytest

from rp_teleop.contracts.frames import CHANNELS, PNFrame, PNJoints, TargetCandidate
from rp_teleop.live_config import LiveConfig
from rp_teleop.processors import body, pn_geometry
from rp_teleop.processors.human import prepare_pn, prepare_hand
from rp_teleop.runtime.buffers import Latest, SharedLatest
from rp_teleop.runtime import workers
from rp_teleop.sources import pnlink
from test_pnlink import body_world, hand_joints


def test_source_dispatches_body_before_copying_hands_and_does_no_fk(monkeypatch):
    boxes = {lane: SharedLatest(mp.get_context("spawn")) for lane in CHANNELS}
    order = []
    original = pnlink.capture_joints

    def capture(raw, lane):
        order.append(lane)
        if lane != "body":
            assert boxes["body"].get().valid
        return original(raw, lane)

    def forbidden(*args, **kwargs):
        raise AssertionError("source must not perform geometry")

    monkeypatch.setattr(pnlink, "capture_joints", capture)
    monkeypatch.setattr(pn_geometry, "body_world_poses", forbidden)
    monkeypatch.setattr(pn_geometry, "hand_geometry", forbidden)
    sample = {"generation": 1, "timestamp_ns": 1, "body": body_world(),
              "hands": {side: hand_joints(side) for side in ("left", "right")}}
    adapter = pnlink.PNAdapter(boxes)
    adapter.handle(sample, now_ns=10)
    assert order == list(CHANNELS)
    frames = {lane: box.get() for lane, box in boxes.items()}
    assert all(isinstance(frame, PNFrame) and frame.valid for frame in frames.values())
    assert len({frame.capture_epoch for frame in frames.values()}) == 1
    left = frames["left"].joints
    sample["hands"]["left"]["LeftHand"]["position"][:] = 999
    assert left.positions[left.names.index("LeftHand")] == (0., 0., 0.)
    assert boxes["left"].get() == frames["left"]
    # Returning to the same input must not refresh its age or sequence.
    sample["hands"]["left"]["LeftHand"]["position"][:] = 0
    adapter.handle(sample, now_ns=20)
    assert boxes["body"].get() == frames["body"]
    assert boxes["left"].get() == frames["left"]
    sample["hands"]["left"].pop("LeftHandIndex1")
    adapter.handle({**sample, "timestamp_ns": 2}, now_ns=30)
    assert not boxes["left"].get().valid
    assert boxes["left"].get().generation > frames["left"].generation
    assert boxes["body"].get().valid and boxes["right"].get().valid


@pytest.mark.parametrize("lane", CHANNELS)
@pytest.mark.parametrize("solve_fails", (False, True))
def test_each_worker_publishes_prepared_geometry_before_solving(monkeypatch, lane, solve_fails):
    config = replace(LiveConfig.load("configs/teleop/pn_demo.yaml"), performance_log=False)
    source, prepared, results, status = (Latest() for _ in range(4))
    raw = body_world() if lane == "body" else hand_joints(lane)
    frame = PNFrame(lane, 1, 1, time.monotonic_ns(), 1, pnlink.capture_joints(raw, lane))
    source.put(frame)
    stop = threading.Event()
    expected = prepare_pn(frame, config.pn["body"]) if lane == "body" else prepare_hand(frame, config.pn["hands"])

    def solving(value):
        assert prepared.get() == expected
        assert results.get() is None
        assert source.get() == frame  # Workers never rewrite the source envelope.
        stop.set()
        if solve_fails:
            raise ValueError("test solver failure")
        if lane == "body":
            return TargetCandidate(frame, time.monotonic_ns(), config.preview.stand)
        return (0.,) * 6

    if lane == "body":
        solver = SimpleNamespace(minimum_period_ns=0, process=solving)
        monkeypatch.setattr(body, "create_body_processor", lambda _: solver)
        workers.body_worker(config, source, prepared, results, stop, status)
    else:
        import rp_teleop.processors.hands as hands
        solver = SimpleNamespace(reset=lambda: None, solve=solving,
                                 mapping=SimpleNamespace(to_counts=lambda _: (0,) * 6))
        monkeypatch.setattr(hands, "RPHandRetargeter", lambda *args: solver)
        workers.hand_worker(config, lane, source, prepared, results, stop, status)
    assert status.get()[0] == "ready"
    assert prepared.get() == expected  # IK failure does not erase valid human geometry.
    assert (results.get().target is None) == solve_fails


def test_worker_preparation_error_clears_preview_and_yields_failed_candidate(monkeypatch):
    config = replace(LiveConfig.load("configs/teleop/pn_demo.yaml"), performance_log=False)
    source, prepared, results, status = (Latest() for _ in range(4))
    frame = PNFrame("body", 1, 1, time.monotonic_ns(), 1, PNJoints((), (), (), ()))
    source.put(frame)
    prepared.put("older preview")
    stop = SimpleNamespace(is_set=lambda: results.get() is not None)
    solver = SimpleNamespace(minimum_period_ns=0, process=lambda _: pytest.fail("IK must not run"))
    monkeypatch.setattr(body, "create_body_processor", lambda _: solver)
    workers.body_worker(config, source, prepared, results, stop, status)
    assert prepared.get() is None
    assert results.get().target is None and "missing" in results.get().error
