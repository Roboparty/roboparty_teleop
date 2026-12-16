"""Login sessions, account seats, offline grace, expiry and server-side kick (auth.md §13)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from rp_app.auth import summarize_agent
from rp_app.config import AppConfig, load_config
from rp_app.export_schemas import export_all
from rp_app.gateway import create_app
from rp_app.gateway.cookies import SessionCookies
from support.api import Api

CHROME_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
FIREFOX_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.1; rv:133.0) Gecko/20100101 Firefox/133.0"
INVALID = {"code": "AUTH_INVALID_CREDENTIALS", "object": "账号", "problem": "账号或密码错误.", "next_step": "请检查后重试."}


# -- helpers -------------------------------------------------------------------------------


def browser(first: TestClient, ip: str = "192.168.1.23", agent: str = CHROME_WIN) -> TestClient:
    """Another browser (own cookie jar, peer address and UA) talking to the same running app and event loop."""
    other = TestClient(first.app, client=(ip, 50100), headers={"user-agent": agent})
    other.portal = first.portal  # Share the lifespan loop so timers and hub queues stay on one loop.
    return other


@contextmanager
def stream(client: TestClient, client_id: str) -> Iterator[WebSocketTestSession]:
    with client.websocket_connect(f"/api/v1/stream?client_id={client_id}") as ws:
        yield ws


def next_session(ws: WebSocketTestSession, predicate=lambda _view: True, *, limit: int = 200) -> dict[str, Any]:
    """Read stream messages until a `session` message whose view satisfies ``predicate``."""
    for _ in range(limit):
        msg = ws.receive_json()
        if msg["type"] == "session" and predicate(msg["data"]):
            return msg["data"]
    raise AssertionError("no matching session message")


def closed_with(ws: WebSocketTestSession, *, limit: int = 500) -> tuple[int, str]:
    """Drain until the server closes the socket; return (code, reason)."""
    with pytest.raises(WebSocketDisconnect) as exc:
        for _ in range(limit):
            ws.receive_json()
    return exc.value.code, exc.value.reason


def refused_ws(client: TestClient, path: str) -> tuple[int, str]:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(path) as ws:
            ws.receive_json()
    return exc.value.code, exc.value.reason


def operator_holder(client: TestClient) -> str | None:
    return client.get("/api/v1/state").json()["operator"]["holder_id"]


def wait_until(predicate, *, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"condition not met within {timeout_s}s")
        time.sleep(0.02)


@pytest.fixture
def mock_cfg(tmp_path: Path) -> AppConfig:
    """LAN access on: "another place" is usually another machine (the admin channel stays loopback-only)."""
    return replace(load_config(mock_mode=True, data_dir=tmp_path / "data"), allow_lan=True)


@pytest.fixture
def short_grace_cfg(mock_cfg: AppConfig) -> AppConfig:
    return replace(mock_cfg, auth_seat_grace_s=0.3)


# -- login -------------------------------------------------------------------------------


def test_login_issues_httponly_strict_cookie_and_stores_only_the_token_hash(anon_client: TestClient, mock_cfg: AppConfig) -> None:
    res = Api(anon_client).login()
    assert res.status_code == 200
    view = res.json()
    assert view["mode"] == "active" and view["account"] == "admin" and view["display_name"] == "管理员"
    assert view["grace_s"] == 300 and view["account_free"] is False and view["occupied_by"] is None
    assert view["session_id"].startswith("ses_") and len(view["session_id"]) == 16

    cookie = res.headers["set-cookie"]
    for attribute in (f"{SessionCookies(mock_cfg.data_dir / 'app.db').name}=", "HttpOnly", "SameSite=strict", "Path=/", "Max-Age=43"):
        assert attribute.lower() in cookie.lower(), cookie
    assert "domain" not in cookie.lower() and "secure" not in cookie.lower()

    token = anon_client.cookies[SessionCookies(mock_cfg.data_dir / "app.db").name]
    with sqlite3.connect(mock_cfg.data_dir / "app.db") as db:
        rows = db.execute("SELECT token_hash, session_id FROM auth_sessions").fetchall()
    assert len(rows) == 1 and rows[0][1] == view["session_id"]
    assert rows[0][0] != token and len(rows[0][0]) == 64
    dump = (mock_cfg.data_dir / "app.db").read_bytes()
    assert token.encode() not in dump


def test_wrong_password_and_unknown_account_are_indistinguishable(anon_client: TestClient) -> None:
    api = Api(anon_client)
    wrong = api.login(password="nope")
    unknown = api.login(username="root", password="admin")
    case = api.login(username="Admin", password="admin")
    for res in (wrong, unknown, case):
        assert res.status_code == 401 and res.json() == INVALID
    assert "set-cookie" not in wrong.headers
    # Surrounding spaces in the account name are ignored; the password is taken verbatim.
    assert api.login(username="  admin ", password="admin").status_code == 200
    assert Api(browser(anon_client)).login(password=" admin").status_code == 401


def test_login_again_from_the_same_browser_replaces_its_session(client: TestClient) -> None:
    api = Api(client)
    first = api.session().json()["session_id"]
    second = api.login().json()
    assert second["session_id"] != first and second["mode"] == "active"
    sessions = api.runtime.auth.list_sessions().sessions
    assert [s.session_id for s in sessions] == [second["session_id"]]


# -- gate ----------------------------------------------------------------------------------


def test_anonymous_requests_are_refused_everywhere_but_the_whitelist(anon_client: TestClient, mock_cfg: AppConfig) -> None:
    api = Api(anon_client)
    for res in (
        anon_client.get("/api/v1/state"),
        anon_client.get("/api/v1/tasks"),
        anon_client.get("/api/v1/auth/session"),
        anon_client.post("/api/v1/auth/occupy"),
        anon_client.post("/api/v1/operator/claim", headers=api.headers()),
        anon_client.post("/api/v1/operator/release", headers=api.headers()),
        api.post("batch_rename", {"name": "x"}),
        anon_client.get("/api/v1/pose-assets/v_pose.webp"),
        anon_client.get("/preview/"),
    ):
        assert res.status_code == 401, res.request.url
        assert res.json()["code"] == "AUTH_REQUIRED"
    assert refused_ws(anon_client, "/api/v1/stream?client_id=anon") == (4401, "AUTH_REQUIRED")
    assert refused_ws(anon_client, "/preview/websocket") == (4401, "AUTH_REQUIRED")

    anon_client.cookies.set("rp_session", "forged-token")
    assert anon_client.get("/api/v1/state").json()["code"] == "AUTH_REQUIRED"

    assert anon_client.get("/api/v1/health").status_code == 200
    assert api.logout().status_code == 204


def test_static_spa_is_served_without_login(anon_client: TestClient, mock_cfg: AppConfig, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<div id="root"></div>', encoding="utf-8")
    with TestClient(create_app(replace(mock_cfg, web_dist_dir=dist), fast_mock=True)) as spa_client:
        for path in ("/", "/login", "/capture"):
            res = spa_client.get(path)
            assert res.status_code == 200 and '<div id="root"></div>' in res.text


# -- one account, two places ------------------------------------------------------------------


def test_second_place_is_watch_only_until_it_occupies_a_released_seat(client: TestClient) -> None:
    holder = Api(client)
    other_client = browser(client)
    other = Api(other_client, "cli-other")

    with stream(client, "cli-a") as holder_ws:
        assert next_session(holder_ws)["mode"] == "active"
        watch = other.login().json()
        assert watch["mode"] == "watch" and watch["account_free"] is False and watch["others"] == []
        place = watch["occupied_by"]
        assert place["session_id"] == holder.session().json()["session_id"]
        assert place["online"] is True and place["ip"] == "testclient"

        # Once the other place is online, the holder hears it is there (read-only).
        with stream(other_client, "cli-other") as other_ws:
            assert next_session(other_ws)["mode"] == "watch"
            others = next_session(holder_ws, lambda v: v["others"] and v["others"][0]["online"])["others"]
            assert others[0]["ip"] == "192.168.1.23" and others[0]["agent"] == "Chrome · Windows"

            for res in (other.post("batch_rename", {"name": "hijack"}), other.claim()):
                assert res.status_code == 403
                assert res.json()["code"] == "ACCOUNT_WATCH_ONLY"
                assert "admin" in res.json()["problem"]
            busy = other.occupy()
            assert busy.status_code == 409 and busy.json()["code"] == "ACCOUNT_IN_USE"

            # The holder logs out: the watcher is told, stays read-only, and may then occupy.
            assert holder.logout().status_code == 204
            assert closed_with(holder_ws) == (4401, "AUTH_REQUIRED")
            freed = next_session(other_ws, lambda v: v["account_free"])
            assert freed["mode"] == "watch" and freed["release_reason"] == "logout" and freed["occupied_by"] is None

            taken = other.occupy()
            assert taken.status_code == 200
            assert taken.json()["mode"] == "active" and taken.json()["release_reason"] is None
            assert next_session(other_ws, lambda v: v["mode"] == "active")["account_free"] is False
            # The free lease went to the tab that occupied.
            assert operator_holder(other_client) == "cli-other"
            other.ok("batch_rename", {"name": "20261216-接手"})


def test_concurrent_occupy_lets_exactly_one_place_win(client: TestClient) -> None:
    b_client, c_client = browser(client, "192.168.1.30"), browser(client, "192.168.1.40")
    b, c = Api(b_client, "cli-b"), Api(c_client, "cli-c")
    assert b.login().json()["mode"] == "watch" and c.login().json()["mode"] == "watch"
    assert Api(client).logout().status_code == 204

    first, second = b.occupy(), c.occupy()
    assert first.status_code == 200 and first.json()["mode"] == "active"
    assert second.status_code == 409
    body = second.json()
    assert body == {
        "code": "ACCOUNT_IN_USE",
        "object": "账号 admin",
        "problem": "已被另一处占用 (192.168.1.30).",
        "next_step": "请等待对方退出后重试.",
    }
    assert b.occupy().status_code == 200  # Occupying a seat you already hold is a no-op success.


def test_two_tabs_of_one_browser_share_the_session_and_hand_the_lease_by_claim(client: TestClient) -> None:
    tab_a, tab_b = Api(client, "tab-a"), Api(client, "tab-b")
    with stream(client, "tab-a") as ws_a, stream(client, "tab-b") as ws_b:
        view_a, view_b = next_session(ws_a), next_session(ws_b)
        assert view_a["session_id"] == view_b["session_id"] and view_a["mode"] == view_b["mode"] == "active"
        assert view_a["others"] == []  # The same browser is one place.
        assert operator_holder(client) == "tab-a"
        assert tab_b.rejected("batch_rename", {"name": "x"}, status=403)["code"] == "NOT_OPERATOR"
        claimed = tab_b.claim().json()
        assert claimed["holder_id"] == "tab-b" and claimed["holder_account"] == "admin"
        assert claimed["holder_session_id"] == view_a["session_id"]
        tab_b.ok("batch_rename", {"name": "20261216-标签页"})


# -- offline grace ------------------------------------------------------------------------------


def test_holder_reconnecting_within_grace_keeps_the_seat(client: TestClient) -> None:
    api = Api(client)
    with stream(client, "cli-a") as ws:
        assert next_session(ws)["mode"] == "active"
    seat = api.runtime.auth.seats
    sid = api.session().json()["session_id"]
    assert seat.get("admin").holder == sid and seat.grace_remaining(sid) is not None
    with stream(client, "cli-a") as ws:
        view = next_session(ws)
        assert view["mode"] == "active" and view["account_free"] is False
        assert seat.grace_remaining(sid) is None
    assert operator_holder(client) == "cli-a"


def test_holder_offline_past_grace_releases_and_auto_restores_if_nobody_took_over(short_grace_cfg: AppConfig) -> None:
    with TestClient(create_app(short_grace_cfg, fast_mock=True)) as client:
        holder, watcher_client = Api(client), browser(client)
        watcher = Api(watcher_client, "cli-w")
        assert holder.login().status_code == 200
        assert watcher.login().json()["mode"] == "watch"
        with stream(watcher_client, "cli-w") as watcher_ws:
            next_session(watcher_ws)
            with stream(client, "cli-a") as ws:
                next_session(ws)
            freed = next_session(watcher_ws, lambda v: v["account_free"])
            assert freed["release_reason"] == "offline" and freed["mode"] == "watch"  # No automatic switch.

            with stream(client, "cli-a") as ws:
                assert next_session(ws)["mode"] == "active"  # Still the last holder: restored on reconnect.
                restored = next_session(watcher_ws, lambda v: not v["account_free"])
                assert restored["occupied_by"]["ip"] == "testclient"


def test_holder_offline_past_grace_and_taken_over_comes_back_read_only(short_grace_cfg: AppConfig) -> None:
    with TestClient(create_app(short_grace_cfg, fast_mock=True)) as client:
        holder, taker_client = Api(client), browser(client)
        taker = Api(taker_client, "cli-t")
        assert holder.login().status_code == 200
        with stream(client, "cli-a") as ws:
            next_session(ws)
            assert operator_holder(client) == "cli-a"
        assert taker.login().json()["mode"] == "watch"
        wait_until(lambda: taker.session().json()["account_free"])
        assert taker.session().json()["release_reason"] == "offline"
        assert taker.occupy().json()["mode"] == "active"
        assert operator_holder(taker_client) == "cli-t"  # The old holder's tab lost the lease.

        with stream(client, "cli-a") as ws:
            view = next_session(ws)
            assert view["mode"] == "watch" and view["occupied_by"]["ip"] == "192.168.1.23"
        assert holder.claim().json()["code"] == "ACCOUNT_WATCH_ONLY"


def test_zero_grace_releases_the_seat_as_soon_as_the_stream_closes(mock_cfg: AppConfig) -> None:
    with TestClient(create_app(replace(mock_cfg, auth_seat_grace_s=0), fast_mock=True)) as client:
        api, other = Api(client), Api(browser(client))
        assert api.login().status_code == 200
        with stream(client, "cli-a") as ws:
            next_session(ws)
        assert other.login().json()["mode"] == "active"  # Free at once, so the new place takes it.


# -- server-side kick -----------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["session", "account", "account_all"])
def test_kick_frees_the_seat_at_once_and_blocks_auto_restore(client: TestClient, target: str) -> None:
    holder, watcher_client = Api(client), browser(client)
    watcher = Api(watcher_client, "cli-w")
    holder_sid = holder.session().json()["session_id"]
    assert watcher.login().json()["mode"] == "watch"

    with stream(client, "cli-a") as holder_ws, stream(watcher_client, "cli-w") as watcher_ws:
        next_session(holder_ws)
        next_session(watcher_ws)
        assert operator_holder(client) == "cli-a"

        kick = {
            "session": {"session_id": holder_sid},
            "account": {"account": "admin"},
            "account_all": {"account": "admin", "scope": "all"},
        }[target]
        res = holder.admin_kick(**kick)
        assert res.status_code == 200, res.text
        kicked = res.json()["kicked_session_ids"]
        assert holder_sid in kicked and res.json()["account_released"] is True

        assert closed_with(holder_ws) == (4401, "AUTH_SESSION_KICKED")
        rest = client.get("/api/v1/state")
        assert rest.status_code == 401 and rest.json()["code"] == "AUTH_SESSION_KICKED"
        assert refused_ws(client, "/api/v1/stream?client_id=cli-a") == (4401, "AUTH_SESSION_KICKED")

        if target == "account_all":
            assert len(kicked) == 2
            assert closed_with(watcher_ws) == (4401, "AUTH_SESSION_KICKED")
            assert watcher.session().json()["code"] == "AUTH_SESSION_KICKED"
            return

        freed = next_session(watcher_ws, lambda v: v["account_free"])
        assert freed["release_reason"] == "kicked" and freed["mode"] == "watch"
        assert operator_holder(watcher_client) is None  # The lease left the kicked tab; watchers are ineligible.
        seat = holder.runtime.auth.seats.get("admin")
        assert seat.holder is None and seat.last_holder is None
        assert watcher.occupy().json()["mode"] == "active"


def test_kick_unknown_session_is_404_and_kick_without_holder_releases_nothing(client: TestClient) -> None:
    api = Api(client)
    missing = api.admin_kick(session_id="ses_000000000000")
    assert missing.status_code == 404 and missing.json()["code"] == "AUTH_SESSION_NOT_FOUND"
    assert api.logout().status_code == 204
    empty = api.admin_kick(account="admin")
    assert empty.json() == {"kicked_session_ids": [], "account_released": True}


def test_admin_endpoints_need_loopback_peer_and_the_admin_token(client: TestClient, mock_cfg: AppConfig) -> None:
    runtime = Api(client).runtime
    token_file = mock_cfg.data_dir / "admin.token"
    assert token_file.read_text(encoding="utf-8") == runtime.admin_token
    assert stat.S_IMODE(os.stat(token_file).st_mode) == 0o600

    loopback = TestClient(client.app, client=("127.0.0.1", 50002))
    good = {"Authorization": f"Bearer {runtime.admin_token}"}
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": runtime.admin_token}):
        res = loopback.get("/api/v1/admin/auth/sessions", headers=headers)
        assert res.status_code == 403 and res.json()["code"] == "ADMIN_LOCAL_ONLY"
    # The cookie session of a browser is no substitute for the token.
    assert client.post("/api/v1/admin/auth/kick", json={"account": "admin"}).json()["code"] == "ADMIN_LOCAL_ONLY"

    listing = loopback.get("/api/v1/admin/auth/sessions", headers=good)
    assert listing.status_code == 200
    body = listing.json()
    assert [s["mode"] for s in body["sessions"]] == ["active"]
    assert body["seats"][0]["account"] == "admin" and body["seats"][0]["session_id"] == body["sessions"][0]["session_id"]
    assert loopback.post("/api/v1/admin/auth/kick", json={}, headers=good).status_code == 422


def test_admin_endpoints_refuse_lan_peers_even_with_lan_access(mock_cfg: AppConfig) -> None:
    lan_cfg = replace(mock_cfg, allow_lan=True, admin_token="fixed-admin-token")
    with TestClient(create_app(lan_cfg, fast_mock=True), client=("192.168.1.20", 50000)) as lan:
        res = lan.get("/api/v1/admin/auth/sessions", headers={"Authorization": "Bearer fixed-admin-token"})
        assert res.status_code == 403 and res.json()["code"] == "ADMIN_LOCAL_ONLY"
        assert Api(lan).login().json()["mode"] == "active"  # LAN browsers can still log in normally.


# -- expiry, logout, restart ------------------------------------------------------------------------


def test_session_expiry_closes_the_stream_releases_the_seat_and_401s(mock_cfg: AppConfig) -> None:
    with TestClient(create_app(replace(mock_cfg, auth_session_ttl_s=1.0), fast_mock=True)) as client:
        api, watcher_client = Api(client), browser(client)
        assert api.login().status_code == 200
        token = client.cookies[SessionCookies(mock_cfg.data_dir / "app.db").name]
        watcher = Api(watcher_client, "cli-w")
        with stream(client, "cli-a") as ws:
            next_session(ws)
            assert watcher.login().json()["mode"] == "watch"
            assert closed_with(ws) == (4401, "AUTH_SESSION_EXPIRED")
        # The cookie's Max-Age equals the TTL, so a browser stops sending it and simply gets AUTH_REQUIRED;
        # a token that is still presented after expiry gets the specific code.
        assert client.get("/api/v1/state").json()["code"] == "AUTH_REQUIRED"
        client.cookies.clear()
        res = client.get("/api/v1/state", headers={"cookie": f"{SessionCookies(mock_cfg.data_dir / 'app.db').name}={token}"})
        assert res.status_code == 401 and res.json()["code"] == "AUTH_SESSION_EXPIRED"
        seats = api.admin_sessions().json()["seats"]
        assert seats == [{"account": "admin", "session_id": None, "last_holder": None, "release_reason": "expired"}]


def test_logout_is_idempotent_clears_the_cookie_and_closes_every_stream(client: TestClient) -> None:
    api = Api(client)
    with stream(client, "tab-a") as ws_a, stream(client, "tab-b") as ws_b:
        next_session(ws_a)
        res = api.logout()
        assert res.status_code == 204
        assert "Max-Age=0" in res.headers["set-cookie"]
        assert closed_with(ws_a) == (4401, "AUTH_REQUIRED")
        assert closed_with(ws_b) == (4401, "AUTH_REQUIRED")
    assert SessionCookies(Api(client).runtime.store.db_path).name not in client.cookies
    assert api.logout().status_code == 204
    assert api.session().json()["code"] == "AUTH_REQUIRED"


def test_sessions_survive_a_backend_restart_and_the_holder_keeps_its_seat(mock_cfg: AppConfig) -> None:
    with TestClient(create_app(mock_cfg, fast_mock=True)) as first:
        api = Api(first)
        view = api.login().json()
        cookies = dict(first.cookies)
    assert not (mock_cfg.data_dir / "admin.token").exists()  # Removed on shutdown.

    with TestClient(create_app(mock_cfg, fast_mock=True), cookies=cookies) as second:
        again = Api(second).session().json()
        assert again["session_id"] == view["session_id"] and again["mode"] == "active"
        runtime = Api(second).runtime
        assert runtime.auth.seats.grace_remaining(view["session_id"]) is not None  # Offline since restart.
        with stream(second, "cli-a") as ws:
            assert next_session(ws)["mode"] == "active"
        assert Api(browser(second)).login().json()["mode"] == "watch"


# -- odds and ends --------------------------------------------------------------------------------------


def test_last_seen_is_written_when_the_stream_closes(client: TestClient, mock_cfg: AppConfig) -> None:
    with stream(client, "cli-a") as ws:
        next_session(ws)
    time.sleep(0.05)
    with sqlite3.connect(mock_cfg.data_dir / "app.db") as db:
        created, seen = db.execute("SELECT created_at, last_seen_at FROM auth_sessions").fetchone()
    assert seen > created


@pytest.mark.parametrize(
    ("agent", "expected"),
    [
        (CHROME_WIN, "Chrome · Windows"),
        (FIREFOX_MAC, "Firefox · macOS"),
        ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0", "Edge · Linux"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605 Version/17.0 Mobile Safari/604.1", "Safari · iOS"),
        (None, "未知浏览器 · 未知系统"),
    ],
)
def test_user_agent_is_reduced_to_browser_and_system(agent: str | None, expected: str) -> None:
    assert summarize_agent(agent) == expected


def test_schema_export_covers_auth_endpoints_and_session_message(tmp_path: Path) -> None:
    openapi_path, ws_path = export_all(tmp_path / "schemas")
    paths = json.loads(openapi_path.read_text(encoding="utf-8"))["paths"]
    for path in ("/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/auth/session", "/api/v1/auth/occupy"):
        assert path in paths, path
    assert "/api/v1/admin/auth/kick" in paths and "/api/v1/admin/auth/sessions" in paths
    defs = json.loads(ws_path.read_text(encoding="utf-8"))["$defs"]
    message = defs["SessionMessage"]
    assert message["properties"]["type"]["const"] == "session" and "type" in message["required"]
    assert message["properties"]["data"]["$ref"] == "#/$defs/SessionView"
    operator = defs["OperatorView"]["properties"]
    assert {"holder_account", "holder_session_id"} <= operator.keys()
