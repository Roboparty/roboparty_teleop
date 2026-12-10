"""Guarded board-side service lifecycle over SSH (check sessions, start/stop rp1_teleop).

Design aligned with origin/dev/webui's validated robot start/stop contract and app-design
safety boundaries:
- Fixed whitelisted SSH operations only (BatchMode=yes, StrictHostKeyChecking=yes).
- Interactive PTY (-tt) is used exclusively when passing a one-time sudo password to
  `./tools/start_rp1_teleop.sh`; only the exit status is logged for that subprocess.
- Fresh `screen -ls` pre-check refuses duplicate starts whenever any target session
  is already running.
- Never auto-retries on timeout: marks state/result as "unknown" and surfaces log path.
- Screen sessions are duplicate-start protection only, never evidence of component health.
"""

from __future__ import annotations

import asyncio
import codecs
from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import threading
import time
from typing import Any, Callable
import uuid

from ..config import RobotConfig
from .control import ROBOT_RMW, validate_host, validate_remote_path, validate_user


SUDO_PROMPT = re.compile(r"\[sudo\][^\r\n]*(?:password|密码)")
SUDO_REJECTED = re.compile(
    r"Sorry, try again|incorrect password|Authentication failure|重试|密码错误|认证失败",
    re.IGNORECASE,
)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
# Only non-sudo screen logs may be tailed for post-failure diagnostics (inference_session runs sudo).
SAFE_DIAG_SESSIONS = frozenset({"capture_session", "dexhand_session", "joy_session"})
LOG_MARKER_PREFIX = "__RP_APP_LOG__:"
MAX_LOG_BYTES = 512 * 1024
MAX_OUTPUT_CHARS = 256 * 1024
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

SSH_ERROR_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        "REMOTE HOST IDENTIFICATION HAS CHANGED",
        "机器人主机指纹发生变化: 请核实设备后再在终端更新 ~/.ssh/known_hosts, 不要盲目继续",
    ),
    (
        "Host key verification failed",
        "机器人主机指纹尚未登记: 请先在终端执行 ssh {target}, 核对指纹后输入 yes, 再重新检查",
    ),
    (
        "No ED25519 host key is known",
        "机器人主机指纹尚未登记: 请先在终端执行 ssh {target}, 核对指纹后输入 yes, 再重新检查",
    ),
    (
        "Permission denied",
        "SSH 免密登录未配置或密钥不匹配: 请把采集电脑公钥加入机器人 (ssh-copy-id {target})",
    ),
    (
        "Connection refused",
        "机器人 SSH 端口拒绝连接: 请确认板端已上电并开启 sshd",
    ),
    (
        "No route to host",
        "采集电脑到机器人无路由: 请检查网线与机器人网口 IP 配置",
    ),
    (
        "Network is unreachable",
        "机器人网段不可达: 请检查网线与机器人网口 IP 配置",
    ),
    (
        "Connection timed out",
        "连接机器人 SSH 超时: 请检查网线, 机器人供电与地址配置",
    ),
    (
        "Could not resolve hostname",
        "无法解析机器人地址: 请检查 configs/recording_transfer.json 中的 host 配置",
    ),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_session_name(name: str) -> str:
    if not isinstance(name, str) or not SESSION_NAME_RE.fullmatch(name):
        raise ValueError(f"板端 screen 会话名配置不合法: {name!r}")
    return name


def validate_password(password: str | None) -> str | None:
    if password is None:
        return None
    if not isinstance(password, str) or not password or len(password) > 256 or any(c in password for c in "\r\n\x00"):
        raise ValueError("机器人密码格式无效")
    return password


def ssh_failure_message(text: str, returncode: int, target: str) -> str:
    for needle, msg in SSH_ERROR_PATTERNS:
        if needle in text:
            return msg.format(target=target)
    if returncode == 127:
        return "机器人端缺少 screen 命令, 无法确认或管理板端会话"
    if "No such file or directory" in text:
        return "机器人部署目录不存在: 请核对 deploy_dir 配置"
    return f"SSH 检查失败 (退出码 {returncode}), 请检查网络连接与 SSH 免密配置"


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "").replace("\r", "")


def _parse_session_log_tails(text: str) -> dict[str, str]:
    if LOG_MARKER_PREFIX not in (text or ""):
        return {}
    tails: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []

    def _flush() -> None:
        if current is None:
            return
        cleaned_lines = [
            line for line in buf
            if not SUDO_PROMPT.search(line)
        ]
        tails[current] = "\n".join(cleaned_lines).strip()[-MAX_DIAG_TAIL_CHARS:]

    for raw_line in _strip_ansi(text).splitlines():
        if raw_line.startswith(LOG_MARKER_PREFIX):
            _flush()
            name = raw_line[len(LOG_MARKER_PREFIX):].strip()
            current = name if name in SAFE_DIAG_SESSIONS else None
            buf = []
        elif current is not None:
            buf.append(raw_line)
    _flush()
    return tails


def _extract_session_log_failure(session: str, tail: str, *, ego: bool) -> str | None:
    lines = [line.strip() for line in _strip_ansi(tail).splitlines() if line.strip()]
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
    failures = [
        line
        for line in recent
        if any(marker in line for marker in ERROR_LINE_MARKERS)
    ]
    if failures:
        return f"{session}: {failures[-1][:240]}"
    return None


def _append_start_diagnostics(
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
    clean_output = _strip_ansi(output)
    lines = [line.strip() for line in clean_output.splitlines() if line.strip()]
    failures = [
        line
        for line in lines
        if any(marker in line for marker in ERROR_LINE_MARKERS)
    ]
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


@dataclass
class CommandRunResult:
    returncode: int
    stdout: str
    log_path: str | None = None
    timed_out: bool = False


@dataclass
class BoardSessionFact:
    ssh_ok: bool | None = None  # None = never checked
    sessions_known: bool = False
    sessions: dict[str, bool] = field(default_factory=dict)
    state: str = "unknown"  # unknown | stopped | partial | running
    checked_at: str = ""
    message: str = ""
    log_path: str | None = None


@dataclass
class BoardServiceOutcome:
    action: str  # check | start | stop
    label: str
    status: str  # succeeded | failed | unknown
    message: str
    updated_at: str
    log_path: str | None = None
    sessions: dict[str, bool] = field(default_factory=dict)
    ego: bool | None = None


class _BoundedLogWriter:
    def __init__(self, path: Path, max_bytes: int = MAX_LOG_BYTES) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self._written = 0
        self._truncated = False
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("w", encoding="utf-8")

    def write(self, text: str) -> None:
        if not text or self._truncated:
            return
        raw_len = len(text.encode("utf-8"))
        if self._written + raw_len > self.max_bytes:
            self._fh.write("\n[log truncated]\n")
            self._fh.flush()
            self._truncated = True
            return
        self._fh.write(text)
        self._fh.flush()
        self._written += raw_len

    def close(self) -> None:
        self._fh.close()


class _ManagedCommand:
    """Subprocess in its own process group with bounded output capture."""

    def __init__(
        self,
        argv: list[str],
        *,
        log_path: Path | None,
        interactive: bool = False,
    ) -> None:
        self.log_path = None if interactive else log_path
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._output = ""
        kwargs = {"start_new_session": True} if os.name == "posix" else {}
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def _read_loop(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        writer = _BoundedLogWriter(self.log_path) if self.log_path is not None else None
        try:
            assert self.proc.stdout is not None
            while True:
                raw = self.proc.stdout.read1(8192)  # type: ignore[attr-defined]
                if not raw:
                    break
                text = decoder.decode(raw)
                with self._lock:
                    self._output = (self._output + text)[-MAX_OUTPUT_CHARS:]
                if writer is not None:
                    writer.write(text)
            tail = decoder.decode(b"", final=True)
            if tail:
                with self._lock:
                    self._output = (self._output + tail)[-MAX_OUTPUT_CHARS:]
                if writer is not None:
                    writer.write(tail)
        finally:
            if self.proc.stdout is not None:
                self.proc.stdout.close()
            if writer is not None:
                writer.close()
            self._done.set()

    def stdout_text(self) -> str:
        with self._lock:
            return self._output

    def write(self, data: bytes) -> None:
        if self.proc.stdin is None or self.proc.poll() is not None:
            return
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    async def wait_done(self, timeout_s: float) -> int | None:
        deadline = time.monotonic() + timeout_s
        while self.proc.poll() is None:
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(0.03)
        for _ in range(100):
            if self._done.is_set():
                break
            await asyncio.sleep(0.01)
        return self.proc.returncode

    async def stop_group(self) -> None:
        if os.name == "posix":
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except ProcessLookupError:
                    break
                if sig == signal.SIGTERM:
                    await asyncio.sleep(0.2)
        elif self.proc.poll() is None:
            self.proc.kill()
        await self.wait_done(3.0)


CommandRunner = Callable[[list[str], float, str], asyncio.Future[CommandRunResult] | CommandRunResult]
async def _maybe_await(val: CommandRunResult | asyncio.Future[CommandRunResult]) -> CommandRunResult:
    if asyncio.isfuture(val) or asyncio.iscoroutine(val):
        return await val  # type: ignore[misc]
    return val


class BoardServiceManager:
    """Manages SSH session inspection and guarded start/stop of board-side teleop services."""

    def __init__(
        self,
        robot: RobotConfig,
        *,
        log_dir: Path | None = None,
        command_runner: Callable[[list[str], float, str], Any] | None = None,
        interactive_runner: Callable[[list[str], Callable[[str], bytes | None], float, str], Any] | None = None,
    ) -> None:
        self.robot = robot
        self.log_dir = log_dir
        self._command_runner = command_runner
        self._interactive_runner = interactive_runner
        self._op_lock = asyncio.Lock()

    def _new_log_path(self, name: str) -> Path | None:
        if self.log_dir is None:
            return None
        safe = "".join(c for c in name if c.isalnum() or c in "-_")[:40] or "board"
        return self.log_dir / f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.log"

    def _ssh_target(self) -> tuple[str, str, int]:
        user = validate_user(self.robot.user)
        host = validate_host(self.robot.host)
        port = int(self.robot.port)
        if not 1 <= port <= 65535:
            raise ValueError("SSH 端口配置不合法")
        return user, host, port

    def _display_target(self) -> str:
        user, host, port = self._ssh_target()
        return f"{user}@{host}" if port == 22 else f"-p {port} {user}@{host}"

    def _build_ssh_argv(self, remote_command: str, *, tty: bool = False) -> list[str]:
        user, host, port = self._ssh_target()
        return [
            "ssh",
            "-p",
            str(port),
            *(["-tt"] if tty else []),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ConnectTimeout=8",
            "--",
            f"{user}@{host}",
            remote_command,
        ]

    def _validated_sessions(self) -> tuple[str, ...]:
        sessions = tuple(validate_session_name(s) for s in self.robot.sessions)
        if not sessions:
            raise ValueError("机器人 screen 会话配置为空")
        return sessions

    def _validated_dds(self) -> tuple[str, str]:
        domain = str(self.robot.domain_id)
        if not re.fullmatch(r"\d{1,3}", domain) or not 0 <= int(domain) <= 232:
            raise ValueError("ROS_DOMAIN_ID 配置不合法")
        rmw = str(self.robot.rmw_implementation or ROBOT_RMW)
        if rmw != ROBOT_RMW:
            raise ValueError("机器人端仅验证过 Fast DDS (rmw_fastrtps_cpp)")
        return domain, rmw

    async def _run_command(
        self,
        argv: list[str],
        *,
        timeout_s: float,
        log_name: str,
        persist_log: bool = True,
    ) -> CommandRunResult:
        if self._command_runner is not None:
            return await _maybe_await(self._command_runner(argv, timeout_s, log_name))
        log_path = self._new_log_path(log_name) if persist_log else None
        cmd = _ManagedCommand(argv, log_path=log_path, interactive=False)
        try:
            rc = await cmd.wait_done(timeout_s)
            if rc is None:
                return CommandRunResult(
                    returncode=-1,
                    stdout=cmd.stdout_text(),
                    log_path=str(log_path) if log_path else None,
                    timed_out=True,
                )
            return CommandRunResult(
                returncode=rc,
                stdout=cmd.stdout_text(),
                log_path=str(log_path) if log_path else None,
            )
        finally:
            await cmd.stop_group()

    async def _inspect_missing_session_logs(
        self,
        deploy: str,
        missing_sessions: list[str],
        *,
        max_age_s: int | None = None,
    ) -> dict[str, str]:
        inspectable = [s for s in missing_sessions if s in SAFE_DIAG_SESSIONS]
        if not inspectable:
            return {}
        cmds: list[str] = ["now=$(date +%s)"]
        base = deploy.rstrip("/")
        for name in inspectable:
            validated = validate_session_name(name)
            remote_log = f"{base}/log/teleop/{validated}.log"
            quoted = shlex.quote(remote_log)
            if max_age_s is not None:
                freshness_guard = (
                    f"mt=$(stat -c %Y {quoted} 2>/dev/null || echo 0); "
                    f"if [ $((now - mt)) -le {int(max_age_s)} ]; then "
                )
                freshness_end = "; fi"
            else:
                freshness_guard = ""
                freshness_end = ""
            cmds.append(
                f"if [ -f {quoted} ]; then "
                f"{freshness_guard}"
                f"printf '{LOG_MARKER_PREFIX}{validated}\\n'; "
                f"tail -n 30 {quoted} 2>/dev/null || true; "
                f"printf '\\n'{freshness_end}; fi"
            )
        try:
            res = await self._run_command(
                self._build_ssh_argv("; ".join(cmds)),
                timeout_s=min(self.robot.service_check_timeout_s, 10.0),
                log_name="board-diag",
                persist_log=False,
            )
        except (OSError, ValueError):
            return {}
        if res.timed_out or res.returncode != 0:
            return {}
        return _parse_session_log_tails(res.stdout or "")

    async def _run_interactive(
        self,
        argv: list[str],
        *,
        responder: Callable[[str], bytes | None],
        timeout_s: float,
        log_name: str,
    ) -> CommandRunResult:
        if self._interactive_runner is not None:
            return await _maybe_await(self._interactive_runner(argv, responder, timeout_s, log_name))
        log_path = self._new_log_path(log_name)
        # PTY bytes can contain password echoes split across reads or decorated by the
        # terminal. Keep them private to the prompt handler and log fixed diagnostics.
        cmd = _ManagedCommand(argv, log_path=None, interactive=True)
        deadline = time.monotonic() + timeout_s
        rc = None
        try:
            while cmd.proc.poll() is None:
                if time.monotonic() >= deadline:
                    break
                reply = responder(cmd.stdout_text())
                if reply:
                    cmd.write(reply)
                await asyncio.sleep(0.05)
            else:
                rc = await cmd.wait_done(10.0)
                if rc not in (None, 0):
                    responder(cmd.stdout_text())  # Observe a rejection just before exit.
        finally:
            await cmd.stop_group()
        if log_path is not None:
            try:
                writer = _BoundedLogWriter(log_path)
                try:
                    writer.write("Interactive SSH: " + ("timed out\n" if rc is None else f"exit code {rc}\n"))
                finally:
                    writer.close()
            except OSError:
                log_path = None
        return CommandRunResult(
            returncode=rc if rc is not None else -1,
            stdout="",
            log_path=str(log_path) if log_path else None,
            timed_out=rc is None,
        )

    @staticmethod
    def _derive_state(ssh_ok: bool, sessions_known: bool, sessions: dict[str, bool]) -> str:
        if not ssh_ok or not sessions_known or not sessions:
            return "unknown"
        alive = sum(1 for v in sessions.values() if v)
        if alive == 0:
            return "stopped"
        if alive == len(sessions):
            return "running"
        return "partial"

    async def check_sessions(self) -> BoardSessionFact:
        checked_at = _utc_now()
        try:
            deploy = validate_remote_path(self.robot.deploy_dir)
            session_names = self._validated_sessions()
            target = self._display_target()
        except ValueError as exc:
            return BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message=str(exc),
            )

        # Preserve strict errors: `screen -ls` returning rc=1 with "No Sockets found" is the
        # only clean empty-session case; missing screen or SSH errors stay state="unknown".
        remote_script = (
            f"test -d {shlex.quote(deploy)} && "
            "printf '__RP_APP_SCREEN__\\n'; "
            "if ! command -v screen >/dev/null 2>&1; then exit 127; fi; "
            "screen_out=$(screen -ls 2>&1); rc=$?; "
            "printf '%s\\n' \"$screen_out\"; "
            "if [ $rc -eq 1 ] && printf '%s' \"$screen_out\" | grep -q 'No Sockets found'; "
            "then exit 0; else exit $rc; fi"
        )
        try:
            res = await self._run_command(
                self._build_ssh_argv(remote_script),
                timeout_s=self.robot.service_check_timeout_s,
                log_name="board-check",
            )
        except OSError as exc:
            return BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message=f"无法执行 ssh 命令: {exc}",
            )

        if res.timed_out:
            return BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message="SSH 检查超时, 请检查网线与机器人状态",
                log_path=res.log_path,
            )

        text = res.stdout or ""
        if res.returncode != 0:
            return BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message=ssh_failure_message(text, res.returncode, target),
                log_path=res.log_path,
            )

        if "__RP_APP_SCREEN__" not in text:
            return BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message="SSH 返回异常, 无法解析 screen 会话状态",
                log_path=res.log_path,
            )

        screen_text = text.split("__RP_APP_SCREEN__", 1)[1]
        sessions: dict[str, bool] = {}
        for name in session_names:
            sessions[name] = bool(re.search(rf"(?:^|[\s.]){re.escape(name)}(?:\s|$)", screen_text, re.MULTILINE))
        state = self._derive_state(True, True, sessions)
        alive_count = sum(1 for v in sessions.values() if v)
        if state == "stopped":
            msg = "SSH 已连通, 未发现运行中的板端 screen 会话"
        elif state == "running":
            msg = f"SSH 已连通, {alive_count}/{len(sessions)} 个板端 screen 会话在运行 (screen 不代表组件健康)"
        else:
            missing = [k for k, v in sessions.items() if not v]
            msg = f"SSH 已连通, 仅部分会话在运行 (缺少: {', '.join(missing)})"
        return BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=sessions,
            state=state,
            checked_at=checked_at,
            message=msg,
            log_path=res.log_path,
        )

    async def start_services(
        self,
        *,
        ego: bool = True,
        password: str | None = None,
    ) -> tuple[BoardServiceOutcome, BoardSessionFact]:
        if not isinstance(ego, bool):
            raise ValueError("ego 必须是布尔值")
        validated_pw = validate_password(password)

        async with self._op_lock:
            fresh = await self.check_sessions()
            if fresh.ssh_ok is not True or not fresh.sessions_known:
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="failed",
                        message=f"启动前无法确认机器人 SSH/screen 状态: {fresh.message}",
                        updated_at=_utc_now(),
                        log_path=fresh.log_path,
                        sessions=dict(fresh.sessions),
                        ego=ego,
                    ),
                    fresh,
                )
            if any(fresh.sessions.values()):
                alive = [k for k, v in fresh.sessions.items() if v]
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="failed",
                        message=f"启动前发现已有板端 screen 会话 ({', '.join(alive)}), 拒绝重复启动; 若需重启请先停止板端服务",
                        updated_at=_utc_now(),
                        log_path=fresh.log_path,
                        sessions=dict(fresh.sessions),
                        ego=ego,
                    ),
                    fresh,
                )

            deploy = validate_remote_path(self.robot.deploy_dir)
            ros_setup = validate_remote_path(self.robot.ros_setup)
            domain, rmw = self._validated_dds()
            target = self._display_target()
            script = (
                f"cd {shlex.quote(deploy)} && source {shlex.quote(ros_setup)} && "
                f"export ROS_DOMAIN_ID={shlex.quote(domain)} ROS_LOCALHOST_ONLY=0 "
                f"RMW_IMPLEMENTATION={shlex.quote(rmw)} && "
                "./tools/start_rp1_teleop.sh --capture" + (" --ego" if ego else "")
            )

            sudo_state = {"sent": False, "rejected": False}
            diag_hints: list[str] = []
            start_mono = time.monotonic()
            if validated_pw is not None:
                def responder(text: str) -> bytes | None:
                    # Record only static allowlisted diagnostic hints; never copy PTY bytes.
                    clean = _strip_ansi(text)
                    for needle, msg in SSH_ERROR_PATTERNS:
                        if needle in clean:
                            rendered = msg.format(target=target)
                            if rendered not in diag_hints:
                                diag_hints.append(rendered)
                    for needle, msg in INTERACTIVE_FAILURE_PATTERNS:
                        if needle in clean and msg not in diag_hints:
                            diag_hints.append(msg)
                    if sudo_state["sent"] and not sudo_state["rejected"] and SUDO_REJECTED.search(text):
                        sudo_state["rejected"] = True
                        return b"\x03"
                    if not sudo_state["sent"] and SUDO_PROMPT.search(text):
                        sudo_state["sent"] = True
                        return validated_pw.encode("utf-8") + b"\n"
                    return None

                res = await self._run_interactive(
                    self._build_ssh_argv("bash -lc " + shlex.quote("export TERM=xterm; " + script), tty=True),
                    responder=responder,
                    timeout_s=self.robot.service_start_timeout_s,
                    log_name="board-start",
                )
            else:
                res = await self._run_command(
                    self._build_ssh_argv("bash -lc " + shlex.quote(script)),
                    timeout_s=self.robot.service_start_timeout_s,
                    log_name="board-start",
                )

            if res.timed_out:
                unknown_fact = BoardSessionFact(
                    ssh_ok=fresh.ssh_ok,
                    sessions_known=False,
                    sessions=dict(fresh.sessions),
                    state="unknown",
                    checked_at=_utc_now(),
                    message="启动命令超时, 远端结果未知; 禁止自动重试, 请重新检查会话与日志",
                    log_path=res.log_path,
                )
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="unknown",
                        message="板端启动命令超时, 远端结果未知; 禁止自动重试, 请点击重新检查或查看日志",
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(fresh.sessions),
                        ego=ego,
                    ),
                    unknown_fact,
                )

            if sudo_state["rejected"]:
                after = await self.check_sessions()
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="failed",
                        message="机器人密码错误, sudo 验证未通过, 推理未启动; 请核对密码并重新检查后再启动",
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(after.sessions),
                        ego=ego,
                    ),
                    after,
                )

            if res.returncode != 0:
                after = await self.check_sessions()
                elapsed_window_s = max(30, int(time.monotonic() - start_mono) + 15)
                alive_sessions = (
                    [name for name, alive in after.sessions.items() if alive]
                    if after.ssh_ok and after.sessions_known
                    else []
                )
                missing_sessions = (
                    [name for name, alive in after.sessions.items() if not alive]
                    if after.ssh_ok and after.sessions_known
                    else []
                )
                # Only tail logs for sessions that could plausibly have run during this attempt.
                diag_candidates: list[str] = []
                if after.ssh_ok and missing_sessions:
                    for name in missing_sessions:
                        if name not in SAFE_DIAG_SESSIONS:
                            continue
                        if alive_sessions or any(name in h for h in diag_hints):
                            diag_candidates.append(name)
                session_tails = (
                    await self._inspect_missing_session_logs(
                        deploy, diag_candidates, max_age_s=elapsed_window_s,
                    )
                    if diag_candidates
                    else {}
                )
                session_errors = [
                    err
                    for name in missing_sessions
                    if name in session_tails
                    and (err := _extract_session_log_failure(name, session_tails[name], ego=ego))
                ]
                _append_start_diagnostics(
                    res.log_path,
                    ego=ego,
                    alive_sessions=alive_sessions,
                    missing_sessions=missing_sessions,
                    hints=diag_hints,
                    session_tails=session_tails,
                )
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="failed",
                        message=extract_start_failure(
                            "" if validated_pw is not None else res.stdout,
                            res.returncode,
                            res.log_path,
                            hints=diag_hints,
                            missing_sessions=missing_sessions if alive_sessions else None,
                            session_errors=session_errors,
                        ),
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(after.sessions),
                        ego=ego,
                    ),
                    after,
                )

            after = await self.check_sessions()
            if after.ssh_ok is True and after.sessions_known:
                missing = [name for name, alive in after.sessions.items() if not alive]
                if missing:
                    return (
                        BoardServiceOutcome(
                            action="start",
                            label="启动板端服务",
                            status="failed",
                            message=f"启动脚本已返回, 但未发现会话: {', '.join(missing)}; 请查看日志后再处理",
                            updated_at=_utc_now(),
                            log_path=res.log_path,
                            sessions=dict(after.sessions),
                            ego=ego,
                        ),
                        after,
                    )
                return (
                    BoardServiceOutcome(
                        action="start",
                        label="启动板端服务",
                        status="succeeded",
                        message=(
                            f"板端启动脚本已返回; {len(after.sessions)} 个 screen 会话均在运行 "
                            "(screen 不代表组件健康, 等待录制状态就绪)"
                        ),
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(after.sessions),
                        ego=ego,
                    ),
                    after,
                )
            return (
                BoardServiceOutcome(
                    action="start",
                    label="启动板端服务",
                    status="unknown",
                    message="板端启动脚本已返回, 但复核会话失败; 请重新检查",
                    updated_at=_utc_now(),
                    log_path=res.log_path,
                    sessions=dict(after.sessions),
                    ego=ego,
                ),
                after,
            )

    async def stop_services(
        self, *, before_stop: Callable[[BoardSessionFact], None],
    ) -> tuple[BoardServiceOutcome, BoardSessionFact]:
        async with self._op_lock:
            fresh = await self.check_sessions()
            if fresh.ssh_ok is not True or not fresh.sessions_known:
                return (
                    BoardServiceOutcome(
                        action="stop",
                        label="停止板端服务",
                        status="failed",
                        message=f"停止前无法确认机器人 SSH/screen 状态: {fresh.message}",
                        updated_at=_utc_now(),
                        log_path=fresh.log_path,
                        sessions=dict(fresh.sessions),
                    ),
                    fresh,
                )
            # No await between the final guard and dispatch of the stop command.
            before_stop(fresh)
            if not any(fresh.sessions.values()):
                return (
                    BoardServiceOutcome(
                        action="stop",
                        label="停止板端服务",
                        status="succeeded",
                        message="板端当前未运行目标 screen 会话",
                        updated_at=_utc_now(),
                        log_path=fresh.log_path,
                        sessions=dict(fresh.sessions),
                    ),
                    fresh,
                )

            deploy = validate_remote_path(self.robot.deploy_dir)
            script = f"cd {shlex.quote(deploy)} && ./tools/stop_rp1_teleop.sh"
            res = await self._run_command(
                self._build_ssh_argv("bash -lc " + shlex.quote(script)),
                timeout_s=self.robot.service_stop_timeout_s,
                log_name="board-stop",
            )
            if res.timed_out:
                unknown_fact = BoardSessionFact(
                    ssh_ok=fresh.ssh_ok,
                    sessions_known=False,
                    sessions=dict(fresh.sessions),
                    state="unknown",
                    checked_at=_utc_now(),
                    message="停止命令超时, 远端结果未知; 禁止自动重试, 请重新检查会话",
                    log_path=res.log_path,
                )
                return (
                    BoardServiceOutcome(
                        action="stop",
                        label="停止板端服务",
                        status="unknown",
                        message="停止板端服务超时, 远端结果未知; 禁止自动重试, 请点击重新检查或查看日志",
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(fresh.sessions),
                    ),
                    unknown_fact,
                )

            after = await self.check_sessions()
            if res.returncode != 0:
                msg = f"板端停止脚本失败 (退出码 {res.returncode})"
                if res.log_path:
                    msg += f"; 日志: {res.log_path}"
                return (
                    BoardServiceOutcome(
                        action="stop",
                        label="停止板端服务",
                        status="failed",
                        message=msg,
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(after.sessions),
                    ),
                    after,
                )

            if after.ssh_ok is True and after.sessions_known:
                alive = [name for name, running in after.sessions.items() if running]
                if alive:
                    return (
                        BoardServiceOutcome(
                            action="stop",
                            label="停止板端服务",
                            status="failed",
                            message=f"停止脚本已返回, 但仍有残留会话: {', '.join(alive)}; 请查看板端日志",
                            updated_at=_utc_now(),
                            log_path=res.log_path,
                            sessions=dict(after.sessions),
                        ),
                        after,
                    )
                return (
                    BoardServiceOutcome(
                        action="stop",
                        label="停止板端服务",
                        status="succeeded",
                        message="已停止板端服务, 4 个目标 screen 会话已全部退出",
                        updated_at=_utc_now(),
                        log_path=res.log_path,
                        sessions=dict(after.sessions),
                    ),
                    after,
                )
            return (
                BoardServiceOutcome(
                    action="stop",
                    label="停止板端服务",
                    status="unknown",
                    message="停止脚本已返回, 但复核会话失败; 请重新检查",
                    updated_at=_utc_now(),
                    log_path=res.log_path,
                    sessions=dict(after.sessions),
                ),
                after,
            )
