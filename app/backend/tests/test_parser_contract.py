"""Contract tests locking B3 log parser and telemetry reader against rp_teleop output."""

from __future__ import annotations

import json
from pathlib import Path

from rp_app.teleop.parser import TeleopLogParser
from rp_app.teleop.telemetry import PerformanceTelemetryReader


def test_parse_real_rp_teleop_lines() -> None:
    parser = TeleopLogParser()

    for worker in ("source", "body", "left", "right"):
        parser.feed(f"[worker] name={worker} ready: initialized")
    assert all(parser.facts.workers.values())

    parser.feed("\x1b[1;36m[control] source=keyboard seq=1 action=A result=applied mode=stand E=True -> mode=follow E=True; body=armed left=armed right=armed\x1b[0m")
    assert parser.facts.mode == "follow"
    assert parser.facts.publish is True
    assert parser.facts.lanes["body"]["arm"] == "armed"

    # Glued PICO SDK chatter without newline before [state].
    events = parser.feed("device find TestDevice[state] left: live; publication permitted[state] right: waiting/stale; timeout")
    assert parser.facts.lanes["left"]["health"] == "live"
    assert parser.facts.lanes["right"]["health"] == "waiting/stale"
    assert any(ev.kind == "state" and ev.data["channel"] == "right" for ev in events)

    # Actual rp_teleop dj06 format ("connected name=...").
    parser.feed("[dj06] connected name=DJ-06")
    assert parser.facts.aux_dj06 == "connected"
    parser.feed("[dj06] device disconnected")
    assert parser.facts.aux_dj06 == "disconnected"

    # Preview URL line from visualization/session.py.
    parser.feed("RP1 preview: http://127.0.0.1:8083")
    assert parser.facts.preview_url == "http://127.0.0.1:8083"

    # Dynamic calibration poses.
    parser.feed("[pn] calibration starts in 7s")
    assert parser.facts.calib.phase == "countdown"
    assert parser.facts.calib.countdown == 7

    parser.feed("[pn] T-Pose: 45%")
    assert parser.facts.calib.phase == "collecting"
    assert parser.facts.calib.pose == "T-Pose"
    assert parser.facts.calib.progress == 45

    parser.feed("[pn] T-Pose: 100%; waiting for calibration completion")
    assert parser.facts.calib.phase == "waiting"

    parser.feed("[pn] calibration complete; press A to follow")
    assert parser.facts.calib.phase == "done"

    # Recording cross-check line.
    parser.feed(
        "[recording] recording: incomplete; pending=-; elapsed=12.4s | "
        "recording session: 20261208_120000_abcd1234 | recording missing topics: /dexhand_right/cmd"
    )
    assert parser.facts.recording_cross_check["detail"] == "incomplete"
    assert parser.facts.recording_cross_check["missing_topics"] == ["/dexhand_right/cmd"]


def test_performance_telemetry_reader(tmp_path: Path) -> None:
    payload = {
        "owner": "body",
        "monotonic_ns": 123456789,
        "window_s": 1.0,
        "streams": {"body": {"hz": 49.8, "max_gap_ms": 24.1, "age_ms": 12.4, "mean_ms": 2.1, "max_ms": 4.5}},
    }
    (tmp_path / "body.log").write_text("2026-12-08 10:00:00 " + json.dumps(payload) + "\n", encoding="utf-8")

    reader = PerformanceTelemetryReader(tmp_path, stale_s=2.0)
    lanes = {
        "body": {"health": "live"},
        "left": {"health": "live"},
        "right": {"health": "waiting/stale"},
    }
    rows = reader.read(lanes, connected=True)
    by_ch = {r["ch"]: r for r in rows}
    assert by_ch["body"]["state"] == "live"
    assert by_ch["body"]["hz"] == 49.8
    assert by_ch["body"]["age_ms"] == 12
    assert by_ch["right"]["state"] == "stale"

    na_rows = reader.read(lanes, connected=False)
    assert all(r["state"] == "na" and r["hz"] is None for r in na_rows)

    # A truncated/partial trailing JSON line must fall back to the previous valid record.
    (tmp_path / "body.log").write_text(
        "2026-12-08 10:00:00 " + json.dumps(payload) + "\n2026-12-08 10:00:01 {\"streams\": {\"body\": {\"hz\":\n",
        encoding="utf-8",
    )
    recovered = {r["ch"]: r for r in reader.read(lanes, connected=True)}
    assert recovered["body"]["hz"] == 49.8
    assert recovered["body"]["age_ms"] == 12


def test_legacy_pico_idle_controller_and_hardware_gate_parsing(tmp_path: Path) -> None:
    parser = TeleopLogParser()
    parser.feed("[worker] name=source ready: SDK connected; legacy controller freshness may use payload changes")
    assert parser.facts.legacy_controller_freshness is True
    assert parser.facts.hardware_controls_unlocked is False

    # Before controllers have ever reported live, waiting/stale remains waiting/stale.
    parser.feed("[state] body: live; publication permitted")
    parser.feed("[state] left: waiting/stale; publication permitted")
    parser.feed("[state] right: waiting/stale; publication permitted")
    assert parser.facts.effective_lane_health("body") == "live"
    assert parser.facts.effective_lane_health("left") == "waiting/stale"
    assert parser.facts.effective_lane_health("right") == "waiting/stale"

    # Once controllers report live, stationary waiting/stale in stand mode becomes "idle" while body stays live.
    parser.feed("[state] left: live; publication permitted")
    parser.feed("[state] right: live; publication permitted")
    parser.feed("[state] left: waiting/stale; publication permitted")
    assert parser.facts.effective_lane_health("left") == "idle"
    assert parser.facts.effective_lane_health("right") == "live"

    # Explicit disconnect and invalid-frame reasons must never be treated as stationary idle.
    parser.feed("[state] left: waiting/stale; Controller disconnected")
    assert parser.facts.effective_lane_health("left") == "waiting/stale"
    parser.feed("[state] left: live; publication permitted")
    parser.feed("[state] left: waiting/stale; publication permitted")
    assert parser.facts.effective_lane_health("left") == "idle"

    reader = PerformanceTelemetryReader(tmp_path, stale_s=2.0)
    rows = {r["ch"]: r for r in reader.read(parser.facts.effective_lanes(), connected=True)}
    assert rows["left"]["state"] == "live"

    # Real headset disconnect (body stale or device missing) immediately invalidates idle tolerance.
    parser.feed("[state] body: waiting/stale; publication permitted")
    assert parser.facts.effective_lane_health("body") == "waiting/stale"
    assert parser.facts.effective_lane_health("left") == "waiting/stale"

    parser.feed("[state] body: live; publication permitted")
    assert parser.facts.effective_lane_health("left") == "idle"

    parser.feed("device missing TestDevice")
    assert all(not seen for seen in parser.facts.lane_seen_live.values())
    assert parser.facts.effective_lane_health("left") == "waiting/stale"

    # Hardware gate unlock/lock receipts update facts.hardware_controls_unlocked.
    parser.feed(
        "[control] source=keyboard seq=1 action=HW_UNLOCK result=hardware controls unlocked "
        "mode=stand E=True -> mode=stand E=True; body=requires-A left=requires-A right=requires-A"
    )
    assert parser.facts.hardware_controls_unlocked is True
    parser.feed(
        "[control] source=keyboard seq=2 action=HW_LOCK result=hardware controls locked "
        "mode=stand E=True -> mode=stand E=True; body=requires-A left=requires-A right=requires-A"
    )
    assert parser.facts.hardware_controls_unlocked is False
