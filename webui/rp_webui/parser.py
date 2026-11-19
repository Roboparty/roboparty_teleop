"""Turn rp_teleop console lines into page state.

Every pattern here mirrors a ``print`` in rp_teleop (runtime/live.py,
runtime/policy.py, sources/pnlink.py, recording/client.py, control/*.py).
If those formats change, tests/test_parser.py should fail first.
"""

import re
import time

CHANNELS = ("body", "left", "right")
WORKERS = ("source", "body", "left", "right")

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# The PICO SDK writes without a trailing newline, so its chatter can be glued
# in front of (or between) our own status lines: "device find TestDevice[state]
# left: live; ...". Split those back apart before dispatch.
MARKERS = ("[control-received] ", "[control] ", "[state] ", "[worker] ", "[pn] ",
           "[recording] ", "[dj06] ", "[gamepad] ")
MARKER_RE = re.compile("|".join(re.escape(marker) for marker in MARKERS))


def _segments(line):
    """Yield log-line segments that each start with a known marker."""
    cuts = [m.start() for m in MARKER_RE.finditer(line)]
    if not cuts:
        return (line,)
    if cuts[0] > 0:
        cuts.insert(0, 0)  # Keep the glued SDK chatter as its own segment.
    return tuple(line[start:end] for start, end in zip(cuts, cuts[1:] + [len(line)]))

CONTROL = re.compile(
    r"^\[control\] source=(?P<source>\S+) seq=(?P<seq>\d+) action=(?P<action>\S+) "
    r"result=(?P<result>.*) mode=(?P<m0>\w+) E=(?P<e0>True|False) "
    r"-> mode=(?P<m1>\w+) E=(?P<e1>True|False); (?P<lanes>.*)$")
STATE = re.compile(r"^\[state\] (?P<channel>body|left|right): (?P<health>live|waiting/stale); (?P<reason>.*)$")
WORKER_READY = re.compile(r"^\[worker\] name=(?P<name>\w+) ready: ")
PREVIEW = re.compile(r"^RP1 preview: (?P<url>http\S+)")

PN_COUNTDOWN = re.compile(r"^\[pn\] calibration starts in (?P<s>\d+)s$")
PN_FAILED = re.compile(r"^\[pn\] calibration failed: (?P<detail>.*) \(code=(?P<code>-?\d+)\)$")
PN_RESULT = re.compile(r"^\[pn\] command=(?P<key>[nfcr]) result=(?P<detail>.*) code=(?P<code>-?\d+)$")
PN_QUEUED = re.compile(r"^\[pn\] command=(?P<key>[nfcr]) queued generation=\d+$")
PN_POSE = re.compile(
    r"^\[pn\] (?P<pose>[^:]+): (?:(?P<prepare>preparing)|countdown (?P<countdown>\d+)|"
    r"(?P<percent>\d+)%(?P<finishing>; waiting for calibration completion)?)$")

RECORDING = re.compile(r"^\[recording\] recording: (?P<detail>\S+); pending=(?P<pending>\S+); elapsed=(?P<elapsed>[\d.]+)s")

# (pattern, Chinese hint) for errors an operator can act on.
HINTS = (
    (r"Cannot assign requested address|Errno 99", "本机没有动捕网口地址（默认 10.42.0.101）：检查动捕网线和电脑网口 IP"),
    (r"Address already in use|Errno 98", "端口被占用：可能已有另一个遥操程序在运行，先关闭它"),
    (r"PN-Link open failed", "无法连接 PN-Link：检查主节点供电和网线"),
    (r"\[dj06\] device not found", "未找到 DJ06：确认蓝牙已连接；连接后需重新开始遥操"),
    (r"Recording unavailable|CAPTURE_SETUP not found", "录制接口不可用：检查电脑本机录制接口（CAPTURE_SETUP）和 ROS 环境"),
    (r"startup timed out", "启动超时：检查设备是否连接、是否在发送数据"),
    (r"forced shutdown after timeout", "有后台进程没有按时退出，已被强制结束：请确认没有残留进程"),
    (r"xrobotoolkit_sdk", "未找到 PICO XRobot SDK：请工程师安装"),
    (r"PICO source error", "PICO 数据源出错：检查 PC Service 是否运行、头显是否连接"),
    (r"uv: (command )?not found", "未找到 uv：请工程师安装项目环境"),
    (r"No module named '?rclpy", "未加载 ROS 环境：请工程师检查 ROS Jazzy 安装"),
    (r"requires gamepad.address", "Xbox 手柄未配置地址：请工程师填写 gamepad.yaml"),
)
# A preview client may open a connection and close it without an HTTP request.
# Ignore only these websocket diagnostics; unrelated source errors must still surface.
WS_PROBE_NOISE = re.compile(r"^(?:opening handshake failed|EOFError: stream ends after \d+ bytes, before end of line|"
                            r"EOFError: connection closed while reading HTTP request line|"
                            r"websockets\.exceptions\.InvalidMessage: did not receive a valid HTTP request)$")
ERROR = re.compile(r"Traceback|Error\b|Error:|startup failed|startup timed out|source error|"
                   r"calibration failed|not found|\bfailed\b", re.IGNORECASE)

# Policy/runtime results that the operator should hear about, in plain words.
RESULT_TEXT = (
    ("recording disabled", "录制未启用：开始遥操时需勾选“启用机器人录制”"),
    ("recording stop takes priority", "同时收到开始和停止录制，已优先停止"),
    ("calibration requires stand mode", "标定前请先按“复原”"),
    ("PN command requires a PN source", "该操作只适用于 PN 动捕"),
    ("ignored: stopping", "程序正在退出，操作未执行"),
)


def hint_for(text):
    for pattern, hint in HINTS:
        if re.search(pattern, text):
            return hint
    return ""


def now_ms():
    return int(time.time() * 1000)


def initial_state(*, source="pn", publish=False, recording=False, dj06=False, gamepad=False):
    return {
        "mode": "stand",
        "publish": bool(publish),
        "lanes": {c: {"health": "unknown", "reason": ""} for c in CHANNELS},
        "workers": dict.fromkeys(WORKERS, False),
        "preview_url": None,
        "pn": {
            "capture": "starting" if source == "pn" else "n/a",
            "calib": {"phase": "idle", "countdown": None, "pose": "", "step": "", "value": None, "message": "",
                      "at": None},
        },
        "recording": {
            "enabled": bool(recording), "state": "unknown" if recording else "disabled", "pending": "-",
            "elapsed": 0.0, "elapsed_at": None, "session": "", "path": "", "error": "", "missing": [],
        },
        "devices": {
            "dj06": {"status": "waiting" if dj06 else "off", "text": ""},
            "gamepad": {"status": "waiting" if gamepad else "off", "text": ""},
        },
        "last_control": None,
        "alerts": [],
        "stop_requested_by_teleop": False,
    }


class LogParser:
    """Feed one line at a time; returns a list of notices ({level, text}) for toasts."""

    def __init__(self, state):
        self.state = state
        self._traceback = False
        self._capture_before = "off"  # rp_teleop starts without capture until N (or auto-start) succeeds

    def feed(self, raw):
        line = ANSI.sub("", raw).rstrip()
        if not line:
            return []
        notices = []
        for segment in _segments(line):
            try:
                self._dispatch(segment, notices)
            except Exception as exc:  # Never let a parsing slip break the console.
                notices.append({"level": "warn", "text": f"无法解析日志行：{exc}"})
        self._track_errors(line, notices)
        return notices

    # -- dispatch -----------------------------------------------------------------
    def _dispatch(self, line, notices):
        s = self.state
        if line.startswith("[control] "):
            self._control(line, notices)
        elif line.startswith("[state] "):
            m = STATE.match(line)
            if m:
                s["lanes"][m["channel"]] = {"health": m["health"], "reason": m["reason"]}
        elif line.startswith("[worker] "):
            m = WORKER_READY.match(line)
            if m and m["name"] in s["workers"]:
                s["workers"][m["name"]] = True
        elif line.startswith("[pn] "):
            self._pn(line, notices)
        elif line.startswith("[recording] "):
            self._recording(line, notices)
        elif line.startswith("[dj06] "):
            self._device("dj06", line[len("[dj06] "):])
        elif line.startswith("[gamepad] "):
            self._device("gamepad", line[len("[gamepad] "):])
        else:
            m = PREVIEW.match(line)
            if m:
                s["preview_url"] = m["url"]

    def _control(self, line, notices):
        s = self.state
        if line.startswith("[control] action=STOP result=publication-revoked"):
            s["stop_requested_by_teleop"] = True
            s["publish"] = False
            return
        m = CONTROL.match(line)
        if not m:
            return
        s["mode"], s["publish"] = m["m1"], m["e1"] == "True"
        result = m["result"]
        ok = not ("ignored" in result or "rejected" in result or "overflow" in result)
        s["last_control"] = {"source": m["source"], "action": m["action"], "result": result,
                             "ok": ok, "t": now_ms()}
        if ok or "duplicate" in result:
            return
        for needle, text in RESULT_TEXT:
            if needle in result:
                notices.append({"level": "warn", "text": text})
                return
        if result.startswith("recording request ignored"):
            state = re.search(r"state=(\S+)", result)
            state = state.group(1) if state else "?"
            if state == "unknown":
                text = "未收到机器人录制状态：确认机器人端已带 --capture 启动、网络正常"
            else:
                text = f"录制请求未执行（当前录制状态：{state}）"
            notices.append({"level": "warn", "text": text})
            return
        notices.append({"level": "warn", "text": f"操作未执行：{result}"})

    def _pn(self, line, notices):
        pn = self.state["pn"]
        calib = pn["calib"]
        if line == "[pn] auto-start capture":
            pn["capture"] = "starting"
        elif line == "[pn] capture stream detected":
            pn["capture"] = "on"
        elif line == "[pn] calibration complete; press A to follow":
            calib.update(phase="done", countdown=None, step="", value=100, message="", at=now_ms())
            notices.append({"level": "ok", "text": "标定成功"})
        elif line == "[pn] press N and wait for capture before calibration/hand reset":
            notices.append({"level": "warn", "text": "动捕还没有开始采集：先点“开始采集”，等数据正常后再操作"})
        elif line.startswith("[pn] command ") and line.endswith("still pending"):
            notices.append({"level": "warn", "text": "上一条动捕命令还在执行，请稍候"})
        elif line.startswith("[pn] avatar stream resumed"):
            notices.append({"level": "warn", "text": "动捕数据中断后已恢复：确认姿态正常后需重新按“跟随”"})
        elif line.startswith("[pn] source error:"):
            pn["capture"] = "error"
        elif m := PN_COUNTDOWN.match(line):
            calib.update(phase="waiting", countdown=int(m["s"]), pose="", step="", value=None, message="")
        elif m := PN_FAILED.match(line):
            calib.update(phase="failed", countdown=None, message=m["detail"], at=now_ms())
            notices.append({"level": "error", "text": f"标定失败：{m['detail']}"})
        elif m := PN_QUEUED.match(line):
            if m["key"] == "c":
                calib.update(phase="running", countdown=None, pose="", step="dispatched", value=None, message="")
            elif m["key"] in ("n", "f"):
                # The program changes its capture state only on success; remember it for a refusal.
                if pn["capture"] not in ("starting", "stopping"):
                    self._capture_before = pn["capture"]
                pn["capture"] = "starting" if m["key"] == "n" else "stopping"
        elif m := PN_RESULT.match(line):
            key, detail, success = m["key"], m["detail"], m["code"] == "0"
            lower = detail.lower()
            if key == "n" and (success or "capture is running" in lower):
                pn["capture"] = "on"
            elif key == "f" and (success or "capture is stopped" in lower):
                pn["capture"] = "off"
            elif key == "r" and success:
                notices.append({"level": "ok", "text": "手部姿态已复位"})
            elif not success:
                if key in ("n", "f") and pn["capture"] in ("starting", "stopping"):
                    pn["capture"] = self._capture_before
                name = {"n": "开始采集", "f": "停止采集", "r": "手部复位", "c": "标定"}[key]
                notices.append({"level": "warn", "text": f"{name}未成功：{detail}"})
        elif m := PN_POSE.match(line):
            calib.update(phase="running", countdown=None, pose=m["pose"].strip(), message="")
            if m["prepare"]:
                calib.update(step="prepare", value=None)
            elif m["countdown"] is not None:
                calib.update(step="countdown", value=int(m["countdown"]))
            else:
                calib.update(step="finishing" if m["finishing"] else "progress", value=int(m["percent"]))

    def _recording(self, line, notices):
        rec = self.state["recording"]
        if line.startswith("[recording] teleop exited; robot recording may still be active"):
            notices.append({"level": "error", "text": "遥操已退出，但机器人端录制可能仍在进行：请确认录制状态"})
            return
        m = RECORDING.match(line)
        if not m:
            return
        previous, previous_error = rec["state"], rec["error"]
        rec.update(state=m["detail"], pending=m["pending"], elapsed=float(m["elapsed"]), elapsed_at=now_ms(),
                   session="", path="", error="", missing=[])
        for part in line.split(" | ")[1:]:
            if part.startswith("recording session: "):
                rec["session"] = part[len("recording session: "):]
            elif part.startswith("recording path: "):
                rec["path"] = part[len("recording path: "):]
            elif part.startswith("recording error: "):
                rec["error"] = part[len("recording error: "):]
            elif part.startswith("recording missing topics: "):
                rec["missing"] = [t.strip() for t in part[len("recording missing topics: "):].split(",") if t.strip()]
        if rec["state"] != previous:
            if rec["state"] == "saved":
                notices.append({"level": "ok", "text": "录制已保存"})
            elif rec["state"] == "incomplete":
                notices.append({"level": "warn", "text": "录制已结束，但数据不完整：请检查缺失话题"})
            elif rec["state"] == "recording":
                notices.append({"level": "ok", "text": "机器人已开始录制"})
        if rec["error"] and rec["error"] != previous_error:
            notices.append({"level": "error", "text": f"录制出错：{rec['error']}"})

    def _device(self, name, message):
        device = self.state["devices"][name]
        if message.startswith("connected address="):
            device.update(status="on", text="")
        elif message.startswith("disabled"):
            device.update(status="off", text=message)
        elif message.startswith("waiting for device") or message.startswith("device not found"):
            device.update(status="missing", text=message)
        elif "disconnected" in message or "read failed" in message or "retrying" in message or "cannot open" in message:
            device.update(status="lost", text=message)

    # -- alerts -------------------------------------------------------------------
    def _track_errors(self, line, notices):
        if line.startswith("Traceback"):
            self._traceback = True
            return
        if self._traceback:
            # The exception summary is the first unindented line after the traceback.
            if line.startswith((" ", "\t")):
                return
            self._traceback = False
        if WS_PROBE_NOISE.match(line):
            return
        hint = hint_for(line)
        if not hint:
            # Lanes, recording and calibration panels already show these.
            quiet = ("[control-received]", "[pico-button]", "[control] ", "[state] ", "[recording] ",
                     "[pn] calibration failed")
            if line.startswith(quiet) or not ERROR.search(line):
                return
        alert = {"t": now_ms(), "text": line, "hint": hint}
        alerts = self.state["alerts"]
        if alerts and alerts[-1]["text"] == line:
            return
        alerts.append(alert)
        del alerts[:-6]
