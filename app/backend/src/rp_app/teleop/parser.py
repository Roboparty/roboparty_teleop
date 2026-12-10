"""Contract-tested parser for rp_teleop stdout/stderr log streams (Grade-A bridge)."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from typing import Any


CHANNELS = ("body", "left", "right")
WORKERS = ("source", "body", "left", "right")
STANDBY_STALE_REASONS = frozenset({"publication permitted", "E off"})

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MARKERS = (
    "[control-received] ",
    "[control-error] ",
    "[control] ",
    "[state] ",
    "[worker] ",
    "[pn] ",
    "[recording] ",
    "[dj06] ",
    "[gamepad] ",
    "[pico] ",
    "[pico-button] ",
)
MARKER_RE = re.compile("|".join(re.escape(m) for m in MARKERS))

# Exact formats verified against rp_teleop/src/rp_teleop/{runtime/live.py,control/*.py,sources/pnlink.py,recording/client.py}.
CONTROL_RECEIVED_RE = re.compile(
    r"^\[control-received\] source=(?P<source>\S+)(?:\s+seq=(?P<seq>\d+))?.*?\s+action=(?P<action>\S+)$"
)
CONTROL_RE = re.compile(
    r"^\[control\] source=(?P<source>\S+) seq=(?P<seq>\d+) action=(?P<action>\S+) "
    r"result=(?P<result>.*) mode=(?P<m0>\w+) E=(?P<e0>True|False|on|off) "
    r"-> mode=(?P<m1>\w+) E=(?P<e1>True|False|on|off); (?P<lanes>.*)$"
)
STATE_RE = re.compile(
    r"^\[state\] (?P<channel>body|left|right): (?P<health>live|waiting/stale); (?P<reason>.*)$"
)
WORKER_READY_RE = re.compile(r"^\[worker\] name=(?P<name>\w+) ready:")
PREVIEW_RE = re.compile(r"^RP1 preview: (?P<url>http\S+)")

PN_COUNTDOWN_RE = re.compile(r"^\[pn\] calibration starts in (?P<s>\d+)s$")
PN_FAILED_RE = re.compile(r"^\[pn\] calibration failed: (?P<detail>.*) \(code=(?P<code>-?\d+)\)$")
PN_RESULT_RE = re.compile(r"^\[pn\] command=(?P<key>[nfcr]) result=(?P<detail>.*) code=(?P<code>-?\d+)$")
PN_QUEUED_RE = re.compile(r"^\[pn\] command=(?P<key>[nfcr]) queued generation=\d+$")
PN_POSE_RE = re.compile(
    r"^\[pn\] (?P<pose>[^:]+): (?:(?P<prepare>preparing)|countdown (?P<countdown>\d+)|"
    r"(?P<percent>\d+)%(?P<finishing>; waiting for calibration completion)?)$"
)
RECORDING_RE = re.compile(
    r"^\[recording\] recording: (?P<detail>\S+); pending=(?P<pending>\S+); elapsed=(?P<elapsed>[\d.]+)s"
)


def _segments(line: str) -> tuple[str, ...]:
    cuts = [m.start() for m in MARKER_RE.finditer(line)]
    if not cuts:
        return (line,)
    if cuts[0] > 0:
        cuts.insert(0, 0)
    return tuple(line[s:e] for s, e in zip(cuts, [*cuts[1:], len(line)]))


def _parse_bool_e(val: str) -> bool:
    return val in ("True", "on")


@dataclass
class ParsedEvent:
    kind: str  # control_received | control | state | worker_ready | preview | pn_calib | recording | aux | error
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class CalibrationFacts:
    phase: str = "idle"  # idle | countdown | collecting | waiting | done | failed
    countdown: int | None = None
    pose: str = "V-Pose"
    progress: int = 0
    error: str = ""


@dataclass
class TeleopFacts:
    mode: str = "stand"  # stand | follow
    publish: bool = False
    workers: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(WORKERS, False))
    lanes: dict[str, dict[str, str]] = field(
        default_factory=lambda: {c: {"health": "unknown", "reason": "", "arm": "unknown"} for c in CHANNELS}
    )
    lane_seen_live: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(CHANNELS, False))
    legacy_controller_freshness: bool = False
    hardware_controls_unlocked: bool = False
    preview_url: str | None = None
    pn_capture_stream: bool = False
    calib: CalibrationFacts = field(default_factory=CalibrationFacts)
    aux_dj06: str = "none"  # none | connected | disconnected
    aux_xbox: str = "none"
    recording_cross_check: dict[str, Any] = field(default_factory=dict)
    stop_requested_by_teleop: bool = False
    last_updated_mono: float = field(default_factory=time.monotonic)

    def is_legacy_controller_idle(self, channel: str) -> bool:
        """True when a legacy PICO controller is stationary while headset body stream is live in stand mode."""
        if channel not in ("left", "right") or not self.legacy_controller_freshness:
            return False
        if self.mode != "stand":
            return False
        if (self.lanes.get("body") or {}).get("health") != "live":
            return False
        if not self.lane_seen_live.get(channel, False):
            return False
        lane = self.lanes.get(channel) or {}
        return lane.get("health") == "waiting/stale" and lane.get("reason", "") in STANDBY_STALE_REASONS

    def effective_lane_health(self, channel: str) -> str:
        lane = self.lanes.get(channel) or {}
        health = lane.get("health", "unknown")
        if health == "live":
            return "live"
        if self.is_legacy_controller_idle(channel):
            return "idle"
        return health

    def effective_lanes(self) -> dict[str, dict[str, str]]:
        return {
            c: {**(self.lanes.get(c) or {}), "health": self.effective_lane_health(c)}
            for c in CHANNELS
        }


class TeleopLogParser:
    """Line-by-line parser transforming rp_teleop console output into normalized facts and events."""

    def __init__(self, facts: TeleopFacts | None = None) -> None:
        self.facts = facts if facts is not None else TeleopFacts()

    def feed(self, raw_line: str) -> list[ParsedEvent]:
        clean = ANSI_RE.sub("", raw_line).rstrip("\r\n")
        if not clean:
            return []
        events: list[ParsedEvent] = []
        for segment in _segments(clean):
            self._dispatch(segment.strip(), events)
        self.facts.last_updated_mono = time.monotonic()
        return events

    def _dispatch(self, line: str, events: list[ParsedEvent]) -> None:
        if not line:
            return
        if line.startswith("[control-received] "):
            m = CONTROL_RECEIVED_RE.match(line)
            if m:
                events.append(
                    ParsedEvent(
                        "control_received",
                        {
                            "source": m["source"],
                            "seq": int(m["seq"]) if m["seq"] else None,
                            "action": m["action"],
                        },
                    )
                )
            return

        if line.startswith("[control-error] "):
            events.append(ParsedEvent("error", {"text": line}))
            return

        if line.startswith("[control] "):
            if line.startswith("[control] action=STOP result=publication-revoked"):
                self.facts.stop_requested_by_teleop = True
                self.facts.publish = False
                events.append(ParsedEvent("stopping", {"text": line}))
                return
            m = CONTROL_RE.match(line)
            if m:
                self.facts.mode = m["m1"]
                self.facts.publish = _parse_bool_e(m["e1"])
                lanes: dict[str, str] = {}
                recording_request_id = ""
                for token in m["lanes"].split():
                    if "=" in token:
                        k, v = token.split("=", 1)
                        if k in self.facts.lanes:
                            self.facts.lanes[k]["arm"] = v
                            lanes[k] = v
                        elif k == "request_id" and m["action"] == "RECORD_START":
                            recording_request_id = v
                result = m["result"].strip()
                ok = not any(w in result for w in ("ignored", "rejected", "overflow"))
                if ok and m["action"] == "HW_LOCK":
                    self.facts.hardware_controls_unlocked = False
                elif ok and m["action"] == "HW_UNLOCK":
                    self.facts.hardware_controls_unlocked = True
                events.append(
                    ParsedEvent(
                        "control",
                        {
                            "source": m["source"],
                            "seq": int(m["seq"]),
                            "action": m["action"],
                            "result": result,
                            "ok": ok,
                            "mode_before": m["m0"],
                            "mode": m["m1"],
                            "publish_before": _parse_bool_e(m["e0"]),
                            "publish": self.facts.publish,
                            "lanes": lanes,
                            **({"request_id": recording_request_id} if recording_request_id else {}),
                        },
                    )
                )
            return

        if line.startswith("[state] "):
            m = STATE_RE.match(line)
            if m:
                ch = m["channel"]
                self.facts.lanes[ch]["health"] = m["health"]
                self.facts.lanes[ch]["reason"] = m["reason"]
                if m["health"] == "live":
                    self.facts.lane_seen_live[ch] = True
                events.append(
                    ParsedEvent(
                        "state",
                        {"channel": ch, "health": m["health"], "reason": m["reason"]},
                    )
                )
            return

        if line.startswith("[worker] "):
            m = WORKER_READY_RE.match(line)
            if m and m["name"] in self.facts.workers:
                self.facts.workers[m["name"]] = True
                if m["name"] == "source" and "legacy controller freshness" in line:
                    self.facts.legacy_controller_freshness = True
                events.append(ParsedEvent("worker_ready", {"name": m["name"]}))
            return

        if line.startswith("[pn] "):
            self._parse_pn(line, events)
            return

        if line.startswith("[recording] "):
            self._parse_recording(line, events)
            return

        if line.startswith("[dj06] "):
            self._parse_aux("dj06", line[len("[dj06] "):], events)
            return

        if line.startswith("[gamepad] "):
            self._parse_aux("xbox", line[len("[gamepad] "):], events)
            return

        if "device missing" in line:
            for ch in CHANNELS:
                self.facts.lane_seen_live[ch] = False
            events.append(ParsedEvent("pico_disconnected", {"text": line}))
            return

        m = PREVIEW_RE.match(line)
        if m:
            self.facts.preview_url = m["url"]
            events.append(ParsedEvent("preview", {"url": m["url"]}))

    def _parse_pn(self, line: str, events: list[ParsedEvent]) -> None:
        calib = self.facts.calib
        if line == "[pn] capture stream detected":
            self.facts.pn_capture_stream = True
            events.append(ParsedEvent("pn_stream", {"active": True}))
            return
        if line.startswith("[pn] avatar stream resumed"):
            self.facts.pn_capture_stream = True
            events.append(ParsedEvent("pn_resumed", {"text": line}))
            return
        if line == "[pn] calibration complete; press A to follow":
            calib.phase = "done"
            calib.countdown = None
            calib.progress = 100
            calib.error = ""
            events.append(ParsedEvent("pn_calib", {"phase": "done"}))
            return
        if m := PN_COUNTDOWN_RE.match(line):
            calib.phase = "countdown"
            calib.countdown = int(m["s"])
            calib.error = ""
            events.append(ParsedEvent("pn_calib", {"phase": "countdown", "countdown": calib.countdown}))
            return
        if m := PN_FAILED_RE.match(line):
            calib.phase = "failed"
            calib.countdown = None
            calib.error = m["detail"]
            events.append(ParsedEvent("pn_calib", {"phase": "failed", "error": m["detail"], "code": int(m["code"])}))
            return
        if m := PN_POSE_RE.match(line):
            calib.pose = m["pose"].strip()
            calib.error = ""
            if m["prepare"]:
                calib.phase = "countdown"
            elif m["countdown"] is not None:
                calib.phase = "countdown"
                calib.countdown = int(m["countdown"])
            else:
                calib.countdown = None
                calib.progress = int(m["percent"])
                calib.phase = "waiting" if m["finishing"] else "collecting"
            events.append(
                ParsedEvent(
                    "pn_calib",
                    {"phase": calib.phase, "pose": calib.pose, "countdown": calib.countdown, "progress": calib.progress},
                )
            )
            return
        if m := PN_RESULT_RE.match(line):
            events.append(
                ParsedEvent("pn_result", {"key": m["key"], "detail": m["detail"], "code": int(m["code"])})
            )
            return
        if line.startswith("[pn] source error:"):
            events.append(ParsedEvent("error", {"text": line}))

    def _parse_recording(self, line: str, events: list[ParsedEvent]) -> None:
        m = RECORDING_RE.match(line)
        if not m:
            return
        info: dict[str, Any] = {
            "detail": m["detail"],
            "pending": m["pending"],
            "elapsed_s": float(m["elapsed"]),
            "session_id": "",
            "path": "",
            "error": "",
            "missing_topics": [],
        }
        for part in line.split(" | ")[1:]:
            if part.startswith("recording session: "):
                info["session_id"] = part[len("recording session: "):]
            elif part.startswith("recording path: "):
                info["path"] = part[len("recording path: "):]
            elif part.startswith("recording error: "):
                info["error"] = part[len("recording error: "):]
            elif part.startswith("recording missing topics: "):
                info["missing_topics"] = [t.strip() for t in part[len("recording missing topics: "):].split(",") if t.strip()]
        self.facts.recording_cross_check = info
        events.append(ParsedEvent("recording", info))

    def _parse_aux(self, kind: str, msg: str, events: list[ParsedEvent]) -> None:
        new_state: str | None = None
        # Both THIS branch ("connected name=...") and dev/webui ("connected address=...") are accepted.
        if msg.startswith("connected "):
            new_state = "connected"
        elif "disconnected" in msg or "read failed" in msg or "cannot open" in msg:
            new_state = "disconnected"
        elif msg.startswith("device not found") or msg.startswith("disabled"):
            new_state = "none"
        if new_state is None:
            return
        if kind == "dj06":
            self.facts.aux_dj06 = new_state
        else:
            self.facts.aux_xbox = new_state
        events.append(ParsedEvent("aux", {"device": kind, "state": new_state, "text": msg}))
