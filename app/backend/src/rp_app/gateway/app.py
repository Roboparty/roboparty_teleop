"""B1 FastAPI Gateway: login, REST endpoints, WebSocket stream, operator lease, preview proxy, static SPA."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import re
from typing import Annotated, Any
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .. import __version__
from ..auth import AUTH_CLOSE_CODE, AuthError, AuthSession
from ..config import AppConfig, load_config
from ..contracts import (
    AccountView,
    AdminSessionList,
    AppSnapshot,
    CommandReceipt,
    CommandRequest,
    ConfirmRequiredResponse,
    ErrorDetail,
    KickRequest,
    KickResponse,
    LoginRequest,
    OperatorView,
    SessionView,
    TaskCreateRequest,
    TaskDetailView,
    TaskListView,
    TaskReportRetryView,
    TaskSyncResultView,
)
from ..workflow import WorkflowError
from .cookies import SessionCookies
from .access import (
    AccessDenied,
    ClientId,
    LocalOnlyMiddleware,
    access_denied_handler,
    active_session_dependency,
    local_admin_dependency,
    operator_dependency,
    require_client_id,
    session_dependency,
)
from ..hub.state_hub import close_message
from .data_routes import build_data_router, build_replay_router, data_error_handler
from .duplex import run_until_first_exits
from ..library.errors import DataError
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
    if cfg.allow_lan and not cfg.mock_mode and (not cfg.admin_password.strip() or cfg.admin_password == AppConfig.admin_password):
        raise ValueError("启用局域网访问前请通过 RP_APP_ADMIN_PASSWORD 设置非默认的管理员密码")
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
    app.add_exception_handler(AuthError, access_denied_handler)
    # Closure-bound dependencies: string annotations cannot see locals, so they are used as default values.
    session_cookies = SessionCookies(rt.store.db_path)
    session_fn = session_dependency(rt.auth, session_cookies)
    active_fn = active_session_dependency(rt.auth, session_fn)
    require_session = Depends(session_fn)
    require_active = Depends(active_fn)
    require_operator = Depends(operator_dependency(rt.hub, active_fn))
    require_admin = Depends(local_admin_dependency(lambda: rt.admin_token))
    protected = [require_session]
    unauthorized = {401: {"model": ErrorDetail}}
    not_operator = {**unauthorized, 403: {"model": ErrorDetail}}
    app.add_exception_handler(DataError, data_error_handler)
    # -- Health & state ---------------------------------------------------------

    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "mock_mode": cfg.mock_mode, "rev": rt.hub.rev}

    @app.get("/api/v1/state", response_model=AppSnapshot, dependencies=protected, responses=unauthorized)
    async def get_state() -> AppSnapshot:
        return rt.hub.snapshot()

    # -- Login session (auth.md §4.2) --------------------------------------------

    @app.post(
        "/api/v1/auth/login",
        response_model=SessionView,
        responses={401: {"model": ErrorDetail}, 500: {"model": ErrorDetail}, 503: {"model": ErrorDetail}},
    )
    async def login(payload: LoginRequest, request: Request, response: Response) -> SessionView:
        result = await rt.auth.login(
            payload.username,
            payload.password,
            client_ip=request.client.host if request.client else "",
            user_agent=request.headers.get("user-agent"),
            current_token=session_cookies.token(request.cookies),
        )
        session_cookies.set(response, result.token, result.max_age_s)
        return result.view

    @app.post("/api/v1/auth/logout", status_code=204, response_class=Response)
    async def logout(request: Request) -> Response:
        rt.auth.logout(session_cookies.token(request.cookies))
        response = Response(status_code=204)
        session_cookies.clear(response)
        return response

    @app.get("/api/v1/auth/session", response_model=SessionView, responses=unauthorized)
    async def get_session(session: AuthSession = require_session) -> SessionView:
        return rt.auth.view(session)

    @app.post("/api/v1/auth/occupy", response_model=SessionView, responses={**unauthorized, 409: {"model": ErrorDetail}})
    async def occupy(client_id: ClientId, session: AuthSession = require_session) -> SessionView:
        return rt.auth.occupy(session, client_id or None)

    # -- Server-side kick: loopback + admin token only (auth.md §5.2) ------------

    @app.get("/api/v1/admin/auth/sessions", response_model=AdminSessionList, dependencies=[require_admin], responses={403: {"model": ErrorDetail}})
    async def admin_list_sessions() -> AdminSessionList:
        return rt.auth.list_sessions()

    @app.post(
        "/api/v1/admin/auth/kick",
        response_model=KickResponse,
        dependencies=[require_admin],
        responses={403: {"model": ErrorDetail}, 404: {"model": ErrorDetail}},
    )
    async def admin_kick(payload: KickRequest) -> KickResponse:
        if payload.session_id:
            return rt.auth.kick_session(payload.session_id)
        assert payload.account is not None
        return rt.auth.kick_account(payload.account, payload.scope)

    # -- Operator lease ---------------------------------------------------------

    @app.post(
        "/api/v1/operator/claim",
        response_model=OperatorView,
        responses={400: {"model": ErrorDetail}, **not_operator},
    )
    async def claim_operator(
        client_id: Annotated[str, Depends(require_client_id)],
        _session: AuthSession = require_active,
    ) -> OperatorView:
        return rt.hub.claim_operator(client_id)

    @app.post("/api/v1/operator/release", response_model=OperatorView, dependencies=protected, responses=unauthorized)
    async def release_operator(client_id: ClientId) -> OperatorView:
        return rt.hub.release_operator(client_id)

    # -- Account & tasks (B11, backend/docs/tasks.md §7.1) -------------------------

    def _error(status: int, code: str, obj: str, problem: str, next_step: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content=ErrorDetail(code=code, object=obj, problem=problem, next_step=next_step).model_dump(),
        )

    not_found = {404: {"model": ErrorDetail}}

    # Task routes need a login like every other /api/v1 route (auth.md §4); writes also need the operator lease.
    @app.get("/api/v1/me", response_model=AccountView, dependencies=protected, responses=unauthorized)
    async def get_me() -> AccountView:
        return rt.tasks.session.view()

    @app.get("/api/v1/tasks/mine", response_model=TaskListView, dependencies=protected, responses=unauthorized)
    async def list_my_tasks() -> TaskListView:
        return rt.tasks.list_view()

    @app.post("/api/v1/tasks/sync", response_model=TaskSyncResultView, dependencies=protected, responses=unauthorized)
    async def sync_tasks() -> TaskSyncResultView:
        # Read-only windows may sync too: it only refreshes the mirror, never business data.
        return await rt.tasks.request_sync()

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

    @app.get("/api/v1/tasks/{task_id}", response_model=TaskDetailView, dependencies=protected, responses={**unauthorized, **not_found})
    async def get_task(task_id: str, client_id: ClientId):
        detail = rt.tasks.detail_view(task_id, is_operator=rt.hub.is_operator_view(client_id))
        if detail is None:
            return _error(404, "TASK_NOT_FOUND", "任务", "该任务不存在或不属于当前账号.", "请回到任务列表重新选择.")
        return detail

    @app.get("/api/v1/tasks", dependencies=protected, responses=unauthorized)
    async def list_tasks() -> list[dict[str, Any]]:
        """Legacy shape kept for compatibility: selectable tasks as `{id, name, target, done}`."""
        return [
            {"id": o.id, "name": o.name, "target": o.target, "done": o.done}
            for o in rt.tasks.capture_options()
        ]

    @app.post("/api/v1/tasks", responses={**not_operator, 409: {"model": ErrorDetail}})
    async def upsert_task(payload: TaskCreateRequest, _operator: str = require_operator):
        upsert = getattr(rt.platform, "upsert_fixture_task", None)
        if getattr(rt.platform, "kind", "") != "mock" or not callable(upsert):
            return _error(
                409, "TASKS_MANAGED_BY_PLATFORM", "任务", "任务由任务平台统一分配, 本机不能新增.",
                "请联系采集负责人在任务平台分配任务.",
            )
        upsert(payload.id, payload.name, payload.target, payload.base_done)
        await rt.tasks.sync.start_now()
        rt.hub.publish_state_change("capture")
        return {"ok": True, "id": payload.id}

    # -- Commands ---------------------------------------------------------------

    @app.post(
        "/api/v1/commands/{command_name}",
        response_model=CommandReceipt,
        responses={**not_operator, 409: {"model": ConfirmRequiredResponse | ErrorDetail}},
    )
    async def run_command(command_name: str, payload: CommandRequest, operator: str = require_operator):
        command_id = (payload.command_id or "").strip() or uuid.uuid4().hex
        return await rt.commands.run(operator, command_id, command_name, payload)

    # -- Data module (recordings, QC, jobs, cleanup, export, replay proxy) ------

    # Data module: reads need a login like every other /api/v1 route, writes the operator lease of an active
    # session; the replay proxy serves a same-origin iframe, so the session cookie rides along.
    app.include_router(build_data_router(rt.data, rt.hub, require_operator), dependencies=protected)
    app.include_router(build_replay_router(rt.data), dependencies=protected)

    # -- WebSocket state stream -------------------------------------------------

    @app.websocket("/api/v1/stream")
    async def stream_ws(
        websocket: WebSocket,
        client_id: str = Query(default=""),
        since: int | None = Query(default=None),
    ) -> None:
        cid = client_id.strip() or f"ws_{uuid.uuid4().hex[:8]}"
        session = await _authorize_ws(websocket)
        if session is None:
            return
        rt.auth.attach(session, cid)
        queue, initial = rt.hub.subscribe(cid, since=since)
        initial.append(rt.auth.session_message(session))

        async def push_updates() -> None:
            while True:
                msg = await queue.get()
                close = close_message(msg)
                if close is not None:
                    await websocket.close(code=close[0], reason=close[1])
                    return
                await websocket.send_json(msg)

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
            rt.auth.detach(session, cid)

    async def _authorize_ws(websocket: WebSocket) -> AuthSession | None:
        """Resolve the handshake cookie; refuse with close code 4401 + reason code when there is no valid session.

        The socket is accepted before closing so browsers actually see 4401 and the reason (a close sent before
        accept turns into an HTTP 403 handshake failure, which surfaces to scripts only as 1006).
        """
        try:
            session = rt.auth.resolve(session_cookies.token(websocket.cookies))
        except AuthError as exc:
            await websocket.accept()
            await websocket.close(code=AUTH_CLOSE_CODE, reason=exc.detail.code)
            return None
        await websocket.accept()
        return session

    # -- Calibration pose illustrations ----------------------------------------

    @app.get("/api/v1/pose-assets/{filename}", include_in_schema=False, dependencies=protected)
    async def pose_asset(filename: str) -> Response:
        target = _resolve_within(cfg.pose_assets_dir, filename) if POSE_NAME_RE.match(filename) else None
        if target is None or not target.is_file():
            raise HTTPException(status_code=404, detail="Pose image not found")
        return FileResponse(target, media_type="image/webp")

    # -- Preview reverse proxy (/preview/*) -------------------------------------

    @app.api_route("/preview", methods=PROXY_METHODS, include_in_schema=False, dependencies=protected)
    @app.api_route("/preview/{subpath:path}", methods=PROXY_METHODS, include_in_schema=False, dependencies=protected)
    async def preview_http(request: Request, subpath: str = "") -> Response:
        return await proxy_http_preview(request, rt.active_preview_url(), subpath)

    @app.websocket("/preview")
    @app.websocket("/preview/{subpath:path}")
    async def preview_ws(websocket: WebSocket, subpath: str = "") -> None:
        try:
            rt.auth.resolve(session_cookies.token(websocket.cookies))
        except AuthError as exc:
            await websocket.accept()
            await websocket.close(code=AUTH_CLOSE_CODE, reason=exc.detail.code)
            return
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
