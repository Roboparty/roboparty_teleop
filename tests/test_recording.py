from types import SimpleNamespace as NS

import pytest

from unified_teleop.recording.client import RecordingController
from unified_teleop.recording.config import validate_recording
from unified_teleop.config import TeleopConfig
from unified_teleop.contract import TeleopValidationError


def status(state='idle', rid='', sid='', tick=1, result='', final=False):
    return NS(stamp=NS(sec=tick, nanosec=0), state=state, request_id=rid,
              session_id=sid, path='/raw/' + sid if sid else '', result=result,
              elapsed_seconds=1.5, error='', counts_final=final, missing_topics=['/imu'])


def controller():
    c = RecordingController(validate_recording({'enabled': True}), clock=lambda: 1)
    c.receive_status(status())
    return c


def test_buttons_require_release_and_stop_wins():
    c = controller()
    c.observe_buttons(True, False)
    assert not c.commands
    c.observe_buttons(False, False)
    c.observe_buttons(True, False)
    rid = c.request_id
    c.observe_buttons(True, False)
    assert len(c.commands) == 1
    c.observe_buttons(False, False)
    c.observe_buttons(True, True)
    assert [cmd[0] for cmd in c.commands] == ['start', 'stop']
    assert c.commands[-1][1] == rid


def test_stop_during_start_and_late_response():
    c = controller()
    assert c.start_recording('test')
    rid = c.request_id
    assert c.stop_recording()
    c.receive_response('stop', rid, NS(success=False, session_id='', path='', error='Unknown request'))
    c.receive_response('start', rid, NS(success=True, session_id='s1', path='/s1', error=''))
    assert c.pending == 'stop'
    assert c.commands[-1] == ('stop', rid, 's1', '')
    c.receive_status(status('idle', rid, 's1', tick=2, result='saved', final=True))
    assert c.snapshot()['can_start']
    assert c.start_recording('next')
    c.receive_response('stop', rid, NS(success=True, session_id='s1', path='/s1', error=''))
    assert c.state == 'starting'
    assert c.session_id == ''


def test_status_loss_does_not_claim_stopped():
    c = controller()
    c.receive_status(status('recording', 'r1', 's1', tick=2))
    c.clock = lambda: 10
    s = c.snapshot()
    assert s['state'] == 'unknown'
    assert not s['can_start']
    assert s['can_stop']
    assert c.stop_recording()
    assert c.commands[-1][1:3] == ('r1', 's1')


def test_stale_and_unrelated_status_cannot_replace_pending_start():
    c = controller()
    c.start_recording()
    rid = c.request_id
    c.receive_status(status('idle', 'older', 'old', tick=2))
    assert c.request_id == rid
    c.receive_status(status('recording', rid, 'new', tick=3))
    c.receive_status(status('idle', rid, 'new', tick=2))
    assert c.state == 'recording'


def test_configuration_is_optional_and_requires_buttons_when_enabled():
    cfg = TeleopConfig(processors=(), retarget=False, components=('body',))
    assert not cfg.recording['enabled']
    with pytest.raises(TeleopValidationError, match='controllers'):
        TeleopConfig(processors=(), retarget=False, components=('body',), recording={'enabled': True})
    with pytest.raises(ValueError):
        validate_recording({'status_timeout_s': float('nan')})
    with pytest.raises(ValueError):
        validate_recording({'enabled': 'false'})


def test_disconnect_resets_button_edge():
    c = controller()
    c.observe_buttons(False, False)
    c.observe_buttons(None, None)
    c.observe_buttons(True, False)
    assert not c.commands


def test_recording_status_resolves_missing_start_response():
    c = controller()
    c.start_recording()
    c.receive_status(status('recording', c.request_id, 'session', tick=2))
    assert c.pending is None
    assert not c.snapshot()['can_start']
    assert c.snapshot()['can_stop']


def test_recording_reserves_b_and_uses_x_for_controller_gate():
    from unified_teleop.normalizer import XRobotFrameNormalizer
    from unified_teleop.selector import FrameSelector
    from unified_teleop.runtime.pipeline import TeleopPipeline
    from unified_teleop.sources import SourceFrame
    pipeline = TeleopPipeline(XRobotFrameNormalizer(), FrameSelector({'controllers'}), [], [], command_gate='controller')
    pipeline.recording_buttons = True
    def frame(t, a=False, b=False, x=False):
        pose = [0., 0., 0., 0., 0., 0., 1.]
        return SourceFrame(timestamp_ns=t, controllers={
            'right': {'pose': pose, 'primary_button': a, 'secondary_button': b},
            'left': {'pose': pose, 'primary_button': x}}, component_timestamps={'controllers': t})
    pipeline.handle_source_frame(frame(1, a=True))
    assert pipeline.armed
    pipeline.handle_source_frame(frame(2, b=True))
    assert pipeline.armed
    pipeline.handle_source_frame(frame(3, x=True))
    assert not pipeline.armed
    pipeline.handle_tracking_lost()
    assert not pipeline.handle_recovery_frame(frame(4, b=True), body_ready=True)
    assert pipeline.handle_recovery_frame(frame(5, a=True, b=True), body_ready=True)


def test_stop_response_waits_for_authoritative_saved_status(capsys):
    c = controller()
    c.receive_status(status('recording', 'r1', 's1', tick=2))
    assert c.stop_recording()
    c.receive_response('stop', 'r1', NS(success=True, session_id='s1', path='/s1', error=''))
    assert c.state == 'saving'
    assert c.result != 'saved'
    assert not c.snapshot()['can_start']
    c.receive_status(status('idle', 'r1', 's1', tick=3, result='incomplete', final=True))
    c._report_status()
    output = capsys.readouterr().err
    assert 'result=incomplete' in output
    assert 'session=s1' in output
    assert "missing=['/imu']" in output
    c._report_status()
    assert capsys.readouterr().err == ''


def test_runner_routes_b_y_separately_from_teleop_buttons():
    from unified_teleop.runner import UnifiedTeleopRunner
    from unified_teleop.sources import SourceFrame

    runner = object.__new__(UnifiedTeleopRunner)
    runner._recording = controller()
    observed = []
    runner._supervisor_worker = NS(observe_buttons=lambda **buttons: observed.append(buttons))
    def send(a=False, b=False, x=False, y=False):
        runner._observe_supervisor_buttons(SourceFrame(timestamp_ns=1, controllers={
            'right': {'primary_button': a, 'secondary_button': b},
            'left': {'primary_button': x, 'secondary_button': y},
        }))
    send()
    send(a=True, b=True)
    assert runner._recording.commands[-1][0] == 'start'
    assert observed[-1] == dict(right_primary=True, right_secondary=False, left_primary=False)
    send(x=True, y=True)
    assert runner._recording.commands[-1][0] == 'stop'
    assert observed[-1]['left_primary'] is True


def test_recording_deploy_entry_enables_recording_with_viewer(monkeypatch):
    from pathlib import Path
    from unified_teleop.config import load_config

    monkeypatch.setenv('XR_SOURCE_MODE', 'polling')
    config = load_config(Path(__file__).resolve().parents[1] / 'configs/rp1_deploy/teleop_ros2_28dof_recording.yaml')
    assert config.recording['enabled']
    assert config.visualization['enabled']
    assert config.deploy['enabled']
    assert config.supervision['enabled']
