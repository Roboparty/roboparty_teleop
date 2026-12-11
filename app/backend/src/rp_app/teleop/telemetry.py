"""Read rp_teleop performance JSON logs to produce per-channel Hz and freshness telemetry."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any


from .parser import CHANNELS


CHANNEL_LABELS = {"body": "身体", "left": "左手", "right": "右手"}


def _tail_last_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
        if size == 0:
            return None
        read_len = min(size, 4096)
        with path.open("rb") as fh:
            fh.seek(size - read_len)
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None

    for line in reversed(chunk.splitlines()):
        idx = line.find("{")
        if idx == -1:
            continue
        try:
            data = json.loads(line[idx:])
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict) and "streams" in data:
            return data
    return None


class PerformanceTelemetryReader:
    """Reads latest 1 Hz JSON records from rp_teleop logs/performance/*.log."""

    def __init__(self, performance_dir: Path | None = None, *, stale_s: float = 2.0) -> None:
        self.performance_dir = performance_dir
        self.stale_s = stale_s

    def set_dir(self, performance_dir: Path | None) -> None:
        self.performance_dir = performance_dir

    def read(self, lanes: dict[str, dict[str, str]], *, connected: bool) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        now = time.time()
        for ch in CHANNELS:
            if not connected:
                results.append({"ch": ch, "name": CHANNEL_LABELS[ch], "state": "na", "hz": None, "age_ms": None})
                continue
            lane_health = (lanes.get(ch) or {}).get("health", "unknown")
            hz: float | None = None
            age_ms: int | None = None
            state = "live" if lane_health in ("live", "idle") else "stale"

            if self.performance_dir is not None:
                log_path = self.performance_dir / f"{ch}.log"
                if log_path.is_file():
                    file_age = now - log_path.stat().st_mtime
                    payload = _tail_last_json(log_path)
                    if payload and isinstance(payload.get("streams"), dict) and payload["streams"]:
                        # Prefer the primary stream entry for this worker.
                        stream = next(iter(payload["streams"].values()))
                        if isinstance(stream, dict):
                            if stream.get("hz") is not None:
                                hz = round(float(stream["hz"]), 1)
                            if stream.get("age_ms") is not None:
                                age_ms = int(round(float(stream["age_ms"])))
                    if file_age > self.stale_s:
                        state = "stale"
                        age_ms = max(age_ms or 0, int(file_age * 1000))

            results.append({"ch": ch, "name": CHANNEL_LABELS[ch], "state": state, "hz": hz, "age_ms": age_ms})
        return results
