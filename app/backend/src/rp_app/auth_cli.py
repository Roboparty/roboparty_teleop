"""`rp-app auth ...`: list and kick login sessions through the loopback admin channel (auth.md §5.2).

The CLI talks to a *running* backend over `http://127.0.0.1:<port>`, proving itself with the admin token
the backend wrote to `<data_dir>/admin.token`. It never opens the database itself, so the running
process stays the single writer and every kick has its live effects (sockets closed, lease handed off).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
import sys
from typing import Any, TextIO
import unicodedata

import httpx

from .config import load_config

ADMIN_HOST = "127.0.0.1"  # The admin endpoints refuse every non-loopback peer, whatever --allow-lan says.
TIMEOUT_S = 5.0
_RELEASE_REASON = {"logout": "已退出", "expired": "已到期", "offline": "离线超时", "kicked": "被踢出"}

EXIT_OK, EXIT_API_ERROR, EXIT_LOCAL_ERROR = 0, 1, 2


class CliError(Exception):
    """A failure reported to the operator as `problem` + `next_step` lines, with an exit code."""

    def __init__(self, problem: str, next_step: str = "", *, code: int = EXIT_LOCAL_ERROR) -> None:
        super().__init__(problem)
        self.problem = problem
        self.next_step = next_step
        self.code = code


# -- argument parsing ------------------------------------------------------------------------------


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register `auth sessions` / `auth kick` under the top-level `rp-app` parser."""
    # SUPPRESS: only override what the top level parsed (`rp-app --mock auth sessions`) when given here.
    target = argparse.ArgumentParser(add_help=False)
    target.add_argument("--port", type=int, default=argparse.SUPPRESS, help="后端端口 (默认: 8090 或 RP_APP_PORT)")
    target.add_argument("--mock", action="store_true", default=argparse.SUPPRESS, help="连接以 --mock 启动的后端 (使用 mock 数据目录)")
    target.add_argument("--data-dir", type=Path, default=argparse.SUPPRESS, help="后端数据目录 (用于定位 admin.token)")

    auth = subparsers.add_parser("auth", help="查看 / 踢出登录会话 (仅限服务端本机)")
    actions = auth.add_subparsers(dest="auth_command", metavar="{sessions,kick}", required=True)

    actions.add_parser("sessions", parents=[target], help="列出有效会话及账号占用情况")

    kick = actions.add_parser("kick", parents=[target], help="踢出会话 (立即释放占用并关闭其页面连接)")
    which = kick.add_mutually_exclusive_group(required=True)
    which.add_argument("--session", dest="session_id", metavar="SESSION_ID", help="踢出指定会话")
    which.add_argument("--account", metavar="ACCOUNT", help="踢出该账号的会话 (默认只踢当前占用者)")
    scope = kick.add_mutually_exclusive_group()
    scope.add_argument("--scope", choices=("seat", "all"), default="seat", help="seat: 当前占用者 (默认); all: 该账号全部会话")
    scope.add_argument("--all", dest="scope", action="store_const", const="all", help="等同 --scope all")


# -- admin channel -----------------------------------------------------------------------------------


def read_admin_token(data_dir: Path) -> str:
    path = data_dir / "admin.token"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise CliError(
            f"未找到管理令牌 {path}.",
            "请确认后端正在本机运行, 且 --mock / --data-dir 与启动后端时一致.",
        ) from None
    except OSError as exc:
        raise CliError(f"无法读取管理令牌 {path}: {exc.strerror or exc}.", "请用启动后端的同一系统用户执行.") from None
    if not token:
        raise CliError(f"管理令牌 {path} 为空.", "请重启后端以重新生成.")
    return token


class AdminClient:
    """The two admin calls; ``http`` must already carry the base URL and the Bearer token."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def sessions(self) -> dict[str, Any]:
        return self._call("GET", "/api/v1/admin/auth/sessions")

    def kick(self, target: dict[str, str]) -> dict[str, Any]:
        return self._call("POST", "/api/v1/admin/auth/kick", json=target)

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            res = self._http.request(method, path, **kwargs)
        except httpx.ConnectError:
            raise CliError(f"无法连接后端 {self._http.base_url}.", "请确认后端正在运行, 且 --port 与其一致.") from None
        except httpx.HTTPError as exc:
            raise CliError(f"请求后端失败: {exc}.", "请稍后重试并检查后端日志.") from None
        try:
            body = res.json()
        except ValueError:
            body = None
        if res.is_success and isinstance(body, dict):
            return body
        if isinstance(body, dict) and "problem" in body:
            obj = body.get("object") or ""
            raise CliError(f"{obj} {body['problem']}".strip(), body.get("next_step") or "", code=EXIT_API_ERROR)
        raise CliError(f"后端返回 HTTP {res.status_code}.", "请检查后端版本与日志.", code=EXIT_API_ERROR)


def connect(*, port: int, token: str) -> httpx.Client:
    return httpx.Client(
        base_url=f"http://{ADMIN_HOST}:{port}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT_S,
        trust_env=False,  # Never route the admin token through an HTTP(S)_PROXY.
    )


# -- rendering ----------------------------------------------------------------------------------------


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(_width(cell) for cell in column) for column in zip(headers, *rows)]

    def line(cells: Sequence[str]) -> str:
        return "  ".join(cell + " " * (w - _width(cell)) for cell, w in zip(cells, widths)).rstrip()

    return [line(headers), *(line(row) for row in rows)]


def _clock(iso: str, *, with_date: bool = False) -> str:
    dt = datetime.fromisoformat(iso).astimezone()
    return dt.strftime("%m-%d %H:%M" if with_date else "%H:%M:%S")


def _duration(seconds: float) -> str:
    total = max(0, int(seconds + 0.5))
    minutes, secs = divmod(total, 60)
    return f"{minutes}m{secs:02d}s" if minutes else f"{secs}s"


def _status(item: dict[str, Any]) -> str:
    if item["mode"] != "active":
        return "只读"
    if item["online"]:
        return "操作中"
    remaining = item.get("grace_remaining_s")
    return f"操作 (离线, 宽限剩 {_duration(remaining)})" if remaining is not None else "操作 (离线)"


def render_sessions(listing: dict[str, Any]) -> list[str]:
    sessions = sorted(listing["sessions"], key=lambda s: (s["account"], s["mode"] != "active", s["created_at"]))
    lines: list[str] = []
    if sessions:
        rows = [
            [
                s["session_id"],
                s["account"],
                _status(s),
                s["ip"] or "-",
                s["agent"] or "-",
                _clock(s["created_at"], with_date=True),
                "在线" if s["online"] else _clock(s["last_seen_at"]),
                _clock(s["expires_at"], with_date=True),
            ]
            for s in sessions
        ]
        lines += _table(["会话", "账号", "状态", "地址", "浏览器", "登录于", "最近活动", "到期"], rows)
    else:
        lines.append("当前没有有效会话.")
    for seat in sorted(listing["seats"], key=lambda s: s["account"]):
        if seat["session_id"]:
            lines.append(f"占用: {seat['account']} → {seat['session_id']}")
            continue
        reason = _RELEASE_REASON.get(seat.get("release_reason") or "", "")
        restore = f"; {seat['last_holder']} 重连可自动恢复" if seat.get("last_holder") else ""
        lines.append(f"占用: {seat['account']} → 空闲{f' ({reason}{restore})' if reason or restore else ''}")
    return lines


def render_kick(result: dict[str, Any], target: dict[str, str]) -> list[str]:
    kicked = result["kicked_session_ids"]
    if not kicked:
        return [f"账号 {target['account']} 当前没有{'有效会话' if target.get('scope') == 'all' else '占用者'}, 未踢出任何会话."]
    released = "账号已空闲, 其他页面可点击「在此处操作」." if result["account_released"] else "账号仍被其他会话占用."
    return [f"已踢出 {len(kicked)} 个会话: {', '.join(kicked)}", released]


# -- entry --------------------------------------------------------------------------------------------


def run(args: argparse.Namespace, *, client_factory: Callable[[int, str], httpx.Client] | None = None, out: TextIO | None = None) -> int:
    """Execute a parsed `rp-app auth ...` command; returns the process exit code."""
    out = out or sys.stdout
    try:
        cfg = load_config(mock_mode=getattr(args, "mock", None), port=getattr(args, "port", None), data_dir=getattr(args, "data_dir", None))
        token = read_admin_token(cfg.data_dir)
        http = (client_factory or (lambda port, tok: connect(port=port, token=tok)))(cfg.port, token)
        try:
            admin = AdminClient(http)
            if args.auth_command == "sessions":
                lines = render_sessions(admin.sessions())
            else:
                target = {"session_id": args.session_id} if args.session_id else {"account": args.account, "scope": args.scope}
                lines = render_kick(admin.kick(target), target)
        finally:
            http.close()
    except CliError as exc:
        print(f"错误: {exc.problem}", file=sys.stderr)
        if exc.next_step:
            print(f"处理: {exc.next_step}", file=sys.stderr)
        return exc.code
    print("\n".join(lines), file=out)
    return EXIT_OK
