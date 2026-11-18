"""Own one rp_teleop child process: start, send keys, read output, stop.

Buttons write the same single characters a terminal user would type; the
teleop keyboard thread already accepts redirected stdin (control/keyboard.py).
All state changes happen on the asyncio loop; a reader thread only forwards lines.
"""

import asyncio
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

from . import logs, modes
from .parser import LogParser, initial_state, now_ms

# Page action -> character written to teleop stdin (see rp_teleop control/console.py).
KEYS = {
    "follow": b"a", "stand": b"x", "publish": b"e",
    "record_start": b"b", "record_stop": b"s",
    "calibrate": b"c", "capture_start": b"n", "capture_stop": b"f", "hand_reset": b"r",
}
PN_ONLY = {"calibrate", "capture_start", "capture_stop", "hand_reset"}
ACTION_LABELS = {
    "follow": "跟随 (A)", "stand": "复原 (X)", "publish": "发布开关 (E)",
    "record_start": "开始录制 (B)", "record_stop": "停止录制 (S)",
    "calibrate": "标定 (C)", "capture_start": "开始采集 (N)", "capture_stop": "停止采集 (F)",
    "hand_reset": "手部复位 (R)",
}
ESC = b"\x1b"
POSIX = os.name == "posix"
# Escalation after Esc: wait, then signal. Teleop's own shutdown joins workers for a few seconds.
STOP_STEPS = ((12.0, "SIGINT"), (5.0, "SIGTERM"), (3.0, "SIGKILL"))


def _exit_with_parent():
    """Linux: if the console dies, teleop gets SIGTERM (its normal stop path) instead of running unattended."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


class TeleopRunner:
    def __init__(self, emit, *, mock=False):
        """``emit(kind, payload)`` publishes to pages: kind is "notice" or "state"."""
        self.emit = emit
        self.mock = mock
        self.loop = None
        self.proc = None
        self.options = None
        self.status = "idle"  # idle | starting | running | stopping | exited | failed
        self.message = ""
        self.exit_code = None
        self.started_at = self.ended_at = None
        self.log_path = None
        self.state = initial_state()
        self.parser = LogParser(self.state)
        self._log_file = None
        self._stop_task = None
        self._we_stopped = False
        self._forced = False
        self._exited = asyncio.Event()

    # -- public -------------------------------------------------------------------
    def snapshot(self):
        options = self.options.public() if self.options else None
        return {
            "status": self.status, "message": self.message, "exit_code": self.exit_code,
            "started_at": self.started_at, "ended_at": self.ended_at, "options": options,
            "log_path": str(self.log_path) if self.log_path else None, "mock": self.mock,
            "teleop": self.state,
        }

    @property
    def active(self):
        return self.status in ("starting", "running", "stopping")

    def start(self, options, *, prepared_env=None):
        if self.active or (self._stop_task is not None and not self._stop_task.done()):
            raise RuntimeError("遥操程序已在运行或正在清理")
        self.loop = asyncio.get_running_loop()
        config = modes.runtime_config(options.mode, options.task)
        argv, cwd = self._command(options, config)
        env = self._environment(options)
        if prepared_env:
            env.update(prepared_env)
        # Demo isolation always wins over any optional launch preparation.
        for key, value in options.mode.env.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        modes.LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = modes.LOG_DIR / time.strftime(f"teleop_%Y%m%d_%H%M%S_{options.mode.id}.log")
        self._log_file = logs.RotatingLog(self.log_path, max_bytes=logs.TELEOP_LOG_BYTES)
        self.options = options
        self.state = initial_state(source=options.mode.source, publish=options.publish,
                                   recording=options.recording, dj06=options.dj06, gamepad=options.gamepad)
        self.parser = LogParser(self.state)
        self.status, self.message, self.exit_code = "starting", "", None
        self.started_at, self.ended_at = now_ms(), None
        self._we_stopped = self._forced = False
        self._exited = asyncio.Event()
        self._system(f"开始遥操：{options.mode.label}，参数 {' '.join(options.flags()) or '（无）'}"
                     + (f"，任务名 {options.task}" if options.recording else ""))
        self._system("命令：" + " ".join(str(a) for a in argv))
        try:
            kwargs = {"start_new_session": True, "preexec_fn": _exit_with_parent} if POSIX else {
                "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, **kwargs)
        except OSError as exc:
            self._finish(None, f"无法启动遥操程序：{exc}")
            raise RuntimeError(f"无法启动遥操程序：{exc}") from exc
        threading.Thread(target=self._reader, args=(self.proc,), name="teleop-reader", daemon=True).start()
        self._publish_state()

    def send(self, action):
        if self.status != "running":
            raise RuntimeError("遥操程序没有在运行" if not self.active else "遥操程序还没有就绪")
        if action not in KEYS:
            raise ValueError(f"未知操作：{action}")
        if action in PN_ONLY and self.options.mode.source != "pn":
            raise ValueError("该操作只适用于 PN 动捕")
        if action.startswith("record_") and not self.options.recording:
            raise ValueError("本次遥操没有启用录制")
        self._system(f"网页按下：{ACTION_LABELS[action]}")
        self._write(KEYS[action])

    def request_stop(self):
        if not self.active:
            return False
        if self._stop_task is None or self._stop_task.done():
            self._we_stopped = True
            self.status = "stopping"
            self._publish_state()
            self._stop_task = asyncio.get_running_loop().create_task(self._stop())
        return True

    async def shutdown(self):
        """Server exit: stop the child the same way as the button does."""
        if self.active:
            self.request_stop()
            await self._stop_task

    # -- launch details -----------------------------------------------------------
    def _command(self, options, config):
        if self.mock:
            script = modes.WEBUI_DIR / "dev" / "mock_teleop.py"
            return [sys.executable, "-u", str(script), "--config", str(config), *options.flags()], modes.WEBUI_DIR
        return (["bash", str(modes.LAUNCHER), str(modes.TELEOP_DIR), ",".join(options.mode.extras),
                 str(config), *options.flags()], modes.TELEOP_DIR)

    def _environment(self, options):
        env = dict(os.environ)
        # The console runs in its own venv; teleop must use rp_teleop's uv environment.
        venv = env.pop("VIRTUAL_ENV", None)
        if venv:
            prefix = str(Path(venv).resolve())
            env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                          if not str(Path(p).resolve()).startswith(prefix))
        for key in ("PYTHONHOME", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT"):
            env.pop(key, None)
        env.update(PYTHONUNBUFFERED="1", NO_COLOR="1", PYTHONIOENCODING="utf-8")
        for key, value in options.mode.env.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    # -- process io ---------------------------------------------------------------
    def _write(self, data):
        proc = self.proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise RuntimeError("遥操程序没有在运行")
        try:
            proc.stdin.write(data)
            proc.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"无法发送按键：{exc}") from exc

    def _reader(self, proc):
        stream = proc.stdout
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self.loop.call_soon_threadsafe(self._on_line, line)
            code = proc.wait()
            self.loop.call_soon_threadsafe(self._on_exit, code)
        except RuntimeError:
            pass  # Event loop already closed during server exit.
        finally:
            stream.close()

    def _on_line(self, line):
        self._append(line, "teleop")
        for notice in self.parser.feed(line):
            self.emit("notice", notice)
        if self.status == "starting" and all(self.state["workers"].values()):
            self.status = "running"
            self._system("遥操程序已就绪")
        if self.state.get("stop_requested_by_teleop") and self.status in ("starting", "running"):
            self.status = "stopping"
        self._publish_state()

    def _on_exit(self, code):
        if self.status == "idle":
            return
        alerts = self.state["alerts"]
        if self._forced:
            failed, message = True, "遥操程序没有正常退出，已强制结束"
        elif self._we_stopped and code == 0:
            failed, message = False, "遥操已结束"
        elif code == 0 and self.status != "starting":
            failed, message = False, "遥操程序已退出"
        else:
            last = alerts[-1] if alerts else None
            reason = (last["hint"] or last["text"]) if last else f"退出码 {code}"
            failed = True
            message = ("启动失败：" if self.status == "starting" else "遥操程序异常退出：") + reason
        if not failed and any("forced shutdown after timeout" in a["text"] for a in alerts):
            # rp_teleop terminated a worker that ignored the stop; the terminal shows that line too.
            message += "（有后台进程没有按时退出，已被强制结束，详见日志）"
        self._finish(code, message, failed=failed)

    def _finish(self, code, message, *, failed=True):
        self.exit_code = code
        self.status = "failed" if failed else "exited"
        self.message = message
        self.ended_at = now_ms()
        self._system(message + (f"（退出码 {code}）" if code not in (None, 0) else ""))
        self._system(f"完整日志：{self.log_path}" if self.log_path else "")
        if self._log_file:
            self._log_file.close()
            self._log_file = None
        if self.proc and self.proc.stdin:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
        self.proc = None
        self._exited.set()
        self._publish_state()

    async def _stop(self):
        # Exit callbacks may run between request_stop() and this task starting.
        if self._exited.is_set():
            return
        self._system("正在结束遥操（发送 Esc）")
        self._publish_state()
        try:
            self._write(ESC)
        except RuntimeError:
            pass
        for timeout, name in STOP_STEPS:
            try:
                await asyncio.wait_for(self._exited.wait(), timeout)
                return
            except asyncio.TimeoutError:
                pass
            self._forced = True
            self._system(f"遥操程序 {timeout:g} 秒内未退出，发送 {name}")
            self._signal(name)
        await self._exited.wait()

    def _signal(self, name):
        proc = self.proc
        if proc is None:
            return
        try:
            if POSIX:
                # Workers can retain stdout after the group leader has exited.
                # Still signal its process group so the reader can reach EOF.
                os.killpg(proc.pid, getattr(signal, name))
            elif proc.poll() is not None:
                return
            elif name == "SIGKILL":
                proc.kill()
            else:
                proc.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            pass

    # -- helpers ------------------------------------------------------------------
    def _system(self, text):
        if text:
            self._append(text, "console")

    def _append(self, text, kind):
        stamp = time.strftime("%H:%M:%S")
        if self._log_file:
            prefix = "" if kind == "teleop" else "[网页控制台] "
            self._log_file.write(f"{stamp} {prefix}{text}\n")

    def _publish_state(self):
        self.emit("state", None)
