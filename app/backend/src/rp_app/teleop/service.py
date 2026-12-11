"""B3 Teleop service: subprocess lifecycle, Grade-A stdin bridge, and receipt matching."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import time
from typing import Any, Callable
import uuid

from ..config import AppConfig
from ..store.overlays import OverlayResult, build_teleop_overlay
from .parser import TeleopFacts, TeleopLogParser
from .process import ManagedSubprocess, SubprocessStartError, build_clean_python_env
from .telemetry import PerformanceTelemetryReader


KEY_MAP: dict[str, bytes] = {
    "follow": b"a",
    "restore": b"x",
    "publish_toggle": b"e",
    "record_start": b"b",
    "record_stop": b"s",
    "pn_calibrate": b"c",
    "pn_capture_start": b"n",
    "pn_capture_stop": b"f",
    "pn_hand_reset": b"r",
    "hw_lock": b"{",
    "hw_unlock": b"}",
}
ESC_BYTE = b"\x1b"
STOP_GRACEFUL_WAIT_S = 5.0
STOP_ESCALATION = ((signal.SIGINT, 3.0), (signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0))
COMMAND_SPACING_S = 0.045  # >= 2 ticks at 50 Hz so commands never collide in one batch.


def _probe_evdev_device(needle: str) -> bool:
    """Return True if a readable /dev/input/event* device matches needle (best effort)."""
    input_dir = Path("/sys/class/input")
    if not input_dir.is_dir():
        return False
    lower = needle.lower()
    for entry in input_dir.glob("event*"):
        name_file = entry / "device" / "name"
        dev_node = Path("/dev/input") / entry.name
        try:
            if name_file.is_file() and lower in name_file.read_text(encoding="utf-8", errors="ignore").lower():
                if os.access(dev_node, os.R_OK):
                    return True
        except OSError:
            continue
    return False


@dataclass
class TeleopCommandResult:
    ok: bool
    status: str  # confirmed | failed
    code: str = ""
    message: str = ""
    seq: int | None = None


class BaseTeleopService:
    """Common interface for B3 TeleopService and MockTeleopService."""

    def __init__(self, on_event: Callable[[str, dict[str, Any]], None]) -> None:
        self.on_event = on_event
        self.status: str = "stopped"  # stopped | starting | running | stopping | failed
        self.device: str | None = None
        self.task_name: str | None = None
        self.run_id: str | None = None
        self.config_hash: str | None = None
        self.transition_ms: int = 2000
        self.preview_port: int | None = None
        self.facts = TeleopFacts()
        self.last_error: str = ""

    @property
    def active(self) -> bool:
        return self.status in ("starting", "running", "stopping")

    def telemetry_channels(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def start(
        self,
        *,
        device: str,
        task: str,
        publish: bool,
        dds_profile: Path | None = None,
    ) -> OverlayResult | None:
        raise NotImplementedError

    async def stop(self, *, recording_active: bool = False, force: bool = False) -> None:
        raise NotImplementedError

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        raise NotImplementedError

    async def publish_set(self, enabled: bool) -> TeleopCommandResult:
        if self.facts.publish == enabled:
            return TeleopCommandResult(ok=True, status="confirmed", message="发布许可已处于目标状态")
        return await self.send_command("publish_toggle")

    async def set_hardware_controls(self, unlocked: bool) -> TeleopCommandResult:
        if self.facts.hardware_controls_unlocked == unlocked:
            return TeleopCommandResult(ok=True, status="confirmed", message="硬件控制门禁已处于目标状态")
        return await self.send_command("hw_unlock" if unlocked else "hw_lock")

    async def shutdown(self) -> None:
        await self.stop(recording_active=False, force=True)


class TeleopService(BaseTeleopService):
    """Real Grade-A subprocess bridge to rp_teleop."""

    def __init__(
        self,
        config: AppConfig,
        on_event: Callable[[str, dict[str, Any]], None],
        *,
        command_factory: Callable[[str, OverlayResult, list[str]], tuple[list[str], Path]] | None = None,
    ) -> None:
        super().__init__(on_event)
        self.config = config
        self._command_factory = command_factory
        self._parser = TeleopLogParser(self.facts)
        self._telemetry = PerformanceTelemetryReader(stale_s=config.telemetry_stale_s)
        self._runner = ManagedSubprocess(
            on_line=self._on_stdout_line,
            on_exit=self._on_process_exit,
            default_thread_name="rp-teleop-reader",
        )
        self._ready = asyncio.Event()
        self._cmd_lock = asyncio.Lock()
        self._last_cmd_mono = 0.0
        self._sent_seq = 0
        self._waiters: dict[int, asyncio.Future[dict[str, Any]]] = {}

    def telemetry_channels(self) -> list[dict[str, Any]]:
        connected = self.status == "running"
        return self._telemetry.read(self.facts.effective_lanes(), connected=connected)

    async def start(
        self,
        *,
        device: str,
        task: str,
        publish: bool,
        dds_profile: Path | None = None,
    ) -> OverlayResult:
        if self.active:
            await self.stop(force=True)

        overlay = build_teleop_overlay(
            teleop_dir=self.config.teleop_dir,
            overlays_root=self.config.data_dir / "overlays",
            device=device,
            task=task,
            performance_dir=self.config.data_dir / "logs" / "performance",
        )
        flags = self._build_flags(publish=publish)
        argv, cwd = (
            self._command_factory(device, overlay, flags)
            if self._command_factory is not None
            else self._build_real_command(device, overlay, flags)
        )
        env = self._build_env(dds_profile)

        self.device = device
        self.task_name = task
        self.run_id = f"run_{uuid.uuid4().hex[:10]}"
        self.config_hash = overlay.config_hash
        self.transition_ms = overlay.transition_ms
        self.preview_port = overlay.preview_port
        self.facts = TeleopFacts(publish=publish)
        self._parser = TeleopLogParser(self.facts)
        self._telemetry.set_dir(overlay.performance_dir)
        self._sent_seq = 0
        self._waiters.clear()
        self._ready = asyncio.Event()
        self.status = "starting"
        self.last_error = ""

        log_path = self.config.data_dir / "logs" / time.strftime(f"teleop_%Y%m%d_%H%M%S_{device}.log")
        try:
            self._runner.start(
                argv,
                cwd=cwd,
                env=env,
                log_path=log_path,
                stdin_pipe=True,
                thread_name=f"rp-teleop-reader-{device}",
            )
        except SubprocessStartError as exc:
            self.status = "failed"
            self.last_error = (
                f"无法打开遥操日志: {exc.cause}" if exc.stage == "log" else f"无法启动遥操进程: {exc.cause}"
            )
            self.on_event("teleop_status", {"status": self.status, "error": self.last_error})
            raise RuntimeError(self.last_error) from exc

        self.on_event("teleop_status", {"status": self.status, "device": device, "run_id": self.run_id})

        completed = await self._runner.wait_ready_or_exit(self._ready, timeout_s=60.0)
        if not completed:
            self.last_error = "遥操进程启动超时 (60 秒)"
            await self.stop(force=True)
            self.status = "failed"
            self.on_event("teleop_status", {"status": self.status, "error": self.last_error})
            raise RuntimeError(self.last_error)

        if self.status != "running":
            raise RuntimeError(self.last_error or "遥操进程启动失败")
        return overlay

    @staticmethod
    def _build_flags(*, publish: bool) -> list[str]:
        flags = ["--recording", "--hardware-gate"]
        if publish:
            flags.append("--publish")
        if _probe_evdev_device("DJ-06") or _probe_evdev_device("DJ06"):
            flags.append("--dj06")
        if _probe_evdev_device("Xbox") or _probe_evdev_device("X-Box"):
            flags.append("--gamepad")
        return flags

    def _build_real_command(self, device: str, overlay: OverlayResult, flags: list[str]) -> tuple[list[str], Path]:
        extras = ["--extra", "pn", "--extra", "dexpilot"] if device == "pnlink" else ["--extra", "gmr"]
        ros_env = self.config.teleop_dir / "scripts" / "ros_environment.sh"
        script = (
            f'set -euo pipefail; '
            f'source "{ros_env}"; '
            f'rp_source_ros "{self.config.teleop_dir}"; '
            f'exec uv run --locked --inexact {" ".join(extras)} '
            f'python -m rp_teleop --config "{overlay.config_path}" '
            + " ".join(flags)
        )
        return ["bash", "-c", script], self.config.teleop_dir

    def _build_env(self, dds_profile: Path | None) -> dict[str, str]:
        extra: dict[str, str] = {
            "ROS_DOMAIN_ID": self.config.robot.domain_id,
            "ROS_LOCALHOST_ONLY": "0",
            "RMW_IMPLEMENTATION": self.config.robot.rmw_implementation,
        }
        if self.config.capture_setup:
            extra["CAPTURE_SETUP"] = self.config.capture_setup
        env = build_clean_python_env(extra)
        if dds_profile is not None:
            env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(dds_profile)
        elif "FASTRTPS_DEFAULT_PROFILES_FILE" not in env:
            default_dds = self.config.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
            if default_dds.is_file():
                env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(default_dds)
        return env

    async def stop(self, *, recording_active: bool = False, force: bool = False) -> None:
        if recording_active and not force:
            raise RuntimeError("RECORDING_ACTIVE")
        if not self._runner.has_process:
            self.status = "stopped"
            return
        self.status = "stopping"
        self.on_event("teleop_status", {"status": self.status})
        await self._runner.stop(
            escalation=STOP_ESCALATION,
            graceful_stdin=ESC_BYTE,
            graceful_wait_s=STOP_GRACEFUL_WAIT_S,
        )
        self._fail_pending_waiters("遥操进程已退出")
        if self.status != "stopped":
            self.status = "stopped"
            self.on_event("teleop_status", {"status": self.status})

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        if self.status != "running" or not self._runner.is_running:
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程未运行")
        key_bytes = KEY_MAP.get(cmd)
        if key_bytes is None:
            return TeleopCommandResult(ok=False, status="failed", code="UNKNOWN_CMD", message=f"未知遥操命令: {cmd}")

        async with self._cmd_lock:
            if cmd == "pn_calibrate" and self.facts.mode != "stand":
                restore_res = await self._write_and_wait(KEY_MAP["restore"], timeout_s=3.0)
                if not restore_res.ok:
                    return restore_res
            return await self._write_and_wait(key_bytes, timeout_s=float(kwargs.get("timeout_s", 3.0)))

    async def _write_and_wait(self, key_bytes: bytes, *, timeout_s: float) -> TeleopCommandResult:
        now = time.monotonic()
        wait_gap = COMMAND_SPACING_S - (now - self._last_cmd_mono)
        if wait_gap > 0:
            await asyncio.sleep(wait_gap)

        if not self._runner.is_running:
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程已退出")

        self._sent_seq += 1
        expected_seq = self._sent_seq
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiters[expected_seq] = fut

        try:
            try:
                self._runner.write_stdin(key_bytes)
                self._last_cmd_mono = time.monotonic()
            except ProcessLookupError:
                return TeleopCommandResult(
                    ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程已退出"
                )
            except OSError as exc:
                return TeleopCommandResult(
                    ok=False, status="failed", code="STDIN_ERROR", message=f"发送按键失败: {exc}"
                )

            try:
                event = await asyncio.wait_for(fut, timeout=timeout_s)
            except asyncio.TimeoutError:
                return TeleopCommandResult(
                    ok=False, status="failed", code="TIMEOUT", message="等待遥操确认超时", seq=expected_seq
                )
        finally:
            self._waiters.pop(expected_seq, None)

        if not event.get("ok"):
            return TeleopCommandResult(
                ok=False,
                status="failed",
                code="REJECTED",
                message=str(event.get("result") or "遥操拒绝命令"),
                seq=expected_seq,
            )
        if event.get("action") == "A":
            lanes = event.get("lanes") or {}
            if lanes and not any(v == "armed" for v in lanes.values()):
                return TeleopCommandResult(
                    ok=False,
                    status="failed",
                    code="NO_FRESH_INPUT",
                    message="所有输入通路无有效数据, 无法进入跟随",
                    seq=expected_seq,
                )
        return TeleopCommandResult(
            ok=True, status="confirmed", message=str(event.get("result") or "applied"), seq=expected_seq
        )

    def _on_stdout_line(self, line: str) -> None:
        for ev in self._parser.feed(line):
            if ev.kind == "control" and ev.data.get("source") == "keyboard":
                seq = ev.data.get("seq")
                fut = self._waiters.pop(seq, None)
                if fut is not None and not fut.done():
                    fut.set_result(ev.data)
            if ev.kind == "worker_ready":
                if self.status == "starting" and all(self.facts.workers.values()):
                    self.status = "running"
                    self._ready.set()
                    self.on_event("teleop_status", {"status": "running", "device": self.device})
            self.on_event(f"teleop_{ev.kind}", ev.data)

    def _on_process_exit(self, code: int, we_stopped: bool) -> None:
        self._fail_pending_waiters("遥操进程已退出")
        if we_stopped or code == 0:
            self.status = "stopped"
        else:
            self.status = "failed"
            self.last_error = f"遥操进程异常退出 (exit={code})"
        self.on_event("teleop_status", {"status": self.status, "exit_code": code, "error": self.last_error})

    def _fail_pending_waiters(self, reason: str) -> None:
        for fut in self._waiters.values():
            if not fut.done():
                fut.set_result({"ok": False, "result": reason})
        self._waiters.clear()
