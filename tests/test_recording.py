"""Tests for Stage 1 remote ROS 2 recording config, controller, panel, schema, and runner wiring."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sys
import time
from types import SimpleNamespace as NS
from typing import Any

import pytest
import yaml

from roboparty_teleop import __main__ as cli_main
from roboparty_teleop.config import (
    TeleopConfig,
    config_to_effective_dict,
    load_config,
)
from roboparty_teleop.config_schema import describe_schema_path
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.recording import (
    RECORDING_DEFAULTS,
    RecordingController,
    RecordingPanel,
    validate_recording,
)
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime.pipeline import TeleopPipeline
from roboparty_teleop.selector import FrameSelector
from roboparty_teleop.sources import SourceFrame
from roboparty_teleop.visualization.config import (
    PicoVisualizationConfig,
    VisualizationLayers,
)
from roboparty_teleop.visualization.mjviser import AsyncMjviserObserver


def _status(
    state: str = "idle",
    rid: str = "",
    sid: str = "",
    tick: int = 1,
    result: str = "",
    final: bool = False,
    error: str = "",
    elapsed: float = 1.5,
    missing: list[str] | None = None,
) -> NS:
    return NS(
        stamp=NS(sec=tick, nanosec=0),
        state=state,
        request_id=rid,
        session_id=sid,
        path="/raw/" + sid if sid else "",
        result=result,
        elapsed_seconds=elapsed,
        error=error,
        counts_final=final,
        missing_topics=["/imu"] if missing is None else missing,
    )


def _response(
    rid: str,
    *,
    success: bool = True,
    sid: str = "s1",
    path: str = "/s1",
    error: str = "",
) -> NS:
    return NS(
        request_id=rid,
        success=success,
        session_id=sid,
        path=path,
        error=error,
    )


def _controller(task: str = "") -> RecordingController:
    c = RecordingController(
        validate_recording({"enabled": True, "task": task}),
        clock=lambda: 1.0,
    )
    c.receive_status(_status())
    return c


# ---------------------------------------------------------------------------
# 1. Recording config validation
# ---------------------------------------------------------------------------


def test_validate_recording_defaults_and_overrides() -> None:
    assert validate_recording(None) == RECORDING_DEFAULTS
    assert validate_recording({}) == RECORDING_DEFAULTS

    cfg = validate_recording(
        {
            "enabled": True,
            "task": "pick_and_place",
            "start_service": "/capture/start",
            "stop_service": "/capture/stop",
            "status_topic": "/capture/status",
            "status_timeout_s": 5,
            "request_timeout_s": 60,
        }
    )
    assert cfg == {
        "enabled": True,
        "task": "pick_and_place",
        "start_service": "/capture/start",
        "stop_service": "/capture/stop",
        "status_topic": "/capture/status",
        "status_timeout_s": 5.0,
        "request_timeout_s": 60.0,
    }


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-mapping",
        ["enabled"],
        {"unknown": 1},
        {"enabled": "false"},
        {"enabled": 1},
        {"task": 123},
        {"start_service": "relative"},
        {"stop_service": "/"},
        {"status_topic": "status"},
        {"status_timeout_s": True},
        {"status_timeout_s": 0},
        {"status_timeout_s": -1.0},
        {"status_timeout_s": float("nan")},
        {"request_timeout_s": float("inf")},
        {"request_timeout_s": "abc"},
    ],
)
def test_validate_recording_rejects_invalid_values(bad: Any) -> None:
    with pytest.raises(ValueError):
        validate_recording(bad)


# ---------------------------------------------------------------------------
# 2. RecordingController state machine & B/Y triggers
# ---------------------------------------------------------------------------


def test_buttons_require_release_and_stop_wins() -> None:
    c = _controller()
    # Held B on startup without prior release must not trigger.
    c.observe_buttons(True, False)
    assert not c.commands

    # Release then press B starts recording.
    c.observe_buttons(False, False)
    c.observe_buttons(True, False)
    rid = c.request_id
    # Held B does not duplicate start.
    c.observe_buttons(True, False)
    assert len(c.commands) == 1
    assert c.commands[0][0] == "start"

    # Confirm start so stop queues immediately, then press B+Y together -> Y wins.
    c.receive_status(_status("recording", rid, "s1", tick=2))
    c.observe_buttons(False, False)
    c.observe_buttons(True, True)
    assert [cmd[0] for cmd in c.commands] == ["start", "stop"]
    assert c.commands[-1][1:3] == (rid, "s1")


def test_disconnect_resets_button_edge() -> None:
    c = _controller()
    c.observe_buttons(False, False)
    c.observe_buttons(None, None)
    c.observe_buttons(True, False)
    assert not c.commands


@pytest.mark.parametrize("ack", ("response", "status"))
def test_stop_during_start_defers_until_confirmation_and_ignores_late_responses(
    ack: str,
) -> None:
    c = _controller()
    assert c.start_recording("test")
    rid = c.request_id
    assert c.stop_recording()
    assert c.snapshot()["pending"] == "stop-after-start"
    assert [cmd[0] for cmd in c.commands] == ["start"]

    # Unexpected early stop response while pending is still start is ignored.
    c.receive_response("stop", rid, _response(rid, success=False, sid="", path="", error="Unknown"))
    assert [cmd[0] for cmd in c.commands] == ["start"]

    if ack == "response":
        c.receive_response("start", rid, _response(rid, success=True, sid="s1", path="/s1"))
    else:
        c.receive_status(_status("recording", rid, "s1", tick=2))
    assert c.pending == "stop"
    assert c.commands[-1] == ("stop", rid, "s1", "")

    # Late start confirmation after stop is queued must not emit duplicate stop.
    c.receive_response("start", rid, _response(rid, success=True, sid="s1", path="/s1"))
    assert [cmd[0] for cmd in c.commands] == ["start", "stop"]

    c.receive_status(_status("idle", rid, "s1", tick=3, result="saved", final=True))
    assert c.snapshot()["can_start"]
    assert c.start_recording("next")
    # Late stop response for the previous request_id must not corrupt the new session.
    c.receive_response("stop", rid, _response(rid, success=True, sid="s1", path="/s1"))
    assert c.state == "starting"
    assert c.session_id == ""


def test_status_loss_does_not_claim_stopped() -> None:
    c = _controller()
    assert c.start_recording()
    rid = c.request_id
    c.receive_status(_status("recording", rid, "s1", tick=2))
    c.clock = lambda: 10.0
    snap = c.snapshot()
    assert snap["connected"] is False
    assert snap["state"] == "unknown"
    assert not snap["can_start"]
    assert snap["can_stop"]
    assert c.stop_recording()
    assert c.commands[-1][1:3] == (rid, "s1")


def test_stale_and_unrelated_status_cannot_replace_or_refresh_active_session() -> None:
    now = [1.0]
    c = RecordingController(validate_recording({"enabled": True}), clock=lambda: now[0])
    c.receive_status(_status(tick=1))
    assert c.start_recording()
    rid = c.request_id

    now[0] = 2.0
    c.receive_status(_status("idle", "older", "old", tick=2))
    assert c.request_id == rid
    assert c.state == "starting"
    assert c.last_status == pytest.approx(1.0)

    now[0] = 2.5
    c.receive_status(_status("recording", rid, "new", tick=3))
    assert c.state == "recording"
    assert c.last_status == pytest.approx(2.5)

    # Older stamp is dropped.
    c.receive_status(_status("idle", rid, "new", tick=2, result="saved"))
    assert c.state == "recording"


def test_other_clients_recording_is_displayed_but_cannot_be_stopped() -> None:
    c = _controller()
    c.receive_status(_status("recording", "other-rid", "other-session", tick=2))
    snap = c.snapshot()
    assert snap["state"] == "recording"
    assert snap["session_id"] == "other-session"
    assert not snap["can_start"]
    assert not snap["can_stop"]
    assert not c.start_recording()
    assert not c.stop_recording()
    assert not c.commands


def test_timed_out_start_and_unavailable_service_recovery() -> None:
    c = _controller()
    assert c.start_recording()
    rid = c.request_id
    c.commands.clear()
    # Uncertain timeout preserves active identity so operator can stop explicitly.
    c.request_failed("start", rid, "start response timeout; remote outcome unknown", uncertain=True)
    assert c.state == "unknown"
    assert not c.start_recording()
    assert c.stop_recording()
    assert list(c.commands) == [("stop", rid, "", "")]

    # Stop failure allows retrying targeted stop.
    c.receive_response("stop", rid, _response(rid, success=False, sid="", path="", error="busy"))
    assert c.snapshot()["can_stop"]
    assert c.stop_recording()

    # Non-uncertain service unavailable clears active flag so next idle allows retry.
    c2 = _controller()
    assert c2.start_recording()
    c2.request_failed("start", c2.request_id, "start service unavailable", uncertain=False)
    c2.receive_status(_status("idle", tick=2))
    assert c2.start_recording()


def test_stop_response_waits_for_authoritative_status_and_reports_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    c = _controller()
    assert c.start_recording()
    rid = c.request_id
    c.receive_status(_status("recording", rid, "s1", tick=2))
    assert c.stop_recording()
    c.receive_response("stop", rid, _response(rid, success=True, sid="s1", path="/s1"))
    assert c.state == "saving"
    assert c.result != "saved"
    assert not c.snapshot()["can_start"]

    c.receive_status(_status("idle", rid, "s1", tick=3, result="incomplete", final=True))
    c._report_status()
    output = capsys.readouterr().err
    assert "result=incomplete" in output
    assert "session=s1" in output
    assert "missing=['/imu']" in output
    # Identical state does not re-log.
    c._report_status()
    assert capsys.readouterr().err == ""


def test_close_does_not_stop_remote_session_and_warns_when_active(
    capsys: pytest.CaptureFixture[str],
) -> None:
    c = _controller()
    assert c.start_recording()
    c.commands.clear()
    c.close()
    assert not c.commands
    assert "remote recording may still be active" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 3. Viser RecordingPanel
# ---------------------------------------------------------------------------


class _FakeHtml:
    def __init__(self, content: str, *, visible: bool = True) -> None:
        self.content = content
        self.visible = visible


class _FakeGui:
    def __init__(self) -> None:
        self.folders: list[tuple[str, bool]] = []
        self.htmls: list[_FakeHtml] = []

    @contextmanager
    def add_folder(self, label: str, *, expand_by_default: bool = True):
        self.folders.append((label, expand_by_default))
        yield

    def add_html(self, content: str, *, visible: bool = True) -> _FakeHtml:
        handle = _FakeHtml(content, visible=visible)
        self.htmls.append(handle)
        return handle


def test_recording_panel_renders_states_durations_and_escapes_html() -> None:
    now = [1.0]
    ctrl = RecordingController(
        validate_recording({"enabled": True, "task": "<pick & place>"}),
        clock=lambda: now[0],
    )
    server = NS(gui=_FakeGui())
    panel = RecordingPanel(server, ctrl)

    assert server.gui.folders == [("录制 / Recording", True), ("详情", False)]
    assert "等待连接" in panel.status.content
    assert not panel.warning.visible
    assert "&lt;pick &amp; place&gt;" in panel.details.content

    # Connected idle
    ctrl.receive_status(_status("idle", tick=1))
    panel.refresh()
    assert "空闲" in panel.status.content

    # Starting -> Recording (with HH:MM:SS duration)
    assert ctrl.start_recording()
    rid = ctrl.request_id
    panel.refresh()
    assert "启动中" in panel.status.content

    ctrl.receive_status(_status("recording", rid, "sess<1>", tick=2, elapsed=3665.9))
    panel.refresh()
    assert "录制中" in panel.status.content
    assert "01:01:05" in panel.status.content
    assert "sess&lt;1&gt;" in panel.details.content

    # Stopping / Saving
    assert ctrl.stop_recording()
    panel.refresh()
    assert "正在停止并保存" in panel.status.content

    ctrl.receive_response("stop", rid, _response(rid, success=True, sid="sess<1>", path="/raw/s"))
    panel.refresh()
    assert "保存中" in panel.status.content

    # Saved
    ctrl.receive_status(_status("idle", rid, "sess<1>", tick=3, result="saved", final=True, elapsed=12.0, missing=[]))
    panel.refresh()
    assert "已保存" in panel.status.content
    assert "00:12" in panel.status.content
    assert not panel.warning.visible

    # Incomplete with missing topics & error warning
    ctrl.receive_status(
        _status(
            "idle",
            rid,
            "sess<1>",
            tick=4,
            result="incomplete",
            final=True,
            error="<disk full>",
            missing=["/cam0", "/imu"],
        )
    )
    panel.refresh()
    assert "录制未完整保存" in panel.status.content
    assert panel.warning.visible
    assert "&lt;disk full&gt;" in panel.warning.content
    assert "/cam0, /imu" in panel.warning.content

    # Disconnected after having connected -> 连接中断
    now[0] = 20.0
    panel.refresh()
    assert "连接中断" in panel.status.content


# ---------------------------------------------------------------------------
# 4. Option B config, auto-derivation, schema, and CLI
# ---------------------------------------------------------------------------


def test_recording_config_is_optional_and_validates_controller_buttons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = TeleopConfig(processors=(), retarget=False, components=("body",))
    assert cfg.recording["enabled"] is False

    # PICO with recording enabled requires controllers and controllers.secondary.
    with pytest.raises(TeleopValidationError, match="controllers"):
        TeleopConfig(
            processors=(),
            retarget=False,
            components=("body",),
            recording={"enabled": True},
        )
    with pytest.raises(TeleopValidationError, match="controllers.secondary"):
        TeleopConfig(
            processors=(),
            retarget=False,
            components=("body", "controllers"),
            input_fields={"controllers": {"pose": True, "primary": True, "secondary": False}},
            command_gate="always",
            recording={"enabled": True},
        )

    # PN-Link does not require PICO controllers when recording is enabled.
    pn_cfg = TeleopConfig(
        source="pnlink",
        processors=(),
        retarget=False,
        components=("body",),
        command_gate="always",
        recording={"enabled": True, "task": "pn_demo"},
    )
    assert pn_cfg.recording["enabled"] is True
    assert pn_cfg.recording["task"] == "pn_demo"

    # Option B omitted capture auto-derives controllers.secondary even with deploy enabled.
    monkeypatch.setenv("REC_TEST_TASK", "cube_pick")
    yaml_path = tmp_path / "optb_recording.yaml"
    yaml_path.write_text(
        """
input:
  source: pico
  rate_hz: 50
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/current_reference
      qos: reliable_history_21
runtime:
  supervision: true
deploy:
  enabled: true
  idle_preset: rp1_28dof_stand
recording:
  enabled: true
  task: "${REC_TEST_TASK:-fallback}"
  start_service: /recording/start
  stop_service: /recording/stop
  status_topic: /recording/status
  status_timeout_s: 4.0
  request_timeout_s: 30.0
""",
        encoding="utf-8",
    )
    loaded = load_config(yaml_path)
    assert loaded.recording["enabled"] is True
    assert loaded.recording["task"] == "cube_pick"
    assert loaded.recording["status_timeout_s"] == pytest.approx(4.0)
    assert loaded.acquisition_plan.enabled("controllers", "secondary") is True

    # config_to_effective_dict round-trip preserves recording settings.
    effective = config_to_effective_dict(loaded)
    assert effective["recording"] == loaded.recording
    reloaded_path = tmp_path / "reloaded_recording.yaml"
    reloaded_path.write_text(
        yaml.safe_dump(effective, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    reloaded = load_config(reloaded_path)
    assert reloaded.recording == loaded.recording


def test_recording_schema_and_cli_describe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc = describe_schema_path("recording")
    assert "Path: recording" in desc
    for key in RECORDING_DEFAULTS:
        assert key in desc

    monkeypatch.setattr(cli_main.faulthandler, "enable", lambda *a, **kw: None)
    monkeypatch.setattr(cli_main.faulthandler, "register", lambda *a, **kw: None)
    monkeypatch.setattr(sys, "argv", ["roboparty_teleop", "--describe", "recording"])
    assert cli_main.main() == 0
    out = capsys.readouterr().out
    assert "Path: recording" in out
    assert "start_service" in out
    assert "status_topic" in out


# ---------------------------------------------------------------------------
# 5. Pipeline, Runner, and AsyncMjviserObserver wiring
# ---------------------------------------------------------------------------


def test_recording_reserves_b_and_uses_x_for_controller_gate() -> None:
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"controllers"}),
        [],
        [],
        command_gate="controller",
    )
    pipeline.recording_buttons = True

    def make_frame(t: int, *, a: bool = False, b: bool = False, x: bool = False) -> SourceFrame:
        pose = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        return SourceFrame(
            timestamp_ns=t,
            controllers={
                "right": {"pose": pose, "primary_button": a, "secondary_button": b},
                "left": {"pose": pose, "primary_button": x},
            },
            component_timestamps={"controllers": t},
        )

    pipeline.handle_source_frame(make_frame(1, a=True))
    assert pipeline.armed
    # B must NOT disarm teleop when recording owns B/Y.
    pipeline.handle_source_frame(make_frame(2, b=True))
    assert pipeline.armed
    # X disarms teleop.
    pipeline.handle_source_frame(make_frame(3, x=True))
    assert not pipeline.armed
    # During recovery, holding B does not block right A recovery.
    pipeline.handle_tracking_lost()
    assert not pipeline.handle_recovery_frame(make_frame(4, b=True), body_ready=True)
    assert pipeline.handle_recovery_frame(make_frame(5, a=True, b=True), body_ready=True)


def test_runner_routes_b_y_separately_from_teleop_buttons_and_manages_lifecycle() -> None:
    cfg = TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_body",),
        processor_options={"rp1_body": {"retargeter": "none", "joint_count": 28}},
        outputs=(),
        command_gate="always",
        supervision={"enabled": True},
        visualization={
            "enabled": True,
            "layers": {
                "pico_body": True,
                "pico_hands": False,
                "pico_controllers": False,
                "scaled_body": False,
                "robot_reference": False,
            },
        },
        recording={"enabled": True, "task": "runner_test"},
    )
    runner = UnifiedTeleopRunner(cfg)
    assert isinstance(runner._recording, RecordingController)
    assert runner.pipeline.recording_buttons is True
    assert len(runner._observers) == 1
    assert runner._observers[0].recording_controller is runner._recording

    # Prime recording controller as connected & idle.
    runner._recording.receive_status(_status("idle", tick=1))
    observed: list[dict[str, Any]] = []
    runner._supervisor_worker = NS(
        observe_buttons=lambda **buttons: observed.append(buttons),
        stop=lambda: None,
    )

    def send(*, a: bool = False, b: bool = False, x: bool = False, y: bool = False) -> None:
        runner._observe_supervisor_buttons(
            SourceFrame(
                timestamp_ns=1,
                controllers={
                    "right": {"primary_button": a, "secondary_button": b},
                    "left": {"primary_button": x, "secondary_button": y},
                },
            )
        )

    send()
    send(a=True, b=True)
    assert runner._recording.commands[-1][0] == "start"
    assert runner._recording.commands[-1][3] == "runner_test"
    assert observed[-1] == {
        "right_primary": True,
        "right_secondary": False,
        "left_primary": False,
    }
    rid = runner._recording.request_id
    runner._recording.receive_status(_status("recording", rid, "s1", tick=2))
    send(x=True, y=True)
    assert runner._recording.commands[-1][0] == "stop"
    assert observed[-1]["left_primary"] is True

    # Unsupervised path (_observe_source_sample) also forwards B/Y to recording.
    runner._recording.receive_status(_status("idle", rid, "s1", tick=3, result="saved"))
    runner._recording.commands.clear()
    runner._observe_source_sample(
        SourceFrame(
            timestamp_ns=2,
            controllers={
                "right": {"secondary_button": False},
                "left": {"secondary_button": False},
            },
        )
    )
    runner._observe_source_sample(
        SourceFrame(
            timestamp_ns=3,
            controllers={
                "right": {"secondary_button": True},
                "left": {"secondary_button": False},
            },
        )
    )
    assert runner._recording.commands[-1][0] == "start"

    # Rollback on _open failure closes recording cleanly.
    events: list[str] = []
    runner._recording = NS(
        start=lambda: events.append("rec.start"),
        close=lambda: events.append("rec.close"),
    )
    runner._observers = [
        NS(
            start=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
            close=lambda: events.append("obs.close"),
        )
    ]
    with pytest.raises(RuntimeError, match="boom"):
        runner._open()
    assert "rec.start" in events
    assert "rec.close" in events

    events.clear()
    runner._close()
    assert "rec.close" in events


def test_async_mjviser_observer_mounts_and_refreshes_recording_panel() -> None:
    ctrl = _controller(task="viser_demo")
    fake_gui = _FakeGui()

    class _FakeBackend:
        def __init__(self, _cfg: Any) -> None:
            self.server = NS(gui=fake_gui)
            self.closed = False

        def render(self, snapshot: Any) -> None:
            pass

        def set_health(self, health: Any) -> None:
            pass

        def set_status(self, message: str) -> None:
            pass

        def set_supervisor_status(self, message: str, *, color: str) -> None:
            pass

        def close(self) -> None:
            self.closed = True

    vis_cfg = PicoVisualizationConfig(
        name="pico",
        layers=VisualizationLayers(
            normalized_body=True,
            scaled_body=False,
            robot_reference=False,
            pico_hands=False,
            pico_controllers=False,
        ),
    )
    observer = AsyncMjviserObserver(
        vis_cfg,
        backend_factory=_FakeBackend,
        render_hz=200.0,
        required=True,
        recording_controller=ctrl,
    )
    observer.start()
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not fake_gui.htmls:
            time.sleep(0.01)
        assert fake_gui.folders == [("录制 / Recording", True), ("详情", False)]
        assert "空闲" in fake_gui.htmls[0].content

        # Mutate controller state -> observer loop refreshes panel automatically.
        assert ctrl.start_recording()
        rid = ctrl.request_id
        ctrl.receive_status(_status("recording", rid, "s42", tick=2, elapsed=75.0))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "录制中" not in fake_gui.htmls[0].content:
            time.sleep(0.01)
        assert "录制中" in fake_gui.htmls[0].content
        assert "01:15" in fake_gui.htmls[0].content
        assert "s42" in fake_gui.htmls[2].content
    finally:
        observer.close()
    assert observer.error is None
