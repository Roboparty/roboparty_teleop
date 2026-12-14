"""TeleopService and ManagedSubprocess against a fake rp_teleop subprocess."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import pytest

from rp_app.config import load_config
from rp_app.teleop.process import ManagedSubprocess
from rp_app.teleop.service import TeleopService
from support.waiting import eventually


FAKE_TELEOP_SCRIPT = r'''
import os
import sys

mode = "stand"
publish = "--publish" in sys.argv
hw_unlocked = "--hardware-gate" not in sys.argv
seq = 0
armed = True

for name in ("source", "body", "left", "right"):
    print(f"[worker] name={name} ready: ok", flush=True)
print("RP1 preview: http://127.0.0.1:18083", flush=True)
for ch in ("body", "left", "right"):
    print(f"[state] {ch}: live; ok", flush=True)
print("[dj06] connected name=DJ-06", flush=True)

fd = sys.stdin.fileno()
while True:
    data = os.read(fd, 64)
    if not data:
        break
    for b in data:
        if b in (27, 3):
            print("[control] action=STOP result=publication-revoked; shutting down", flush=True)
            sys.exit(0)
        raw_ch = chr(b)
        ch = raw_ch.upper()
        seq += 1
        before = f"mode={mode} E={publish}"
        if raw_ch == "{":
            hw_unlocked = False
            print(f"[control-received] source=keyboard seq={seq} action=HW_LOCK", flush=True)
            print(f"[control] source=keyboard seq={seq} action=HW_LOCK result=hardware controls locked {before} -> mode={mode} E={publish}; body=requires-A left=requires-A right=requires-A", flush=True)
        elif raw_ch == "}":
            hw_unlocked = True
            print(f"[control-received] source=keyboard seq={seq} action=HW_UNLOCK", flush=True)
            print(f"[control] source=keyboard seq={seq} action=HW_UNLOCK result=hardware controls unlocked {before} -> mode={mode} E={publish}; body=requires-A left=requires-A right=requires-A", flush=True)
        elif ch == "A":
            print(f"[control-received] source=keyboard seq={seq} action=A", flush=True)
            if armed:
                mode = "follow"
                lanes = "body=armed left=armed right=armed"
                result = "applied"
            else:
                lanes = "body=no-fresh-target left=no-fresh-target right=no-fresh-target"
                result = "applied"
            print(f"[control] source=keyboard seq={seq} action=A result={result} {before} -> mode={mode} E={publish}; {lanes}", flush=True)
        elif ch == "X":
            print(f"[control-received] source=keyboard seq={seq} action=X", flush=True)
            mode = "stand"
            print(f"[control] source=keyboard seq={seq} action=X result=applied {before} -> mode={mode} E={publish}; body=requires-A left=requires-A right=requires-A", flush=True)
        elif ch == "E":
            print(f"[control-received] source=keyboard seq={seq} action=E", flush=True)
            publish = not publish
            print(f"[control] source=keyboard seq={seq} action=E result=applied {before} -> mode={mode} E={publish}; body=requires-A left=requires-A right=requires-A", flush=True)
        elif ch == "C":
            print(f"[control-received] source=keyboard seq={seq} action=C", flush=True)
            print(f"[control] source=keyboard seq={seq} action=C result=queued to PN source {before} -> mode={mode} E={publish}; body=requires-A left=requires-A right=requires-A", flush=True)
            print("[pn] calibration starts in 1s", flush=True)
            print("[pn] B-Pose: 100%; waiting for calibration completion", flush=True)
            print("[pn] calibration complete; press A to follow", flush=True)
        elif ch == "B":
            print(f"[control-received] source=keyboard seq={seq} action=RECORD_START", flush=True)
            print(f"[control] source=keyboard seq={seq} action=RECORD_START result=recording request queued {before} -> mode={mode} E={publish}; request_id=rec-123", flush=True)
'''


async def test_teleop_service_subprocess_roundtrip(tmp_path: Path) -> None:
    script_path = tmp_path / "fake_teleop.py"
    script_path.write_text(FAKE_TELEOP_SCRIPT, encoding="utf-8")

    events: list[tuple[str, dict]] = []
    aux_ready = asyncio.Event()

    def on_event(kind, data):
        events.append((kind, data))
        if kind == "teleop_aux" and data.get("state") == "connected":
            aux_ready.set()

    cfg = load_config(mock_mode=False, data_dir=tmp_path / "data")
    captured_flags: list[str] = []

    def command_factory(_dev, _ov, flags):
        captured_flags[:] = list(flags)
        return ([sys.executable, "-u", str(script_path), *flags], tmp_path)

    svc = TeleopService(
        cfg,
        on_event,
        command_factory=command_factory,
    )

    overlay = await svc.start(device="pnlink", task="pick_cup", publish=True)
    assert overlay.config_path.is_file()
    assert "--hardware-gate" in captured_flags
    assert svc.status == "running"
    assert svc.facts.publish is True
    assert svc.facts.hardware_controls_unlocked is False
    await asyncio.wait_for(aux_ready.wait(), timeout=2)
    assert svc.facts.preview_url == "http://127.0.0.1:18083"
    assert svc.facts.aux_dj06 == "connected"

    res_unlock = await svc.set_hardware_controls(True)
    assert res_unlock.ok is True
    assert svc.facts.hardware_controls_unlocked is True

    res_lock = await svc.set_hardware_controls(False)
    assert res_lock.ok is True
    assert svc.facts.hardware_controls_unlocked is False

    res_follow = await svc.send_command("follow")
    assert res_follow.ok is True
    assert svc.facts.mode == "follow"

    # Idempotent publish_set should not toggle when already True.
    res_pub_noop = await svc.publish_set(True)
    assert res_pub_noop.ok is True
    assert svc.facts.publish is True

    res_pub_off = await svc.publish_set(False)
    assert res_pub_off.ok is True
    assert svc.facts.publish is False

    # Calibration auto-restores to stand mode before sending C.
    res_cal = await svc.send_command("pn_calibrate")
    assert res_cal.ok is True
    assert svc.facts.mode == "stand"

    res_record = await svc.send_command("record_start")
    assert res_record.ok is True
    start_event = next(data for kind, data in events if kind == "teleop_control" and data["action"] == "RECORD_START")
    assert start_event["request_id"] == "rec-123"

    # Hard guard refuses stopping while recording is active.
    with pytest.raises(RuntimeError, match="RECORDING_ACTIVE"):
        await svc.stop(recording_active=True)

    await svc.stop(recording_active=False)
    assert svc.status == "stopped"


async def test_managed_subprocess_ignores_stale_callbacks_and_cleans_cancelled_waiter(tmp_path: Path) -> None:
    lines: list[str] = []
    exits: list[tuple[int, bool]] = []
    runner = ManagedSubprocess(on_line=lines.append, on_exit=lambda code, stopped: exits.append((code, stopped)))

    stale_proc = object()
    active_proc = object()
    runner._proc = active_proc  # type: ignore[assignment]
    runner._handle_line(stale_proc, "stale-line")  # type: ignore[arg-type]
    runner._handle_exit(stale_proc, 1)  # type: ignore[arg-type]
    assert runner._proc is active_proc
    assert lines == []
    assert exits == []

    # Cancelled send_command must not leak its pending waiter future.
    script_path = tmp_path / "silent_teleop.py"
    script_path.write_text(
        "import os, sys\n"
        "for name in ('source', 'body', 'left', 'right'):\n"
        "    print(f'[worker] name={name} ready: ok', flush=True)\n"
        "# Never answers commands; exits on ESC (graceful stop) or stdin EOF.\n"
        "while (data := os.read(sys.stdin.fileno(), 64)) and b'\\x1b' not in data:\n"
        "    pass\n",
        encoding="utf-8",
    )
    cfg = load_config(mock_mode=False, data_dir=tmp_path / "data")
    svc = TeleopService(
        cfg,
        lambda _k, _d: None,
        command_factory=lambda _dev, _ov, _flags: ([sys.executable, "-u", str(script_path)], tmp_path),
    )
    try:
        await svc.start(device="pico", task="pick_cup", publish=False)
        task = asyncio.create_task(svc.send_command("follow", timeout_s=5.0))
        await eventually(lambda: len(svc._waiters) == 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert svc._waiters == {}
    finally:
        await svc.stop(force=True)
