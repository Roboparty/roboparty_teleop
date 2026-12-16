"""B1 FastAPI Gateway: REST endpoints, WebSocket stream, operator lease, preview proxy, static SPA."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import re
from typing import Annotated, Any
import uuid

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse

from .. import __version__
from ..config import AppConfig, load_config
from ..contracts import (
    AppSnapshot,
    CommandReceipt,
    CommandRequest,
    ConfirmRequiredResponse,
    ErrorDetail,
    OperatorView,
    TaskCreateRequest,
)
from .access import (
    AccessDenied,
    ClientId,
    LocalOnlyMiddleware,
    access_denied_handler,
    operator_dependency,
    require_client_id,
)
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
    app.add_exception_handler(DataError, data_error_handler)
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

    # -- Tasks ------------------------------------------------------------------

    @app.get("/api/v1/tasks")
    async def list_tasks() -> list[dict[str, Any]]:
        return rt.store.list_tasks()

    @app.post("/api/v1/tasks", responses=not_operator)
    async def upsert_task(payload: TaskCreateRequest, _operator: str = require_operator) -> dict[str, Any]:
        rt.store.upsert_task(payload.id, payload.name, payload.target, payload.base_done)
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

    app.include_router(build_data_router(rt.data, rt.hub, require_operator))
    app.include_router(build_replay_router(rt.data))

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
