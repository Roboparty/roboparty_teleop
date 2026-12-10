"""B1 FastAPI Gateway: REST endpoints, WebSocket stream, operator lease, preview proxy, static SPA."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
import logging
from pathlib import Path
import re
from typing import Any
import uuid

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from ..config import AppConfig, load_config
from ..contracts import (
    AppSnapshot,
    CommandReceipt,
    CommandRequest,
    ConfirmRequiredResponse,
    ErrorDetail,
    OperatorView,
)
from ..hub.state_hub import StateHub
from ..readiness.service import ReadinessService
from ..robotlink.service import BaseRobotLinkService, MockRobotLinkService, RobotLinkService
from ..store.database import AppStore
from ..teleop.pico_service import BasePicoPcServiceManager, MockPicoPcServiceManager, PicoPcServiceManager
from ..teleop.preview import BaseStandbyPreviewService, MockStandbyPreviewService, StandbyPreviewService
from ..teleop.service import BaseTeleopService, MockTeleopService, TeleopService
from ..workflow.engine import CaptureWorkflowEngine, ConfirmRequiredError, WorkflowError
from .proxy import proxy_http_preview, proxy_ws_preview


POSE_NAME_RE = re.compile(r"^[a-z0-9_]+\.webp$")
LOCAL_CLIENTS = frozenset({"127.0.0.1", "::1", "testclient", ""})
PICO_SERVICE_POLL_S = 5.0
logger = logging.getLogger(__name__)


class TaskCreateRequest(BaseModel):
    id: str
    name: str
    target: int
    base_done: int = 0


class AppRuntime:
    """Wires B2, B3, B4, B5, B6, and B10 into a cohesive single-process runtime."""

    def __init__(self, config: AppConfig, *, fast_mock: bool = False) -> None:
        self.config = config
        self.store = AppStore(config.data_dir / "app.db", seed_demo_tasks=config.mock_mode)
        self.readiness = ReadinessService(self.store, ack_ttl_s=config.ack_ttl_s)
        self._receipts: OrderedDict[tuple[str, str], CommandReceipt | JSONResponse] = OrderedDict()
        self._inflight: dict[tuple[str, str], asyncio.Task[CommandReceipt | JSONResponse]] = {}
        self._pico_monitor: asyncio.Task[None] | None = None
        self._standby_preview_task: asyncio.Task[None] | None = None

        # Late-bound callbacks so B3/B4 can forward events into B6 once constructed.
        self.workflow: CaptureWorkflowEngine | None = None
        self.hub = StateHub(self._build_snapshot)

        if config.mock_mode:
            self.teleop: BaseTeleopService = MockTeleopService(self._on_teleop_event, fast=fast_mock)
            self.robot: BaseRobotLinkService = MockRobotLinkService(config, self._on_robot_status, fast=fast_mock)
            self.pico_service: BasePicoPcServiceManager = MockPicoPcServiceManager(config.pico_service_dir)
            self.standby_preview: BaseStandbyPreviewService = MockStandbyPreviewService(self.hub.mark_dirty)
        else:
            self.teleop = TeleopService(config, self._on_teleop_event)
            self.robot = RobotLinkService(config, self._on_robot_status)
            self.pico_service = PicoPcServiceManager(
                config.pico_service_dir,
                config.data_dir / "logs",
                robot_host=config.robot.host,
                preferred_ip=config.pico_pc_server_ip,
            )
            self.standby_preview = StandbyPreviewService(config, on_change=self.hub.mark_dirty)

        self.workflow = CaptureWorkflowEngine(
            config=config,
            store=self.store,
            readiness=self.readiness,
            teleop=self.teleop,
            robot=self.robot,
            pico_service=self.pico_service,
            standby_preview=self.standby_preview,
            on_change=self.hub.mark_dirty,
            get_rev=lambda: self.hub.rev,
        )

    def active_preview_url(self) -> str | None:
        if self.teleop.status == "running" and self.teleop.facts.preview_url:
            return self.teleop.facts.preview_url
        return self.standby_preview.preview_url

    def _build_snapshot(self, rev: int, operator: OperatorView) -> AppSnapshot:
        assert self.workflow is not None
        return self.workflow.build_snapshot(rev, operator)

    def _on_teleop_event(self, kind: str, data: dict[str, Any]) -> None:
        if self.workflow is not None:
            self.workflow.on_teleop_event(kind, data)
            if kind == "teleop_control":
                self.hub.publish_event("control_event", data)

    def _on_robot_status(self, fact: Any) -> None:
        if self.workflow is not None:
            self.workflow.on_robot_status(fact)

    async def start(self) -> None:
        self.hub.start()
        await self.robot.start()
        await self.robot.refresh_disk()
        try:
            await self.robot.check_board_services()
        except Exception:
            pass
        try:
            await self.pico_service.check()
        except Exception:
            pass
        self.hub.publish_state_change("capture")
        self._standby_preview_task = asyncio.create_task(self.standby_preview.start(), name="rp-standby-preview")
        self._pico_monitor = asyncio.create_task(self._monitor_pico_service(), name="rp-pico-service-monitor")

    async def _monitor_pico_service(self) -> None:
        while True:
            await asyncio.sleep(PICO_SERVICE_POLL_S)
            if self.teleop.device != "pico" or self.pico_service.current_fact().state != "running":
                continue
            try:
                await self.pico_service.check()
            except OSError:
                continue
            self.hub.mark_dirty()

    async def stop(self) -> None:
        if self._pico_monitor is not None:
            self._pico_monitor.cancel()
            with suppress(asyncio.CancelledError):
                await self._pico_monitor
            self._pico_monitor = None
        if self._standby_preview_task is not None:
            self._standby_preview_task.cancel()
            try:
                await self._standby_preview_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("待机 3D 预览后台任务异常退出")
            self._standby_preview_task = None
        if self._inflight:
            await asyncio.gather(*self._inflight.values(), return_exceptions=True)
        if self.workflow is not None:
            self.workflow.shutdown_timers()
        try:
            await self.standby_preview.stop()
        finally:
            try:
                await self.teleop.shutdown()
            finally:
                try:
                    await self.robot.stop()
                finally:
                    try:
                        await self.hub.stop()
                    finally:
                        self.store.close()

    async def run_command(
        self, client_id: str, command_id: str, command: str, payload: CommandRequest,
    ) -> CommandReceipt | JSONResponse:
        key = (client_id, command_id)
        if cached := self._receipts.get(key):
            return cached
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._execute_command(key, command, payload))
            self._inflight[key] = task
        # Disconnecting one caller must not cancel a command already sent to hardware.
        return await asyncio.shield(task)

    async def _execute_command(
        self, key: tuple[str, str], command: str, payload: CommandRequest,
    ) -> CommandReceipt | JSONResponse:
        assert self.workflow is not None
        try:
            data = await self.workflow.execute_command(
                command, payload.args, confirm_token=payload.confirm_token, who=payload.who,
            )
        except ConfirmRequiredError as exc:
            body = ConfirmRequiredResponse(confirm=exc.prompt)
            return JSONResponse(status_code=409, content=body.model_dump())
        except WorkflowError as exc:
            response = _error_response(exc.status_code, exc.detail)
        else:
            error = None
            status = "confirmed"
            if command == "wrap_up":
                problems = [
                    f"{label}失败: {data[field]}"
                    for field, label in (("stop_error", "停止并保存"), ("restore_error", "复原"))
                    if data.get(field)
                ]
                if problems:
                    status = "failed"
                    error = ErrorDetail(
                        code="WRAP_UP_FAILED", object="一键收尾", problem="；".join(problems),
                        next_step="请核对板端录制和遥操状态, 再单独处理失败的步骤.",
                    )
            elif command in ("board_services_start", "board_services_stop"):
                result = data.get("status")
                if result in ("failed", "unknown"):
                    status = result
                    error = ErrorDetail(
                        code="BOARD_SERVICES_UNKNOWN" if result == "unknown" else "BOARD_SERVICES_FAILED",
                        object="启动板端服务" if command == "board_services_start" else "停止板端服务",
                        problem=data["message"],
                        next_step="请先点击重新检查, 再决定后续操作." if result == "unknown" else "",
                    )
            elif command == "pico_service_start":
                if data.get("status") == "failed":
                    status = "failed"
                    if data.get("teleop_retried"):
                        error = ErrorDetail(
                            code="TELEOP_START_FAILED", object="PICO 遥操", problem=data["message"],
                            next_step="请检查遥操进程日志后重新选择 PICO.",
                        )
                    else:
                        error = ErrorDetail(
                            code="PICO_SERVICE_NOT_INSTALLED" if data.get("state") == "not_installed" else "PICO_SERVICE_FAILED",
                            object="PICO PC Service",
                            problem=data["message"],
                            next_step="请按 README 安装或检查 XRoboToolkit PC Service 后重试.",
                        )
            snap = self.hub.publish_state_change("capture")
            receipt = CommandReceipt(
                command_id=key[1], command=command, status=status,
                rev=snap.rev, data=data, error=error,
            )
            self.hub.publish_event("command_receipt", receipt.model_dump())
            response = receipt
        finally:
            self._inflight.pop(key, None)
        self._receipts[key] = response
        while len(self._receipts) > 512:
            self._receipts.popitem(last=False)
        return response


def _error_response(status_code: int, detail: ErrorDetail) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=detail.model_dump())


def create_app(
    config: AppConfig | None = None,
    *,
    runtime: AppRuntime | None = None,
    fast_mock: bool = False,
) -> FastAPI:
    cfg = config or load_config()
    rt = runtime or AppRuntime(cfg, fast_mock=fast_mock)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await rt.start()
        try:
            yield
        finally:
            await rt.stop()

    app = FastAPI(
        title="RoboParty Capture App API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.runtime = rt

    @app.middleware("http")
    async def local_guard(request: Request, call_next):
        if not cfg.allow_lan:
            peer = request.client.host if request.client else ""
            if peer not in LOCAL_CLIENTS:
                return PlainTextResponse("仅允许本机访问; 如需局域网查看请显式启用 --allow-lan", status_code=403)
        return await call_next(request)

    # -- Health & state ---------------------------------------------------------

    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "mock_mode": cfg.mock_mode, "rev": rt.hub.rev}

    @app.get("/api/v1/state", response_model=AppSnapshot)
    async def get_state() -> AppSnapshot:
        return rt.hub.snapshot()

    # -- Operator lease ---------------------------------------------------------

    @app.post("/api/v1/operator/claim", response_model=OperatorView)
    async def claim_operator(
        x_rp_client_id: str | None = Header(default=None, alias="X-RP-Client-Id"),
    ) -> OperatorView:
        client_id = (x_rp_client_id or "").strip()
        if not client_id:
            raise HTTPException(
                status_code=400,
                detail=ErrorDetail(
                    code="MISSING_CLIENT_ID",
                    object="客户端标识",
                    problem="缺少 X-RP-Client-Id 请求头.",
                    next_step="请刷新页面后重试.",
                ).model_dump(),
            )
        return rt.hub.claim_operator(client_id)

    @app.post("/api/v1/operator/release", response_model=OperatorView)
    async def release_operator(
        x_rp_client_id: str | None = Header(default=None, alias="X-RP-Client-Id"),
    ) -> OperatorView:
        client_id = (x_rp_client_id or "").strip()
        return rt.hub.release_operator(client_id)

    # -- Tasks ------------------------------------------------------------------

    @app.get("/api/v1/tasks")
    async def list_tasks() -> list[dict[str, Any]]:
        return rt.store.list_tasks()

    @app.post("/api/v1/tasks")
    async def upsert_task(
        payload: TaskCreateRequest,
        x_rp_client_id: str | None = Header(default=None, alias="X-RP-Client-Id"),
    ) -> dict[str, Any]:
        if not rt.hub.is_operator(x_rp_client_id):
            return _error_response(
                403,
                ErrorDetail(
                    code="NOT_OPERATOR",
                    object="操作端",
                    problem="当前浏览器为只读观看模式, 不能修改任务列表.",
                    next_step="点击顶部「接管操作」后重试.",
                ),
            )
        rt.store.upsert_task(payload.id, payload.name, payload.target, payload.base_done)
        rt.hub.publish_state_change("capture")
        return {"ok": True, "id": payload.id}

    # -- Commands ---------------------------------------------------------------

    @app.post(
        "/api/v1/commands/{command_name}",
        response_model=CommandReceipt,
        responses={
            403: {"model": ErrorDetail},
            409: {"model": ConfirmRequiredResponse | ErrorDetail},
        },
    )
    async def run_command(
        command_name: str,
        payload: CommandRequest,
        x_rp_client_id: str | None = Header(default=None, alias="X-RP-Client-Id"),
    ):
        if not rt.hub.is_operator(x_rp_client_id):
            return _error_response(
                403,
                ErrorDetail(
                    code="NOT_OPERATOR",
                    object="操作端",
                    problem="当前页面为只读模式, 另一个浏览器窗口正持有操作权.",
                    next_step="如需在此窗口控制, 请先点击「接管操作」.",
                ),
            )

        cmd_id = (payload.command_id or "").strip() or uuid.uuid4().hex
        return await rt.run_command(x_rp_client_id or "", cmd_id, command_name, payload)

    # -- WebSocket state stream -------------------------------------------------

    @app.websocket("/api/v1/stream")
    async def stream_ws(
        websocket: WebSocket,
        client_id: str = Query(default=""),
        since: int | None = Query(default=None),
    ) -> None:
        if not cfg.allow_lan:
            peer = websocket.client.host if websocket.client else ""
            if peer not in LOCAL_CLIENTS:
                await websocket.close(code=1008)
                return
        cid = client_id.strip() or f"ws_{uuid.uuid4().hex[:8]}"
        await websocket.accept()
        queue, initial = rt.hub.subscribe(cid, since=since)
        try:
            for msg in initial:
                await websocket.send_json(msg)

            async def _sender() -> None:
                while True:
                    msg = await queue.get()
                    await websocket.send_json(msg)

            async def _receiver() -> None:
                while True:
                    await websocket.receive_text()

            t_send = asyncio.create_task(_sender())
            t_recv = asyncio.create_task(_receiver())
            done, pending = await asyncio.wait({t_send, t_recv}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                task.exception()
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            rt.hub.unsubscribe(cid, queue)

    # -- Calibration pose illustrations ----------------------------------------

    @app.get("/api/v1/pose-assets/{filename}", include_in_schema=False)
    async def pose_asset(filename: str) -> Response:
        if not POSE_NAME_RE.match(filename):
            raise HTTPException(status_code=404, detail="Pose image not found")
        target = (cfg.pose_assets_dir / filename).resolve()
        try:
            target.relative_to(cfg.pose_assets_dir.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Pose image not found") from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Pose image not found")
        return FileResponse(target, media_type="image/webp")

    # -- Preview reverse proxy (/preview/*) -------------------------------------

    @app.api_route("/preview", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"], include_in_schema=False)
    @app.api_route("/preview/{subpath:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"], include_in_schema=False)
    async def preview_http(request: Request, subpath: str = "") -> Response:
        return await proxy_http_preview(request, rt.active_preview_url(), subpath)

    @app.websocket("/preview")
    @app.websocket("/preview/{subpath:path}")
    async def preview_ws(websocket: WebSocket, subpath: str = "") -> None:
        await proxy_ws_preview(websocket, rt.active_preview_url(), subpath)

    # -- Static frontend hosting (app/frontend/web/dist) ------------------------

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> Response:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        dist = cfg.web_dist_dir
        if not dist.is_dir():
            return PlainTextResponse(
                "前端尚未构建 (缺少 app/frontend/web/dist). 开发模式请运行 Vite Dev Server.",
                status_code=503,
            )
        candidate = (dist / full_path).resolve()
        try:
            candidate.relative_to(dist.resolve())
        except ValueError:
            candidate = dist / "index.html"
        if full_path and candidate.is_file():
            headers = {"Cache-Control": "no-cache"} if candidate.name == "index.html" else {}
            return FileResponse(candidate, headers=headers)
        index_html = dist / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
        return PlainTextResponse("缺少 dist/index.html", status_code=503)

    return app
