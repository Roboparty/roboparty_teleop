"""Log parsing against the exact line formats printed by rp_teleop."""

from pathlib import Path

import pytest

from rp_webui.modes import TELEOP_DIR
from rp_webui.parser import LogParser, initial_state

SRC = TELEOP_DIR / "src" / "rp_teleop"


def feed(parser, *lines):
    notices = []
    for line in lines:
        notices += parser.feed(line)
    return notices


def make(**kw):
    state = initial_state(**kw)
    return state, LogParser(state)


def test_control_line_updates_mode_and_publish():
    state, p = make(publish=False)
    feed(p, "[control] source=keyboard seq=1 action=A result=applied mode=stand E=False -> mode=follow E=False; "
            "body=armed left=requires-A right=no-fresh-target")
    assert state["mode"] == "follow" and state["publish"] is False
    assert state["last_control"]["action"] == "A" and state["last_control"]["ok"]
    feed(p, "[control] source=dj06 seq=4 action=E result=applied mode=follow E=False -> mode=follow E=True; "
            "body=armed left=armed right=armed")
    assert state["publish"] is True and state["last_control"]["source"] == "dj06"


def test_rejected_control_gives_plain_notice():
    state, p = make()
    notices = feed(p, "[control] source=keyboard seq=2 action=C result=rejected: calibration requires stand mode; "
                      "press X (DJ06 Button B) first mode=follow E=True -> mode=follow E=True; body=armed left=armed right=armed")
    assert state["mode"] == "follow"
    assert notices and "复原" in notices[0]["text"]
    notices = feed(p, "[control] source=keyboard seq=3 action=RECORD_START result=recording request ignored: "
                      "state=unknown pending=- mode=stand E=False -> mode=stand E=False; body=armed left=armed right=armed")
    assert "录制状态" in notices[0]["text"]


def test_state_lines_and_workers():
    state, p = make()
    feed(p, "[worker] name=rp-pnlink-source pid=12 started", "[worker] name=source ready: PN-Link source owner ready",
         "[worker] name=body ready: x", "[state] body: live; E off", "[state] left: waiting/stale; waiting for A",
         "RP1 preview: http://127.0.0.1:8083")
    assert state["workers"] == {"source": True, "body": True, "left": False, "right": False}
    assert state["lanes"]["body"] == {"health": "live", "reason": "E off"}
    assert state["lanes"]["left"]["reason"] == "waiting for A"
    assert state["preview_url"] == "http://127.0.0.1:8083"


def test_pn_calibration_sequence():
    state, p = make(source="pn")
    calib = state["pn"]["calib"]
    feed(p, "[pn] auto-start capture")
    assert state["pn"]["capture"] == "starting"
    feed(p, "[pn] capture stream detected")
    assert state["pn"]["capture"] == "on"
    feed(p, "[pn] calibration starts in 7s")
    assert calib["phase"] == "waiting" and calib["countdown"] == 7
    feed(p, "[pn] command=c queued generation=3")
    assert calib["phase"] == "running" and calib["step"] == "dispatched"
    feed(p, "[pn] T-Pose: preparing")
    assert calib["pose"] == "T-Pose" and calib["step"] == "prepare"
    feed(p, "[pn] T-Pose: countdown 2")
    assert calib["step"] == "countdown" and calib["value"] == 2
    feed(p, "[pn] T-Pose: 50%")
    assert calib["step"] == "progress" and calib["value"] == 50
    feed(p, "[pn] A-Pose: 100%; waiting for calibration completion")
    assert calib["pose"] == "A-Pose" and calib["step"] == "finishing"
    assert calib["at"] is None
    notices = feed(p, "[pn] calibration complete; press A to follow")
    assert calib["phase"] == "done" and notices[0]["level"] == "ok"
    done_at = calib["at"]
    assert done_at, "each result is time-stamped so the page can tell a new result from one already seen"
    notices = feed(p, "[pn] calibration failed: Calibration pose rejected (code=7)")
    assert calib["phase"] == "failed" and calib["message"] == "Calibration pose rejected"
    assert calib["at"] >= done_at
    assert not state["alerts"], "calibration failure is shown in its panel, not as an alert"


def test_pn_capture_commands():
    state, p = make(source="pn")
    feed(p, "[pn] command=f queued generation=2")
    assert state["pn"]["capture"] == "stopping"
    feed(p, "[pn] command=f result=done code=0")
    assert state["pn"]["capture"] == "off"
    feed(p, "[pn] command=n result=Capture is Running code=5")
    assert state["pn"]["capture"] == "on"
    assert feed(p, "[pn] press N and wait for capture before calibration/hand reset")


@pytest.mark.parametrize("before, key, after", [
    ("[pn] command=f result=done code=0", "f", "off"),  # pressing F twice: still stopped
    ("[pn] capture stream detected", "n", "on"),
])
def test_refused_capture_command_keeps_the_program_state(before, key, after):
    # rp_teleop changes its capture state only on success; the page must not stay "正在停止/启动中".
    state, p = make(source="pn")
    feed(p, before, f"[pn] command={key} queued generation=3")
    notices = feed(p, f"[pn] command={key} result=Capture is not running code=7")
    assert state["pn"]["capture"] == after and "未成功" in notices[-1]["text"]
    state, p = make(source="pn")  # a refused auto-start: never captured
    feed(p, "[pn] auto-start capture", "[pn] command=n result=device busy code=3")
    assert state["pn"]["capture"] == "off"


def test_preview_connection_without_request_is_not_an_alert():
    # Seen on the real machine: a browser preconnected to the 3D preview and closed without a request.
    state, p = make()
    block = ["opening handshake failed", "Traceback (most recent call last):",
             '  File "websockets/streams.py", line 46, in read_line',
             "EOFError: stream ends after 0 bytes, before end of line", "",
             "The above exception was the direct cause of the following exception:", "",
             "Traceback (most recent call last):", '  File "websockets/http11.py", line 140, in parse',
             "EOFError: connection closed while reading HTTP request line", "",
             "The above exception was the direct cause of the following exception:", "",
             "Traceback (most recent call last):", '  File "websockets/asyncio/server.py", line 207, in handshake',
             "websockets.exceptions.InvalidMessage: did not receive a valid HTTP request"]
    feed(p, *block, *block)
    assert state["alerts"] == []
    feed(p, "EOFError: PN stream closed unexpectedly")  # other errors still alert
    assert len(state["alerts"]) == 1


def test_worker_forced_at_exit_is_reported():
    state, p = make()
    feed(p, "rp-pnlink-source: forced shutdown after timeout")
    assert "已被强制结束" in state["alerts"][-1]["hint"]


def test_recording_lifecycle():
    state, p = make(recording=True)
    rec = state["recording"]
    assert rec["state"] == "unknown"
    feed(p, "[recording] recording: idle; pending=-; elapsed=0.0s")
    assert rec["state"] == "idle"
    notices = feed(p, "[recording] recording: recording; pending=-; elapsed=0.2s | recording session: 20261112_teleop "
                      "| recording path: /home/robo/raw/20261112_teleop")
    assert rec["state"] == "recording" and rec["session"] == "20261112_teleop"
    assert rec["path"] == "/home/robo/raw/20261112_teleop" and notices
    feed(p, "[recording] recording: incomplete; pending=-; elapsed=31.5s | recording session: s1 | recording path: /p "
            "| recording missing topics: /imu, /ego/left/video")
    assert rec["state"] == "incomplete" and rec["missing"] == ["/imu", "/ego/left/video"] and rec["elapsed"] == 31.5
    notices = feed(p, "[recording] recording: unknown; pending=-; elapsed=0.0s | recording error: Recording unavailable: "
                      "No module named 'capture_recorder'; check ROS and CAPTURE_SETUP")
    assert rec["error"].startswith("Recording unavailable") and notices[-1]["level"] == "error"
    assert state["alerts"] and "录制接口" in state["alerts"][-1]["hint"]
    assert not feed(p, "[recording] recording: unknown; pending=-; elapsed=0.0s | recording error: Recording unavailable: "
                       "No module named 'capture_recorder'; check ROS and CAPTURE_SETUP"), "same error is not repeated"


def test_devices():
    state, p = make(dj06=True, gamepad=True)
    feed(p, "[dj06] connected address=68:89:75:D6:69:CA", "[gamepad] waiting for device: 83:28; keyboard remains available")
    assert state["devices"]["dj06"]["status"] == "on"
    assert state["devices"]["gamepad"]["status"] == "missing"
    feed(p, "[dj06] device disconnected")
    assert state["devices"]["dj06"]["status"] == "lost"


def test_errors_become_alerts_with_hints():
    state, p = make()
    feed(p, "Traceback (most recent call last):", '  File "x.py", line 1, in <module>',
         "RuntimeError: source startup failed: OSError: [Errno 99] Cannot assign requested address")
    assert len(state["alerts"]) == 1 and "动捕网口" in state["alerts"][0]["hint"]
    feed(p, "[control-received] source=keyboard seq=1 action=A", "[state] body: waiting/stale; source startup failed")
    assert len(state["alerts"]) == 1


def test_teleop_requested_stop():
    state, p = make()
    feed(p, "[control] action=STOP result=publication-revoked; shutting down")
    assert state["stop_requested_by_teleop"]


def test_ansi_and_garbage_are_harmless():
    state, p = make()
    feed(p, "\x1b[1;36m[control] source=keyboard seq=1 action=X result=applied mode=follow E=True -> "
            "mode=stand E=True; body=armed left=armed right=armed\x1b[0m", "", "[pn] ", "[recording] nonsense")
    assert state["mode"] == "stand"


# The console reads rp_teleop output instead of changing rp_teleop. These checks
# fail loudly when a print format the parser depends on is edited upstream.
FORMATS = {
    "runtime/live.py": [
        'f"[control] source={event.source} seq={event.sequence} action={event.action} "',
        'f"result={result} {before} -> mode={self.policy.mode} E={self.policy.enabled}; "',
        'before = f"mode={self.policy.mode} E={self.policy.enabled}"',
        'print(f"[state] {description}", flush=True)',
        'print(f"[worker] name={name} ready: {message}", flush=True)',
        '"[control] action=STOP result=publication-revoked; shutting down"',
    ],
    "runtime/policy.py": ['status.append(f"{channel}: {health}; {reason}")', 'reason = "waiting for A"',
                          'reason = "publication permitted"', 'reason = "E off"'],
    "runtime/session.py": ['print(f"RP1 preview: http://{self.config.host}:{self.server.get_port()}", flush=True)'],
    "sources/pnlink.py": [
        'print(f"[pn] calibration starts in {remaining}s", flush=True)',
        'text = f"{name}: preparing"', 'text = f"{name}: countdown {value}"', 'text = f"{name}: {value}%"',
        'text += "; waiting for calibration completion"',
        'print("[pn] calibration complete; press A to follow", flush=True)',
        'print(f"[pn] calibration failed: {detail} (code={code})", flush=True)',
        'print(f"[pn] command={key} result={detail} code={code}", flush=True)',
        'print(f"[pn] command={key} queued generation={self.generation}", flush=True)',
        'print("[pn] capture stream detected", flush=True)',
    ],
    "recording/client.py": [
        'lines = [f"recording: {detail}; pending={state[\'pending\'] or \'-\'}; elapsed={state[\'elapsed\']:.1f}s"]',
        'lines.append(f"recording session: {state[\'session_id\']}")',
        'lines.append(f"recording path: {state[\'path\']}")',
        'lines.append(f"recording error: {state[\'error\']}")',
        'lines.append("recording missing topics: " + ", ".join(state["missing"]))',
        'print(colored("[recording] " + " | ".join(self.diagnostics()), color), flush=True)',
    ],
    "control/keyboard.py": ['action = "STOP" if value in (27, 3) else KEYBOARD_ACTIONS.get(chr(value).upper())',
                            "previous = termios.tcgetattr(fd) if os.isatty(fd) else None"],
    "control/console.py": ['"A": "A", "X": "X", "B": "RECORD_START", "S": "RECORD_STOP", "E": "E",',
                           '"N": "N", "F": "F", "C": "C", "R": "R", "H": "HELP",'],
    "control/dj06.py": ['print(f"[dj06] connected address={address}", flush=True)'],
}


@pytest.mark.parametrize("relative", sorted(FORMATS))
def test_rp_teleop_formats_unchanged(relative):
    path = SRC / relative
    if not path.is_file():
        pytest.skip(f"rp_teleop source not found: {path}")
    text = Path(path).read_text(encoding="utf-8")
    missing = [fragment for fragment in FORMATS[relative] if fragment not in text]
    assert not missing, f"{relative} output format changed; update rp_webui/parser.py: {missing}"
