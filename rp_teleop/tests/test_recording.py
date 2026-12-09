from dataclasses import replace
import time
from types import SimpleNamespace as NS

import pytest

from rp_teleop.contracts.frames import ControlEvent
from rp_teleop.live_config import LiveConfig
from rp_teleop.recording.client import RecordingClient
from rp_teleop.recording.config import recording_settings
from rp_teleop.runtime.live import LiveRuntime


def status(state="idle", rid="", sid="", tick=1, result="", final=False):
    return NS(stamp=NS(sec=tick, nanosec=0), state=state, request_id=rid,
              session_id=sid, path="/robot/raw/" + sid if sid else "", result=result,
              elapsed_seconds=1.5, error="", counts_final=final, missing_topics=["/imu"])


def response(rid, success=True, error=""):
    return NS(request_id=rid, success=success, session_id="session1", path="/robot/raw/session1", error=error)


def client():
    result = RecordingClient(recording_settings({"enabled": True}), clock=lambda: 1.)
    result.receive_status(status())
    return result


def test_live_runtime_reports_the_accepted_recording_request_id(capsys, monkeypatch):
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    runtime = LiveRuntime(replace(config, ros_enabled=False, performance_log=False), keyboard=False)
    runtime.recording = client()
    monkeypatch.setattr(runtime, "_health", lambda now: None)
    try:
        now = time.monotonic_ns()
        runtime.keys.put(ControlEvent("RECORD_START", "keyboard", 1, now))
        runtime.keys.put(ControlEvent("RECORD_START", "keyboard", 2, now + 1))
        runtime.tick()
        controls = [line for line in capsys.readouterr().out.splitlines() if "[control]" in line]
        assert len(controls) == 2
        assert "recording request queued" in controls[0]
        assert f"request_id={runtime.recording.request_id}" in controls[0]
        assert "recording request ignored" in controls[1]
        assert "request_id=" not in controls[1]
    finally:
        runtime.close()


def test_start_stop_are_independent_and_wait_for_final_status():
    c = client()
    assert c.start_recording()
    rid = c.request_id
    assert not c.start_recording()
    assert list(c.commands) == [("start", rid, "", "teleop")]
    c.commands.clear()
    c.receive_status(status("recording", rid, "session1", tick=2))
    assert c.stop_recording()
    assert not c.stop_recording()
    assert list(c.commands) == [("stop", rid, "session1", "")]
    c.commands.clear()
    c.receive_response("stop", rid, response(rid))
    assert c.snapshot()["state"] == "saving"
    assert not c.start_recording() and not c.stop_recording()
    # A late start response must not send another stop or regress saving.
    c.receive_response("start", rid, response(rid))
    assert not c.commands and c.state == "saving"
    c.receive_status(status("idle", rid, "session1", tick=3, result="saved", final=True))
    assert c.snapshot()["result"] == "saved"
    assert c.snapshot()["missing"] == ("/imu",)
    assert not c.stop_recording()
    assert "recording path: /robot/raw/session1" in c.diagnostics()
    assert c.start_recording()
    assert c.request_id != rid
    c.receive_response("stop", rid, response(rid))
    assert c.state == "starting" and c.session_id == ""


@pytest.mark.parametrize("ack", ("response", "status"))
def test_stop_during_start_targets_same_request_after_confirmation(ack):
    c = client()
    c.start_recording()
    rid = c.request_id
    assert c.stop_recording()
    assert c.snapshot()["pending"] == "stop-after-start"
    assert [command[0] for command in c.commands] == ["start"]
    c.commands.clear()
    if ack == "response":
        c.receive_response("start", rid, response(rid))
    else:
        c.receive_status(status("recording", rid, "session1", tick=2))
    assert list(c.commands) == [("stop", rid, "session1", "")]


def test_timed_out_start_preserves_identity_until_resolved():
    c = client()
    c.start_recording()
    rid = c.request_id
    c.commands.clear()
    c.request_failed("start", rid, "start response timeout; remote outcome unknown")
    assert c.state == "unknown" and not c.start_recording()
    assert c.stop_recording()
    assert list(c.commands) == [("stop", rid, "", "")]
    c.commands.clear()
    c.receive_status(status("idle", "unrelated", tick=2))
    assert c.request_id == rid and c._active
    c.receive_status(status("recording", rid, "session1", tick=3))
    assert c.session_id == "session1"
    c.request_failed("stop", rid, "stop timeout; remote outcome unknown")
    assert c.stop_recording()
    assert c.commands[-1] == ("stop", rid, "session1", "")


def test_timeout_sends_deferred_stop_and_allows_retry_after_failure():
    c = client()
    c.start_recording()
    rid = c.request_id
    c.stop_recording()
    c.commands.clear()
    c.request_failed("start", rid, "timeout")
    assert c.commands[-1] == ("stop", rid, "", "")
    c.receive_response("stop", rid, response(rid, False, "Unknown request"))
    assert c.snapshot()["can_stop"]
    assert c.stop_recording()


def test_unrelated_and_stale_status_cannot_replace_own_active_session():
    c = client()
    c.start_recording()
    rid = c.request_id
    c.receive_status(status("idle", "other", tick=2))
    assert c.state == "starting" and c.last_status == 1.
    c.receive_status(status("recording", rid, "session1", tick=3))
    c.receive_status(status("idle", rid, "session1", tick=2, result="saved"))
    assert c.state == "recording"
    c.clock = lambda: 10.
    assert c.snapshot()["state"] == "unknown"
    assert not c.snapshot()["can_start"] and c.snapshot()["can_stop"]


def test_other_clients_recording_is_not_stopped():
    c = client()
    c.receive_status(status("recording", "other", "other-session", tick=2))
    assert not c.start_recording() and not c.stop_recording()
    assert not c.commands and not c.request_id


def test_final_status_precedes_response_and_keeps_incomplete_result():
    c = client()
    c.start_recording()
    rid = c.request_id
    c.receive_status(status("error", rid, "session1", tick=2, result="incomplete", final=True))
    c.receive_response("start", rid, response(rid))
    assert c.state == "error" and c.result == "incomplete"
    assert c.snapshot()["can_start"] and not c.commands


def test_matching_status_resolves_lost_start_response():
    c = client()
    c.start_recording()
    c.receive_status(status("recording", c.request_id, "session1", tick=2))
    c.request_failed("start", c.request_id, "late response timeout")
    assert c.state == "recording" and not c.error
    assert c.stop_recording()


def test_unavailable_service_can_retry_after_fresh_idle_status():
    c = client()
    c.start_recording()
    c.request_failed("start", c.request_id, "service unavailable", uncertain=False)
    c.receive_status(status(tick=2))
    assert c.start_recording()


def test_close_does_not_stop_unknown_remote_session(capsys):
    c = client()
    c.start_recording()
    c.commands.clear()
    c.close()
    assert not c.commands
    assert "robot recording may still be active" in capsys.readouterr().out


@pytest.mark.parametrize("settings", ({"enabled": "true"}, {"request_timeout_s": float("nan")},
                                      {"status_timeout_s": 0}, {"stop_service": "relative"}, {"unknown": 1}))
def test_recording_configuration_is_validated(settings):
    with pytest.raises(ValueError):
        recording_settings(settings)
