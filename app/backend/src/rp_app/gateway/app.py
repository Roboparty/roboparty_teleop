"""B1 FastAPI Gateway: REST endpoints, WebSocket stream, operator lease, preview proxy, static SPA."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import re
from typing import Annotated, Any
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .. import __version__
from ..config import AppConfig, load_config
from ..contracts import (
    AccountView,
    AppSnapshot,
    CommandReceipt,
    CommandRequest,
    ConfirmRequiredResponse,
    ErrorDetail,
    OperatorView,
    TaskCreateRequest,
    TaskDetailView,
    TaskListView,
    TaskReportRetryView,
    TaskSyncResultView,
)
from ..workflow import WorkflowError
from .access import (
    AccessDenied,
    ClientId,
    LocalOnlyMiddleware,
    access_denied_handler,
    operator_dependency,
    require_client_id,
)
from .duplex import run_until_first_exits
from .proxy import proxy_http_preview, proxy_ws_preview
from .runtime import AppRuntime

__all__ = ["AppRuntime", "create_app"]

POSE_NAME_RE = re.compile(r"^[a-z0-9_]+\.webp$")
PROXY_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]
NO_CACHE = {"Cache-Control": "no-cache"}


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

    app = FastAPI(title="RoboParty Capture App API", version=__version__, lifespan=lifespan)
    app.state.runtime = rt
    app.add_middleware(LocalOnlyMiddleware, allow_lan=cfg.allow_lan)
    app.add_exception_handler(AccessDenied, access_denied_handler)
    # Closure-bound dependency: string annotations cannot see locals, so it is used as a default value.
    require_operator = Depends(operator_dependency(rt.hub))
    not_operator = {403: {"model": ErrorDetail}}

    # -- Health & state ---------------------------------------------------------

    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "mock_mode": cfg.mock_mode, "rev": rt.hub.rev}

    @app.get("/api/v1/state", response_model=AppSnapshot)
    async def get_state() -> AppSnapshot:
        return rt.hub.snapshot()

    # -- Operator lease ---------------------------------------------------------

    @app.post("/api/v1/operator/claim", response_model=OperatorView, responses={400: {"model": ErrorDetail}})
    async def claim_operator(client_id: Annotated[str, Depends(require_client_id)]) -> OperatorView:
        return rt.hub.claim_operator(client_id)

    @app.post("/api/v1/operator/release", response_model=OperatorView)
    async def release_operator(client_id: ClientId) -> OperatorView:
        return rt.hub.release_operator(client_id)

    # -- Account & tasks (B11, backend/docs/tasks.md §7.1) -------------------------

    def _error(status: int, code: str, obj: str, problem: str, next_step: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content=ErrorDetail(code=code, object=obj, problem=problem, next_step=next_step).model_dump(),
        )

    not_found = {404: {"model": ErrorDetail}}

    @app.get("/api/v1/me", response_model=AccountView)
    async def get_me() -> AccountView:
        return rt.tasks.session.view()

    @app.get("/api/v1/tasks/mine", response_model=TaskListView)
    async def list_my_tasks() -> TaskListView:
        return rt.tasks.list_view()

    @app.post("/api/v1/tasks/sync", response_model=TaskSyncResultView)
    async def sync_tasks() -> TaskSyncResultView:
        # Read-only windows may sync too: it only refreshes the mirror, never business data.
        return rt.tasks.request_sync()

    @app.post(
        "/api/v1/tasks/reports/{report_id}/retry",
        response_model=TaskReportRetryView,
        responses={**not_operator, **not_found, 409: {"model": ErrorDetail}},
    )
    async def retry_task_report(
        report_id: str,
        _operator: str = require_operator,
        x_rp_command_id: Annotated[str | None, Header(alias="X-RP-Command-Id")] = None,
    ):
        try:
            result = await rt.tasks.retry_report(report_id, (x_rp_command_id or "").strip() or None)
        except WorkflowError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.detail.model_dump())
        rt.hub.publish_state_change("tasks")
        return result

    @app.get("/api/v1/tasks/{task_id}", response_model=TaskDetailView, responses=not_found)
    async def get_task(task_id: str, client_id: ClientId):
        detail = rt.tasks.detail_view(task_id, is_operator=rt.hub.is_operator_view(client_id))
        if detail is None:
            return _error(404, "TASK_NOT_FOUND", "任务", "该任务不存在或不属于当前账号.", "请回到任务列表重新选择.")
        return detail

    @app.get("/api/v1/tasks")
    async def list_tasks() -> list[dict[str, Any]]:
        """Legacy shape kept for compatibility: selectable tasks as `{id, name, target, done}`."""
        return [
            {"id": o.id, "name": o.name, "target": o.target, "done": o.done}
            for o in rt.tasks.capture_options()
        ]

    @app.post("/api/v1/tasks", responses={**not_operator, 409: {"model": ErrorDetail}})
    async def upsert_task(payload: TaskCreateRequest, _operator: str = require_operator):
        upsert = getattr(rt.platform, "upsert_fixture_task", None)
        if not callable(upsert):
            return _error(
                409, "TASKS_MANAGED_BY_PLATFORM", "任务", "任务由任务平台统一分配, 本机不能新增.",
                "请联系采集负责人在任务平台分配任务.",
            )
        upsert(payload.id, payload.name, payload.target, payload.base_done)
        await rt.tasks.sync.start_now()
        rt.hub.publish_state_change("capture")
        return {"ok": True, "id": payload.id}

    @app.post("/api/v1/auth/login", status_code=501, responses={501: {"model": ErrorDetail}})
    @app.post("/api/v1/auth/logout", status_code=501, responses={501: {"model": ErrorDetail}})
    async def auth_not_available():
        return _error(501, "NOT_AVAILABLE", "账号", "账号平台尚未接入.", "当前使用模拟账号, 无需登录.")

    # -- Commands ---------------------------------------------------------------

    @app.post(
        "/api/v1/commands/{command_name}",
        response_model=CommandReceipt,
        responses={**not_operator, 409: {"model": ConfirmRequiredResponse | ErrorDetail}},
    )
    async def run_command(command_name: str, payload: CommandRequest, operator: str = require_operator):
        command_id = (payload.command_id or "").strip() or uuid.uuid4().hex
        return await rt.commands.run(operator, command_id, command_name, payload)

    # -- WebSocket state stream -------------------------------------------------

    @app.websocket("/api/v1/stream")
    async def stream_ws(
        websocket: WebSocket,
        client_id: str = Query(default=""),
        since: int | None = Query(default=None),
    ) -> None:
        cid = client_id.strip() or f"ws_{uuid.uuid4().hex[:8]}"
        await websocket.accept()
        queue, initial = rt.hub.subscribe(cid, since=since)

        async def push_updates() -> None:
            while True:
                await websocket.send_json(await queue.get())

        async def drain_client() -> None:
            while True:
                await websocket.receive_text()

        try:
            for msg in initial:
                await websocket.send_json(msg)
            await run_until_first_exits(push_updates(), drain_client())
        except WebSocketDisconnect:
            pass
        finally:
            rt.hub.unsubscribe(cid, queue)

    # -- Calibration pose illustrations ----------------------------------------

    @app.get("/api/v1/pose-assets/{filename}", include_in_schema=False)
    async def pose_asset(filename: str) -> Response:
        target = _resolve_within(cfg.pose_assets_dir, filename) if POSE_NAME_RE.match(filename) else None
        if target is None or not target.is_file():
            raise HTTPException(status_code=404, detail="Pose image not found")
        return FileResponse(target, media_type="image/webp")

    # -- Preview reverse proxy (/preview/*) -------------------------------------

    @app.api_route("/preview", methods=PROXY_METHODS, include_in_schema=False)
    @app.api_route("/preview/{subpath:path}", methods=PROXY_METHODS, include_in_schema=False)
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
        asset = _resolve_within(dist, full_path) if full_path else None
        if asset is not None and asset.is_file():
            return FileResponse(asset, headers=NO_CACHE if asset.name == "index.html" else {})
        index_html = dist / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, headers=NO_CACHE)
        return PlainTextResponse("缺少 dist/index.html", status_code=503)

    return app


def _resolve_within(root: Path, relative: str) -> Path | None:
    """Resolve `relative` under `root`, rejecting anything that escapes it (`..`, symlinks)."""
    candidate = (root / relative).resolve()
    return candidate if candidate.is_relative_to(root.resolve()) else None
