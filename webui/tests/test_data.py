import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from rp_webui import modes
from rp_webui.data import DataService


class Jobs:
    async def spawn(self, *args, **kwargs):
        import subprocess
        proc = subprocess.Popen(args[0], cwd=kwargs.get("cwd"), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)

        class Process:
            def __init__(self):
                self.proc = proc

            async def wait(self):
                return await asyncio.to_thread(proc.wait)

            async def stop(self):
                if proc.poll() is None:
                    proc.kill()
                await asyncio.to_thread(proc.wait)

        return Process()


class CommandJobs:
    def __init__(self, result=None, exception=None):
        self.result = result
        self.exception = exception
        self.calls = []

    async def run_command(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.exception:
            raise self.exception
        return self.result


def test_replay_cleanup_does_not_unlink_new_generation(tmp_path):
    async def run():
        service = DataService(Jobs(), lambda *_: None)
        old = [tmp_path / "old-input", tmp_path / "old-result"]
        new = [tmp_path / "new-input", tmp_path / "new-result"]
        for path in old + new:
            path.touch()
        service._replay_input, service._replay_result = old
        class OldProcess:
            async def stop(self):
                service._replay_input, service._replay_result = new
        service._replay_worker = OldProcess()
        await service._stop_replay_process()
        assert all(not path.exists() for path in old)
        assert all(path.exists() for path in new)
        assert service._replay_input == new[0]
    asyncio.run(run())


def test_snapshot_shape_and_refresh():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        snapshot = service.snapshot()
        assert snapshot == {
            "busy": False, "operation": None, "tokens": 0,
            "robot": {"rows": [], "updated_at": None, "error": None, "stale": True},
            "local": {"rows": [], "updated_at": None, "error": None, "stale": True},
            "replay": {"status": "stopped", "url": None, "name": None},
        }
        refreshed = await service.refresh("local")
        assert refreshed["local"]["stale"] is False
        assert refreshed["local"]["updated_at"] > 0
        assert refreshed["local"]["rows"][0]["mock"] is True
        assert refreshed["local"]["rows"][0]["start_time_ms"] == 1767268800000
        remote = await service.refresh("remote")
        assert remote["robot"]["rows"][0]["name"] == "20260101_120000_demo"
        await service.shutdown()
    asyncio.run(run())


def test_refresh_result_names_location_and_count():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        assert (await service.refresh("local"))["message"] == "已刷新本机录制列表：共 1 条"
        service._mock_remote_rows = []
        assert (await service.refresh("remote"))["message"] == "已刷新机器人录制列表：没有录制"
        await service.shutdown()
    asyncio.run(run())


def test_robot_list_uses_record_cli_order_newest_first():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        row = {"status": "saved", "duration_s": 1.0, "bytes": 1, "mock": True}
        # The remote helper returns directory-name order; an unreadable session has no start time.
        service._mock_remote_rows = [
            {**row, "name": "20261104_141830_aaaaaaaa", "start_time_ns": 1_000},
            {**row, "name": "20261105_112156_bbbbbbbb", "start_time_ns": 3_000},
            {**row, "name": "20261109_185306_cccccccc", "start_time_ns": 2_000},
            {**row, "name": "20261110_000000_dddddddd", "status": "unreadable", "start_time_ns": 0},
        ]
        rows = (await service.refresh("remote"))["robot"]["rows"]
        assert [r["name"] for r in rows] == ["20261105_112156_bbbbbbbb", "20261109_185306_cccccccc",
                                             "20261104_141830_aaaaaaaa", "20261110_000000_dddddddd"]
        await service.shutdown()
    asyncio.run(run())


def test_robot_rows_and_robot_delete_preview_carry_local_copy():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        name = "20260101_120000_demo"
        assert (await service.refresh("remote"))["robot"]["rows"][0]["local_copy"] == "下载时已校验"
        assert "local_copy" not in (await service.delete_preview("p", "local", name))
        service._mock_local_rows = []
        assert (await service.refresh("remote"))["robot"]["rows"][0]["local_copy"] == "未下载"
        assert (await service.delete_preview("p", "remote", name))["local_copy"] == "未下载"
        await service.shutdown()

        real = DataService(Jobs(), lambda *_: None, mock=False)
        async def worker(payload, timeout=120):
            return {"plan": {"name": "session", "cache_only": False, "entries": []},
                    "config_id": {}, "local_copy": "下载时已校验"}
        real._call_worker = worker
        assert (await real.delete_preview("page", "remote", "session"))["local_copy"] == "下载时已校验"
    asyncio.run(run())


def test_delete_preview_result_describes_scope_without_claiming_deletion():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        name = "20260101_120000_demo"
        local = await service.delete_preview("p", "local", name)
        assert local["message"] == f"已列出本机录制的删除范围：{name}，共 2 项、0.00 MiB（仅预览，尚未删除）"
        cache = await service.delete_preview("p", "local", name, cache_only=True)
        assert cache["message"].startswith(f"已列出本机回放缓存的删除范围：{name}，共 1 项")
        remote = await service.delete_preview("p", "remote", name)
        assert remote["message"].startswith("已列出机器人录制的删除范围")
        assert "尚未删除" in remote["message"]
        await service.shutdown()
    asyncio.run(run())


def test_delete_preview_token_page_binding_and_once_only():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        await service.refresh("local")
        name = service.snapshot()["local"]["rows"][0]["name"]
        preview = await service.delete_preview("page-a", "local", name, False)
        assert preview["plan"]["name"] == name
        with pytest.raises(ValueError):
            await service.delete_confirm("page-b", preview["token"])
        result = await service.delete_confirm("page-a", preview["token"])
        assert result["deleted"] == name
        with pytest.raises(ValueError):
            await service.delete_confirm("page-a", preview["token"])
        await service.shutdown()
    asyncio.run(run())


def test_mock_replay_uses_loopback_viewer_and_busy_lifecycle():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        replay = await service.replay_start("20260101_120000_demo")
        assert replay["status"] == "ready"
        assert replay["url"].startswith("http://127.0.0.1:")
        assert "回放已就绪" in replay["message"]
        assert service.snapshot()["busy"] is True
        with pytest.raises(RuntimeError):
            await service.refresh()
        assert (await service.replay_stop())["message"] == "回放已停止，查看器已关闭"
        assert service.snapshot()["busy"] is False
        await service.shutdown()
    asyncio.run(run())


def test_mock_download_and_cache_only_delete_keep_locations_separate():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        name = "20260101_120000_demo"
        await service.download(name)
        local = await service.refresh("local")
        remote = await service.refresh("remote")
        assert any(row["name"] == name for row in local["local"]["rows"])
        assert any(row["name"] == name for row in remote["robot"]["rows"])
        preview = await service.delete_preview("p", "local", name, cache_only=True)
        assert preview["plan"]["entries"][0]["fingerprint"] == "mock-cache-v1"
        await service.delete_confirm("p", preview["token"])
        assert any(row["name"] == name for row in (await service.refresh("local"))["local"]["rows"])
        assert any(row["name"] == name for row in (await service.refresh("remote"))["robot"]["rows"])
        with pytest.raises(ValueError):
            await service.replay_start("20260101_120001_missing")
        await service.shutdown()
    asyncio.run(run())


def test_mock_delete_fingerprint_recheck_rejects_changed_cache():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        preview = await service.delete_preview("p", "local", "20260101_120000_demo", cache_only=True)
        service._mock_cache["20260101_120000_demo"]["fingerprint"] = "changed"
        with pytest.raises(ValueError):
            await service.delete_confirm("p", preview["token"])
        assert service.snapshot()["robot"]["rows"] == []
        await service.shutdown()
    asyncio.run(run())


def test_mock_replay_worker_early_exit_clears_ready_and_busy():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        await service.refresh("local")
        replay = await service.replay_start("20260101_120000_demo")
        assert replay["status"] == "ready"
        worker = service._replay_worker
        assert worker is not None
        await worker.stop()
        await asyncio.sleep(.1)
        assert service.snapshot()["busy"] is False
        assert service.snapshot()["replay"]["status"] == "error"
        await service.shutdown()
    asyncio.run(run())


def test_busy_rejects_preview_and_second_replay():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        await service.replay_start("20260101_120000_demo")
        with pytest.raises(RuntimeError):
            await service.delete_preview("p", "local", "20260101_120000_demo")
        with pytest.raises(RuntimeError):
            await service.replay_start("20260101_120000_demo")
        await service.replay_stop()
        await service.shutdown()
    asyncio.run(run())


def test_command_uses_jobs_bounded_interface_and_hides_raw_output(tmp_path, monkeypatch):
    async def run():
        monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
        result = SimpleNamespace(returncode=7, stdout="secret raw output", log_path="/logs/data.log")
        jobs = CommandJobs(result=result)
        service = DataService(jobs, lambda *_: None, mock=False)
        monkeypatch.setattr("rp_webui.data._is_posix", lambda: True)
        with pytest.raises(RuntimeError) as caught:
            await service._call_worker({"op": "refresh"})
        assert "secret raw output" not in str(caught.value)
        assert "/logs/data.log" in str(caught.value)
        assert jobs.calls[0][1]["timeout"] == 120
        assert not list((tmp_path / "runtime").glob("data-*"))
    asyncio.run(run())


def test_command_timeout_carries_log_and_cleans_runtime(tmp_path, monkeypatch):
    async def run():
        monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
        from rp_webui.jobs import CommandTimeout
        error = CommandTimeout("/logs/timeout.log")
        jobs = CommandJobs(exception=error)
        service = DataService(jobs, lambda *_: None, mock=False)
        monkeypatch.setattr("rp_webui.data._is_posix", lambda: True)
        with pytest.raises(CommandTimeout) as caught:
            await service._call_worker({"op": "refresh"}, timeout=1)
        assert "/logs/timeout.log" in str(caught.value)
        assert not list((tmp_path / "runtime").glob("data-*"))
    asyncio.run(run())


def test_delete_config_identity_is_sent_for_atomic_worker_recheck():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=False)
        calls = []
        async def worker(payload, timeout=120):
            calls.append(payload)
            if payload["op"] == "preview":
                return {"plan": {"name": "session", "cache_only": False, "entries": []},
                        "config_id": {"host": "robot", "port": 22, "connect_timeout": 5}}
            return {"deleted": "session"}
        service._call_worker = worker
        preview = await service.delete_preview("page", "remote", "session")
        await service.delete_confirm("page", preview["token"])
        assert len(calls) == 2
        assert calls[1]["op"] == "delete"
        assert calls[1]["config_id"] == {"host": "robot", "port": 22, "connect_timeout": 5}
    asyncio.run(run())


def test_download_timeout_releases_busy_and_keeps_last_list():
    async def run():
        from rp_webui.jobs import CommandTimeout
        service = DataService(Jobs(), lambda *_: None, mock=False)
        service._state["local"]["rows"] = [{"name": "existing", "status": "saved"}]
        async def timeout(*args, **kwargs):
            raise CommandTimeout("timeout.log")
        service._call_worker = timeout
        with pytest.raises(CommandTimeout):
            await service.download("session")
        assert not service.snapshot()["busy"]
        with pytest.raises(CommandTimeout):
            await service.refresh("remote")
        assert service.snapshot()["robot"]["stale"]
        assert service.snapshot()["local"]["rows"][0]["name"] == "existing"
        await service.shutdown()
    asyncio.run(run())


def test_stop_replay_cannot_clear_download_lock():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        service._busy = "download"
        with pytest.raises(RuntimeError):
            await service.replay_stop()
        assert service.snapshot()["operation"] == "download"
        with pytest.raises(RuntimeError):
            await service.download("20260101_120000_demo")
        service._busy = None
        await service.shutdown()
    asyncio.run(run())


def test_expired_delete_token_and_remote_delete_preserves_local_cache():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        name = "20260101_120000_demo"
        preview = await service.delete_preview("p", "remote", name)
        service._token_plans[preview["token"]]["expires"] = 0
        with pytest.raises(ValueError):
            await service.delete_confirm("p", preview["token"])
        preview = await service.delete_preview("p", "remote", name)
        await service.delete_confirm("p", preview["token"])
        assert name in service._mock_cache
        assert (await service.refresh("local"))["local"]["rows"]
        assert not (await service.refresh("remote"))["robot"]["rows"]
        await service.shutdown()
    asyncio.run(run())


def test_invalid_location_and_names_rejected():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=True)
        with pytest.raises(ValueError):
            await service.refresh("anything")
        with pytest.raises(ValueError):
            await service.delete_preview("page", "local", "../escape")
        with pytest.raises(ValueError):
            await service.download("bad/name")
        await service.shutdown()
    asyncio.run(run())


def test_download_result_names_recording_and_verification():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=False)
        async def done(*args, **kwargs):
            return {"downloaded": "20261105_112156_608a1b15", "log_path": "data.log"}
        service._call_worker = done
        result = await service.download("20261105_112156_608a1b15")
        assert result["message"] == "已下载到本机并通过 SHA256 校验：20261105_112156_608a1b15"
        assert result["log_path"] == "data.log"
        await service.shutdown()
    asyncio.run(run())


@pytest.mark.parametrize("output, cache_only, expected", [
    ("Traceback ...\nValueError: No matching data: 20261105_112156_608a1b15\n", True, "这条录制没有回放缓存，无需清理"),
    ("ValueError: No matching data: x\n", False, "找不到这条录制的数据"),
    ("ValueError: Recording is not finalized: x\n", False, "还没有结束保存"),
    ("ValueError: Missing local executable: rsync\n", False, "本机缺少命令 rsync"),
    ("ValueError: Another transfer is using /x/recordings\n", False, "数据正在操作：另一个程序（例如终端里的 ./record）"),
    ("RuntimeError: something new\n", False, "数据操作失败：something new"),
])
def test_worker_failures_are_explained(output, cache_only, expected):
    from rp_webui.data import _worker_failure
    assert expected in _worker_failure(output, {"op": "preview", "cache_only": cache_only})


def test_cache_cleanup_is_not_reported_as_recording_deletion():
    async def run():
        service = DataService(Jobs(), lambda *_: None, mock=False)
        service._token_plans["t"] = {"client": "c", "location": "local", "name": "20261105_112156_608a1b15",
                                     "cache_only": True, "plan": {}, "identity": {},
                                     "expires": __import__("time").monotonic() + 60}
        assert service.deletion_kind("t") == "清理回放缓存"
        async def done(*args, **kwargs):
            return {"deleted": "20261105_112156_608a1b15"}
        service._call_worker = done
        result = await service.delete_confirm("c", "t")
        assert result["message"] == "已清理回放缓存：20261105_112156_608a1b15（录制本身保留）"
        assert service.deletion_kind("missing") == "删除录制"
        await service.shutdown()
    asyncio.run(run())
