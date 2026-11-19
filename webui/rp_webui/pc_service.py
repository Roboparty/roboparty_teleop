"""Own the PICO PC Service process from the web console.

Only the local service configuration may choose the executable: the
``pc_service`` object in ``devices.json`` plus an optional git-ignored
``config/pc_service.local.json`` override.  Browser requests never carry a
command, path or environment; they only select the fixed ``pico_controller``
mode.

Readiness is intentionally conservative.  The console reports ``running`` only
while the process it started is still alive and both local TCP ports accept a
connection.  That is not proof that the headset is connected, that the service
is healthy internally, or that the PICO data path works.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import time

WEBUI_DIR = Path(__file__).resolve().parents[1]
LOCAL_OVERRIDE = WEBUI_DIR / "config" / "pc_service.local.json"

# The service is a local helper; never point it at a LAN address.
HOST = "127.0.0.1"
DEFAULT_GRPC_PORT = 60061
DEFAULT_DEVICE_PORT = 63901
DEFAULT_TIMEOUT_S = 10.0
# Short probes: a check must not stall the management job or the poll loop.
PROBE_TIMEOUT_S = 0.4
POLL_INTERVAL_S = 0.25

STATUSES = ("unconfigured", "stopped", "starting", "running",
            "external", "failed", "stopping")


def _port_open(host, port, timeout=PROBE_TIMEOUT_S):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class PcService:
    """A PC Service process owned by this console, plus external-port detection.

    ``jobs`` must provide the shared ``spawn`` adapter (``JobManager``), which
    wraps the owned process in ``ManagedProcess``.  No shell is involved.
    """

    def __init__(self, jobs, config=None, emit=lambda: None, *, mock=False,
                 base_dir=None, local_override=LOCAL_OVERRIDE):
        self.jobs = jobs
        self.emit = emit
        self.mock = bool(mock)
        self.base = Path(base_dir or WEBUI_DIR).resolve()
        self._local_override = Path(local_override) if local_override else None
        self._lock = asyncio.Lock()
        self._monitor = None
        self._proc = None
        self._owned = False
        self._status = "unconfigured"
        self._message = ""
        self._configured = False
        self._log_path = None
        self._started_monotonic = None
        self._grpc_port = DEFAULT_GRPC_PORT
        self._device_port = DEFAULT_DEVICE_PORT
        self._timeout = DEFAULT_TIMEOUT_S
        self._argv = None
        self._cwd = None
        self._library_dirs = []
        self._load(config)
        if self.mock:
            # A simulated service is always available, but it stays fully local:
            # no config path, process, socket or command is touched.
            self._configured = True
            self._status = "stopped"
            self._message = "模拟：PC Service 未运行（不会启动真实进程）"

    # -- configuration ------------------------------------------------------------
    def _unconfigured(self, message):
        self._configured = False
        self._status = "unconfigured"
        self._message = message
        self._argv = self._cwd = None
        self._library_dirs = []

    def _load(self, config):
        data = dict(config) if isinstance(config, dict) else {}
        if self._local_override is not None and self._local_override.is_file():
            try:
                override = json.loads(self._local_override.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                self._unconfigured(f"PC Service 本机覆盖配置无法读取：{exc}")
                return
            if not isinstance(override, dict):
                self._unconfigured("PC Service 本机覆盖配置格式无效")
                return
            # The override only supplies service settings; it can never carry
            # browser input, and unknown keys are ignored below.
            data.update(override)

        executable = data.get("executable", "")
        if not isinstance(executable, str) or not executable.strip():
            hint = "（可写在 devices.json 的 pc_service，或 config/pc_service.local.json）"
            self._unconfigured("PC Service 未配置：请填写可执行文件路径" + hint)
            return
        executable = executable.strip()

        host = data.get("host", HOST)
        if host != HOST:
            self._unconfigured("PC Service 只允许本机 127.0.0.1，不接受其他主机地址")
            return

        ports = []
        for key, default in (("grpc_port", DEFAULT_GRPC_PORT),
                             ("device_port", DEFAULT_DEVICE_PORT)):
            value = data.get(key, default)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
                self._unconfigured(f"PC Service 配置无效：{key} 必须是 1-65535 的整数")
                return
            ports.append(value)
        grpc_port, device_port = ports
        if grpc_port == device_port:
            self._unconfigured("PC Service 配置无效：两个端口不能相同")
            return

        timeout = data.get("start_timeout_s", DEFAULT_TIMEOUT_S)
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not 0 < float(timeout) <= 120):
            self._unconfigured("PC Service 配置无效：start_timeout_s 必须在 0-120 秒之间")
            return

        cwd = data.get("cwd", ".")
        if not isinstance(cwd, str):
            self._unconfigured("PC Service 配置无效：cwd 必须是路径")
            return
        if not cwd.strip():
            cwd = "."  # an empty optional value means the webui directory
        libraries = data.get("library_dirs", [])
        if libraries is None:
            libraries = []
        if (not isinstance(libraries, list)
                or any(not isinstance(item, str) or not item.strip() for item in libraries)):
            self._unconfigured("PC Service 配置无效：library_dirs 必须是路径列表")
            return

        executable_path = self._resolve(executable)
        # The two ports are readiness probes only; no command-line argument is
        # invented for them.  The local service reads its own configuration.
        self._argv = [str(executable_path)]
        self._cwd = self._resolve(cwd)
        self._library_dirs = [str(self._resolve(item)) for item in libraries]
        self._grpc_port = grpc_port
        self._device_port = device_port
        self._timeout = float(timeout)
        self._configured = True
        self._status = "stopped"
        self._message = "PC Service 未运行；本网页可以启动"

    def _resolve(self, value):
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.base / path
        return path.resolve()

    # -- reporting -----------------------------------------------------------------
    def snapshot(self):
        # ``supported`` is kept only for pages built against the old snapshot
        # shape, where it meant "this console is operating the service".  The
        # authoritative availability signal is ``configured``; ``owned`` says
        # whether the current process was started by this console.
        return {"status": self._status, "message": self._message,
                "owned": self._owned, "configured": self._configured,
                "log_path": self._log_path, "supported": self._owned}

    def _notify(self):
        try:
            self.emit()
        except TypeError:
            self.emit("state", None)

    def _set(self, status, message):
        if status == self._status and message == self._message:
            return
        self._status, self._message = status, message
        self._notify()

    def _log_hint(self):
        return f"；日志：{self._log_path}" if self._log_path else ""

    def _port_text(self, grpc, device):
        grpc_state = "可连接" if grpc else "未就绪"
        device_state = "可连接" if device else "未就绪"
        return (f"gRPC {self._grpc_port} {grpc_state}，"
                f"设备端口 {self._device_port} {device_state}")

    def _ensure_monitor(self):
        if self._monitor is None or self._monitor.done():
            self._monitor = asyncio.create_task(self._monitor_loop())

    async def _monitor_loop(self):
        while True:
            await asyncio.sleep(POLL_INTERVAL_S)
            try:
                await self._reconcile()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A transient probe/spawn failure must not freeze the page state.
                pass

    # -- probing and reconciliation -----------------------------------------------
    async def _probe(self):
        return tuple(await asyncio.gather(
            asyncio.to_thread(_port_open, HOST, self._grpc_port),
            asyncio.to_thread(_port_open, HOST, self._device_port)))

    async def _stop_owned(self):
        proc, self._proc = self._proc, None
        self._owned = False
        if proc is not None:
            try:
                await proc.stop()
            except Exception:
                pass

    async def _reconcile(self, *, force=False):
        """Refresh status from the owned process and the two local ports.

        Called by the poll loop and explicitly by check/start.  The lock keeps
        check, start, stop and the monitor from interleaving state transitions.
        """
        if self.mock:
            return
        async with self._lock:
            if self._proc is not None:
                code = self._proc.proc.poll()
                if code is not None:
                    await self._stop_owned()
                    self._set("failed",
                              f"PC Service 进程已退出（退出码 {code}），服务不可用"
                              + self._log_hint())
                    return
                grpc, device = await self._probe()
                if grpc and device:
                    self._set("running",
                              "PC Service 已启动（本网页管理）；"
                              + self._port_text(grpc, device)
                              + "；不代表头显已连接或服务内部健康")
                elif self._status == "starting":
                    elapsed = time.monotonic() - (self._started_monotonic or time.monotonic())
                    if elapsed > self._timeout:
                        await self._stop_owned()
                        self._set("failed",
                                  f"启动超时（{self._timeout:g} 秒），已停止本网页启动的进程；"
                                  f"两个端口未同时就绪{self._log_hint()}")
                    else:
                        self._set("starting", "正在启动 PC Service：" + self._port_text(grpc, device))
                else:
                    # A previously running process is still ours, but the ports are
                    # no longer both reachable.  Keep the process so the operator can
                    # stop it deliberately; do not kill a service on one probe miss.
                    self._set("failed",
                              "PC Service 进程仍在，但端口未同时就绪："
                              + self._port_text(grpc, device)
                              + "；可停止后重启" + self._log_hint())
                return

            if self._status == "stopping":
                return
            # While idle there is nothing to poll: only a check/start forces a
            # probe.  An external service is polled so its exit is noticed.
            if not force and self._status != "external":
                return
            grpc, device = await self._probe()
            if grpc or device:
                self._owned = False
                self._set("external",
                          "本地端口已被其他程序占用："
                          + self._port_text(grpc, device)
                          + "；未确认它是 PC Service，本网页不会启动或停止外部进程")
            elif self._status == "failed":
                # Keep the last failure visible until the operator starts again.
                return
            elif self._configured:
                self._set("stopped", "PC Service 未运行")
            else:
                self._set("unconfigured", self._message)

    # -- public operations ---------------------------------------------------------
    async def check(self):
        if not self.mock:
            await self._reconcile(force=True)
        return self.snapshot()

    async def start(self):
        if self.mock:
            self._owned = True
            self._set("running", "模拟：PC Service 已启动（未启动真实进程，也不连接头显）")
            return {"status": "succeeded", "mock": True, "message": self._message,
                    "log_path": None}

        if not self._configured:
            raise RuntimeError(self._message or "PC Service 未配置")
        await self._reconcile(force=True)
        if self._proc is not None or self._owned:
            # A failed port probe must not silently orphan a still-running
            # process while a second copy is launched.
            raise RuntimeError("PC Service 进程仍由本网页管理，请先停止再重新启动")
        if self._status in ("starting", "running"):
            raise RuntimeError("PC Service 已在启动或运行，拒绝重复启动")
        if self._status == "stopping":
            raise RuntimeError("PC Service 正在停止，请等待完成")
        if self._status == "external":
            raise RuntimeError(self._message)

        executable = Path(self._argv[0])
        if not executable.is_file():
            self._log_path = None
            self._set("failed", f"PC Service 可执行文件不存在：{executable}")
            raise RuntimeError(self._message)
        if self._cwd is None or not self._cwd.is_dir():
            self._log_path = None
            self._set("failed", f"PC Service 工作目录不存在：{self._cwd}")
            raise RuntimeError(self._message)
        missing = [path for path in self._library_dirs if not Path(path).is_dir()]
        if missing:
            self._log_path = None
            self._set("failed", "PC Service 库目录不存在：" + "、".join(missing))
            raise RuntimeError(self._message)

        env = dict(os.environ)
        if self._library_dirs:
            previous = env.get("LD_LIBRARY_PATH")
            env["LD_LIBRARY_PATH"] = os.pathsep.join(
                [*self._library_dirs, *([previous] if previous else [])])

        self._log_path = None
        try:
            proc = await self.jobs.spawn(self._argv, cwd=str(self._cwd), env=env,
                                         log_name="pc-service")
        except (OSError, RuntimeError) as exc:
            self._set("failed", f"无法启动 PC Service：{exc}")
            raise RuntimeError(self._message) from exc

        self._proc = proc
        self._owned = True
        self._log_path = str(proc.log_path)
        self._started_monotonic = time.monotonic()
        self._set("starting", "正在启动 PC Service…")
        self._ensure_monitor()

        # The job stays active until readiness or failure, so the operator gets
        # an immediate answer and a timed-out process is cleaned up here.
        deadline = self._started_monotonic + self._timeout + POLL_INTERVAL_S
        while True:
            await self._reconcile()
            if self._status == "running":
                return {"status": "succeeded", "mock": False,
                        "message": self._message, "log_path": self._log_path}
            if self._status == "failed":
                raise RuntimeError(self._message)
            if time.monotonic() > deadline:
                async with self._lock:
                    await self._stop_owned()
                    self._set("failed",
                              f"启动超时（{self._timeout:g} 秒），已停止本网页启动的进程"
                              + self._log_hint())
                raise RuntimeError(self._message)
            await asyncio.sleep(POLL_INTERVAL_S / 5)

    async def stop(self):
        if self.mock:
            if not self._owned:
                raise RuntimeError("PC Service 没有在运行")
            self._owned = False
            self._set("stopped", "模拟：PC Service 已停止（未启动真实进程）")
            return {"status": "succeeded", "mock": True, "message": self._message,
                    "log_path": None}

        async with self._lock:
            if self._proc is None:
                if self._status == "external":
                    raise RuntimeError("PC Service 由其他程序启动；本网页不会停止外部进程")
                raise RuntimeError("PC Service 没有在运行")
            self._set("stopping", "正在停止 PC Service…")
            await self._stop_owned()
            grpc, device = await self._probe()
            if grpc or device:
                self._set("failed",
                          "已停止本网页启动的进程，但端口仍被占用："
                          + self._port_text(grpc, device)
                          + "；不会进一步处理其他进程" + self._log_hint())
                return {"status": "failed", "mock": False,
                        "message": self._message, "log_path": self._log_path}
            self._set("stopped", "PC Service 已停止")
            return {"status": "succeeded", "mock": False,
                    "message": self._message, "log_path": self._log_path}

    async def shutdown(self):
        """Server exit: stop only the process this console started."""
        monitor, self._monitor = self._monitor, None
        if monitor is not None:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        if self.mock:
            self._owned = False
            self._set("stopped", "模拟：PC Service 未运行")
            return
        async with self._lock:
            if self._proc is not None:
                self._set("stopping", "服务退出，正在停止本网页启动的 PC Service")
                await self._stop_owned()
                self._set("stopped", "PC Service 已停止")
