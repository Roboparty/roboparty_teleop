"""Shared SSH target/DDS validation, argv construction, error diagnosis, and bounded subprocess execution."""

from __future__ import annotations

import asyncio
import codecs
from collections.abc import Mapping
from dataclasses import dataclass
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


ROBOT_RMW = "rmw_fastrtps_cpp"
MAX_LOG_BYTES = 512 * 1024
MAX_OUTPUT_CHARS = 256 * 1024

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

_SSH_PRECONNECT_RE = re.compile(
    "|".join(
        [
            r"No \S+ host key is known",
            *(
                re.escape(needle)
                for needle, _ in SSH_ERROR_PATTERNS
                if needle != "No ED25519 host key is known"
            ),
        ]
    )
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_host(host: str) -> str:
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", host):
        raise ValueError("机器人主机名配置不合法")
    return host


def validate_user(user: str) -> str:
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}", user):
        raise ValueError("SSH 用户名配置不合法")
    return user


def validate_port(port: int) -> int:
    value = int(port)
    if not 1 <= value <= 65535:
        raise ValueError("SSH 端口配置不合法")
    return value


def validate_remote_path(path: str) -> str:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise ValueError("机器人部署路径必须是绝对路径")
    if ".." in Path(path).parts or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,240}", path):
        raise ValueError("机器人部署路径配置不合法")
    return path.rstrip("/") or "/"


def validate_dds_config(robot: RobotConfig) -> tuple[str, str]:
    domain = str(robot.domain_id)
    if not re.fullmatch(r"\d{1,3}", domain) or not 0 <= int(domain) <= 232:
        raise ValueError("ROS_DOMAIN_ID 配置不合法")
    rmw = str(robot.rmw_implementation or ROBOT_RMW)
    if rmw != ROBOT_RMW:
        raise ValueError("机器人端仅验证过 Fast DDS (rmw_fastrtps_cpp)")
    return domain, rmw


def resolve_ssh_target(robot: RobotConfig) -> tuple[str, str, int]:
    return validate_user(robot.user), validate_host(robot.host), validate_port(robot.port)


def format_ssh_target(robot: RobotConfig) -> str:
    user, host, port = resolve_ssh_target(robot)
    return f"{user}@{host}" if port == 22 else f"-p {port} {user}@{host}"


def build_ssh_argv(
    robot: RobotConfig,
    remote_command: str,
    *,
    tty: bool = False,
    connect_timeout_s: int = 8,
) -> list[str]:
    user, host, port = resolve_ssh_target(robot)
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
        f"ConnectTimeout={int(connect_timeout_s)}",
        "--",
        f"{user}@{host}",
        remote_command,
    ]


def build_remote_ros_prefix(
    robot: RobotConfig,
    *,
    extra_exports: Mapping[str, str] | None = None,
) -> str:
    deploy = validate_remote_path(robot.deploy_dir)
    ros_setup = validate_remote_path(robot.ros_setup)
    domain, rmw = validate_dds_config(robot)
    exports = [
        f"ROS_DOMAIN_ID={shlex.quote(domain)}",
        "ROS_LOCALHOST_ONLY=0",
        f"RMW_IMPLEMENTATION={shlex.quote(rmw)}",
    ]
    if extra_exports:
        for key, value in extra_exports.items():
            exports.append(f"{key}={shlex.quote(value)}")
    return f"cd {shlex.quote(deploy)} && source {shlex.quote(ros_setup)} && export {' '.join(exports)}"


def is_ssh_preconnect_error(text: str) -> bool:
    return bool(_SSH_PRECONNECT_RE.search(text or ""))


def ssh_failure_message(text: str, returncode: int, target: str) -> str:
    for needle, msg in SSH_ERROR_PATTERNS:
        if needle in text:
            return msg.format(target=target)
    if returncode == 127:
        return "机器人端缺少 screen 命令, 无法确认或管理板端会话"
    if "No such file or directory" in text:
        return "机器人部署目录不存在: 请核对 deploy_dir 配置"
    return f"SSH 检查失败 (退出码 {returncode}), 请检查网络连接与 SSH 免密配置"


@dataclass
class CommandRunResult:
    returncode: int
    stdout: str
    log_path: str | None = None
    timed_out: bool = False


class BoundedLogWriter:
    """Append-only UTF-8 log writer with a hard byte cap."""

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


class ManagedCommand:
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
        writer = BoundedLogWriter(self.log_path) if self.log_path is not None else None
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


def new_log_path(log_dir: Path | None, name: str) -> Path | None:
    if log_dir is None:
        return None
    safe = "".join(c for c in name if c.isalnum() or c in "-_")[:40] or "board"
    return log_dir / f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.log"


async def maybe_await(val: CommandRunResult | Any) -> CommandRunResult:
    if asyncio.isfuture(val) or asyncio.iscoroutine(val):
        return await val
    return val


async def run_managed_command(
    argv: list[str],
    *,
    timeout_s: float,
    log_path: Path | None,
) -> CommandRunResult:
    cmd = ManagedCommand(argv, log_path=log_path, interactive=False)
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


async def run_interactive_command(
    argv: list[str],
    *,
    responder: Callable[[str], bytes | None],
    timeout_s: float,
    log_path: Path | None,
) -> CommandRunResult:
    # PTY bytes can contain password echoes split across reads or decorated by the
    # terminal. Keep them private to the prompt handler and log fixed diagnostics.
    cmd = ManagedCommand(argv, log_path=None, interactive=True)
    deadline = time.monotonic() + timeout_s
    rc: int | None = None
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

    resolved_log = log_path
    if resolved_log is not None:
        try:
            writer = BoundedLogWriter(resolved_log)
            try:
                writer.write("Interactive SSH: " + ("timed out\n" if rc is None else f"exit code {rc}\n"))
            finally:
                writer.close()
        except OSError:
            resolved_log = None
    return CommandRunResult(
        returncode=rc if rc is not None else -1,
        stdout="",
        log_path=str(resolved_log) if resolved_log else None,
        timed_out=rc is None,
    )
