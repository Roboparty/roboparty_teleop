"""AuthService: login sessions + account seats + their effect on live sockets and the operator lease (auth.md §5-§7).

Single-process asyncio: every mutation runs on the event loop, so no locks are needed.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any, Literal, Protocol

from ..contracts import (
    AdminSeatItem,
    AdminSessionItem,
    AdminSessionList,
    ErrorDetail,
    KickResponse,
    KickScope,
    PlaceView,
    SessionMessage,
    SessionView,
)
from ..store.database import AppStore
from .provider import AccountProvider, AccountProviderUnavailable
from .seats import AccountSeats
from .sessions import AuthSession, Clock, SessionRegistry, summarize_agent, to_view_iso, utc_now

logger = logging.getLogger(__name__)

AUTH_CLOSE_CODE = 4401
EndReason = Literal["logout", "expired", "kicked"]
_CLOSE_REASON: dict[EndReason, str] = {
    "logout": "AUTH_REQUIRED",
    "expired": "AUTH_SESSION_EXPIRED",
    "kicked": "AUTH_SESSION_KICKED",
}


class AuthError(Exception):
    """Auth-level rejection rendered as a flat `ErrorDetail` body with ``status_code``."""

    def __init__(self, status_code: int, detail: ErrorDetail) -> None:
        super().__init__(detail.problem)
        self.status_code = status_code
        self.detail = detail


def _err(status: int, code: str, obj: str, problem: str, next_step: str) -> AuthError:
    return AuthError(status, ErrorDetail(code=code, object=obj, problem=problem, next_step=next_step))


def auth_required() -> AuthError:
    return _err(401, "AUTH_REQUIRED", "登录", "尚未登录或登录已失效.", "请重新登录.")


def session_expired() -> AuthError:
    return _err(401, "AUTH_SESSION_EXPIRED", "登录", "登录已过期.", "请重新登录.")


def session_kicked() -> AuthError:
    return _err(401, "AUTH_SESSION_KICKED", "登录", "当前登录已被服务端下线.", "请重新登录.")


def watch_only(account: str) -> AuthError:
    return _err(
        403,
        "ACCOUNT_WATCH_ONLY",
        "操作端",
        f"当前页面为只读观看, 账号 {account} 已在另一处操作.",
        "请等待对方退出后点击「在此处操作」.",
    )


class LiveChannel(Protocol):
    """What AuthService needs from the State Hub (B2)."""

    def send_to(self, client_ids: list[str], message: dict[str, Any]) -> None: ...

    def close_clients(self, client_ids: list[str], code: int, reason: str) -> None: ...

    def reevaluate_operator(self, preferred: str | None = None) -> None: ...


@dataclass(frozen=True)
class LoginResult:
    view: SessionView
    token: str
    max_age_s: int


class AuthService:
    def __init__(
        self,
        store: AppStore,
        provider: AccountProvider,
        *,
        ttl_s: float,
        grace_s: float,
        clock: Clock = utc_now,
    ) -> None:
        self._clock = clock
        self._provider = provider
        self.sessions = SessionRegistry(store, ttl_s=ttl_s, clock=clock, on_expire=self._on_expired)
        self.seats = AccountSeats(store, grace_s=grace_s, on_grace_expired=self._on_grace_expired, clock=clock)
        self._live: LiveChannel | None = None
        self._client_session: dict[str, str] = {}
        self._last_pushed: dict[str, dict[str, Any]] = {}
        self._presence_handle: asyncio.TimerHandle | None = None
        self._stopped = False

    def bind_live_channel(self, live: LiveChannel) -> None:
        self._live = live

    @property
    def grace_s(self) -> float:
        return self.seats.grace_s

    # -- lifecycle ----------------------------------------------------------------------

    def start(self) -> None:
        """Restore the persisted offline deadlines without extending them on each restart."""
        self._stopped = False
        self.sessions.start()
        self._schedule_presence_touch()
        for seat in self.seats.all():
            holder = self.sessions.get(seat.holder)
            if seat.holder and not self.sessions.is_valid(holder):
                state = holder.state(self._clock()) if holder else "expired"
                self.seats.release(seat.account, "expired" if state == "expired" else state, forget=seat.holder)
            elif seat.holder and holder is not None:
                # Legacy rows and abrupt process exits have no saved offline deadline.
                deadline = seat.grace_expires_at or (holder.last_seen_at + timedelta(seconds=self.grace_s))
                self.seats.arm_grace(seat.account, seat.holder, expires_at=deadline)
            if seat.last_holder and not self.sessions.is_valid(self.sessions.get(seat.last_holder)):
                self.seats.forget(seat.account, seat.last_holder)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        if self._presence_handle is not None:
            self._presence_handle.cancel()
            self._presence_handle = None
        # Record a real disconnect for live holders before the hub tears down its sockets.
        for seat in self.seats.all():
            if seat.holder and self.seats.is_online(seat.holder):
                holder = self.sessions.get(seat.holder)
                if holder is not None:
                    self.sessions.touch(holder, force_write=True)
                self.seats.arm_grace(seat.account, seat.holder)
        self.sessions.stop()
        self.seats.stop()

    def _schedule_presence_touch(self) -> None:
        """Persist recent presence so an abrupt exit can also recover a bounded grace period."""
        if self._presence_handle is not None:
            self._presence_handle.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def refresh() -> None:
            self._presence_handle = None
            if self._stopped:
                return
            for session in self.sessions.valid_sessions():
                if self.seats.is_online(session.session_id):
                    self.sessions.touch(session, force_write=True)
            self._schedule_presence_touch()

        self._presence_handle = loop.call_later(SessionRegistry.TOUCH_WRITE_INTERVAL_S, refresh)

    # -- resolution -----------------------------------------------------------------------

    def resolve(self, token: str | None) -> AuthSession:
        """Map a cookie token to a valid session or raise the matching 401."""
        session = self.sessions.by_token(token)
        if session is None:
            raise auth_required()
        state = session.state(self._clock())
        if state == "valid":
            return session
        if state == "expired":
            self._on_expired(session)  # The timer may not have fired yet (or there was no loop to arm it).
            raise session_expired()
        if state == "kicked":
            raise session_kicked()
        raise auth_required()

    def remaining_ttl_s(self, session: AuthSession) -> int:
        return max(1, int((session.expires_at - self._clock()).total_seconds()))

    def touch(self, session: AuthSession) -> None:
        self.sessions.touch(session)

    def is_active(self, session: AuthSession) -> bool:
        return self._holder(session.account) == session.session_id

    def bind_client(self, session: AuthSession, client_id: str) -> None:
        """Associate a tab's client id with the session its request cookie proves."""
        if client_id:
            self._client_session[client_id] = session.session_id

    def is_client_eligible(self, client_id: str) -> bool:
        """Operator-lease eligibility: the tab's session currently holds its account seat."""
        session = self.sessions.get(self._client_session.get(client_id))
        return self.sessions.is_valid(session) and self.is_active(session)  # type: ignore[arg-type]

    def client_owner(self, client_id: str) -> tuple[str, str] | None:
        session = self.sessions.get(self._client_session.get(client_id))
        return (session.account, session.session_id) if session is not None else None

    def _holder(self, account: str) -> str | None:
        """The effective seat holder: a valid session (online or still inside its grace)."""
        holder = self.seats.get(account).holder
        return holder if self.sessions.is_valid(self.sessions.get(holder)) else None

    # -- views ----------------------------------------------------------------------------

    def _place(self, session: AuthSession) -> PlaceView:
        online = self.seats.is_online(session.session_id)
        return PlaceView(
            session_id=session.session_id,
            ip=session.client_ip,
            agent=session.agent,
            created_at=to_view_iso(session.created_at),
            online=online,
            last_seen_at=to_view_iso(self._clock() if online else session.last_seen_at),
        )

    def view(self, session: AuthSession) -> SessionView:
        seat = self.seats.get(session.account)
        holder_id = self._holder(session.account)
        active = holder_id == session.session_id
        holder = self.sessions.get(holder_id)
        others = (
            [
                self._place(other)
                for other in self.sessions.valid_sessions(session.account)
                if other.session_id != session.session_id and self.seats.is_online(other.session_id)
            ]
            if active
            else []
        )
        return SessionView(
            session_id=session.session_id,
            account=session.account,
            display_name=session.display_name,
            created_at=to_view_iso(session.created_at),
            expires_at=to_view_iso(session.expires_at),
            mode="active" if active else "watch",
            account_free=holder_id is None,
            release_reason=seat.release_reason if holder_id is None else None,  # type: ignore[arg-type]
            grace_s=self.grace_s,
            occupied_by=self._place(holder) if (not active and holder is not None) else None,
            others=others,
        )

    def session_message(self, session: AuthSession) -> dict[str, Any]:
        message = SessionMessage(data=self.view(session)).model_dump()
        self._last_pushed[session.session_id] = message
        return message

    def _publish_account(self, account: str) -> None:
        """Push a changed SessionView to every online session of ``account`` (each of its connections)."""
        if self._live is None:
            return
        for session in self.sessions.valid_sessions(account):
            client_ids = self.seats.client_ids(session.session_id)
            if not client_ids:
                continue
            message = SessionMessage(data=self.view(session)).model_dump()
            if self._last_pushed.get(session.session_id) == message:
                continue
            self._last_pushed[session.session_id] = message
            self._live.send_to(client_ids, message)

    def _reevaluate_lease(self, preferred: str | None = None) -> None:
        if self._live is not None:
            self._live.reevaluate_operator(preferred)

    # -- login / logout / occupy ------------------------------------------------------------

    async def login(
        self,
        username: str,
        password: str,
        *,
        client_ip: str,
        user_agent: str | None,
        current_token: str | None,
    ) -> LoginResult:
        account_name = username.strip()
        try:
            account = await self._provider.authenticate(account_name, password)
        except AccountProviderUnavailable:
            logger.warning("登录失败 account=%s ip=%s result=provider_unavailable", account_name, client_ip)
            raise _err(503, "AUTH_PROVIDER_UNAVAILABLE", "账号服务", "暂不可用.", "请稍后重试或联系管理员.") from None
        if account is None:
            logger.info("登录失败 account=%s ip=%s result=invalid_credentials", account_name, client_ip)
            raise _err(401, "AUTH_INVALID_CREDENTIALS", "账号", "账号或密码错误.", "请检查后重试.")

        previous = self.sessions.by_token(current_token)
        if previous is not None and self.sessions.is_valid(previous):
            self._end(previous, "logout")  # Same browser switching (or re-entering) an account.

        issued = self.sessions.issue(
            account=account.account,
            display_name=account.display_name,
            client_ip=client_ip,
            agent=summarize_agent(user_agent),
        )
        if issued is None:
            logger.error("登录失败 account=%s ip=%s result=session_store_failed", account.account, client_ip)
            raise _err(500, "AUTH_SESSION_STORE_FAILED", "登录", "无法保存登录会话.", "请稍后重试; 如持续失败请检查后端磁盘与日志.")
        session, token = issued
        if self._holder(account.account) is None:
            self.seats.take(account.account, session.session_id)
            self.seats.arm_grace(account.account, session.session_id, first_connect=True)
            self._reevaluate_lease()
        self._publish_account(account.account)
        logger.info(
            "登录成功 account=%s ip=%s session=%s mode=%s",
            account.account,
            client_ip,
            session.session_id,
            "active" if self.is_active(session) else "watch",
        )
        max_age = self.remaining_ttl_s(session)
        return LoginResult(view=self.view(session), token=token, max_age_s=max_age)

    def logout(self, token: str | None) -> None:
        """Idempotent: an unknown, expired or already revoked token is simply ignored."""
        session = self.sessions.by_token(token)
        if session is not None and self.sessions.is_valid(session):
            self._end(session, "logout")
            logger.info("退出登录 account=%s session=%s", session.account, session.session_id)

    def occupy(self, session: AuthSession, client_id: str | None) -> SessionView:
        holder_id = self._holder(session.account)
        if holder_id is not None and holder_id != session.session_id:
            holder = self.sessions.get(holder_id)
            where = f" ({holder.client_ip})" if holder is not None and holder.client_ip else ""
            raise _err(409, "ACCOUNT_IN_USE", f"账号 {session.account}", f"已被另一处占用{where}.", "请等待对方退出后重试.")
        if holder_id is None:
            self.seats.take(session.account, session.session_id)
            if not self.seats.is_online(session.session_id):
                self.seats.arm_grace(session.account, session.session_id, first_connect=True)
            logger.info("在此处操作 account=%s session=%s", session.account, session.session_id)
        if client_id:
            self.bind_client(session, client_id)
        self._reevaluate_lease(preferred=client_id or None)
        self._publish_account(session.account)
        return self.view(session)

    # -- live connections -------------------------------------------------------------------

    def attach(self, session: AuthSession, client_id: str) -> None:
        """A `WS /api/v1/stream` connection opened for ``session``."""
        self.bind_client(session, client_id)
        self.seats.connect(session.session_id, client_id)
        self.sessions.touch(session)
        seat = self.seats.get(session.account)
        if self._holder(session.account) is None and seat.last_holder == session.session_id:
            self.seats.take(session.account, session.session_id)  # Last holder back before anyone took over.
            logger.info("恢复占用 account=%s session=%s", session.account, session.session_id)
            self._reevaluate_lease()
        self._publish_account(session.account)

    def detach(self, session: AuthSession, client_id: str) -> None:
        """A stream connection closed. Ended sessions have already been cleaned up."""
        if session.ended or not self.sessions.is_valid(session):
            return
        if self._stopped:
            self.seats.disconnect(session.session_id, client_id)
            return
        self.seats.disconnect(session.session_id, client_id)
        if not self.seats.is_online(session.session_id):
            self.sessions.touch(session, force_write=True)
            if self._holder(session.account) == session.session_id:
                if self.seats.grace_s <= 0:
                    self._on_grace_expired(session.account, session.session_id)
                    return
                self.seats.arm_grace(session.account, session.session_id)
        self._publish_account(session.account)

    # -- server-side kick (local admin channel only) -------------------------------------------

    def list_sessions(self) -> AdminSessionList:
        items = [
            AdminSessionItem(
                session_id=s.session_id,
                account=s.account,
                mode="active" if self.is_active(s) else "watch",
                ip=s.client_ip,
                agent=s.agent,
                created_at=to_view_iso(s.created_at),
                expires_at=to_view_iso(s.expires_at),
                last_seen_at=to_view_iso(self._clock() if self.seats.is_online(s.session_id) else s.last_seen_at),
                online=self.seats.is_online(s.session_id),
                grace_remaining_s=self.seats.grace_remaining(s.session_id) if self.is_active(s) else None,
            )
            for s in self.sessions.valid_sessions()
        ]
        seats = [
            AdminSeatItem(
                account=seat.account,
                session_id=self._holder(seat.account),
                last_holder=seat.last_holder,
                release_reason=seat.release_reason if self._holder(seat.account) is None else None,  # type: ignore[arg-type]
            )
            for seat in self.seats.all()
        ]
        return AdminSessionList(sessions=items, seats=seats)

    def kick_session(self, session_id: str, *, actor: str = "local-admin") -> KickResponse:
        session = self.sessions.get(session_id)
        if session is None or not self.sessions.is_valid(session):
            raise _err(404, "AUTH_SESSION_NOT_FOUND", f"会话 {session_id}", "不存在, 已退出或已过期.", "请用 `rp-app auth sessions` 查看当前会话.")
        self._end(session, "kicked")
        released = self._holder(session.account) is None
        logger.warning("服务端踢出 actor=%s session=%s account=%s account_released=%s", actor, session_id, session.account, released)
        return KickResponse(kicked_session_ids=[session_id], account_released=released)

    def kick_account(self, account: str, scope: KickScope = "seat", *, actor: str = "local-admin") -> KickResponse:
        if scope == "all":
            targets = self.sessions.valid_sessions(account)
        else:
            holder = self.sessions.get(self._holder(account))
            targets = [holder] if holder is not None else []
        for session in targets:
            self._end(session, "kicked")
        released = self._holder(account) is None
        kicked = [s.session_id for s in targets]
        logger.warning("服务端踢出 actor=%s account=%s scope=%s sessions=%s account_released=%s", actor, account, scope, kicked, released)
        return KickResponse(kicked_session_ids=kicked, account_released=released)

    # -- session end & timers ------------------------------------------------------------------

    def _end(self, session: AuthSession, reason: EndReason) -> None:
        """Logout / expiry / kick: revoke, release the seat, close its sockets, hand off the lease, notify."""
        if session.ended:
            return
        session.ended = True
        if reason != "expired":
            self.sessions.revoke(session, reason)
        else:
            self.sessions.cancel_expiry(session.session_id)
        seat = self.seats.get(session.account)
        if seat.holder == session.session_id:
            self.seats.release(session.account, reason, forget=session.session_id)
        elif seat.last_holder == session.session_id:
            # Already released (offline); dropping it as last holder blocks any auto-restore.
            self.seats.release(session.account, reason, forget=session.session_id)
        self.seats.cancel_grace(session.session_id)
        client_ids = sorted(
            set(self.seats.drop_connections(session.session_id))
            | {cid for cid, sid in self._client_session.items() if sid == session.session_id}
        )
        for cid in client_ids:
            self._client_session.pop(cid, None)
        self._last_pushed.pop(session.session_id, None)
        if self._live is not None and client_ids:
            self._live.close_clients(client_ids, AUTH_CLOSE_CODE, _CLOSE_REASON[reason])
        self._reevaluate_lease()
        self._publish_account(session.account)

    def _on_expired(self, session: AuthSession) -> None:
        if not session.ended and session.state(self._clock()) == "expired":
            logger.info("登录到期 account=%s session=%s", session.account, session.session_id)
            self._end(session, "expired")

    def _on_grace_expired(self, account: str, session_id: str) -> None:
        if self.seats.get(account).holder != session_id or self.seats.is_online(session_id):
            return
        self.seats.release(account, "offline")  # Keeps last_holder so the same session can auto-restore.
        logger.info("离线释放占用 account=%s session=%s grace_s=%s", account, session_id, self.seats.grace_s)
        self._reevaluate_lease()
        self._publish_account(account)

