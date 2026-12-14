"""Shared subprocess runtime primitives for B3 teleop and standby preview services."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Any, Literal


_ENV_VARS_TO_STRIP = (
    "PYTHONHOME",
    "PYTHONPATH",
    "UV_PROJECT_ENVIRONMENT",
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
)


def set_pdeathsig() -> None:
    """Ask Linux to SIGTERM the child process if its parent dies."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)
    except (OSError, AttributeError):
        pass


def build_clean_python_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an environment stripped of the backend's own virtualenv/conda vars."""
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", None)
    if venv:
        prefix = str(Path(venv).resolve())
        env["PATH"] = os.pathsep.join(
            p
            for p in env.get("PATH", "").split(os.pathsep)
            if p and not str(Path(p).resolve()).startswith(prefix)
        )
    for key in _ENV_VARS_TO_STRIP:
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


class SubprocessStartError(RuntimeError):
    """Raised when opening the log file or spawning the subprocess fails."""

    def __init__(self, stage: Literal["log", "spawn"], cause: OSError) -> None:
        super().__init__(str(cause))
        self.stage = stage
        self.cause = cause


class ManagedSubprocess:
    """Async-friendly line-oriented subprocess with log teeing, stale-callback guards, and escalating stop."""

    def __init__(
        self,
        *,
        on_line: Callable[[str], None],
        on_exit: Callable[[int, bool], None],
        default_thread_name: str = "rp-subprocess-reader",
    ) -> None:
        self._on_line = on_line
        self._on_exit = on_exit
        self._default_thread_name = default_thread_name
        self._proc: subprocess.Popen[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._exited = asyncio.Event()
        self._we_stopped = False
        self._log_fh: Any = None

    @property
    def has_process(self) -> bool:
        return self._proc is not None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def exited(self) -> asyncio.Event:
        return self._exited

    def start(
        self,
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        log_path: Path,
        stdin_pipe: bool = False,
        thread_name: str | None = None,
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._exited = asyncio.Event()
        self._we_stopped = False

        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = log_path.open("a", encoding="utf-8")
        except OSError as exc:
            raise SubprocessStartError("log", exc) from exc

        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.PIPE if stdin_pipe else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
                preexec_fn=set_pdeathsig,
            )
        except OSError as exc:
            try:
                log_fh.close()
            except OSError:
                pass
            raise SubprocessStartError("spawn", exc) from exc

        self._close_log()
        self._log_fh = log_fh
        self._proc = proc
        threading.Thread(
            target=self._reader_thread,
            args=(proc,),
            name=thread_name or self._default_thread_name,
            daemon=True,
        ).start()

    def write_stdin(self, data: bytes) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise ProcessLookupError("subprocess is not running")
        proc.stdin.write(data)
        proc.stdin.flush()

    async def wait_ready_or_exit(self, ready: asyncio.Event, *, timeout_s: float) -> bool:
        """Wait until either ready or process exit fires. Returns False on timeout."""
        ready_task = asyncio.create_task(ready.wait())
        exit_task = asyncio.create_task(self._exited.wait())
        try:
            done, pending = await asyncio.wait(
                {ready_task, exit_task},
                timeout=timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
            return bool(done)
        except asyncio.CancelledError:
            for task in (ready_task, exit_task):
                if not task.done():
                    task.cancel()
            raise

    async def stop(
        self,
        *,
        escalation: tuple[tuple[signal.Signals, float], ...],
        graceful_stdin: bytes | None = None,
        graceful_wait_s: float = 0.0,
        final_wait_s: float = 2.0,
    ) -> None:
        proc = self._proc
        if proc is None:
            return
        self._we_stopped = True

        if graceful_stdin is not None and proc.stdin is not None and proc.poll() is None:
            try:
                proc.stdin.write(graceful_stdin)
                proc.stdin.flush()
            except OSError:
                pass
            if graceful_wait_s > 0:
                if await self._wait_exit(graceful_wait_s):
                    return

        for sig, timeout_s in escalation:
            if proc.poll() is not None or self._exited.is_set():
                break
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                pass
            if await self._wait_exit(timeout_s):
                break

        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        await self._wait_exit(final_wait_s)

        if self._proc is proc:
            self._proc = None
            self._close_log()
            self._exited.set()

    async def _wait_exit(self, timeout_s: float) -> bool:
        try:
            await asyncio.wait_for(self._exited.wait(), timeout=timeout_s)
            return True
        except asyncio.TimeoutError:
            return False

    def _reader_thread(self, proc: subprocess.Popen[bytes]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self._dispatch(self._handle_line, proc, line)
            code = proc.wait()
            self._dispatch(self._handle_exit, proc, code)
        except RuntimeError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _dispatch(self, fn: Callable[..., None], *args: Any) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(fn, *args)

    def _handle_line(self, proc: subprocess.Popen[bytes], line: str) -> None:
        if proc is not self._proc:
            return
        if self._log_fh is not None:
            try:
                self._log_fh.write(f"{time.strftime('%H:%M:%S')} {line}\n")
                self._log_fh.flush()
            except OSError:
                pass
        self._on_line(line)

    def _handle_exit(self, proc: subprocess.Popen[bytes], code: int) -> None:
        if proc is not self._proc:
            return
        self._proc = None
        self._close_log()
        we_stopped = self._we_stopped
        self._exited.set()
        self._on_exit(code, we_stopped)

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
