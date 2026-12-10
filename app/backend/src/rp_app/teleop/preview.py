"""Standby read-only Viser 3D preview subprocess before an input device is connected."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time
from typing import Any, Callable
import uuid

from ..config import AppConfig
from .parser import ANSI_RE, PREVIEW_RE
from .service import _set_pdeathsig


DEFAULT_STANDBY_PORT = 8080
STOP_ESCALATION = ((3.0, signal.SIGINT), (2.0, signal.SIGTERM), (1.0, signal.SIGKILL))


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


def _build_clean_env() -> dict[str, str]:
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", None)
    if venv:
        prefix = str(Path(venv).resolve())
        env["PATH"] = os.pathsep.join(
            p for p in env.get("PATH", "").split(os.pathsep) if not str(Path(p).resolve()).startswith(prefix)
        )
    for key in ("PYTHONHOME", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"):
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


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


class MockStandbyPreviewService(BaseStandbyPreviewService):
    """No-op standby preview adapter for --mock mode and automated tests."""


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
        self._proc: subprocess.Popen[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = asyncio.Event()
        self._exited = asyncio.Event()
        self._we_stopped = False
        self._log_fh: Any = None

    def _notify(self) -> None:
        if self.on_change is not None:
            self.on_change()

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
        if self._proc is not None and self._proc.poll() is None:
            return
        preview_cfg = (self.config.teleop_dir / "configs" / "teleop" / "preview.yaml").resolve()
        if not preview_cfg.is_file():
            self.status = "failed"
            self.last_error = f"缺少预览配置: {preview_cfg}"
            self._notify()
            return

        self._loop = asyncio.get_running_loop()
        self._ready = asyncio.Event()
        self._exited = asyncio.Event()
        self._we_stopped = False
        self.preview_url = None
        self.instance_id = f"standby_{uuid.uuid4().hex[:8]}"
        self.status = "starting"
        self.last_error = ""

        try:
            port = _pick_preview_port(self._preferred_port)
        except RuntimeError as exc:
            self.status = "failed"
            self.last_error = str(exc)
            self._notify()
            return

        if self._command_factory is not None:
            argv, cwd = self._command_factory(preview_cfg, port)
        else:
            argv, cwd = self._build_real_command(preview_cfg, port)

        log_dir = self.config.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            self._log_fh = (log_dir / "standby_preview.log").open("a", encoding="utf-8")
        except OSError as exc:
            self.status = "failed"
            self.last_error = f"无法打开待机预览日志: {exc}"
            self._notify()
            return

        try:
            self._proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=_build_clean_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
                preexec_fn=_set_pdeathsig,
            )
        except OSError as exc:
            self.status = "failed"
            self.last_error = f"无法启动待机 3D 预览: {exc}"
            self._close_log()
            self._notify()
            return

        threading.Thread(
            target=self._reader_thread,
            args=(self._proc,),
            name="rp-standby-preview-reader",
            daemon=True,
        ).start()
        self._notify()

        ready_task = asyncio.create_task(self._ready.wait())
        exit_task = asyncio.create_task(self._exited.wait())
        try:
            done, pending = await asyncio.wait(
                {ready_task, exit_task},
                timeout=30.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in done:
                task.result()
            if not self._ready.is_set() and not self._exited.is_set():
                self.last_error = "待机 3D 预览启动超时 (30 秒)"
                await self.stop()
                self.status = "failed"
                self._notify()
        except asyncio.CancelledError:
            for task in (ready_task, exit_task):
                if not task.done():
                    task.cancel()
            raise

    async def stop(self) -> None:
        proc = self._proc
        if proc is None:
            self.status = "stopped"
            self.preview_url = None
            return
        self._we_stopped = True
        self.preview_url = None
        for timeout_s, sig in STOP_ESCALATION:
            if proc.poll() is not None:
                break
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                pass
            try:
                await asyncio.wait_for(self._exited.wait(), timeout=timeout_s)
                break
            except asyncio.TimeoutError:
                continue
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            await asyncio.wait_for(self._exited.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass
        self._proc = None
        self._close_log()
        self.status = "stopped"
        self.preview_url = None
        self._notify()

    def _reader_thread(self, proc: subprocess.Popen[bytes]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if self._loop is not None and not self._loop.is_closed():
                    self._loop.call_soon_threadsafe(self._on_stdout_line, line)
            code = proc.wait()
            if self._loop is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._on_process_exit, code)
        except RuntimeError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _on_stdout_line(self, line: str) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.write(f"{time.strftime('%H:%M:%S')} {line}\n")
                self._log_fh.flush()
            except OSError:
                pass
        clean = ANSI_RE.sub("", line).strip()
        m = PREVIEW_RE.match(clean)
        if m:
            self.preview_url = m["url"]
            self.status = "running"
            self._ready.set()
            self._notify()

    def _on_process_exit(self, code: int) -> None:
        self._proc = None
        self._close_log()
        self.preview_url = None
        if self._we_stopped or code == 0:
            self.status = "stopped"
        else:
            self.status = "failed"
            self.last_error = f"待机 3D 预览异常退出 (exit={code})"
        self._exited.set()
        self._notify()

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
