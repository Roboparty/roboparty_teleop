"""Subprocess integration test for B3 TeleopService using a fake rp_teleop script."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import pytest

from rp_app.config import load_config
from rp_app.teleop.service import TeleopService


FAKE_TELEOP_SCRIPT = r'''
import os
import sys

mode = "stand"
publish = "--publish" in sys.argv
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
        ch = chr(b).upper()
        seq += 1
        before = f"mode={mode} E={publish}"
        if ch == "A":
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
    svc = TeleopService(
        cfg,
        on_event,
        command_factory=lambda _dev, _ov, flags: ([sys.executable, "-u", str(script_path), *flags], tmp_path),
    )

    overlay = await svc.start(device="pnlink", task="pick_cup", publish=True)
    assert overlay.config_path.is_file()
    assert svc.status == "running"
    assert svc.facts.publish is True
    await asyncio.wait_for(aux_ready.wait(), timeout=2)
    assert svc.facts.preview_url == "http://127.0.0.1:18083"
    assert svc.facts.aux_dj06 == "connected"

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
