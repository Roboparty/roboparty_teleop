from dataclasses import replace
import multiprocessing as mp
from types import SimpleNamespace

import numpy as np
import pytest

from rp_teleop.contracts.frames import CHANNELS, PN_BODY_NAMES, PNFrame, SourceFrame
from rp_teleop.live_config import LiveConfig
from rp_teleop.processors.human import prepare_pn, prepare_hand, attach_hand
from rp_teleop.runtime.buffers import SharedLatest
from rp_teleop.runtime.policy import RuntimePolicy
from rp_teleop.sources.pnlink import PNAdapter, PNLinkProvider, capture_joints
from rp_teleop.processors.pn_geometry import hand_geometry, native_pose_to_canonical


CONFIG = "configs/teleop/pn_demo.yaml"


@pytest.fixture
def calibration_provider(monkeypatch):
    from rp_teleop.sources import pnlink

    clock = [100.]
    queued, polled, closed = [], [], []
    app = SimpleNamespace(set_settings=lambda _: None, open=lambda: (True, "NoError"),
                          queue_command=queued.append, poll_next_event=lambda: polled.append(clock[0]) or [],
                          close=lambda: closed.append(True))
    settings = SimpleNamespace(**{name: lambda *args: None for name in (
        "set_bvh_data", "set_bvh_transformation", "set_bvh_rotation", "SetSettingsUDPEx", "SetSettingsUDPServer")})
    sdk = SimpleNamespace(MCPApplication=lambda: app, MCPSettings=lambda: settings,
                          MCPBvhData=SimpleNamespace(Binary=1), MCPBvhDisplacement=SimpleNamespace(Enable=1),
                          MCPBvhRotation=SimpleNamespace(YXZ=1),
                          EMCPCommand=SimpleNamespace(CommandCalibrateMotion="calibrate", CommandStopCapture="stop",
                                                      CommandStartCapture="start"))
    monkeypatch.setattr(pnlink, "importlib", SimpleNamespace(import_module=lambda _: sdk))
    monkeypatch.setattr(pnlink, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    provider = PNLinkProvider({"network": {"local_ip": "127.0.0.1", "local_port": 0},
                               "calibration_delay_s": 10, "auto_start_capture": False})
    yield provider, clock, queued, polled, closed
    provider.close()


@pytest.mark.parametrize("code,message,capturing", (
    (0, "", True), (7, "Capture is Running", True), (1, "Device unavailable", False),
))
def test_default_auto_capture_waits_for_result_and_preserves_manual_stop(calibration_provider, code, message, capturing):
    _, clock, queued, _, _ = calibration_provider
    assert LiveConfig.load("configs/teleop/pnlink.yaml").pn["auto_start_capture"] is True
    provider = PNLinkProvider({"network": {"local_ip": "127.0.0.1", "local_port": 0}})
    destroyed = []
    result = {"code": code, "message": message}
    provider.sdk.MCPReplay = SimpleNamespace(MCPReplay_Running=1, MCPReplay_Result=2)
    provider.sdk.MCPCommand = lambda: SimpleNamespace(
        get_result_code=lambda _: result["code"], get_result_message=lambda _: result["message"],
        destroy_command=destroyed.append)
    reply = SimpleNamespace(_commandHandle=42, _replay=2)
    try:
        assert queued == ["start"] and provider.pending == "n"
        assert not provider.capturing
        assert not provider.command("c")
        provider.poll()
        provider.poll()
        assert queued == ["start"]
        provider._reply(reply)
        assert provider.capturing is capturing and provider.pending is None
        if capturing:
            assert provider.command("f")
            result["code"] = 0
            provider._reply(reply)
            assert not provider.capturing
        clock[0] += 10
        provider.poll()
        assert queued == (["start", "stop"] if capturing else ["start"])
        assert provider.command("n")
        assert queued[-1] == "start"
    finally:
        provider.close()


def test_manual_capture_setting_does_not_queue_on_open(calibration_provider):
    provider, _, queued, _, _ = calibration_provider
    provider.poll()
    assert queued == [] and provider.pending is None
    assert provider.command("n")
    assert queued == ["start"]


@pytest.mark.parametrize("value", ("true", 1, None))
def test_invalid_auto_capture_rejected_before_sdk_open(value):
    with pytest.raises(ValueError, match="auto_start_capture"):
        PNLinkProvider({"auto_start_capture": value})


def test_calibration_preparation_waits_ten_seconds_without_blocking(calibration_provider, capsys):
    provider, clock, queued, polled, _ = calibration_provider
    assert LiveConfig.load("configs/teleop/pnlink.yaml").pn["calibration_delay_s"] == 10
    assert not provider.command("c")  # Capture must be running first.
    provider.capturing = True
    assert provider.command("c")
    assert provider.pending == "c" and provider.generation == 1
    assert queued == []
    for now in (100., 105., 109.999):
        clock[0] = now
        provider.poll()
        assert queued == []
    assert len(polled) == 3
    assert not provider.command("c")  # Repeated presses do not extend the deadline.
    clock[0] = 110.
    provider.poll()
    provider.poll()
    assert queued == ["calibrate"]
    assert provider._command_started == 110.
    assert provider.generation == 1
    output = capsys.readouterr().out
    assert "calibration starts in 10s" in output and "calibration starts in 1s" in output


def test_calibration_countdown_closes_without_dispatch(calibration_provider):
    provider, clock, queued, _, closed = calibration_provider
    provider.capturing = True
    assert provider.command("c")
    clock[0] = 105.
    provider.close()
    clock[0] = 115.
    provider.poll()
    assert closed and queued == []


def test_zero_calibration_delay_dispatches_immediately(calibration_provider):
    provider, _, queued, _, _ = calibration_provider
    provider.capturing = True
    provider.calibration_delay_s = 0
    assert provider.command("c")
    assert queued == ["calibrate"]


@pytest.mark.parametrize("delay", (-1, 121, float("nan"), float("inf")))
def test_invalid_calibration_delay_rejected_before_sdk_open(delay):
    with pytest.raises(ValueError, match="calibration_delay_s"):
        PNLinkProvider({"calibration_delay_s": delay})


@pytest.fixture
def calibration_replies(calibration_provider):
    provider, clock, _, _, _ = calibration_provider
    state = SimpleNamespace(step=0, name="T-Pose", value=0, code=0,
                            message="", progress_error=None, destroyed=[])

    def current_pose():
        if state.progress_error:
            raise RuntimeError(state.progress_error)
        return state.step, state.name

    def countdown():
        assert state.step == 1
        return state.value, state.name

    def progress_value():
        assert state.step == 2
        return state.value, state.name

    progress = SimpleNamespace(get_step_current_pose=current_pose,
                               get_countdown_current_pose=countdown,
                               get_progress_current_pose=progress_value)
    provider.sdk.MCPCommand = lambda: SimpleNamespace(
        get_progress=lambda _: progress, get_result_code=lambda _: state.code,
        get_result_message=lambda _: state.message, destroy_command=state.destroyed.append)
    provider.sdk.MCPCalibrateMotionProgress = lambda value: value
    provider.sdk.MCPCalibrateMotionProgressStep = SimpleNamespace(
        CalibrateMotionProgressStep_Prepare=0, CalibrateMotionProgressStep_Countdown=1,
        CalibrateMotionProgressStep_Progress=2)
    provider.sdk.MCPReplay = SimpleNamespace(MCPReplay_Response=0, MCPReplay_Running=1, MCPReplay_Result=2)

    def reply(kind):
        provider._reply(SimpleNamespace(_commandHandle=42, _replay=getattr(provider.sdk.MCPReplay, kind)))

    provider.capturing = True
    provider.command("c")
    clock[0] = 110.
    provider.poll()
    return provider, clock, state, reply


def test_calibration_logs_device_stages_and_waits_for_final_result(calibration_replies, capsys):
    provider, clock, state, reply = calibration_replies
    capsys.readouterr()
    reply("MCPReplay_Response")
    reply("MCPReplay_Running")
    reply("MCPReplay_Running")
    state.step, state.value = 1, 3
    reply("MCPReplay_Running")
    state.value = 2
    reply("MCPReplay_Running")
    state.step, state.value = 2, 50
    reply("MCPReplay_Running")
    state.value = 100
    clock[0] = 117.
    reply("MCPReplay_Running")
    output = capsys.readouterr().out
    assert output.count("T-Pose: preparing") == 1
    assert "T-Pose: countdown 3" in output
    assert "T-Pose: countdown 2" in output
    assert "T-Pose: 50%" in output and "T-Pose: 100%" in output
    assert "waiting for calibration completion" in output and "calibration complete;" not in output
    assert provider.pending == "c" and state.destroyed == []
    state.name, state.step = "A-Pose", 0
    reply("MCPReplay_Running")
    assert "A-Pose: preparing" in capsys.readouterr().out
    assert provider.pending == "c"
    reply("MCPReplay_Result")
    output = capsys.readouterr().out
    assert "calibration complete;" in output
    assert "press A to follow" in output
    assert provider.pending is None and state.destroyed == [42]
    clock[0] = 130.
    provider.poll()
    assert capsys.readouterr().out == ""


def test_calibration_failure_logs_device_error_and_allows_retry(calibration_replies, capsys):
    provider, _, state, reply = calibration_replies
    state.code, state.message = 7, "Calibration pose rejected"
    reply("MCPReplay_Result")
    output = capsys.readouterr().out
    assert "calibration failed: Calibration pose rejected (code=7)" in output
    assert "calibration complete;" not in output and "press A to follow" not in output
    assert provider.pending is None and state.destroyed == [42]
    assert provider.command("c")


def test_calibration_unavailable_progress_does_not_drop_result(calibration_replies, capsys):
    provider, _, state, reply = calibration_replies
    state.progress_error = "NoMessage"
    reply("MCPReplay_Running")
    reply("MCPReplay_Running")
    assert capsys.readouterr().out.count("progress unavailable: NoMessage") == 1
    assert provider.pending == "c"
    reply("MCPReplay_Result")
    assert "calibration complete;" in capsys.readouterr().out
    assert provider.pending is None


def body_world():
    return {name: dict(position=[0.0, 0.0, 1.0 + index * 0.01], wxyz=[1.0, 0.0, 0.0, 0.0], parent=None)
            for index, name in enumerate(PN_BODY_NAMES)}


def hand_joints(side="left"):
    prefix = side.capitalize()
    root = prefix + "Hand"
    result = {root: dict(parent=None, position=np.zeros(3),
                                    wxyz=np.array([1., 0., 0., 0.]))}
    for finger_index, finger in enumerate(("Thumb", "Index", "Middle", "Ring", "Pinky")):
        parent = root
        if finger != "Thumb":
            name = prefix + "InHand" + finger
            result[name] = dict(parent=parent, position=np.array([1., finger_index, 0.]),
                                           wxyz=np.array([1., 0., 0., 0.]))
            parent = name
        for number in (1, 2, 3):
            name = root + finger + str(number)
            result[name] = dict(parent=parent, position=np.array([2., 0., 0.]),
                                           wxyz=np.array([1., 0., 0., 0.]))
            parent = name
    return result


def test_native_pn_axes_convert_centimetres_to_canonical_metres():
    position, quaternion = native_pose_to_canonical((1., 2., 3.), (1., 0., 0., 0.))
    np.testing.assert_allclose(position, (0.03, 0.01, 0.02))
    np.testing.assert_allclose(quaternion, (1., 0., 0., 0.))


def test_pn_hand_basis_can_be_selected_per_side():
    options = {"position_scale": 0.01,
               "basis": {"left": np.eye(3).tolist(),
                         "right": np.diag((-1., -1., 1.)).tolist()}}
    left, _ = hand_geometry(capture_joints(hand_joints("left"), "left").pose_map(), "left", options)
    right, _ = hand_geometry(capture_joints(hand_joints("right"), "right").pose_map(), "right", options)
    assert np.isfinite(left).all()
    assert np.isfinite(right).all()
    assert left != right


def test_pn_body_preserves_topology_and_preprocessor_root():
    prepared = prepare_pn(PNFrame("body", 1, 1, 1, 1, capture_joints(body_world(), "body")))
    assert prepared.source_kind == "pn"
    assert prepared.root_name == "Hips"
    assert prepared.points.names == PN_BODY_NAMES
    assert prepared.points.parents[0] is None


def test_pn_body_cannot_use_the_old_flat_source_frame():
    with pytest.raises(ValueError, match="PICO body input must contain 168"):
        SourceFrame("body", 1, 1, 1, 1, (0.,) * (len(PN_BODY_NAMES) * 7))


def test_pn_sdk_flat_joint_list_gets_contract_parent_links():
    class Joint:
        def __init__(self, name):
            self.name = name
        def get_name(self):
            return self.name
        def get_local_position(self):
            return (1., 2., 3.)
        def get_default_local_position(self):
            return (1., 2., 3.)
        def get_local_rotation(self):
            return (1., 0., 0., 0.)

    class Avatar:
        def get_joints(self):
            return [Joint("Hips"), Joint("Spine"), Joint("LeftHand"),
                    Joint("LeftHandIndex1")]

    records = PNLinkProvider._flat_joints(Avatar())
    assert records["Hips"]["parent"] is None
    assert records["Spine"]["parent"] == "Hips"
    assert records["LeftHandIndex1"]["parent"] == "LeftInHandIndex"


def test_pn_adapter_generation_invalidates_all_channels():
    # Keep the mailbox fake explicit so each channel records independent frames.
    records = {name: [] for name in ("body", "left", "right")}
    boxes = {name: SimpleNamespace(put=records[name].append) for name in records}
    adapter = PNAdapter(boxes)
    adapter.handle({"generation": 4, "timestamp_ns": 1, "body": body_world(), "hands": {}}, now_ns=10)
    first = {name: records[name][-1] for name in records}
    assert first["body"].generation == 1
    assert first["left"].generation == first["right"].generation == 1
    adapter.handle({"generation": 5, "timestamp_ns": 2, "body": body_world(), "hands": {}}, now_ns=20)
    assert records["body"][-1].generation == 2
    assert records["left"][-1].generation == records["right"][-1].generation == 2
    assert records["body"][-1].sequence > first["body"].sequence
    assert records["left"][-1].valid is False


def test_pn_hands_recover_independently():
    records = {name: [] for name in ("body", "left", "right")}
    boxes = {name: SimpleNamespace(put=records[name].append) for name in records}
    adapter = PNAdapter(boxes)
    adapter.handle({"generation": 1, "timestamp_ns": 1,
                    "body": body_world(), "hands": {"left": hand_joints("left")}}, now_ns=10)
    assert records["left"][-1].valid is True
    assert records["right"][-1].valid is False
    left_generation = records["left"][-1].generation
    adapter.handle({"generation": 1, "timestamp_ns": 2,
                    "body": body_world(), "hands": {"right": hand_joints("right")}}, now_ns=20)
    assert records["left"][-1].valid is False
    assert records["left"][-1].generation > left_generation
    assert records["right"][-1].valid is True


@pytest.mark.parametrize("side", ("left", "right"))
@pytest.mark.parametrize("native", (False, True))
def test_hand_preview_axes_do_not_change_native_solver_points(side, native):
    joints = hand_joints(side)
    root = side.capitalize() + "Hand"
    # Root translation and rotation must cancel in the wrist-local payload.
    joints[root]["position"] = np.array((30., -20., 40.))
    joints[root]["wxyz"] = np.array((.5, .5, .5, .5))
    basis = np.array(((0., 0., 1.), (1., 0., 0.), (0., 1., 0.)))
    values, skeleton = hand_geometry(capture_joints(joints, side).pose_map(), side,
                                     {"native_axes": native, "basis": basis, "scale": 1.7})
    assert len(skeleton.names) == 25
    assert sum(parent is not None for parent in skeleton.parents) == 24
    assert sum(name.endswith("Tip") for name in skeleton.names) == 5
    np.testing.assert_allclose(skeleton.positions[0], (0, 0, 0), atol=1e-12)
    sign = 1 if side == "left" else -1
    expected = [(0., 0., 0.)]
    for index, (finger, length) in enumerate(zip(("Thumb", "Index", "Middle", "Ring", "Pinky"),
                                               (.025, .022, .025, .023, .020))):
        x = .06 if index == 0 else .07
        y = index * .01
        # hand_demo's basis always consumes native wrist-local coordinates.
        expected.append((x + sign * length, y, 0.))
        tip = skeleton.positions[skeleton.names.index(root + finger + "Tip")]
        physical = (0., x + sign * length, y) if native else (x + sign * length, y, 0.)
        np.testing.assert_allclose(tip, physical, atol=1e-12)
    np.testing.assert_allclose(np.asarray(values).reshape(6, 3), np.asarray(expected) @ basis.T * 1.7,
                               atol=1e-12)


def test_hand_preview_uses_sdk_endpoint_when_present():
    joints = hand_joints()
    joints["LeftThumbEnd"] = dict(parent="LeftHandThumb3", position=np.array((3., 1., 0.)),
                                             wxyz=np.array((1., 0., 0., 0.)))
    values, skeleton = hand_geometry(capture_joints(joints, "left").pose_map(), "left")
    tip = skeleton.positions[skeleton.names.index("LeftHandThumbTip")]
    np.testing.assert_allclose(tip, (.09, .01, 0.))
    np.testing.assert_allclose(values[3:6], tip)
    assert len(skeleton.names) == 25


def test_hand_preview_attachment_freshness_recovery_and_mailbox():
    config = LiveConfig.load(CONFIG)
    boxes = {channel: SharedLatest(mp.get_context("spawn")) for channel in CHANNELS}
    adapter = PNAdapter(boxes)
    policy = RuntimePolicy(config.preview.stand, dict.fromkeys(("left", "right"), config.preview.hand_presets["open"]),
                           {"body": 1000, "left": 100, "right": 1000}, dict.fromkeys(CHANNELS, 0))
    body = body_world()
    body["Hips"].update(position=(3., -4., 1.), wxyz=(np.sqrt(.5), 0., 0., np.sqrt(.5)))
    body["LeftHand"].update(position=(3., -3.5, 1.3), wxyz=(.5, .5, .5, .5))
    body["RightHand"].update(position=(3., -4.5, 1.3), wxyz=(np.sqrt(.5), 0., np.sqrt(.5), 0.))
    sample = {"generation": 1, "body": body,
              "hands": {side: hand_joints(side) for side in ("left", "right")}}

    def capture(stamp, now):
        adapter.handle({**sample, "timestamp_ns": stamp}, now_ns=now)
        frames = {channel: box.get() for channel, box in boxes.items()}
        prepared = prepare_pn(frames["body"])
        assert boxes["body"].put(prepared)  # Largest payload fits the actual shared slot.
        assert boxes["body"].get() == prepared
        hands = {side: prepare_hand(frames[side]) if frames[side].valid else None
                 for side in ("left", "right")}
        policy.observe(frames, {}, {}, now, human=prepared, hands=hands)
        return frames, prepared, policy.decide(now).snapshot

    frames, prepared, snapshot = capture(1, 10)
    assert len(prepared.points.names) == 21
    assert snapshot.body == config.preview.stand and not policy.enabled
    for side, hand in policy.hands.items():
        attached = attach_hand(prepared, hand)
        wrist_index = prepared.points.names.index(hand.skeleton.root_name)
        np.testing.assert_allclose(attached.positions[0], prepared.points.positions[wrist_index])
        # Use an independent quaternion rotation for the entire skeleton.
        from scipy.spatial.transform import Rotation
        rotation = Rotation.from_quat(np.roll(prepared.orientations[wrist_index], -1))
        expected = rotation.apply(hand.skeleton.positions) + prepared.points.positions[wrist_index]
        np.testing.assert_allclose(attached.positions, expected, atol=1e-12)
        shown = getattr(snapshot.preview, side + "_hand")
        np.testing.assert_allclose(shown.positions[0], snapshot.preview.human.positions[wrist_index])
    expired = policy.decide(111).snapshot
    assert expired.preview.left_hand is None and expired.preview.right_hand is not None
    assert expired.preview.human is not None

    sample["hands"].pop("left")
    _, _, dropped = capture(2, 120)
    assert dropped.preview.left_hand is None and dropped.preview.right_hand is not None
    sample["hands"]["left"] = hand_joints("left")
    frames, prepared, recovered = capture(3, 130)
    assert frames["left"].generation != frames["body"].generation
    assert recovered.preview.left_hand is not None
    # A newer hand generation must not revive an older prepared skeleton.
    changed = replace(frames["left"], sequence=frames["left"].sequence + 1,
                      generation=frames["left"].generation + 1)
    policy.observe({**frames, "left": changed}, {}, {}, 131, human=prepared, hands=policy.hands)
    assert policy.decide(131).snapshot.preview.left_hand is None
    old_hands = policy.hands
    sample["generation"] = 2
    frames, prepared, reconnected = capture(4, 140)
    assert reconnected.preview.left_hand is not None and reconnected.preview.right_hand is not None
    # The body may arrive first after a reconnect; do not attach a previous epoch.
    mixed = {side: replace(old_hands[side], frame=replace(old_hands[side].frame,
                          generation=frames[side].generation)) for side in old_hands}
    policy.observe(frames, {}, {}, 140, human=prepared, hands=mixed)
    assert policy.preview(140).left_hand is None and policy.preview(140).right_hand is None
    invalid = replace(frames["body"], valid=False)
    assert invalid.joints is None
    policy.observe({"body": replace(invalid, sequence=100)}, {}, {}, 141, human=prepared)
    assert policy.decide(141).snapshot.preview.left_hand is None
