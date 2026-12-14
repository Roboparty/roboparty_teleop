"""Board startup failure diagnostics, safe screen-log tail parsing, and sudo PTY responder."""

from __future__ import annotations

from pathlib import Path
import re

from .ssh import SSH_ERROR_PATTERNS


SUDO_PROMPT = re.compile(r"\[sudo\][^\r\n]*(?:password|密码)")
SUDO_REJECTED = re.compile(
    r"Sorry, try again|incorrect password|Authentication failure|重试|密码错误|认证失败",
    re.IGNORECASE,
)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# Only non-sudo screen logs may be tailed for post-failure diagnostics (inference_session runs sudo).
SAFE_DIAG_SESSIONS = frozenset({"capture_session", "dexhand_session", "joy_session"})
LOG_MARKER_PREFIX = "__RP_APP_LOG__:"
MAX_DIAG_TAIL_CHARS = 4096

INTERACTIVE_FAILURE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("采集未就绪", "采集服务 capture_session 未就绪 (其他组件可能仍在运行)"),
    ("capture_session 已在运行", "板端 capture_session 已在运行, 请先停止后再启动"),
    ("/recorder 已在运行", "板端 /recorder 节点已在运行, 请先停止后再启动"),
    ("先运行 ./tools/setup_capture.sh", "板端尚未编译采集程序, 请先在板端运行 ./tools/setup_capture.sh"),
    ("dexhand_session 未就绪", "灵巧手会话 dexhand_session 未就绪 (其他组件可能仍在运行)"),
    ("无法检查 ROS 节点", "板端无法检查 ROS 2 节点 (ros2 node list 失败或超时)"),
    ("实时管理程序尚未退出", "板端实时隔离管理程序尚未退出或锁不可访问, 请检查推理进程及权限"),
    ("sudo 非交互授权", "推理的实时隔离程序需要 sudo 验证; 请在启动弹窗输入机器人 SSH 用户密码"),
    ("未安装 colcon", "板端缺少 colcon 命令"),
    ("未安装 ros2", "板端缺少 ros2 命令"),
    ("未安装 screen", "板端缺少 screen 命令"),
)

ERROR_LINE_MARKERS: tuple[str, ...] = (
    "[FATAL]",
    "[ERROR]",
    "错误:",
    "std::runtime_error",
    "Exception",
    "Traceback",
    "No EGO connected",
    "failed",
    "Failed",
    "失败",
    "拒绝",
    "超时",
    "不存在",
    "未就绪",
    "未安装",
    "已在运行",
    "需要",
    "sudo",
    "No such file",
    "Permission denied",
)


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "").replace("\r", "")


class InteractiveSudoResponder:
    """One-shot sudo prompt responder that records only allowlisted static hints (never raw PTY bytes)."""

    def __init__(self, password: str, target: str) -> None:
        self._password = password
        self._target = target
        self.sent = False
        self.rejected = False
        self.hints: list[str] = []

    def __call__(self, text: str) -> bytes | None:
        clean = strip_ansi(text)
        for needle, msg in SSH_ERROR_PATTERNS:
            if needle in clean:
                rendered = msg.format(target=self._target)
                if rendered not in self.hints:
                    self.hints.append(rendered)
        for needle, msg in INTERACTIVE_FAILURE_PATTERNS:
            if needle in clean and msg not in self.hints:
                self.hints.append(msg)
        if self.sent and not self.rejected and SUDO_REJECTED.search(text):
            self.rejected = True
            return b"\x03"
        if not self.sent and SUDO_PROMPT.search(text):
            self.sent = True
            return self._password.encode("utf-8") + b"\n"
        return None


def parse_session_log_tails(text: str) -> dict[str, str]:
    if LOG_MARKER_PREFIX not in (text or ""):
        return {}
    tails: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []

    def _flush() -> None:
        if current is None:
            return
        cleaned_lines = [line for line in buf if not SUDO_PROMPT.search(line)]
        tails[current] = "\n".join(cleaned_lines).strip()[-MAX_DIAG_TAIL_CHARS:]

    for raw_line in strip_ansi(text).splitlines():
        if raw_line.startswith(LOG_MARKER_PREFIX):
            _flush()
            name = raw_line[len(LOG_MARKER_PREFIX):].strip()
            current = name if name in SAFE_DIAG_SESSIONS else None
            buf = []
        elif current is not None:
            buf.append(raw_line)
    _flush()
    return tails


def extract_session_log_failure(session: str, tail: str, *, ego: bool) -> str | None:
    lines = [line.strip() for line in strip_ansi(tail).splitlines() if line.strip()]
    if not lines:
        return None
    # Screen logs append across runs; focus on lines after the last clean shutdown marker.
    last_stop = -1
    for idx, line in enumerate(lines):
        if "signal_handler(SIGINT/SIGTERM)" in line or line.startswith("^C"):
            last_stop = idx
    recent = lines[last_stop + 1:] if last_stop >= 0 and last_stop + 1 < len(lines) else lines
    recent_text = "\n".join(recent)
    if "No EGO connected" in recent_text:
        if ego:
            return (
                "未检测到 EGO 双目相机 (No EGO connected): "
                "请确认已按「先拔 USB → 上电完成 → 插回 USB」接入相机, "
                "或先停止板端服务并取消勾选「启用 EGO 双目相机 (--ego)」后重试"
            )
        return "未检测到 EGO 双目相机 (No EGO connected)"
    if "Multiple devices connected" in recent_text:
        return "检测到多个 EGO 相机设备 (Multiple devices connected), 请在板端 capture.yaml 配置 serial"
    if "Nothing to record" in recent_text:
        return "板端采集配置无有效录制项 (Nothing to record)"
    failures = [line for line in recent if any(marker in line for marker in ERROR_LINE_MARKERS)]
    if failures:
        return f"{session}: {failures[-1][:240]}"
    return None


def append_start_diagnostics(
    log_path: str | None,
    *,
    ego: bool,
    alive_sessions: list[str],
    missing_sessions: list[str],
    hints: list[str],
    session_tails: dict[str, str],
) -> None:
    if not log_path:
        return
    path = Path(log_path)
    if not path.is_file():
        return
    blocks = [
        "",
        "--- Post-failure diagnostics ---",
        f"ego: {'true' if ego else 'false'}",
    ]
    if alive_sessions:
        blocks.append(f"alive_sessions: {', '.join(alive_sessions)}")
    if missing_sessions:
        blocks.append(f"missing_sessions: {', '.join(missing_sessions)}")
    if hints:
        blocks.append("hints:")
        blocks.extend(f"  - {h}" for h in hints)
    for name, tail in session_tails.items():
        if not tail:
            continue
        blocks.append(f"--- Remote log tail: log/teleop/{name}.log ---")
        blocks.append(tail)
    try:
        with path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(blocks) + "\n")
    except OSError:
        pass


def extract_start_failure(
    output: str,
    returncode: int,
    log_path: str | None,
    *,
    hints: list[str] | None = None,
    missing_sessions: list[str] | None = None,
    session_errors: list[str] | None = None,
) -> str:
    clean_output = strip_ansi(output)
    lines = [line.strip() for line in clean_output.splitlines() if line.strip()]
    failures = [line for line in lines if any(marker in line for marker in ERROR_LINE_MARKERS)]
    parts = [f"板端启动脚本失败 (退出码 {returncode})"]
    if missing_sessions:
        parts.append(f"缺少会话: {', '.join(missing_sessions)}")
    if session_errors:
        parts.extend(err[:280] for err in session_errors)
    elif failures:
        parts.append(failures[-1][:240])
    elif hints:
        parts.append(hints[-1][:240])
    if "sudo 非交互授权" in clean_output and not any("sudo 验证" in p for p in parts):
        parts.append("推理的实时隔离程序需要 sudo 验证; 请在启动弹窗输入机器人 SSH 用户密码")
    if log_path:
        parts.append(f"日志: {log_path}")
    return "; ".join(parts)
