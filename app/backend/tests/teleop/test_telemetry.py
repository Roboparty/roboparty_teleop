"""Performance telemetry reader over rp_teleop JSON log lines."""

from __future__ import annotations

import json
from pathlib import Path

from rp_app.teleop.telemetry import PerformanceTelemetryReader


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
