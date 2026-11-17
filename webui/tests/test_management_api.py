"""HTTP permission/validation and mock backend integration."""
import time

import pytest
from fastapi.testclient import TestClient

from rp_webui.app import create_app

BASE = "http://127.0.0.1:8090"
HEADERS = {"Origin": BASE, "X-RP-Console": "1", "X-RP-Client": "test-owner"}


@pytest.fixture
def console(tmp_path, monkeypatch):
    from rp_webui import modes
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    wrapped = create_app(port=8090, mock=True)
    hub = wrapped.app.state.hub
    hub.controller = "test-owner"
    with TestClient(wrapped, base_url=BASE) as client:
        yield client, hub


def wait_job(client, hub, response):
    assert response.status_code == 202, response.text
    ident = response.json()["task_id"]
    for _ in range(300):
        row = hub.jobs.records[ident]
        if row["status"] != "running":
            return row
        time.sleep(0.02)
    raise AssertionError("job timed out")


@pytest.mark.parametrize("path", ["/api/devices/check", "/api/devices/robot/start",
    "/api/devices/robot/stop", "/api/devices/recovery/preview", "/api/data/refresh",
    "/api/data/download", "/api/data/delete/preview", "/api/data/delete/confirm",
    "/api/data/replay/start", "/api/data/replay/stop"])
def test_all_management_writes_require_controller(console, path):
    client, _ = console
    assert client.post(path, json={}, headers={**HEADERS, "X-RP-Client": "viewer"}).status_code == 409
    assert client.post(path, json={}, headers={**HEADERS, "Origin": "http://evil.example"}).status_code == 403


def test_robot_confirmation_and_running_guard(console):
    client, hub = console
    assert client.post("/api/devices/robot/start", json={}, headers=HEADERS).status_code == 400
    hub.runner.status = "running"
    assert client.post("/api/devices/robot/stop", json={"confirmed": True}, headers=HEADERS).status_code == 409
    hub.runner.status = "idle"


def test_mock_check_and_listing(console):
    client, hub = console
    async def forbidden(*args, **kwargs):
        raise AssertionError("mock must never execute a device/transfer command")
    hub.jobs.run_command = forbidden
    for path, payload in [("/api/devices/check", {"mode": "pnlink"}),
                          ("/api/data/refresh", {"location": "local"}),
                          ("/api/data/refresh", {"location": "remote"})]:
        row = wait_job(client, hub, client.post(path, json=payload, headers=HEADERS))
        assert row["status"] == "done", row
    assert "devices" in hub.state() and "data" in hub.state()


def test_invalid_data_parameters(console):
    client, _ = console
    for name in ("../recordings", "-option", "a/b", "", {}, None):
        assert client.post("/api/data/download", json={"name": name}, headers=HEADERS).status_code == 400
    assert client.post("/api/data/delete/preview", json={"name": "test", "location": "remote", "cache_only": True}, headers=HEADERS).status_code == 400


def test_api_delete_preview_confirmation_and_side_isolation(console):
    client, hub = console
    name = "20260101_120000_demo"
    downloaded = wait_job(client, hub, client.post("/api/data/download", json={"name": name}, headers=HEADERS))
    assert downloaded["status"] == "done", downloaded
    cache = wait_job(client, hub, client.post("/api/data/delete/preview",
        json={"name": name, "location": "local", "cache_only": True}, headers=HEADERS))
    assert cache["kind"] == "预览清理缓存范围" and "尚未删除" in cache["message"], cache
    preview = wait_job(client, hub, client.post("/api/data/delete/preview",
        json={"name": name, "location": "local"}, headers=HEADERS))
    assert preview["status"] == "done", preview
    # The job card must describe the scope instead of a bare "操作完成".
    assert preview["kind"] == "预览删除范围" and preview["message"].startswith("已列出本机录制的删除范围"), preview
    token = preview["result"]["token"]
    deleted = wait_job(client, hub, client.post("/api/data/delete/confirm", json={"token": token}, headers=HEADERS))
    assert deleted["status"] == "done", deleted
    replayed = wait_job(client, hub, client.post("/api/data/delete/confirm", json={"token": token}, headers=HEADERS))
    assert replayed["status"] == "failed"
    remote = wait_job(client, hub, client.post("/api/data/refresh", json={"location": "remote"}, headers=HEADERS))
    assert any(row["name"] == name for row in remote["result"]["robot"]["rows"])
    assert remote["message"] == "已刷新机器人录制列表：共 1 条", remote


def test_replay_blocks_data_mutations(console):
    client, hub = console
    original = hub.data.snapshot
    hub.data.snapshot = lambda: {"busy": True}
    assert client.post("/api/data/download", json={"name": "test"}, headers=HEADERS).status_code == 409
    hub.data.snapshot = original
