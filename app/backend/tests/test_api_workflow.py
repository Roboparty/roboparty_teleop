"""End-to-end API, WebSocket, operator lease, guard, and capture lifecycle tests."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import gzip
from pathlib import Path
import time
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from starlette.requests import Request

from rp_app.config import load_config
from rp_app.contracts import CommandRequest
from rp_app.export_schemas import export_all
from rp_app.gateway import AppRuntime, create_app
from rp_app.gateway import proxy
from rp_app.robotlink import DiskUsage, RecordingStatusFact
from rp_app.teleop.service import TeleopCommandResult
from rp_app.workflow.engine import WorkflowError
from support.waiting import eventually


def _post_cmd(
    client: TestClient,
    cmd: str,
    *,
    client_id: str = "cli-a",
    args: dict | None = None,
    confirm_token: str | None = None,
    command_id: str | None = None,
):
    body = {"command_id": command_id or uuid.uuid4().hex, "args": args or {}}
    if confirm_token:
        body["confirm_token"] = confirm_token
    return client.post(
        f"/api/v1/commands/{cmd}",
        json=body,
        headers={"X-RP-Client-Id": client_id},
    )


def _confirm_and_run(client: TestClient, cmd: str, *, client_id: str = "cli-a", args: dict | None = None):
    first = _post_cmd(client, cmd, client_id=client_id, args=args)
    assert first.status_code == 409, first.text
    payload = first.json()
    assert payload["code"] == "confirm_required"
    token = payload["confirm"]["token"]
    second = _post_cmd(client, cmd, client_id=client_id, args=args, confirm_token=token)
    assert second.status_code == 200, second.text
    return second.json()


def _wait_until(client: TestClient, predicate, *, timeout_s: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = {}
    while time.monotonic() < deadline:
        last = client.get("/api/v1/state").json()
        if predicate(last):
            return last
        time.sleep(0.03)
    raise AssertionError(f"Condition not met within {timeout_s}s. Last capture mode={last.get('capture', {}).get('mode')}")


def test_operator_lease_and_command_idempotency(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        assert client.post("/api/v1/operator/claim", headers={"X-RP-Client-Id": "cli-a"}).status_code == 200

        # Non-operator receives 403 NOT_OPERATOR.
        blocked = _post_cmd(client, "batch_rename", client_id="cli-b", args={"name": "hijack"})
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "NOT_OPERATOR"

        # Idempotent replay returns exact same receipt without double execution.
        cid = "idem-rename-1"
        r1 = _post_cmd(client, "batch_rename", client_id="cli-a", args={"name": "20261208-专场"}, command_id=cid)
        r2 = _post_cmd(client, "batch_rename", client_id="cli-a", args={"name": "20261208-另一名"}, command_id=cid)
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["rev"] == r2.json()["rev"]
        assert client.get("/api/v1/state").json()["capture"]["batch"]["name"] == "20261208-专场"

        # Takeover by cli-b succeeds.
        assert client.post("/api/v1/operator/claim", headers={"X-RP-Client-Id": "cli-b"}).status_code == 200
        assert _post_cmd(client, "batch_rename", client_id="cli-b", args={"name": "20261208-接管"}).status_code == 200


def test_default_data_dirs_and_takeover_configuration(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("RP_APP_DATA_DIR", raising=False)
    monkeypatch.delenv("RP_APP_TAKEOVER_STOP", raising=False)
    mock = load_config(mock_mode=True)
    production = load_config(mock_mode=False)
    assert mock.data_dir == mock.backend_dir / "data" / "mock"
    assert production.data_dir == production.backend_dir / "data" / "production"
    assert not production.takeover_stop_enabled
    monkeypatch.setenv("RP_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RP_APP_TAKEOVER_STOP", "1")
    override = load_config(mock_mode=False)
    assert override.data_dir == tmp_path
    assert override.takeover_stop_enabled


async def test_preview_proxy_returns_decoded_content_with_matching_headers(monkeypatch) -> None:
    payload = b"window.previewReady = true;"
    compressed = gzip.compress(payload)
    async_client = httpx.AsyncClient

    def send(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/assets/preview.js"
        return httpx.Response(200, content=compressed, headers={
            "content-encoding": "gzip",
            "content-length": str(len(compressed)),
            "content-type": "application/javascript",
        })

    monkeypatch.setattr(proxy.httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(send), **kwargs))

    async def receive():
        return {"type": "http.request", "body": b""}

    request = Request({"type": "http", "method": "GET", "path": "/assets/preview.js", "headers": []}, receive)
    response = await proxy.proxy_http_preview(request, "http://127.0.0.1:8083", "assets/preview.js")
    assert response.body == payload
    assert "content-encoding" not in response.headers
    assert response.headers["content-length"] == str(len(payload))
    assert response.headers["content-type"] == "application/javascript"


def test_full_capture_lifecycle_with_web_enable_and_review_restore_notice(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        # WebSocket initial snapshot test.
        with client.websocket_connect("/api/v1/stream?client_id=cli-a") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "snapshot"
            assert hello["data"]["capture"]["mode"] == "not_ready"

        # 1. Select task.
        assert _post_cmd(client, "task_select", args={"taskId": "t_pick_cup"}).status_code == 200

        # 2. Robot enable via web mode: step-by-step Triggers do NOT auto-pass item #3.
        assert _post_cmd(client, "select_robot_mode", args={"mode": "web"}).status_code == 200
        _confirm_and_run(client, "robot_control", args={"action": "enable"})
        _confirm_and_run(client, "robot_control", args={"action": "reset"})
        _confirm_and_run(client, "robot_control", args={"action": "start_inference"})

        st = client.get("/api/v1/state").json()["capture"]
        robot_check = next(c for c in st["checks"] if c["id"] == "robot")
        assert robot_check["pass"] is False  # Safety contract: manual confirmation still required!
        assert robot_check["enable_select"]["last_result"]["action"] == "start_inference"

        # Confirm robotReady manually -> passes item #3.
        assert _post_cmd(client, "set_check", args={"field": "robotReady", "value": True}).status_code == 200

        # stop_inference runs without confirm and immediately invalidates robotReady.
        assert _post_cmd(client, "robot_control", args={"action": "stop_inference"}).status_code == 200
        st = client.get("/api/v1/state").json()["capture"]
        assert next(c for c in st["checks"] if c["id"] == "robot")["pass"] is False

        # Re-start inference and re-confirm robotReady.
        _confirm_and_run(client, "robot_control", args={"action": "start_inference"})
        assert _post_cmd(client, "set_check", args={"field": "robotReady", "value": True}).status_code == 200

        # 3. Select input device PN-Link (starts with publish=True since robotReady is confirmed).
        assert _post_cmd(client, "select_device", args={"device": "pnlink"}).status_code == 200

        # 4. Run PN-Link calibration wizard.
        assert _post_cmd(client, "calib_open").status_code == 200
        assert _post_cmd(client, "calib_ready", args={"value": True}).status_code == 200
        assert _post_cmd(client, "calib_start").status_code == 200
        _wait_until(client, lambda s: next(c for c in s["capture"]["checks"] if c["id"] == "calib")["pass"] is True)
        assert _post_cmd(client, "calib_close").status_code == 200

        # 5. Confirm preview -> all 7 checks pass -> ready!
        assert _post_cmd(client, "set_check", args={"field": "previewOk", "value": True}).status_code == 200
        st = client.get("/api/v1/state").json()["capture"]
        assert st["mode"] == "ready"
        assert st["pass_count"] == 7

        # 6. Start batch from precheck.
        assert _post_cmd(
            client,
            "batch_start",
            args={"target": "2", "wearer": "张三", "meta": {"instruction": "拿起杯子", "hands": "both"}},
        ).status_code == 200

        # 7. Follow -> wait transition -> Record -> Mark -> Stop & Save.
        assert _post_cmd(client, "follow").status_code == 200
        _wait_until(client, lambda s: s["capture"]["beats"]["primary"]["cmd"] == "record_start")
        assert _post_cmd(client, "record_start").status_code == 200
        _wait_until(client, lambda s: s["capture"]["statusbar"]["recording"]["text"] == "录制中")

        assert _post_cmd(client, "mark", args={"tag": "抖动"}).status_code == 200
        assert "抖动" in client.get("/api/v1/state").json()["capture"]["marked_tags"]

        assert _post_cmd(client, "stop_save").status_code == 200
        st = _wait_until(client, lambda s: s["capture"]["review"] is not None)["capture"]
        assert st["mode"] == "capturing"  # Manual entry into review (not auto-switched).

        # Open review BEFORE restoring -> formal 7034cfe requirement: robot_following is True and restore is allowed!
        assert _post_cmd(client, "open_review").status_code == 200
        st = client.get("/api/v1/state").json()["capture"]
        assert st["mode"] == "review"
        assert st["review"]["robot_following"] is True

        # Restore from review card, wait standby, then accept segment.
        assert _post_cmd(client, "restore").status_code == 200
        _wait_until(client, lambda s: s["capture"]["review"]["robot_following"] is False and s["capture"]["review"]["robot_restoring"] is False)
        assert _post_cmd(client, "accept", args={"completion": "成功", "tags": ["抖动"], "note": "首段正常"}).status_code == 200

        st = client.get("/api/v1/state").json()["capture"]
        assert st["mode"] == "ready"
        assert st["batch"]["done"] == 1
        assert st["batch"]["task_done"] == 25  # 24 base + 1 current batch

        # 8. End batch wizard enforces strict 5-step lock order.
        assert _post_cmd(client, "wizard_open").status_code == 200
        assert _post_cmd(client, "exit_teleop").status_code == 409  # Step 2 not checked yet.
        assert _post_cmd(client, "wizard_set", args={"field": "robotSupported", "value": True}).status_code == 200
        assert _post_cmd(client, "exit_teleop").status_code == 200
        assert _post_cmd(client, "wizard_set", args={"field": "boardClosed", "value": True}).status_code == 200
        res_close = _post_cmd(client, "wizard_close")
        assert res_close.status_code == 200
        assert res_close.json()["data"]["finished"] is True

        # New draft batch auto-created, cumulative task done persisted as 25.
        st = client.get("/api/v1/state").json()["capture"]
        assert st["batch"]["state"] == "draft"
        assert st["batch"]["task"] is None
        pick_opt = next(o for o in st["batch"]["task_options"] if o["id"] == "t_pick_cup")
        assert pick_opt["done"] == 25


def test_disk_alert_orphan_recording_and_schema_export(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        rt = app.state.runtime
        # Simulate low board disk space (< 3 segs at 0.6 GB/seg).
        rt.robot.last_disk = DiskUsage(board_gb=1.0, local_gb=40.0, checked_mono=time.monotonic())
        rt.workflow.capture.evaluate_disk_low()
        rt.hub.publish_state_change("capture")
        st = client.get("/api/v1/state").json()["capture"]
        assert st["disk_alert"] is not None
        assert st["disk_alert"]["segs"] == 1

        # Simulate orphan recording on robot while in draft batch -> select_device prompts resolve.
        rt.robot.status = RecordingStatusFact(
            state="recording", session_id="first-session", request_id="foreign-req",
            received_mono=time.monotonic(), probe_available=True,
        )
        rt.workflow.on_robot_status(rt.robot.status)
        rt.hub.publish_state_change("capture")
        res = _post_cmd(client, "select_device", args={"device": "pnlink"})
        assert res.status_code == 409
        confirm = res.json()["confirm"]
        assert confirm["code"] == "ORPHAN_RECORDING"
        assert confirm["resolve_cmd"] == "orphan_stop"

        assert _post_cmd(client, "orphan_stop").status_code == 409
        rt.robot.status = replace(rt.robot.status, request_id="other-req")
        rt.workflow.on_robot_status(rt.robot.status)
        stale = _post_cmd(client, "orphan_stop", confirm_token=confirm["token"])
        assert stale.status_code == 409 and stale.json()["code"] == "STALE_CONFIRM_TOKEN"
        assert rt.robot.status.state == "recording"
        rt.robot.status = replace(rt.robot.status, session_id="replacement-session")
        rt.workflow.on_robot_status(rt.robot.status)
        stopped = _confirm_and_run(client, "orphan_stop")
        assert stopped["data"]["session_id"] == "replacement-session"
        assert client.get("/api/v1/state").json()["capture"]["rec_unknown"] is False

    # Schema export check (06-engineering.md §6.2-6.3).
    openapi_path, ws_path = export_all(tmp_path / "schemas")
    assert openapi_path.is_file() and ws_path.is_file()
    assert "StreamSnapshotMessage" in ws_path.read_text(encoding="utf-8")


def test_trial_batch_single_segment_and_stale_confirm_rejection(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        # Select trial mode (skips precheck), complete readiness.
        assert _post_cmd(client, "trial_select").status_code == 200
        assert _post_cmd(client, "select_robot_mode", args={"mode": "board"}).status_code == 200
        assert _post_cmd(client, "set_check", args={"field": "robotReady", "value": True}).status_code == 200
        assert _post_cmd(client, "select_device", args={"device": "pico"}).status_code == 200
        assert _post_cmd(client, "set_check", args={"field": "calibrated", "value": True}).status_code == 200
        assert _post_cmd(client, "set_check", args={"field": "previewOk", "value": True}).status_code == 200

        assert _post_cmd(client, "batch_start").status_code == 200

        # Request soft-limit confirm for RECORD_BEFORE_FOLLOW, then mutate rev so token becomes stale.
        c1 = _post_cmd(client, "record_start")
        assert c1.status_code == 409
        token = c1.json()["confirm"]["token"]
        assert _post_cmd(client, "batch_rename", args={"name": "20261208-体验"}).status_code == 200
        stale = _post_cmd(client, "record_start", confirm_token=token)
        assert stale.status_code == 409
        assert stale.json()["code"] == "STALE_CONFIRM_TOKEN"

        # Normal single segment in trial batch -> accept auto-opens end wizard.
        assert _post_cmd(client, "follow").status_code == 200
        _wait_until(client, lambda s: s["capture"]["beats"]["primary"]["cmd"] == "record_start")
        assert _post_cmd(client, "record_start").status_code == 200
        _wait_until(client, lambda s: s["capture"]["statusbar"]["recording"]["text"] == "录制中")
        assert _post_cmd(client, "stop_save").status_code == 200
        _wait_until(client, lambda s: s["capture"]["review"] is not None)
        assert _post_cmd(client, "restore").status_code == 200
        _wait_until(client, lambda s: s["capture"]["review"]["robot_following"] is False and s["capture"]["review"]["robot_restoring"] is False)
        assert _post_cmd(client, "open_review").status_code == 200
        assert _post_cmd(client, "accept", args={"completion": "成功"}).status_code == 200

        st = client.get("/api/v1/state").json()["capture"]
        assert st["wizard"] is not None
        assert st["wizard"]["summary"]["trial"] is True

        # Closing wizard early leaves main CTA as "结束体验", and follow/record_start are hard-blocked (TRIAL_DONE).
        assert _post_cmd(client, "wizard_close").status_code == 200
        st = client.get("/api/v1/state").json()["capture"]
        assert st["beats"]["primary"]["cmd"] == "wizard_open"
        assert st["beats"]["primary"]["label"] == "结束体验"
        blocked = _post_cmd(client, "follow")
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "TRIAL_DONE"


def test_pose_assets_and_spa_static_hosting(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        pose = client.get("/api/v1/pose-assets/v_pose.webp")
        assert pose.status_code == 200
        assert pose.headers["content-type"] == "image/webp"

        assert client.get("/api/v1/pose-assets/../evil.webp").status_code == 404
        assert client.get("/api/v1/unknown-endpoint").status_code == 404

        if cfg.web_dist_dir.is_dir():
            spa = client.get("/capture")
            assert spa.status_code == 200
            assert "no-cache" in spa.headers.get("cache-control", "")
            assert '<div id="root"></div>' in spa.text


def test_local_only_guard_covers_http_and_every_websocket(tmp_path: Path) -> None:
    from starlette.websockets import WebSocketDisconnect

    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app, client=("192.168.1.20", 50000)) as lan_client:
        assert lan_client.get("/api/v1/health").status_code == 403
        for path in ("/api/v1/stream", "/preview/websocket"):
            with pytest.raises(WebSocketDisconnect) as exc:
                with lan_client.websocket_connect(path):
                    pass
            assert exc.value.code == 1008

    lan_cfg = replace(cfg, allow_lan=True)
    with TestClient(create_app(lan_cfg, fast_mock=True), client=("192.168.1.20", 50000)) as lan_client:
        assert lan_client.get("/api/v1/health").status_code == 200


def test_access_errors_share_flat_error_detail_shape(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    app = create_app(cfg, fast_mock=True)

    with TestClient(app) as client:
        missing = client.post("/api/v1/operator/claim")
        assert missing.status_code == 400
        assert missing.json()["code"] == "MISSING_CLIENT_ID"

        assert client.post("/api/v1/operator/claim", headers={"X-RP-Client-Id": "cli-a"}).status_code == 200
        blocked = client.post(
            "/api/v1/tasks",
            json={"id": "t-x", "name": "x", "target": 1},
            headers={"X-RP-Client-Id": "cli-b"},
        )
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "NOT_OPERATOR"


def test_restart_restores_pending_review_and_ignores_saved_replay(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    first = AppRuntime(cfg)
    batch = first.store.get_active_batch()
    assert batch is not None
    for seq, status in enumerate(("accepted", "pending_accept"), start=1):
        first.store.save_segment({"session_id": status, "batch_id": batch["id"], "seq": seq, "status": status})
    first.store.set_setting("active_segment", {"batch_id": batch["id"], "segment": {
        "seq": 2, "trial": False, "request_id": "req-interrupted", "session_id": "pending_accept",
        "marks": [{"tag": "抖动", "elapsed_s": 1.2}],
    }})
    first.store.close()

    app = create_app(cfg, fast_mock=True)
    with TestClient(app) as client:
        rt = app.state.runtime
        for session_id in ("accepted", "pending_accept", "accepted"):
            rt.workflow.on_robot_status(RecordingStatusFact(
                state="idle", result="saved", session_id=session_id, probe_available=True,
            ))
        assert _post_cmd(client, "open_review").json()["data"]["session_id"] == "pending_accept"
        review = client.get("/api/v1/state").json()["capture"]["review"]
        assert review["marks"][0]["tag"] == "抖动"
        assert rt.store.get_setting("active_segment") is None
        assert [segment["status"] for segment in rt.store.list_batch_segments(batch["id"])] == [
            "accepted", "pending_accept",
        ]


async def test_restart_reconciles_owned_save_and_keeps_live_marks(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    first = AppRuntime(cfg, fast_mock=True)
    capture = first.workflow
    assert capture is not None
    capture.state.batch.batch["state"] = "open"
    first.store.save_batch(capture.state.batch.batch)
    first.teleop.status = "running"
    first.teleop.run_id = "previous-run"
    capture.on_robot_status(RecordingStatusFact(state="idle", session_id="external", result="saved"))
    capture.on_teleop_event("teleop_control", {
        "source": "gamepad", "action": "RECORD_START", "ok": True, "request_id": "owned",
    })
    board = RecordingStatusFact(
        state="recording", request_id="owned", session_id="owned-session", probe_available=True,
        received_mono=time.monotonic(),
    )
    capture.on_robot_status(board)
    await capture.execute_command("mark", {"tag": "抖动"})
    capture.shutdown_timers()
    first.store.close()

    second = AppRuntime(cfg, fast_mock=True)
    recovered = second.workflow
    assert recovered is not None
    try:
        second.robot.status = board
        recovered.on_robot_status(board)
        assert recovered.state.recording.orphan is not None and recovered.state.recording.orphan.session_id == "owned-session"
        assert not recovered.state.recording.is_recording_like(
            teleop_status=second.teleop.status, teleop_run_id=second.teleop.run_id,
        )
        recovered.on_robot_status(replace(board, state="idle", result="saved"))
        await asyncio.sleep(0)
        review = recovered.state.recording.review
        assert review is not None and review.session_id == "owned-session"
        assert review.seq == 1 and review.trial and review.marks[0]["tag"] == "抖动"
        assert second.store.list_segment_marks("owned-session")[0]["tag"] == "抖动"
        assert second.store.get_setting("active_segment") is None
    finally:
        await second.stop()


@pytest.mark.parametrize("waiting_state", ["idle", "starting"])
async def test_start_timeout_and_recording_ownership(tmp_path: Path, monkeypatch, waiting_state: str) -> None:
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), record_start_timeout_s=0.02)
    rt = AppRuntime(cfg)
    capture = rt.workflow
    assert capture is not None
    rt.teleop.status = "running"
    rt.teleop.run_id = "test-run"
    fact = RecordingStatusFact(state=waiting_state, request_id="local" if waiting_state == "starting" else "", probe_available=True)

    async def send_command(command: str) -> TeleopCommandResult:
        assert command == "record_start"
        capture.on_robot_status(fact)
        capture.on_teleop_event("teleop_control", {
            "source": "keyboard", "action": "RECORD_START", "ok": True, "request_id": "local",
        })
        return TeleopCommandResult(ok=True, status="confirmed")

    monkeypatch.setattr(rt.teleop, "send_command", send_command)
    try:
        assert (await capture.capture.cmd_record_start({}, "test"))["request_id"] == "local"
        with pytest.raises(WorkflowError) as blocked:
            await capture.execute_command("record_start")
        assert blocked.value.detail.code == "BUSY"
        assert capture.state.recording.start_timeout_timer is not None
        await capture.state.recording.start_timeout_timer
        assert capture.state.recording.result_unknown
        capture.on_robot_status(replace(fact, state="idle", request_id="foreign", session_id="foreign", result="saved"))
        assert capture.state.recording.review is None
        assert rt.store.list_batch_segments(capture.state.batch.batch["id"])[0]["origin"] == "external"
        capture.on_robot_status(replace(fact, state="recording", request_id="local", session_id="owned"))
        assert not capture.state.recording.result_unknown
        assert capture.state.recording.seg is not None and capture.state.recording.seg.session_id == "owned"
        with pytest.raises(WorkflowError) as forbidden:
            await capture.execute_command("robot_control", {"action": "reset"})
        assert forbidden.value.detail.code == "RECORDING_ACTIVE"
        rt.robot.status = replace(fact, state="idle", request_id="foreign", received_mono=time.monotonic())
        await capture.execute_command("refresh_status")
        assert capture.state.recording.result_unknown
        assert capture.state.recording.seg is not None and capture.state.recording.seg.session_id == "owned"
    finally:
        capture.shutdown_timers()
        rt.store.close()


async def test_concurrent_retries_share_one_execution(tmp_path: Path, monkeypatch) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    execute = rt.workflow.execute_command

    async def blocking_command(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return await execute(*args, **kwargs)

    monkeypatch.setattr(rt.workflow, "execute_command", blocking_command)
    command = CommandRequest(args={"name": "重试测试"})
    first = asyncio.create_task(rt.commands.run("operator", "same-id", "batch_rename", command))
    await started.wait()
    second = asyncio.create_task(rt.commands.run("operator", "same-id", "batch_rename", command))
    await asyncio.sleep(0)
    release.set()
    try:
        assert await first == await second
        assert calls == 1
        invalid = CommandRequest(args={"device": "invalid"})
        rejected = await rt.commands.run("operator", "failed-id", "select_device", invalid)
        replay = await rt.commands.run("operator", "failed-id", "select_device", invalid)
        assert rejected is replay
        assert calls == 2
    finally:
        await rt.stop()


def test_robot_confirmation_survives_unrelated_state_updates(tmp_path: Path) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    with TestClient(app) as client:
        rt = app.state.runtime
        assert _post_cmd(client, "select_robot_mode", args={"mode": "web"}).status_code == 200
        args = {"action": "reset"}
        initial = _post_cmd(client, "robot_control", args=args)
        assert initial.status_code == 409
        token = initial.json()["confirm"]["token"]
        rev = client.get("/api/v1/state").json()["rev"]
        rt.workflow.on_robot_status(replace(rt.robot.status, received_mono=time.monotonic()))
        assert _post_cmd(client, "batch_rename", args={"name": "名称已更新"}).status_code == 200
        assert client.get("/api/v1/state").json()["rev"] > rev
        confirmed = _post_cmd(client, "robot_control", args=args, confirm_token=token)
        assert confirmed.status_code == 200
        assert confirmed.json()["data"]["status"] == "succeeded"


async def test_wrap_up_reports_stop_failure_and_completes_restore(tmp_path: Path, monkeypatch) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    capture = rt.workflow
    assert capture is not None
    rt.teleop.status = "running"
    rt.teleop.run_id = "test-run"
    capture.state.batch.batch["state"] = "open"
    capture.state.teleop.phase = "following"
    capture.on_teleop_event("teleop_control", {
        "source": "gamepad", "action": "RECORD_START", "ok": True, "request_id": "owned",
    })
    capture.on_robot_status(RecordingStatusFact(
        state="recording", request_id="owned", session_id="capture", probe_available=True,
    ))
    send = rt.teleop.send_command

    async def send_command(command: str) -> TeleopCommandResult:
        if command == "record_stop":
            return TeleopCommandResult(ok=False, status="failed", code="REJECTED", message="模拟板端拒绝停止")
        return await send(command)

    monkeypatch.setattr(rt.teleop, "send_command", send_command)
    try:
        receipt = await rt.commands.run("operator", "wrap-id", "wrap_up", CommandRequest())
        assert receipt.status == "failed"
        assert receipt.error.code == "WRAP_UP_FAILED"
        assert receipt.data == {"stop_error": "模拟板端拒绝停止", "restore_error": None}
        assert capture.state.teleop.phase == "restoring"
        assert any("停止并保存失败" in entry.text for entry in capture.state.activity.log)
    finally:
        await rt.stop()


async def test_batch_start_rechecks_board_after_disk_refresh(tmp_path: Path, monkeypatch) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    capture = rt.workflow
    assert capture is not None
    rt.teleop.device = "pnlink"
    await capture.execute_command("task_select", {"taskId": "t_pick_cup"})
    refresh_started = asyncio.Event()
    resume = asyncio.Event()
    refresh_disk = rt.robot.refresh_disk

    async def delayed_refresh() -> DiskUsage:
        refresh_started.set()
        await resume.wait()
        return await refresh_disk()

    monkeypatch.setattr(rt.robot, "refresh_disk", delayed_refresh)
    first_start = asyncio.create_task(rt.commands.run("operator", "start-batch", "batch_start", CommandRequest()))
    try:
        await refresh_started.wait()
        second = await rt.commands.run("operator", "different-id", "batch_start", CommandRequest())
        assert second.status_code == 409 and b"BUSY" in second.body
        rt.robot.status = RecordingStatusFact(
            state="recording", request_id="foreign", session_id="board", probe_available=True,
            received_mono=time.monotonic(),
        )
        capture.on_robot_status(rt.robot.status)
        resume.set()
        response = await first_start
        assert response.status_code == 409 and b"ORPHAN_RECORDING" in response.body
        assert capture.state.batch.batch["state"] == "draft"
        assert rt.teleop.run_id is None
    finally:
        resume.set()
        await rt.stop()


async def test_pico_stationary_controllers_stay_ready_without_false_incomplete(tmp_path: Path) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    capture = rt.workflow
    assert capture is not None
    try:
        await rt.start()
        await capture.execute_command("select_device", {"device": "pico"})
        rt.teleop.facts.legacy_controller_freshness = True

        # Stationary PICO controllers in stand mode while body stays live must NOT show incomplete or input fault.
        for side in ("left", "right"):
            rt.teleop.facts.lanes[side] = {"health": "waiting/stale", "reason": "publication permitted", "arm": "requires-A"}
            capture.on_teleop_event("teleop_state", {"channel": side, "health": "waiting/stale", "reason": "publication permitted"})

        snap = rt.hub.snapshot().capture
        dev_item = next(c for c in snap.checks if c.id == "device")
        assert dev_item.pass_ is True
        assert dev_item.device_select is not None and dev_item.device_select.ok is True
        assert "静止待机" in dev_item.summary
        assert capture.state.teleop.input_fault_channel is None
        assert snap.statusbar.input.text == "已连接"

        # A real body outage must immediately fail device readiness and mark body fault.
        rt.teleop.facts.lanes["body"] = {"health": "waiting/stale", "reason": "publication permitted", "arm": "requires-A"}
        capture.on_teleop_event("teleop_state", {"channel": "body", "health": "waiting/stale", "reason": "publication permitted"})
        snap = rt.hub.snapshot().capture
        dev_item = next(c for c in snap.checks if c.id == "device")
        assert dev_item.pass_ is False
        assert dev_item.device_select is not None and dev_item.device_select.ok is False
        assert capture.state.teleop.input_fault_channel == "body"

        # Once body recovers, stationary controllers return to idle and fault clears.
        rt.teleop.facts.lanes["body"] = {"health": "live", "reason": "publication permitted", "arm": "requires-A"}
        capture.on_teleop_event("teleop_state", {"channel": "body", "health": "live", "reason": "publication permitted"})
        snap = rt.hub.snapshot().capture
        dev_item = next(c for c in snap.checks if c.id == "device")
        assert dev_item.pass_ is True
        assert capture.state.teleop.input_fault_channel is None
    finally:
        await rt.stop()


async def test_hardware_controls_stay_locked_until_ready_and_batch_open(tmp_path: Path) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    capture = rt.workflow
    assert capture is not None
    try:
        await rt.start()
        await capture.execute_command("task_select", {"taskId": "t_pick_cup"})
        await capture.execute_command("select_robot_mode", {"mode": "board"})
        await capture.execute_command("set_check", {"field": "robotReady", "value": True})
        await capture.execute_command("select_device", {"device": "pico"})

        # Checklist not yet complete (calib & preview unchecked) -> hardware controls locked.
        await asyncio.sleep(0)
        assert rt.teleop.facts.hardware_controls_unlocked is False
        assert rt.hub.snapshot().capture.mode == "not_ready"

        # Stray PICO A or X before readiness must NOT kick the UI into capturing.
        rt.teleop.facts.mode = "follow"
        capture.on_teleop_event("teleop_control", {
            "source": "pico", "seq": 1, "action": "A", "ok": True,
            "mode_before": "stand", "mode": "follow", "publish": True,
        })
        await eventually(lambda: rt.teleop.facts.mode == "stand")
        assert capture.state.teleop.phase == "standby"
        assert rt.hub.snapshot().capture.mode == "not_ready"

        capture.on_teleop_event("teleop_control", {
            "source": "pico", "seq": 2, "action": "X", "ok": True,
            "mode_before": "stand", "mode": "stand", "publish": True,
        })
        assert capture.state.teleop.phase == "standby"
        assert rt.hub.snapshot().capture.mode == "not_ready"

        # Complete checklist, still draft -> hardware controls STILL locked until batch_start.
        await capture.execute_command("set_check", {"field": "calibrated", "value": True})
        await capture.execute_command("set_check", {"field": "previewOk", "value": True})
        await asyncio.sleep(0)
        assert rt.hub.snapshot().capture.mode == "ready"
        assert rt.teleop.facts.hardware_controls_unlocked is False

        # Start batch -> hardware controls unlock!
        await capture.execute_command("batch_start", {})
        await asyncio.sleep(0)
        assert rt.teleop.facts.hardware_controls_unlocked is True

        # Now PICO A enters following and transitions page to capturing.
        rt.teleop.facts.mode = "follow"
        capture.on_teleop_event("teleop_control", {
            "source": "pico", "seq": 3, "action": "A", "ok": True,
            "mode_before": "stand", "mode": "follow", "publish": True,
        })
        assert capture.state.teleop.phase == "following"
        assert rt.hub.snapshot().capture.mode == "capturing"

        # Recording finishes -> pending review -> hardware controls re-lock!
        capture.on_teleop_event("teleop_control", {
            "source": "pico", "seq": 4, "action": "RECORD_START", "ok": True, "request_id": "req-hw-1",
        })
        capture.on_robot_status(RecordingStatusFact(
            state="recording", request_id="req-hw-1", session_id="sess-hw-1", probe_available=True,
        ))
        capture.on_robot_status(RecordingStatusFact(
            state="idle", request_id="req-hw-1", session_id="sess-hw-1", result="saved",
            elapsed_seconds=5.0, probe_available=True,
        ))
        await asyncio.sleep(0)
        assert capture.state.recording.review is not None
        assert rt.teleop.facts.hardware_controls_unlocked is False

        # Restore to stand and accept review -> hardware controls unlock again!
        capture.on_teleop_event("teleop_control", {
            "source": "pico", "seq": 5, "action": "X", "ok": True,
            "mode_before": "follow", "mode": "stand", "publish": True,
        })
        await eventually(lambda: capture.state.teleop.phase == "standby")
        await capture.execute_command("accept", {"completion": "成功", "tags": []})
        await asyncio.sleep(0)
        assert capture.state.recording.review is None
        assert rt.teleop.facts.hardware_controls_unlocked is True
    finally:
        await rt.stop()


@pytest.mark.asyncio
async def test_open_review_and_restore_log_closure(tmp_path: Path) -> None:
    """Entering review while following logs trial/restore reminders, and restore completion logs standby closure."""
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    rt = AppRuntime(cfg, fast_mock=True)
    await rt.start()
    try:
        capture = rt.workflow
        await capture.execute_command("task_select", {"taskId": "t_pick_cup"})
        await capture.execute_command("select_robot_mode", {"mode": "board"})
        await capture.execute_command("set_check", {"field": "robotReady", "value": True})
        await capture.execute_command("select_device", {"device": "pnlink"})
        await capture.execute_command("set_check", {"field": "calibrated", "value": True})
        await capture.execute_command("set_check", {"field": "previewOk", "value": True})
        await capture.execute_command("batch_start", {"target": 5})

        await capture.execute_command("follow", {}, who="操作员 (页面)")
        await eventually(lambda: capture.state.teleop.phase == "following")
        capture.on_teleop_event("teleop_control", {
            "source": "dj06", "seq": 1, "action": "RECORD_START", "ok": True, "request_id": "req-log-1",
        })
        capture.on_robot_status(RecordingStatusFact(
            state="recording", request_id="req-log-1", session_id="sess-log-1", probe_available=True,
        ))
        capture.on_robot_status(RecordingStatusFact(
            state="idle", request_id="req-log-1", session_id="sess-log-1", result="saved",
            elapsed_seconds=6.0, probe_available=True,
        ))
        await asyncio.sleep(0)

        await capture.execute_command("open_review", {})
        logs = [e.text for e in rt.hub.snapshot().capture.log]
        assert any("首段试采" in text for text in logs)
        assert any("机器人仍在跟随" in text and "更多" in text and "X" in text for text in logs)

        await capture.execute_command("restore", {}, who="操作员 (键盘)")
        logs_mid = [e.text for e in rt.hub.snapshot().capture.log]
        assert any("复原只让目标回站姿" in text for text in logs_mid)

        await eventually(lambda: any(
            (e.text, e.level) == ("目标已回站姿", "ok") for e in rt.hub.snapshot().capture.log
        ))
    finally:
        await rt.stop()


@pytest.mark.asyncio
async def test_wizard_recheck_only_completes_board_step_when_stop_confirmed(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    rt = AppRuntime(cfg, fast_mock=True)
    await rt.start()
    try:
        flow = rt.workflow
        await flow.execute_command("wizard_open", {})
        await flow.execute_command("wizard_set", {"field": "robotSupported", "value": True})
        await flow.execute_command("exit_teleop", {})
        batch_id = rt.hub.snapshot().capture.batch.id

        rt.robot._mock_sessions = dict.fromkeys(cfg.robot.sessions, False)
        rt.robot._mock_ssh_ok = False
        assert (await flow.execute_command("board_services_check", {}))["state"] == "unknown"
        assert rt.store.get_wizard(batch_id)["board_closed"] is False

        rt.robot._mock_ssh_ok = True
        rt.robot._mock_sessions[cfg.robot.sessions[0]] = True
        assert (await flow.execute_command("board_services_check", {}))["state"] == "partial"
        assert rt.store.get_wizard(batch_id)["board_closed"] is False

        rt.robot._mock_sessions[cfg.robot.sessions[0]] = False
        assert (await flow.execute_command("board_services_check", {}))["state"] == "stopped"
        assert rt.store.get_wizard(batch_id)["board_closed"] is True
        assert rt.hub.snapshot().capture.wizard.board_closed is True
    finally:
        await rt.stop()


@pytest.mark.asyncio
async def test_recording_probe_error_is_logged_when_board_sessions_are_running(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    rt = AppRuntime(cfg, fast_mock=True)
    await rt.start()
    try:
        probe_error = "未找到本机 ROS 2 setup: /test/setup.bash"
        fact = RecordingStatusFact(state="unknown", probe_error=probe_error)
        rt.workflow.on_robot_status(RecordingStatusFact(state="unknown"))
        rt.workflow.on_robot_status(fact)
        rt.workflow.on_robot_status(fact)

        capture = rt.hub.snapshot().capture
        link = next(item for item in capture.checks if item.id == "link")
        assert link.board_services.state == "running"
        assert link.pass_ is False
        warnings = [entry for entry in capture.log if probe_error in entry.text]
        assert len(warnings) == 1
        assert warnings[0].level == "warn"
        assert "重新检查" in warnings[0].text
    finally:
        await rt.stop()
