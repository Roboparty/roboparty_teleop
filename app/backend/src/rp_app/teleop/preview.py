"""Standby read-only Viser 3D preview subprocess before an input device is connected."""

from __future__ import annotations

import asyncio
from pathlib import Path
import signal
import socket
from typing import Callable
import uuid

from ..config import AppConfig
from .parser import ANSI_RE, PREVIEW_RE
from .process import ManagedSubprocess, SubprocessStartError, build_clean_python_env


DEFAULT_STANDBY_PORT = 8080
STOP_ESCALATION = ((signal.SIGINT, 3.0), (signal.SIGTERM, 2.0), (signal.SIGKILL, 1.0))


def _pick_preview_port(preferred: int = DEFAULT_STANDBY_PORT) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(sock.getsockname()[1])
    raise RuntimeError("无法为待机 3D 预览分配本地端口")


class BaseStandbyPreviewService:
    """Common interface for StandbyPreviewService and MockStandbyPreviewService."""

    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self.on_change = on_change
        self.status: str = "stopped"  # stopped | starting | running | failed
        self.preview_url: str | None = None
        self.instance_id: str | None = None
        self.last_error: str = ""

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        self.status = "stopped"
        self.preview_url = None
        self.instance_id = None


class StandbyPreviewService(BaseStandbyPreviewService):
    """Runs `rp_teleop --config configs/teleop/preview.yaml` so 3D robot preview is visible immediately."""

    def __init__(
        self,
        config: AppConfig,
        on_change: Callable[[], None] | None = None,
        *,
        command_factory: Callable[[Path, int], tuple[list[str], Path]] | None = None,
        preferred_port: int = DEFAULT_STANDBY_PORT,
    ) -> None:
        super().__init__(on_change)
        self.config = config
        self._command_factory = command_factory
        self._preferred_port = preferred_port
        self._runner = ManagedSubprocess(
            on_line=self._on_stdout_line,
            on_exit=self._on_process_exit,
            default_thread_name="rp-standby-preview-reader",
        )
        self._ready = asyncio.Event()

    def _notify(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def _fail_start(self, message: str) -> None:
        self.status = "failed"
        self.last_error = message
        self._notify()

    def _build_real_command(self, preview_cfg: Path, port: int) -> tuple[list[str], Path]:
        return (
            [
                "uv",
                "run",
                "--locked",
                "--inexact",
                "python",
                "-m",
                "rp_teleop",
                "--config",
                str(preview_cfg),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            self.config.teleop_dir,
        )

    async def start(self) -> None:
        if self._runner.is_running:
            return
        preview_cfg = (self.config.teleop_dir / "configs" / "teleop" / "preview.yaml").resolve()
        if not preview_cfg.is_file():
            self._fail_start(f"缺少预览配置: {preview_cfg}")
            return

        self._ready = asyncio.Event()
        self.preview_url = None
        self.instance_id = f"standby_{uuid.uuid4().hex[:8]}"
        self.status = "starting"
        self.last_error = ""

        try:
            port = _pick_preview_port(self._preferred_port)
        except RuntimeError as exc:
            self._fail_start(str(exc))
            return

        argv, cwd = (
            self._command_factory(preview_cfg, port)
            if self._command_factory is not None
            else self._build_real_command(preview_cfg, port)
        )

        log_path = self.config.data_dir / "logs" / "standby_preview.log"
        try:
            self._runner.start(
                argv,
                cwd=cwd,
                env=build_clean_python_env(),
                log_path=log_path,
                stdin_pipe=False,
            )
        except SubprocessStartError as exc:
            msg = f"无法打开待机预览日志: {exc.cause}" if exc.stage == "log" else f"无法启动待机 3D 预览: {exc.cause}"
            self._fail_start(msg)
            return

        self._notify()

        completed = await self._runner.wait_ready_or_exit(self._ready, timeout_s=30.0)
        if not completed:
            self.last_error = "待机 3D 预览启动超时 (30 秒)"
            await self.stop()
            self.status = "failed"
            self._notify()

    async def stop(self) -> None:
        if not self._runner.has_process:
            self.status = "stopped"
            self.preview_url = None
            return
        self.preview_url = None
        await self._runner.stop(escalation=STOP_ESCALATION)
        self.status = "stopped"
        self.preview_url = None
        self._notify()

    def _on_stdout_line(self, line: str) -> None:
        clean = ANSI_RE.sub("", line).strip()
        m = PREVIEW_RE.match(clean)
        if m:
            self.preview_url = m["url"]
            self.status = "running"
            self._ready.set()
            self._notify()

    def _on_process_exit(self, code: int, we_stopped: bool) -> None:
        self.preview_url = None
        if we_stopped or code == 0:
            self.status = "stopped"
        else:
            self.status = "failed"
            self.last_error = f"待机 3D 预览异常退出 (exit={code})"
        self._notify()
