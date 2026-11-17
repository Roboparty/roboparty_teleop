"""Server safety rules and a full session against the mock teleop process."""

import asyncio
import os

from fastapi.testclient import TestClient
import pytest

from rp_webui import modes
from rp_webui.app import create_app
from rp_webui.teleop import TeleopRunner

BASE = "http://127.0.0.1:8090"
GOOD = {"Origin": BASE, "X-RP-Console": "1"}


@pytest.fixture
def client():
    with TestClient(create_app(port=8090, mock=True), base_url=BASE) as c:
        yield c


def test_page_and_assets(client):
    assert "RP1 遥操控制台" in client.get("/").text
    asset = client.get("/static/app.js")
    assert asset.status_code == 200
    # Browsers must revalidate, otherwise a restarted console can keep running stale UI code.
    assert asset.headers["cache-control"] == "no-cache"


def test_foreign_host_rejected(client):
    assert client.get("/", headers={"Host": "evil.example:8090"}).status_code == 403


def test_cross_origin_post_rejected(client):
    assert client.post("/api/teleop/stop", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/teleop/stop", headers={"Origin": BASE}).status_code == 403, "console header required"


def test_only_controller_may_act(client):
    response = client.post("/api/teleop/key", json={"action": "stand"}, headers={**GOOD, "X-RP-Client": "nobody"})
    assert response.status_code == 409
    assert "只能查看" in response.json()["detail"]


def test_controller_handover():
    from rp_webui.app import Hub

    async def scenario():
        hub = Hub(mock=True)
        first, second = hub.connect("one"), hub.connect("two")
        assert hub.controller == "one"
        hub.claim("two")
        assert hub.controller == "two"
        hub.disconnect("two", second)
        await asyncio.sleep(3.2)
        assert hub.controller == "one", "single remaining page gets control"
        hub.disconnect("one", first)
        await asyncio.sleep(3.2)
        assert hub.controller is None

    asyncio.run(scenario())


def test_mock_session_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("RP_MOCK_FAST", "1")

    async def scenario():
        notices = []
        runner = TeleopRunner(lambda kind, payload: notices.append(payload) if kind == "notice" else None, mock=True)
        options = modes.LaunchOptions.parse({"mode": "pnlink", "dj06": True, "publish": False,
                                             "recording": True, "task": "unit_test"})
        runner.start(options)
        state = runner.state

        async def until(check, timeout=15):
            for _ in range(int(timeout / 0.05)):
                if check():
                    return
                await asyncio.sleep(0.05)
            raise AssertionError(f"timeout; status={runner.status} state={state}")

        await until(lambda: runner.status == "running")
        assert state["devices"]["dj06"]["status"] == "on"
        await until(lambda: state["recording"]["state"] == "idle")
        runner.send("calibrate")
        await until(lambda: state["pn"]["calib"]["phase"] == "done", timeout=30)
        runner.send("follow")
        await until(lambda: state["mode"] == "follow")
        runner.send("publish")
        await until(lambda: state["publish"])
        runner.send("record_start")
        await until(lambda: state["recording"]["state"] == "recording")
        assert state["recording"]["session"].endswith("unit_test")
        runner.send("stand")
        await until(lambda: state["mode"] == "stand")
        runner.send("record_stop")
        await until(lambda: state["recording"]["state"] == "saved")
        runner.request_stop()
        await until(lambda: runner.status in ("exited", "failed"))
        assert runner.status == "exited" and runner.message == "遥操已结束"
        assert runner.log_path.is_file() and "网页按下：跟随 (A)" in runner.log_path.read_text(encoding="utf-8")
        assert any("录制已保存" in n["text"] for n in notices)

    asyncio.run(scenario())


def test_prepared_environment_preserves_teleop_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("RP_MOCK_FAST", "1")
    async def scenario():
        runner = TeleopRunner(lambda *_: None, mock=True)
        options = modes.LaunchOptions.parse({"mode": "pn_demo"})
        captured = {}
        import rp_webui.teleop as teleop
        popen = teleop.subprocess.Popen
        def capture(*args, **kwargs):
            captured.update(kwargs["env"])
            return popen(*args, **kwargs)
        monkeypatch.setattr(teleop.subprocess, "Popen", capture)
        runner.start(options, prepared_env={"ROS_DOMAIN_ID": "0", "ROS_LOCALHOST_ONLY": "0",
                                            "FASTRTPS_DEFAULT_PROFILES_FILE": "/robot.xml"})
        assert captured["ROS_DOMAIN_ID"] == "166"
        assert captured["ROS_LOCALHOST_ONLY"] == "1"
        assert "FASTRTPS_DEFAULT_PROFILES_FILE" not in captured
        assert "VIRTUAL_ENV" not in captured
        await runner.shutdown()
    asyncio.run(scenario())


def test_mock_startup_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("RP_MOCK_FAIL", "1")
    monkeypatch.setenv("RP_MOCK_FAST", "1")

    async def scenario():
        runner = TeleopRunner(lambda *_: None, mock=True)
        runner.start(modes.LaunchOptions.parse({"mode": "pnlink"}))
        for _ in range(200):
            if runner.status in ("exited", "failed"):
                break
            await asyncio.sleep(0.05)
        assert runner.status == "failed"
        assert runner.message.startswith("启动失败") and "动捕网口" in runner.message
        with pytest.raises(RuntimeError):
            runner.send("follow")

    asyncio.run(scenario())
