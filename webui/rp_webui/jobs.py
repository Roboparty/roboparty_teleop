"""Small, bounded background jobs and owned subprocesses (no shell API)."""

import asyncio
from dataclasses import dataclass
import os
import re
import signal
import subprocess
import threading
import time
import uuid

from . import logs, modes
from .parser import now_ms


class CommandTimeout(RuntimeError):
    def __init__(self, log_path):
        self.log_path = str(log_path)
        super().__init__(f"操作超时，结果待确认；日志：{log_path}")


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    log_path: str


class ManagedProcess:
    """A process group whose output cannot grow memory or the log without bounds."""
    def __init__(self, argv, *, cwd=None, env=None, log_name="job", interactive=False, redact=()):
        modes.LOG_DIR.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in log_name if c.isalnum() or c in "-_")[:40] or "job"
        self.log_path = modes.LOG_DIR / f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.log"
        self._output = ""
        # Secrets written to stdin are masked only where a terminal would echo them: alone at the
        # end of a line. Plain substring masking would mangle paths/words that contain the secret
        # and, by showing where it matched, reveal the secret itself.
        self._redact = [re.compile(r"(?m)(?:(?<=^)|(?<=[\s:：]))" + re.escape(s) + r"(?=\r?$)")
                        for s in redact if s]
        self._lock = threading.Lock()
        self._done = threading.Event()
        kwargs = {"start_new_session": True} if os.name == "posix" else {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        self.proc = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env,
                                     stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, **kwargs)
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        import codecs
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            with logs.RotatingLog(self.log_path, max_bytes=logs.TASK_LOG_BYTES) as log:
                while True:
                    raw = self.proc.stdout.read1(8192)
                    if not raw:
                        break
                    text = self._mask(decoder.decode(raw))
                    with self._lock:
                        self._output = (self._output + text)[-262144:]
                    log.write(text)
                rest = self._mask(decoder.decode(b"", final=True))
                log.write(rest)
                with self._lock:
                    self._output = (self._output + rest)[-262144:]
        finally:
            self.proc.stdout.close()
            self._done.set()

    def _mask(self, text):
        for pattern in self._redact:
            text = pattern.sub("******", text)
        return text

    def write(self, data):
        if self.proc.stdin is None or self.proc.poll() is not None:
            return
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def stdout_text(self):
        with self._lock:
            return self._output

    async def wait(self, timeout=None):
        async def finished():
            while self.proc.poll() is None:
                await asyncio.sleep(0.03)
            # Descendants retaining stdout must not hang a completed command forever.
            for _ in range(100):
                if self._done.is_set():
                    break
                await asyncio.sleep(0.01)
            return self.proc.returncode
        if timeout is None:
            return await finished()
        try:
            return await asyncio.wait_for(finished(), timeout)
        except asyncio.TimeoutError:
            raise CommandTimeout(self.log_path) from None

    async def stop(self):
        # On POSIX signal the owned group even when its leader has already exited.
        if os.name == "posix":
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except ProcessLookupError:
                    break
                if sig == signal.SIGTERM:
                    await asyncio.sleep(0.2)
        elif self.proc.poll() is None:
            # taskkill /T is Windows' process-tree cleanup, not a remote operation.
            killer = subprocess.Popen(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                await asyncio.to_thread(killer.wait, timeout=5)
            except subprocess.TimeoutExpired:
                killer.kill()
            if self.proc.poll() is None:
                self.proc.kill()
        try:
            await self.wait(timeout=3)
        except CommandTimeout:
            pass


class JobManager:
    def __init__(self, emit):
        self.emit = emit
        self.records = {}
        self._tasks = {}
        self._processes = set()
        self._closing = False

    def snapshot(self):
        return [dict(row) for row in self.records.values()]

    def busy(self, group):
        return any(row["group"] == group and row["status"] == "running" for row in self.records.values())

    def start(self, *, group, kind, operation):
        if self._closing:
            raise RuntimeError("服务正在退出")
        if self.busy(group):
            raise RuntimeError("上一项操作仍在进行，请等待完成")
        ident = uuid.uuid4().hex
        row = {"id": ident, "group": group, "kind": kind, "status": "running",
               "message": "正在处理", "started_at": now_ms(), "ended_at": None, "result": None}
        self.records[ident] = row
        # Bound retained history; never evict an active task.
        for key in list(self.records):
            if len(self.records) <= 30:
                break
            if self.records[key]["status"] != "running":
                del self.records[key]
        self._tasks[ident] = asyncio.create_task(self._execute(ident, operation))
        self.emit("state", None)
        return ident

    async def _execute(self, ident, operation):
        row = self.records[ident]
        try:
            row["result"] = await operation()
            if isinstance(row["result"], dict) and row["result"].get("status") == "failed":
                raise RuntimeError(row["result"].get("message") or "操作失败，请查看日志")
            row.update(status="done", message="操作完成")
            if isinstance(row["result"], dict):
                if row["result"].get("log_path"):
                    row["log_path"] = row["result"]["log_path"]
                if isinstance(row["result"].get("message"), str):
                    row["message"] = row["result"]["message"]
        except CommandTimeout as exc:
            row.update(status="unknown", message=str(exc), log_path=exc.log_path)
        except asyncio.CancelledError:
            row.update(status="interrupted", message="本机任务已中断；已发送的远端操作需另行确认")
        except Exception as exc:
            row.update(status="failed", message=str(exc)[:2000])
            if getattr(exc, "log_path", None):
                row["log_path"] = str(exc.log_path)
        finally:
            row["ended_at"] = now_ms()
            self._tasks.pop(ident, None)
            self.emit("state", None)

    async def spawn(self, argv, *, cwd=None, env=None, log_name="job", interactive=False, redact=()):
        if self._closing:
            raise RuntimeError("服务正在退出")
        # No network command may inherit an interactive stdin prompt; interactive
        # commands get a private pipe that only their responder writes to.
        proc = ManagedProcess(argv, cwd=cwd, env=env, log_name=log_name,
                              interactive=interactive, redact=redact)
        self._processes.add(proc)
        self._processes = {p for p in self._processes if p is proc or p.proc.poll() is None or not p._done.is_set()}
        return proc

    async def run_command(self, argv, *, timeout=30, cwd=None, env=None, log_name="job"):
        proc = await self.spawn(argv, cwd=cwd, env=env, log_name=log_name)
        try:
            code = await proc.wait(timeout)
            return CommandResult(code, proc.stdout_text(), str(proc.log_path))
        finally:
            await proc.stop()
            self._processes.discard(proc)

    async def run_interactive(self, argv, *, responder, timeout=30, log_name="job", redact=()):
        """Run a command whose output is fed to responder(text); bytes it returns go to stdin."""
        proc = await self.spawn(argv, log_name=log_name, interactive=True, redact=redact)
        deadline = time.monotonic() + timeout
        try:
            while proc.proc.poll() is None:
                if time.monotonic() > deadline:
                    raise CommandTimeout(proc.log_path)
                reply = responder(proc.stdout_text())
                if reply:
                    proc.write(reply)
                await asyncio.sleep(0.05)
            code = await proc.wait(10)
            return CommandResult(code, proc.stdout_text(), str(proc.log_path))
        finally:
            await proc.stop()
            self._processes.discard(proc)

    async def shutdown(self):
        self._closing = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for row in self.records.values():
            if row["status"] == "running":
                row.update(status="interrupted", message="服务已停止，本机任务未完成", ended_at=now_ms())
        await asyncio.gather(*(p.stop() for p in self._processes), return_exceptions=True)
        self._processes.clear()
