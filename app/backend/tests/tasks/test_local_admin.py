"""Local admin provisioning, progress persistence and hardware/data isolation."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import time
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
import pytest

from rp_app.config import load_config
from rp_app.gateway import AppRuntime, create_app
from rp_app.library.service import LiveRecording
from rp_app.platform import LocalAdminTaskPlatform, MockTaskPlatform, build_platform
from rp_app.platform.local import LOCAL_ADMIN_TASK_ID
from rp_app.robotlink.recordings_ssh import RemoteListing
from rp_app.store.database import AppStore
from rp_app.tasks import TaskService
from support.api import Api


@pytest.fixture
async def local_service(tmp_path):
    config = load_config(mock_mode=False, data_dir=tmp_path / "data")
    store = AppStore(config.data_dir / "app.db")
    service = TaskService(config, store, build_platform(config), on_change=lambda: None)
    await service.start()
    try:
        yield service
    finally:
        await service.stop()
        store.close()


@pytest.mark.parametrize("mock_mode", [False, True])
def test_default_task_source_is_local_in_both_hardware_modes(tmp_path, monkeypatch, mock_mode):
    monkeypatch.delenv("RP_TASK_SOURCE", raising=False)
    config = load_config(mock_mode=mock_mode, data_dir=tmp_path)
    platform = build_platform(config)
    assert config.task_source == "local"
    assert isinstance(platform, LocalAdminTaskPlatform)
    assert platform.fixture_path == tmp_path / "platform/local_admin.json"
    explicit_mock = build_platform(replace(config, task_source="mock"))
    assert type(explicit_mock) is MockTaskPlatform


async def test_startup_and_periodic_sync_do_not_provision_task(local_service):
    service = local_service
    assert service.session.account_id == "admin"
    assert service.session.account.role == "admin"
    assert service.session.view().mock is False
    assert service.list_view().items == []
    for _ in range(3):
        await service.sync.run_once()
    assert service.list_view().items == []


async def test_first_click_bypasses_startup_cooldown_and_sync_is_idempotent(local_service):
    service = local_service
    # The startup sync happened within the 10-second cooldown.
    assert service.sync._last_started is not None
    await asyncio.gather(*(service.request_sync() for _ in range(8)))
    cards = service.list_view().items
    assert len(cards) == 1
    card = cards[0]
    assert card.target == 2 and card.progress.done == 0
    assert service.store.task_progress_row(card.id)["platform_task_id"] == LOCAL_ADMIN_TASK_ID
    assert service.capture_options()[0].id == card.id
    detail = service.detail_view(card.id, is_operator=True)
    assert detail.progress_labels.platform == "本机已结算"
    assert "保存在本机" in detail.progress_help
    assert "保存在本机" in service.sync_view().title
    assert not service.store.records.sheets()
    before = service.platform.fixture_path.read_bytes()
    await service.request_sync()
    assert service.platform.fixture_path.read_bytes() == before
    assert [c.id for c in service.list_view().items] == [card.id]


async def test_old_mock_fixture_and_local_tasks_are_preserved_but_not_listed(local_service):
    service = local_service
    from rp_app.store.schema import DEFAULT_DEMO_TASKS
    service.store.seed_tasks_if_empty(DEFAULT_DEMO_TASKS)
    mock = MockTaskPlatform(service.config.platform_fixture_path)
    mock.ensure_fixture()
    before = mock.fixture_path.read_bytes()
    assert service.list_view().items == []
    assert service.detail_view(DEFAULT_DEMO_TASKS[0]["id"], is_operator=True) is None
    await service.request_sync()
    assert len(service.list_view().items) == 1
    assert mock.fixture_path.read_bytes() == before
    assert service.store.task_progress_row(DEFAULT_DEMO_TASKS[0]["id"]) is not None


def test_admin_http_two_segment_capture_close_report_and_restart(tmp_path):
    config = load_config(mock_mode=True, data_dir=tmp_path / "data")
    with TestClient(create_app(config, fast_mock=True)) as client:
        api = Api(client)
        assert client.post("/api/v1/tasks/sync").status_code == 401
        assert api.login().status_code == 200
        assert client.get("/api/v1/tasks/mine").json()["items"] == []
        assert client.get("/api/v1/me").json()["account"]["account_id"] == "admin"
        assert client.post("/api/v1/tasks/sync").status_code == 200
        task = client.get("/api/v1/tasks/mine").json()["items"][0]
        assert task["target"] == 2
        assert api.claim().status_code == 200
        # The legacy developer fixture endpoint cannot add an admin task.
        blocked = client.post("/api/v1/tasks", headers=api.headers(),
                              json={"id": "extra", "name": "extra", "target": 5})
        assert blocked.status_code == 409
        api.ok("task_select", {"taskId": task["id"]})
        api.ok("select_robot_mode", {"mode": "board"})
        api.ok("set_check", {"field": "robotReady", "value": True})
        api.ok("select_device", {"device": "pnlink"})
        api.ok("set_check", {"field": "calibrated", "value": True})
        api.ok("set_check", {"field": "previewOk", "value": True})
        assert api.capture()["precheck"]["target"] == 2
        api.ok("batch_start")
        batch_id = api.capture()["batch"]["id"]
        for done in (1, 2):
            api.ok("follow")
            api.wait(lambda c: c["beats"]["primary"]["cmd"] == "record_start")
            api.ok("record_start")
            api.wait(lambda c: c["statusbar"]["recording"]["text"] == "录制中")
            api.ok("stop_save")
            api.wait(lambda c: c["review"] is not None)
            api.ok("open_review")
            api.ok("restore")
            api.wait(lambda c: not c["review"]["robot_following"] and not c["review"]["robot_restoring"])
            api.ok("accept", {"completion": "成功"})
            assert api.capture()["batch"]["done"] == done
        api.ok("wizard_open")
        assert "将自动在本机结算" in api.capture()["wizard"]["summary"]["task_progress"]["text"]
        api.ok("wizard_set", {"field": "robotSupported", "value": True})
        api.ok("exit_teleop")
        api.ok("wizard_set", {"field": "boardClosed", "value": True})
        assert api.ok("wizard_close")["data"]["finished"] is True
        api.wait(lambda _: api.runtime.store.get_batch_report(batch_id)["state"] == "acked")
        report = api.runtime.store.get_batch_report(batch_id)
        assert report["valid_count"] == 2
        # Replaying a report cannot double count progress.
        client.portal.call(api.runtime.platform.report_batch, report["payload"], [report["report_id"]])
        assert client.post("/api/v1/tasks/sync").status_code == 200
        cards = client.get("/api/v1/tasks/mine").json()["items"]
        assert len(cards) == 1 and cards[0]["id"] == task["id"]
        assert cards[0]["status"]["id"] == "completed"
        assert cards[0]["progress"]["platform"] == 2
        segments = api.runtime.store.list_batch_segments(batch_id)
        assert len(segments) == 2
        rows = client.get("/api/v1/recordings", params={"tab": "all"}).json()["rows"]
        targets = [s["session_id"] for s in segments]
        assert set(targets) <= {r["session_id"] for r in rows}

        def finish_job(job_id):
            deadline = time.monotonic() + 15
            while True:
                job = client.get(f"/api/v1/jobs/{job_id}").json()
                if job["state"] in ("succeeded", "failed", "interrupted", "cancelled"):
                    assert job["state"] == "succeeded", job
                    return
                assert time.monotonic() < deadline, job
                time.sleep(0.01)

        transfer = client.post("/api/v1/jobs", headers=api.headers(),
                               json={"kind": "transfer", "targets": targets})
        assert transfer.status_code == 200, transfer.text
        assert transfer.json()["accepted"] == 2
        finish_job(transfer.json()["job_id"])
        for sid in targets:
            replay = client.post(f"/api/v1/recordings/{sid}/replay/open", headers=api.headers())
            assert replay.status_code == 200, replay.text
            if replay.json()["state"] == "building":
                finish_job(replay.json()["job_id"])
            workspace = client.get(f"/api/v1/recordings/{sid}/qc", headers=api.headers())
            assert workspace.status_code == 200, workspace.text
            assert workspace.json()["suggested"] == "passed", workspace.json()
            qc = client.put(f"/api/v1/recordings/{sid}/qc", headers=api.headers(),
                            json={"conclusion": "passed", "operator": "admin"})
            assert qc.status_code == 200, qc.text
            archive = client.post(f"/api/v1/recordings/{sid}/archive", headers=api.headers(),
                                  json={"confirmed": True, "operator": "admin"})
            assert archive.status_code == 200, archive.text
        archived = client.get("/api/v1/recordings", params={"tab": "all"}).json()["rows"]
        assert all(r["archived"] for r in archived if r["session_id"] in targets)
    with TestClient(create_app(config, fast_mock=True)) as client:
        assert Api(client).login().status_code == 200
        assert client.post("/api/v1/tasks/sync").status_code == 200
        cards = client.get("/api/v1/tasks/mine").json()["items"]
        assert len(cards) == 1 and cards[0]["id"] == task["id"]
        assert cards[0]["progress"]["platform"] == 2 and cards[0]["status"]["id"] == "completed"


async def test_real_mode_empty_library_stays_empty_after_task_sync(tmp_path, monkeypatch):
    config = replace(load_config(mock_mode=False, data_dir=tmp_path / "data"),
                     local_recordings_dir=tmp_path / "recordings")
    rt = AppRuntime(config)
    # No robot is connected. Only transport answers are stubbed, production library startup runs.
    empty = RemoteListing(online=False, fetched=True)
    monkeypatch.setattr(rt.data.remote, "current", AsyncMock(return_value=empty))
    monkeypatch.setattr(rt.data.remote, "get", AsyncMock(return_value=empty))
    # An idle status may retain the last session ID. It must not create a recording row.
    rt.data.library.live = lambda: LiveRecording(state="idle", session_id="last_session", probe_ok=True)
    from rp_app.library import mock_data
    seed = Mock(side_effect=AssertionError("real mode must never seed recordings"))
    monkeypatch.setattr(mock_data, "seed", seed)
    try:
        await rt.tasks.start()
        await rt.data.start()
        assert rt.workflow.state.batch.batch["state"] == "draft"
        assert rt.data.mock_robot is None
        for provision in (False, True):
            if provision:
                await rt.tasks.request_sync()
            listing = await rt.data.library.list_view({"tab": "all"})
            assert listing.rows == [] and listing.tab_counts.all == 0
            assert not rt.store.records.sheets()
            assert not (config.local_recordings_dir / "raw").exists()
        seed.assert_not_called()
    finally:
        await rt.stop()
