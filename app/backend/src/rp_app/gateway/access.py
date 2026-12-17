"""B1 access control: local-only peer guard (HTTP + WS), login session, local admin and operator-lease dependencies."""

from __future__ import annotations

from collections.abc import Callable
import hmac
from typing import Annotated

from fastapi import Depends, Header, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from ..auth import AuthError, AuthService, AuthSession, watch_only
from ..contracts import ErrorDetail
from ..hub.state_hub import StateHub
from .cookies import SessionCookies

LOCAL_CLIENTS = frozenset({"127.0.0.1", "::1", "testclient", ""})
# The admin channel is stricter than the local-only guard: real loopback addresses only, LAN mode or not.
LOOPBACK_ADMIN_CLIENTS = frozenset({"127.0.0.1", "::1"})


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
    assert isinstance(exc, (AccessDenied, AuthError))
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


def session_dependency(auth: AuthService, cookies: SessionCookies) -> Callable[..., AuthSession]:
    """Build the dependency that admits only requests carrying a valid login-session cookie."""

    def require_session(request: Request, response: Response) -> AuthSession:
        token = cookies.token(request.cookies)
        session = auth.resolve(token)
        if cookies.name not in request.cookies:
            # Only a token validated by this database can migrate from the legacy cookie.
            assert token is not None
            cookies.set(response, token, auth.remaining_ttl_s(session))
        auth.touch(session)
        return session

    return require_session


def active_session_dependency(auth: AuthService, require_session: Callable[..., AuthSession]) -> Callable[..., AuthSession]:
    """Valid session that also holds its account seat (`watch` sessions get 403 ACCOUNT_WATCH_ONLY)."""

    def require_active(client_id: ClientId, session: AuthSession = Depends(require_session)) -> AuthSession:
        if not auth.is_active(session):
            raise watch_only(session.account)
        auth.bind_client(session, client_id)
        return session

    return require_active


def operator_dependency(hub: StateHub, require_active: Callable[..., AuthSession]) -> Callable[..., str]:
    """Build a dependency that admits only the operator-lease holder of an active session."""

    def require_operator(client_id: ClientId, _session: AuthSession = Depends(require_active)) -> str:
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


def local_admin_dependency(admin_token: Callable[[], str]) -> Callable[..., None]:
    """Admit only loopback peers presenting the local admin token (`<data_dir>/admin.token`)."""

    def require_local_admin(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        peer = request.client.host if request.client else ""
        scheme, _, presented = (authorization or "").partition(" ")
        expected = admin_token()
        token_ok = (
            scheme.lower() == "bearer"
            and bool(expected)
            and hmac.compare_digest(presented.strip().encode("utf-8"), expected.encode("utf-8"))
        )
        if peer not in LOOPBACK_ADMIN_CLIENTS or not token_ok:
            raise AccessDenied(
                403,
                ErrorDetail(
                    code="ADMIN_LOCAL_ONLY",
                    object="管理接口",
                    problem="仅允许服务端本机调用并需携带有效管理令牌.",
                    next_step="请在服务端本机使用 `rp-app auth` 命令操作.",
                ),
            )

    return require_local_admin
