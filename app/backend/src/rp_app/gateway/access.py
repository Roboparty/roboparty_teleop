"""B1 access control: local-only peer guard (HTTP + WS) and the operator-lease dependency."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from ..contracts import ErrorDetail
from ..hub.state_hub import StateHub

LOCAL_CLIENTS = frozenset({"127.0.0.1", "::1", "testclient", ""})


class LocalOnlyMiddleware:
    """Reject non-local peers unless LAN access is enabled.

    A pure ASGI middleware so WebSocket scopes are covered too; `@app.middleware("http")`
    passes WebSocket handshakes straight through.
    """

    def __init__(self, app: ASGIApp, *, allow_lan: bool) -> None:
        self.app = app
        self.allow_lan = allow_lan

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.allow_lan or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if (client[0] if client else "") in LOCAL_CLIENTS:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await WebSocketClose(code=1008)(scope, receive, send)
        else:
            response = PlainTextResponse("仅允许本机访问; 如需局域网查看请显式启用 --allow-lan", status_code=403)
            await response(scope, receive, send)


class AccessDenied(Exception):
    """Request-level rejection rendered as a flat `ErrorDetail` body."""

    def __init__(self, status_code: int, detail: ErrorDetail) -> None:
        super().__init__(detail.problem)
        self.status_code = status_code
        self.detail = detail


async def access_denied_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AccessDenied)
    return JSONResponse(status_code=exc.status_code, content=exc.detail.model_dump())


def client_id_header(
    x_rp_client_id: Annotated[str | None, Header(alias="X-RP-Client-Id")] = None,
) -> str:
    return (x_rp_client_id or "").strip()


ClientId = Annotated[str, Depends(client_id_header)]


def require_client_id(client_id: ClientId) -> str:
    if not client_id:
        raise AccessDenied(
            400,
            ErrorDetail(
                code="MISSING_CLIENT_ID",
                object="客户端标识",
                problem="缺少 X-RP-Client-Id 请求头.",
                next_step="请刷新页面后重试.",
            ),
        )
    return client_id


def operator_dependency(hub: StateHub) -> Callable[[str], str]:
    """Build a dependency that admits only the current operator-lease holder."""

    def require_operator(client_id: ClientId) -> str:
        if not hub.is_operator(client_id):
            raise AccessDenied(
                403,
                ErrorDetail(
                    code="NOT_OPERATOR",
                    object="操作端",
                    problem="当前页面为只读模式, 另一个浏览器窗口正持有操作权.",
                    next_step="如需在此窗口控制, 请先点击「接管操作」.",
                ),
            )
        return client_id

    return require_operator
