"""Regression coverage for backend switching, legacy cookies and persistent offline deadlines."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from rp_app.auth import AuthService, BuiltinAccountProvider
from rp_app.config import AppConfig, load_config
from rp_app.gateway import create_app
from rp_app.gateway.cookies import SessionCookies
from rp_app.store.database import AppStore
from rp_app.store.schema import MIGRATIONS
from support.api import Api


@pytest.mark.parametrize("logout_other", [False, True])
@pytest.mark.parametrize("other_port", [8090, 8091])
def test_independent_backends_preserve_each_others_browser_sessions(
    mock_cfg: AppConfig, logout_other: bool, other_port: int
) -> None:
    first_cfg = replace(mock_cfg, data_dir=mock_cfg.data_dir / "workspace-a")
    other_cfg = replace(mock_cfg, data_dir=mock_cfg.data_dir / "workspace-b")
    cookie_a = SessionCookies(first_cfg.data_dir / "app.db").name
    cookie_b = SessionCookies(other_cfg.data_dir / "app.db").name
    assert cookie_a != cookie_b

    with TestClient(create_app(first_cfg, fast_mock=True), base_url="http://127.0.0.1:8090") as first:
        original = Api(first).login().json()
        cookies = httpx.Cookies(first.cookies)
    with TestClient(create_app(other_cfg, fast_mock=True), base_url=f"http://127.0.0.1:{other_port}", cookies=cookies) as other:
        assert Api(other).session().status_code == 401
        assert Api(other).login().json()["mode"] == "active"
        assert cookie_a in other.cookies and cookie_b in other.cookies
        if logout_other:
            assert Api(other).logout().status_code == 204
            assert cookie_b not in other.cookies
        assert cookie_a in other.cookies
        cookies = httpx.Cookies(other.cookies)
    with TestClient(create_app(first_cfg, fast_mock=True), base_url="http://127.0.0.1:8090", cookies=cookies) as first:
        restored = Api(first).session().json()
        assert restored["session_id"] == original["session_id"] and restored["mode"] == "active"
        assert Api(first).login().json()["mode"] == "active"
        if not logout_other:
            assert cookie_b in first.cookies
        assert Api(first).logout().status_code == 204
        if not logout_other:
            assert cookie_b in first.cookies


def test_cookie_namespace_separates_mock_and_production_and_resolves_symlinks(tmp_path: Path) -> None:
    mock = load_config(mock_mode=True)
    production = load_config(mock_mode=False)
    assert SessionCookies(mock.data_dir / "app.db").name != SessionCookies(production.data_dir / "app.db").name
    actual = tmp_path / "actual"
    actual.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    assert SessionCookies(actual / "app.db").name == SessionCookies(alias / "app.db").name


def legacy_cookie(client: TestClient, cfg: AppConfig) -> str:
    token = client.cookies[SessionCookies(cfg.data_dir / "app.db").name]
    client.cookies.clear()
    client.cookies.set("rp_session", token, domain="testserver.local", path="/")
    return token


def test_existing_legacy_cookie_is_migrated_without_relogin_or_restarting_its_ttl(client: TestClient, mock_cfg: AppConfig) -> None:
    api = Api(client)
    original = api.session().json()
    token = legacy_cookie(client, mock_cfg)
    response = api.session()
    assert response.status_code == 200 and response.json()["session_id"] == original["session_id"]
    scoped = SessionCookies(mock_cfg.data_dir / "app.db").name
    assert client.cookies[scoped] == token and client.cookies["rp_session"] == token
    assert response.json()["expires_at"] == original["expires_at"]
    assert "HttpOnly" in response.headers["set-cookie"] and "SameSite=strict" in response.headers["set-cookie"]
    # Legacy compatibility also applies to the state WebSocket before the first REST migration.
    client.cookies.delete(scoped, domain="testserver.local", path="/")
    with client.websocket_connect("/api/v1/stream?client_id=legacy") as ws:
        assert ws.receive_json()["type"] == "snapshot"
    assert api.login().json()["mode"] == "active"


def test_invalid_scoped_cookie_never_falls_back_to_a_valid_legacy_cookie(client: TestClient, mock_cfg: AppConfig) -> None:
    legacy_cookie(client, mock_cfg)
    scoped = SessionCookies(mock_cfg.data_dir / "app.db").name
    client.cookies.set(scoped, "invalid-scoped-token", domain="testserver.local", path="/")
    assert Api(client).session().status_code == 401


def test_logout_revokes_a_legacy_session_without_deleting_shared_cookies(client: TestClient, mock_cfg: AppConfig) -> None:
    token = legacy_cookie(client, mock_cfg)
    assert Api(client).logout().status_code == 204
    assert client.cookies["rp_session"] == token
    assert Api(client).session().status_code == 401
    assert Api(client).runtime.auth.list_sessions().sessions == []


def test_foreign_legacy_cookie_is_not_migrated(anon_client: TestClient) -> None:
    anon_client.cookies.set("rp_session", "belongs-to-another-database")
    response = Api(anon_client).session()
    assert response.status_code == 401 and "set-cookie" not in response.headers


@pytest.mark.parametrize("downtime_s", [30, 301])
@pytest.mark.parametrize("disconnect_before_stop", [False, True])
async def test_restart_preserves_the_offline_deadline(
    tmp_path: Path, downtime_s: int, disconnect_before_stop: bool
) -> None:
    now = [datetime(2026, 12, 16, tzinfo=timezone.utc)]
    path = tmp_path / "app.db"

    def service(store: AppStore) -> AuthService:
        return AuthService(store, BuiltinAccountProvider("test-password"), ttl_s=43200, grace_s=300, clock=lambda: now[0])

    store = AppStore(path)
    auth = service(store)
    auth.start()
    try:
        result = await auth.login("admin", "test-password", client_ip="127.0.0.1", user_agent=None, current_token=None)
        session = auth.resolve(result.token)
        auth.attach(session, "same-tab")
        now[0] += timedelta(seconds=60)
        if disconnect_before_stop:
            auth.detach(session, "same-tab")
        auth.stop()
        expected_deadline = now[0] + timedelta(seconds=300)
        assert auth.seats.get("admin").grace_expires_at == expected_deadline
    finally:
        auth.stop()
        store.close()

    # Repeated restarts cannot give a fresh 300 seconds to an already offline holder.
    now[0] += timedelta(seconds=downtime_s)
    for _ in range(2):
        store = AppStore(path)
        auth = service(store)
        auth.start()
        try:
            restored = auth.resolve(result.token)
            if downtime_s < 300:
                assert auth.is_active(restored)
                assert auth.seats.get("admin").grace_expires_at == expected_deadline
                assert 268 <= auth.seats.grace_remaining(restored.session_id) <= 270
            else:
                assert not auth.is_active(restored)
                assert auth.view(restored).account_free
                assert auth.seats.get("admin").release_reason == "offline"
                # The same proven session can still reconnect and recover a free seat.
                auth.attach(restored, "same-tab")
                assert auth.is_active(restored)
                auth.detach(restored, "same-tab")
                now[0] += timedelta(seconds=301)
        finally:
            auth.stop()
            store.close()


async def test_upgrade_releases_legacy_offline_seats_using_last_seen(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    old = datetime(2026, 12, 16, tzinfo=timezone.utc)
    # Construct an actual v3 database, including its existing sessions and seat.
    db = sqlite3.connect(path)
    for version, script in MIGRATIONS:
        if version > 3:
            break
        db.executescript(script)
        db.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, old.isoformat()))
    db.execute(
        "INSERT INTO auth_sessions (session_id, token_hash, account, display_name, created_at, expires_at, last_seen_at) "
        "VALUES ('legacy', 'legacy-hash', 'admin', 'admin', ?, ?, ?)",
        (old.isoformat(), (old + timedelta(hours=12)).isoformat(), old.isoformat()),
    )
    db.execute("INSERT INTO auth_seats VALUES ('admin', 'legacy', 'legacy', NULL, ?)", (old.isoformat(),))
    db.commit()
    db.close()
    store = AppStore(path)
    auth = AuthService(
        store, BuiltinAccountProvider("test"), ttl_s=43200, grace_s=300, clock=lambda: old + timedelta(minutes=10)
    )
    auth.start()
    try:
        assert auth.seats.get("admin").holder is None
        assert auth.seats.get("admin").release_reason == "offline"
    finally:
        auth.stop()
        store.close()


async def test_live_presence_is_checkpointed_for_abrupt_exit_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from rp_app.auth.sessions import SessionRegistry

    monkeypatch.setattr(SessionRegistry, "TOUCH_WRITE_INTERVAL_S", 0.01)
    now = [datetime(2026, 12, 16, tzinfo=timezone.utc)]
    path = tmp_path / "app.db"
    store = AppStore(path)
    auth = AuthService(
        store, BuiltinAccountProvider("test"), ttl_s=43200, grace_s=300, clock=lambda: now[0]
    )
    auth.start()
    try:
        result = await auth.login("admin", "test", client_ip="127.0.0.1", user_agent=None, current_token=None)
        session = auth.resolve(result.token)
        auth.attach(session, "live-tab")
        now[0] += timedelta(hours=1)
        for _ in range(100):
            if store.list_auth_sessions()[0]["last_seen_at"] == now[0].isoformat():
                break
            await asyncio.sleep(0.01)
        assert store.list_auth_sessions()[0]["last_seen_at"] == now[0].isoformat()
        assert store.list_auth_seats()[0]["grace_expires_at"] is None
        # Copy persisted state while it is online to simulate a process lost before shutdown.
        snapshot = tmp_path / "crashed.db"
        with sqlite3.connect(path) as source, sqlite3.connect(snapshot) as dest:
            source.backup(dest)
    finally:
        auth.stop()
        store.close()

    now[0] += timedelta(seconds=60)
    store = AppStore(snapshot)
    recovered = AuthService(
        store, BuiltinAccountProvider("test"), ttl_s=43200, grace_s=300, clock=lambda: now[0]
    )
    recovered.start()
    try:
        assert recovered.is_active(recovered.resolve(result.token))
        assert 239 <= recovered.seats.grace_remaining(session.session_id) <= 240
    finally:
        recovered.stop()
        store.close()
