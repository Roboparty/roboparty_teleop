"""Stand-in for ``python -m rp_teleop`` so the console can be developed on any OS.

Prints the same line formats as rp_teleop and reacts to the same stdin keys.
It does not talk to devices, ROS or the robot.

Environment knobs for testing: RP_MOCK_FAIL=1 fails during startup,
RP_MOCK_FAST=1 shortens calibration timings.
"""

import argparse
import os
from pathlib import Path
import random
import sys
import threading
import time

import yaml

FAST = os.environ.get("RP_MOCK_FAST") == "1"
lock = threading.RLock()
stop = threading.Event()


def say(text):
    with lock:
        print(text, flush=True)


def pause(seconds):
    stop.wait(seconds * (0.1 if FAST else 1.0))


class Mock:
    def __init__(self, args, doc):
        self.args = args
        self.pn = doc.get("source", {}).get("kind") == "pnlink"
        self.port = doc.get("visualization", {}).get("port", 8083)
        self.calibration_delay = int(doc.get("pn", {}).get("calibration_delay_s", 10))
        self.task = (doc.get("recording") or {}).get("task", "teleop") if isinstance(doc.get("recording"), dict) else "teleop"
        self.mode = "stand"
        self.enabled = args.publish
        self.rearm = {c: True for c in ("body", "left", "right")}
        self.data = {c: False for c in ("body", "left", "right")}
        self.last_state = {}
        self.calibrating = False
        self.capturing = False
        self.seq = 0
        self.rec = "unknown"
        self.rec_started = 0.0
        self.session = self.path = ""

    # -- output in rp_teleop formats ------------------------------------------------
    def lanes(self):
        out = []
        for c in ("body", "left", "right"):
            reason = "no-fresh-target" if not self.data[c] else "requires-A" if self.rearm[c] else "armed"
            out.append(f"{c}={reason}")
        return " ".join(out)

    def report_state(self):
        for c in ("body", "left", "right"):
            health = "live" if self.data[c] else "waiting/stale"
            if self.mode == "follow" and not self.data[c]:
                reason = "no fresh target"
            elif self.mode == "follow" and self.rearm[c]:
                reason = "waiting for A"
            elif not self.enabled:
                reason = "E off"
            else:
                reason = "publication permitted"
            text = f"{c}: {health}; {reason}"
            if self.last_state.get(c) != text:
                say(f"[state] {text}")
                self.last_state[c] = text

    def report_recording(self):
        if not self.args.recording:
            return
        elapsed = time.monotonic() - self.rec_started if self.rec in ("recording", "saving", "saved") else 0.0
        pending = "start" if self.rec == "starting" else "-"
        parts = [f"recording: {self.rec}; pending={pending}; elapsed={elapsed:.1f}s"]
        if self.session:
            parts += [f"recording session: {self.session}", f"recording path: {self.path}"]
        say("[recording] " + " | ".join(parts))

    def controls(self):
        say("=" * 66)
        say("  RP TELEOP | SESSION CONTROLS   (mock)")
        say("  TARGET PUBLISH: E toggles on/off")
        say(f"  ROS: ON | RECORDING: {'ON' if self.args.recording else 'OFF (--recording required)'} | "
            f"DJ06: {'ON' if self.args.dj06 else 'OFF'} | GAMEPAD: {'ON' if self.args.gamepad else 'OFF'}")
        say("=" * 66)

    # -- startup ----------------------------------------------------------------------
    def start(self):
        self.controls()
        source = "pnlink" if self.pn else "pico"
        for name in (f"rp-{source}-source", "rp-body", "rp-left-hand", "rp-right-hand"):
            say(f"[worker] name={name} pid={random.randint(2000, 9000)} started")
        say(f"RP1 preview: http://127.0.0.1:{self.port}")
        if self.args.dj06:
            say("[dj06] connected address=68:89:75:D6:69:CA")
            say("[dj06] buttons={114: 'A', 116: 'X'}; swipes={'DOWN': 'C', 'RIGHT': 'RECORD_START', 'LEFT': 'RECORD_STOP'}")
        if self.args.gamepad:
            say("[gamepad] waiting for device: 83:28:03:11:85:C8; keyboard remains available")
        if self.pn:
            say("[pn] UDP 10.42.0.101:8002 <- 10.42.0.202:8080; avatar=auto")
            say("[pn] auto-start capture")
            say("[pn] command=n queued generation=1")
        pause(1.0)
        if os.environ.get("RP_MOCK_FAIL") == "1":
            say("[pn] source error: OSError: [Errno 99] Cannot assign requested address")
            pause(0.5)
            say("Traceback (most recent call last):")
            say('  File "rp_teleop/runtime/live.py", line 119, in _health')
            say("RuntimeError: source startup failed: OSError: [Errno 99] Cannot assign requested address")
            sys.exit(1)
        say("[worker] name=source ready: PN-Link source owner ready" if self.pn else
            "[worker] name=source ready: SDK connected; legacy controller freshness may use payload changes")
        if not self.pn:
            say("[pico] data=callback button_loop_target_hz=100 getter_keys=[] callback_fallback=[]")
        pause(1.5)
        for name in ("body", "left", "right"):
            say(f"[worker] name={name} ready: worker ready")
            pause(0.3)
        if self.pn:
            say("[pn] command=n result=done code=0")
            say("[pn] avatar discovered index=0")
            say("[pn] capture stream detected")
            self.capturing = True
        with lock:
            self.data = {c: True for c in self.data}
            self.report_state()
        if self.args.recording:
            self.report_recording()
            pause(1.0)
            self.rec = "idle"
            self.report_recording()

    # -- key handling -----------------------------------------------------------------
    def key(self, action):
        with lock:
            self.seq += 1
            say(f"[control-received] source=keyboard seq={self.seq} action={action}")
            before = f"mode={self.mode} E={self.enabled}"
            result = "applied"
            if action == "STOP":
                stop.set()
                return
            if action == "A":
                self.mode = "follow"
                for c in self.rearm:
                    if self.data[c]:
                        self.rearm[c] = False
            elif action == "X":
                self.mode = "stand"
            elif action == "E":
                self.enabled = not self.enabled
            elif action == "HELP":
                self.controls()
                result = "shown"
            elif action in ("RECORD_START", "RECORD_STOP"):
                result = self.record(action)
            elif action in ("N", "F", "C", "R"):
                if not self.pn:
                    result = "ignored: PN command requires a PN source"
                elif action == "C" and self.mode != "stand":
                    result = "rejected: calibration requires stand mode; press X (DJ06 Button B) first"
                else:
                    result = "queued to PN source"
                    threading.Thread(target=self.pn_command, args=(action.lower(),), daemon=True).start()
            say(f"[control] source=keyboard seq={self.seq} action={action} result={result} "
                f"{before} -> mode={self.mode} E={self.enabled}; {self.lanes()}")
            self.report_state()

    def record(self, action):
        if not self.args.recording:
            return "ignored: recording disabled (--recording required)"
        if action == "RECORD_START":
            if self.rec not in ("idle", "saved", "incomplete", "error"):
                return f"recording request ignored: state={self.rec} pending=-"
            threading.Thread(target=self.recording_start, daemon=True).start()
            return "recording request queued"
        if self.rec not in ("starting", "recording"):
            return f"recording request ignored: state={self.rec} pending=-"
        threading.Thread(target=self.recording_stop, daemon=True).start()
        return "recording request queued"

    def recording_start(self):
        with lock:
            self.rec, self.session, self.path = "starting", "", ""
            self.report_recording()
        pause(1.0)
        with lock:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            self.session = f"{stamp}_{self.task}"
            self.path = f"/home/robo/rp1_deploy_wbc/recordings/raw/{self.session}"
            self.rec, self.rec_started = "recording", time.monotonic()
            self.report_recording()

    def recording_stop(self):
        with lock:
            self.rec = "saving"
            self.report_recording()
        pause(2.0)
        with lock:
            self.rec = "saved"
            self.report_recording()

    def pn_command(self, key):
        if self.calibrating:
            say(f"[pn] command c still pending")
            return
        if key in ("c", "r") and not self.capturing:
            say("[pn] press N and wait for capture before calibration/hand reset")
            return
        if key == "c":
            self.calibrate()
            return
        with lock:
            self.data = {c: False for c in self.data}
            self.report_state()
        say(f"[pn] command={key} queued generation=2")
        pause(0.8)
        say(f"[pn] command={key} result=done code=0")
        if key == "n":
            self.capturing = True
        elif key == "f":
            self.capturing = False
        with lock:
            self.data = {c: self.capturing for c in self.data}
            self.rearm = {c: True for c in self.rearm}
            self.report_state()

    def calibrate(self):
        self.calibrating = True
        with lock:
            self.data = {c: False for c in self.data}
            self.rearm = {c: True for c in self.rearm}
            self.report_state()
        for remaining in range(self.calibration_delay, 0, -1):
            say(f"[pn] calibration starts in {remaining}s")
            pause(1.0)
        say("[pn] command=c queued generation=3")
        # The real device decides the poses and their order; this covers every pose in the SOP.
        poses = ("VB-Pose", "P-Pose", "T-Pose", "A-Pose", "F-Pose")
        for pose in poses:
            say(f"[pn] {pose}: preparing")
            pause(1.5)
            for value in (3, 2, 1):
                say(f"[pn] {pose}: countdown {value}")
                pause(1.0)
            for value in range(0, 101, 10):
                text = f"[pn] {pose}: {value}%"
                if value == 100 and pose == poses[-1]:
                    text += "; waiting for calibration completion"
                say(text)
                pause(0.3)
        pause(1.5)
        say("[pn] calibration complete; press A to follow")
        self.calibrating = False
        with lock:
            self.data = {c: True for c in self.data}
            self.report_state()


KEYS = {"A": "A", "X": "X", "B": "RECORD_START", "S": "RECORD_STOP", "E": "E",
        "N": "N", "F": "F", "C": "C", "R": "R", "H": "HELP"}


def keyboard(mock):
    while not stop.is_set():
        data = os.read(0, 64)
        if not data:
            return
        for value in data:
            action = "STOP" if value in (27, 3) else KEYS.get(chr(value).upper())
            if action:
                mock.key(action)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    for flag in ("dj06", "gamepad", "publish", "recording"):
        parser.add_argument(f"--{flag}", action="store_true")
    args = parser.parse_args()
    doc = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    mock = Mock(args, doc)
    threading.Thread(target=keyboard, args=(mock,), daemon=True).start()
    try:
        mock.start()
        while not stop.wait(0.2):
            pass
    except KeyboardInterrupt:
        pass
    say("[control] action=STOP result=publication-revoked; shutting down")
    if mock.rec in ("starting", "recording", "saving"):
        say(f"[recording] teleop exited; robot recording may still be active; "
            f"request_id=mock session_id={mock.session or '-'}")
    time.sleep(0.3)


if __name__ == "__main__":
    main()
