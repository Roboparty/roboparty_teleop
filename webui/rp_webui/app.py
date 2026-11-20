"""Console web server: page, live events (SSE) and commands."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import modes
from .parser import now_ms
from .teleop import KEYS, TeleopRunner
from .jobs import JobManager
from .devices import DeviceService
from .control import CONTROL_BY_ID, NORMAL_GROUP, WAVE_ACTIONS
from .data import DataService

STATIC_DIR = modes.WEBUI_DIR / "static"


class RevalidatedStaticFiles(StaticFiles):
    """Make browsers revalidate app.js/style.css so a restarted console never runs stale UI code."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response
POSE_IMAGES = modes.TELEOP_DIR / "docs" / "assets" / "pnlink_sop"
RELEASE_GRACE_S = 3.0


class LocalOnly:
    """Only this computer's browser may use the console (plan: 安全规则).

    Rejects non-loopback peers, foreign Host headers (DNS rebinding) and
    state-changing requests from other origins or without the console header.
    """

    def __init__(self, app, port):
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{h}" for h in self.hosts}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            client = (scope.get("client") or ("",))[0]
            reason = None
            if client not in ("127.0.0.1", "::1", "testclient"):
                reason = "only this computer may use the console"
            elif headers.get("host") not in self.hosts:
                reason = "unexpected host"
            elif scope["method"] not in ("GET", "HEAD"):
                if headers.get("origin") not in self.origins or headers.get("x-rp-console") != "1":
                    reason = "cross-origin request rejected"
            if reason:
                await PlainTextResponse(reason, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class Hub:
    """Connected pages, the single controlling page, and fan-out of events."""

    def __init__(self, mock):
        self.runner = TeleopRunner(self.emit, mock=mock)
        self.boot = uuid.uuid4().hex[:8]
        self.queues = {}  # client id -> set[asyncio.Queue]
        self.controller = None
        self._dirty = False
        self._release = {}
        self.jobs = JobManager(self.emit)
        self.devices = DeviceService(self.jobs, self.emit, mock=mock)
        self.data = DataService(self.jobs, self.emit, mock=mock)

    # -- events -------------------------------------------------------------------
    def emit(self, kind, payload):
        if kind == "notice":
            self.broadcast("notice", payload)
        else:
            self._dirty = True

    def broadcast(self, kind, data):
        for queues in self.queues.values():
            for queue in queues:
                try:
                    queue.put_nowait((kind, data))
                except asyncio.QueueFull:
                    pass  # A stalled page catches up from the next full state.

    def state(self):
        # During the release grace the departed page still holds control; pages must not call it "operating".
        return {"server_time": now_ms(), "controller": self.controller,
                "controller_connected": self.controller in self.queues, "pages": len(self.queues),
                "run": self.runner.snapshot(), "devices": self.devices.snapshot(),
                "data": self.data.snapshot(), "jobs": self.jobs.snapshot()}

    async def flusher(self):
        while True:
            await asyncio.sleep(0.1)
            if self._dirty:
                self._dirty = False
                self.broadcast("state", self.state())

    # -- pages and control --------------------------------------------------------
    def connect(self, client):
        queue = asyncio.Queue(maxsize=2000)
        self.queues.setdefault(client, set()).add(queue)
        handle = self._release.pop(client, None)
        if handle:
            handle.cancel()
        if self.controller is None:
            self.controller = client
        self._dirty = True
        return queue

    def disconnect(self, client, queue):
        queues = self.queues.get(client)
        if queues is None:
            return
        queues.discard(queue)
        if queues:
            return
        del self.queues[client]
        if client == self.controller:
            loop = asyncio.get_running_loop()
            self._release[client] = loop.call_later(RELEASE_GRACE_S, self._release_control, client)
        self._dirty = True

    def _release_control(self, client):
        self._release.pop(client, None)
        if self.controller != client or client in self.queues:
            return
        # Never act on disconnect; only hand the right to operate to a single remaining page.
        self.controller = next(iter(self.queues)) if len(self.queues) == 1 else None
        self._dirty = True

    def claim(self, client):
        if client not in self.queues:
            raise HTTPException(409, "页面未连接，请刷新")
        previous, self.controller = self.controller, client
        self._dirty = True
        if previous and previous != client:
            self.broadcast("notice", {"level": "warn", "text": "操作权已转到另一个页面", "target": previous})

    def require_controller(self, request):
        client = request.headers.get("x-rp-client", "")
        if not client or client != self.controller:
            raise HTTPException(409, "本页面只能查看：另一个页面正在操作")
        return client


def sse(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(*, port=8090, mock=False):
    hub = Hub(mock)

    @asynccontextmanager
    async def lifespan(app):
        flusher = asyncio.create_task(hub.flusher())
        try:
            yield
        finally:
            await hub.runner.shutdown()
            await hub.devices.shutdown()
            await hub.jobs.shutdown()
            await hub.data.shutdown()
            flusher.cancel()

    app = FastAPI(title="RP1 遥操控制台", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub
    app.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")
    if POSE_IMAGES.is_dir():
        app.mount("/pose-images", StaticFiles(directory=POSE_IMAGES), name="pose-images")

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/events")
    async def events(request: Request, client: str):
        if not client or len(client) > 64:
            raise HTTPException(400, "bad client id")
        queue = hub.connect(client)
        hello = {"client": client, "boot": hub.boot, "mock": hub.runner.mock,
                 "modes": modes.public_modes(), "default_task": modes.default_task(),
                 "teleop_dir": str(modes.TELEOP_DIR)}

        async def stream():
            try:
                yield sse("hello", hello)
                yield sse("state", hub.state())
                while True:
                    try:
                        kind, data = await asyncio.wait_for(queue.get(), 15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if kind == "notice" and data.get("target") not in (None, client):
                        continue
                    yield sse(kind, data)
            finally:
                hub.disconnect(client, queue)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def body(request):
        try:
            data = await request.json()
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    @app.post("/api/control/claim")
    async def claim(request: Request):
        hub.claim(request.headers.get("x-rp-client", ""))
        return {"ok": True}

    @app.post("/api/teleop/start")
    async def start(request: Request):
        hub.require_controller(request)
        try:
            if hub.jobs.busy("device"):
                raise RuntimeError("设备管理任务仍在进行，请等待完成")
            # A PC Service start/stop/check holds the local ports and spawns an owned
            # process.  Letting teleop start concurrently would race that transition.
            # A merely stopped/unconfigured PC Service does not block the normal flow.
            if hub.jobs.busy("pc-service"):
                raise RuntimeError("PC Service 操作仍在进行，请等待完成")
            options = modes.LaunchOptions.parse(await body(request))
            if hub.runner.active:
                raise RuntimeError("遥操程序已在运行")
            # The DDS profile needs a fresh robot route; an older device check is refreshed locally.
            await hub.devices.refresh_route_if_stale(options.mode)
            prepared = hub.devices.prepare_environment(options.mode, dict(os.environ))
            # Re-check after the await: a PC Service job may have started meanwhile.
            if hub.jobs.busy("pc-service"):
                raise RuntimeError("PC Service 操作仍在进行，请等待完成")
            hub.runner.start(options, prepared_env=prepared)
        except (ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/teleop/stop")
    async def stop(request: Request):
        hub.require_controller(request)
        if not hub.runner.request_stop():
            raise HTTPException(400, "遥操程序没有在运行")
        return {"ok": True}

    @app.post("/api/teleop/key")
    async def key(request: Request):
        hub.require_controller(request)
        action = str((await body(request)).get("action", ""))
        if action not in KEYS:
            raise HTTPException(400, f"未知操作：{action}")
        try:
            hub.runner.send(action)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    def submit(group, kind, operation):
        try:
            ident = hub.jobs.start(group=group, kind=kind, operation=operation)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse({"ok": True, "task_id": ident}, status_code=202)

    def idle_teleop():
        if hub.runner.active:
            raise HTTPException(409, "请先按原流程结束遥操，再操作机器人程序")

    def data_available():
        if hub.jobs.busy("data") or hub.data.snapshot().get("busy"):
            raise HTTPException(409, "数据操作或回放仍在进行，请等待完成或停止回放")

    @app.post("/api/devices/check")
    async def device_check(request: Request):
        hub.require_controller(request)
        idle_teleop()
        payload = await body(request)
        mode = payload.get("mode", "pnlink")
        if not isinstance(mode, str) or mode not in modes.MODES_BY_ID:
            raise HTTPException(400, "请选择有效采集方式")
        return submit("device", "检查设备", lambda: hub.devices.check(mode))

    @app.post("/api/devices/robot/{action}")
    async def robot_action(action: str, request: Request):
        hub.require_controller(request)
        idle_teleop()
        payload = await body(request)
        if payload.get("confirmed") is not True:
            raise HTTPException(400, "请先确认机器人操作及现场安全条件")
        # Starting/stopping the robot programs must not interleave with motor or
        # inference control.  Those controls themselves still ignore "device" busy.
        if (hub.jobs.busy("robot-control") or hub.jobs.busy("robot-stop")
                or hub.jobs.busy("robot-disable")):
            raise HTTPException(409, "机器人电机或推理操作仍在进行，请等待完成")
        if action == "start":
            ego = payload.get("ego", False)
            if not isinstance(ego, bool):
                raise HTTPException(400, "EGO 选项必须为布尔值")
            password = payload.get("password") or None
            if password is not None and not isinstance(password, str):
                raise HTTPException(400, "机器人密码格式无效")
            # The password lives only in this closure; it is never stored in job records or logs.
            return submit("device", "启动机器人程序", lambda: hub.devices.robot_start(ego=ego, password=password))
        if action == "stop":
            return submit("device", "停止机器人程序", hub.devices.robot_stop)
        raise HTTPException(404, "未知设备操作")

    @app.post("/api/devices/control/{action}")
    async def robot_control(action: str, request: Request):
        hub.require_controller(request)
        spec = CONTROL_BY_ID.get(action)
        if spec is None:
            raise HTTPException(404, "未知机器人控制操作")
        payload = await body(request)
        if payload.get("confirmed") is not True:
            raise HTTPException(400, "请先确认机器人操作及现场安全条件")
        requested = payload.get("mode")
        if not isinstance(requested, str) or requested not in modes.MODES_BY_ID:
            raise HTTPException(400, "请选择有效采集方式")
        # An active teleop's mode is authoritative, so a page-supplied mode cannot
        # talk its way out of an active demo.  With no teleop running, safety
        # actions trust the page's current mode: stale check state must not block
        # stop/disable.  Normal actions still require a completed real check below.
        run = hub.runner.snapshot()
        active = run.get("status") in ("starting", "running", "stopping")
        options = run.get("options") if active else None
        actual = (options or {}).get("mode") if isinstance(options, dict) else None
        effective = actual or requested
        if not isinstance(effective, str) or effective not in modes.MODES_BY_ID:
            raise HTTPException(409, "当前运行模式未知，请刷新后重试")
        if modes.MODES_BY_ID[effective].demo:
            raise HTTPException(409, "演示模式禁止真实机器人操作")
        # The running teleop publishes hand targets on the same /dexhand_<side>/cmd
        # topic; two publishers would overwrite each other.
        if action in WAVE_ACTIONS and active:
            raise HTTPException(409, "遥操运行中不能做手部测试：请先结束遥操")
        if spec.group == NORMAL_GROUP:
            normal_mode = actual if actual is not None else hub.devices.last_mode()
            if normal_mode in modes.MODES_BY_ID and modes.MODES_BY_ID[normal_mode].demo:
                raise HTTPException(409, "演示模式禁止真实机器人操作；请按真实采集方式重新检查设备")
            if normal_mode is not None and requested != normal_mode:
                raise HTTPException(
                    409, f"页面选择与当前模式（{modes.MODES_BY_ID[normal_mode].label}）不一致，请刷新后重试")
            if not hub.devices.control_ready():
                raise HTTPException(409, "请先执行设备检查，再操作机器人电机与推理")
            if hub.jobs.busy("device"):
                raise HTTPException(409, "机器人程序启停仍在进行，请等待完成")
            if hub.jobs.busy("robot-stop") or hub.jobs.busy("robot-disable"):
                raise HTTPException(409, "停止推理或失能仍在进行，请等待完成")
        if hub.jobs.busy(spec.group):
            raise HTTPException(409, "上一项操作仍在进行，请等待完成")
        return submit(spec.group, spec.label, lambda: hub.devices.control(action, effective))

    @app.post("/api/devices/pc-service/{action}")
    async def pc_service(action: str, request: Request):
        hub.require_controller(request)
        if action not in ("check", "start", "stop"):
            raise HTTPException(404, "未知 PC Service 操作")
        payload = await body(request)
        # PC Service belongs to the PICO-controller preparation only.  The browser
        # may not supply an executable, path or environment; those come solely
        # from the local service configuration.
        if payload.get("mode") != "pico_controller":
            raise HTTPException(400, "PC Service 只用于 PICO 手柄采集方式")
        if action in ("start", "stop"):
            if payload.get("confirmed") is not True:
                raise HTTPException(400, "请先确认 PC Service 操作及现场安全条件")
            if hub.runner.active:
                raise HTTPException(409, "遥操运行中不能启动或停止 PC Service")
        labels = {"check": "检查 PC Service", "start": "启动 PC Service",
                  "stop": "停止 PC Service"}
        operation = {"check": hub.devices.pc_check, "start": hub.devices.pc_start,
                     "stop": hub.devices.pc_stop}[action]
        return submit("pc-service", labels[action], operation)

    @app.post("/api/devices/recovery/preview")
    async def recovery_preview(request: Request):
        client = hub.require_controller(request)
        idle_teleop()
        return submit("device", "检查遗留录制", lambda: hub.devices.recovery_preview(client))

    @app.post("/api/devices/recovery/confirm")
    async def recovery_confirm(request: Request):
        client = hub.require_controller(request)
        idle_teleop()
        payload = await body(request)
        token = payload.get("token")
        if not isinstance(token, str):
            raise HTTPException(400, "缺少确认凭证")
        return submit("device", "停止遗留录制", lambda: hub.devices.recovery_stop(client, token))

    @app.post("/api/data/refresh")
    async def data_refresh(request: Request):
        hub.require_controller(request)
        payload = await body(request)
        location = payload.get("location", "local")
        if location not in ("local", "remote"):
            raise HTTPException(400, "请选择本机或机器人")
        # After a download/delete the page refreshes the list itself.  Mark it so the
        # result history can keep the user's actual operation as the newest entry.
        auto = payload.get("auto") is True
        label = ("自动刷新" if auto else "刷新") + ("机器人录制列表" if location == "remote" else "本机录制列表")
        return submit("listing-" + location, label, lambda: hub.data.refresh(location))

    @app.post("/api/data/download")
    async def data_download(request: Request):
        hub.require_controller(request)
        data_available()
        payload = await body(request)
        name = checked_name(payload)
        return submit("data", "下载录制", lambda: hub.data.download(name))

    def checked_name(payload):
        import re
        name = payload.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) or name in (".", ".."):
            raise HTTPException(400, "录制编号无效")
        return name

    @app.post("/api/data/delete/preview")
    async def deletion_preview(request: Request):
        client = hub.require_controller(request)
        data_available()
        payload = await body(request)
        name = checked_name(payload)
        location, cache_only = payload.get("location"), payload.get("cache_only", False)
        if location not in ("local", "remote") or not isinstance(cache_only, bool) or (location == "remote" and cache_only):
            raise HTTPException(400, "删除范围无效")
        kind = "预览清理缓存范围" if cache_only else "预览删除范围"
        return submit("data", kind, lambda: hub.data.delete_preview(client, location, name, cache_only))

    @app.post("/api/data/delete/confirm")
    async def deletion_confirm(request: Request):
        client = hub.require_controller(request)
        data_available()
        payload = await body(request)
        token = payload.get("token")
        if not isinstance(token, str):
            raise HTTPException(400, "缺少确认凭证")
        return submit("data", hub.data.deletion_kind(token), lambda: hub.data.delete_confirm(client, token))

    @app.post("/api/data/replay/start")
    async def replay_start(request: Request):
        hub.require_controller(request)
        data_available()
        name = checked_name(await body(request))
        return submit("data", "准备回放", lambda: hub.data.replay_start(name))

    @app.post("/api/data/replay/stop")
    async def replay_stop(request: Request):
        hub.require_controller(request)
        # Stop remains available while the replay-start job is waiting for readiness.
        return submit("replay-stop", "停止回放", hub.data.replay_stop)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    return LocalOnly(app, port)
