"""Opt-in real loopback SSH checks; start dev/ssh_integration_server.py first.

RP_WEBUI_TEST_SSH=1 env -u PYTHONPATH uv run --project webui --locked \
  python -m pytest -c webui/pyproject.toml webui/tests/test_ssh_integration.py -v

Only disposable roots created by that server are used. No robot config or keys.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import time

import pytest

from rp_webui import modes
from rp_webui.data import DataService
from rp_webui.jobs import JobManager

pytestmark = pytest.mark.skipif(os.environ.get("RP_WEBUI_TEST_SSH") != "1",
                                reason="requires explicit loopback SSH fixture opt-in")


@pytest.fixture
def fixture(monkeypatch, tmp_path):
    state = json.loads((modes.WEBUI_DIR / "runtime/ssh-integration.json").read_text())
    base = Path(state["base"])
    assert base.parent == Path("/tmp") and base.name.startswith("rp-webui-ssh-")
    assert base.is_dir() and not base.is_symlink()
    config = json.loads((base / "project/transfer.json").read_text())
    assert config["host"] == "fixture@127.0.0.1" and config["port"] == 18222
    assert config["remote_root"] == str(base / "remote")
    mode = base / "mode"
    mode.write_text("ok")
    monkeypatch.setenv("PATH", str(base / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    jobs = JobManager(lambda *_: None)
    service = DataService(jobs, lambda *_: None, mock=False)
    def request(path, payload):
        with path.open("x") as stream:
            json.dump({**payload, "teleop_dir": str(base / "project"),
                       "config": str(base / "project/transfer.json"),
                       "local_root": str(tmp_path / "local")}, stream)
    service._request = request
    yield base, service, jobs, tmp_path / "local", state["session"]
    mode.write_text("ok")


def run(fixture, operation):
    async def check():
        _, service, jobs, _, _ = fixture
        try:
            await operation(*fixture)
        finally:
            await service.shutdown()
            await jobs.shutdown()
        assert not list(modes.RUNTIME_DIR.glob("data-*.json"))
        assert not jobs._processes
    asyncio.run(check())


def test_remote_list_resume_hashes_and_repeat_download(fixture):
    async def check(base, service, jobs, local, name):
        state = await service.refresh("remote")
        assert next(r for r in state["robot"]["rows"] if r["name"] == name)["status"] == "saved"
        source = base / "remote" / name
        partial = local / ".incoming" / name / "bag/fixture.mcap"
        partial.parent.mkdir(parents=True)
        partial.write_bytes((source / "bag/fixture.mcap").read_bytes()[:65536])
        await service.download(name)
        target = local / "raw" / name
        for path in source.rglob("*"):
            if path.is_file():
                assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(
                    (target / path.relative_to(source)).read_bytes()).digest()
        assert not partial.parent.parent.exists()
        report = json.loads((local / "transfers" / (name + ".json")).read_text())
        assert report["status"] == "complete"
        await service.download(name)
        assert not service.snapshot()["busy"]
        (target / "bag/fixture.mcap").write_bytes(b"local data must not be overwritten")
        with pytest.raises(RuntimeError):
            await service.download(name)
        assert (target / "bag/fixture.mcap").read_bytes() == b"local data must not be overwritten"
        assert "retained without overwrite" in "\n".join(p.read_text() for p in modes.LOG_DIR.glob("*.log"))
    run(fixture, check)


@pytest.mark.parametrize(("failure", "diagnostic"), [
    ("unknown", "Host key verification failed"),
    ("changed", "REMOTE HOST IDENTIFICATION HAS CHANGED"),
    ("auth", "Permission denied"),
    ("permission", "Permission denied: controlled fixture"),
    ("stall", "timed out"),
])
def test_ssh_failures_retain_lists_and_recover(fixture, failure, diagnostic):
    async def check(base, service, jobs, local, name):
        previous = (await service.refresh("remote"))["robot"]["rows"]
        service._state["local"]["rows"] = [{"name": "keep_local", "status": "saved"}]
        (base / "mode").write_text(failure)
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="日志"):
            await service.refresh("remote")
        assert time.monotonic() - started < 12
        state = service.snapshot()
        assert state["robot"]["stale"] and state["robot"]["rows"] == previous
        assert state["local"]["rows"][0]["name"] == "keep_local"
        assert "数据 worker 执行失败" in state["robot"]["error"]
        assert diagnostic in "\n".join(p.read_text() for p in modes.LOG_DIR.glob("*.log"))
        (base / "mode").write_text("ok")
        assert not (await service.refresh("remote"))["robot"]["stale"]
    run(fixture, check)


def test_whole_job_timeout_unknown_status_and_cleanup(fixture):
    async def check(base, service, jobs, local, name):
        (base / "mode").write_text("hang")
        ident = jobs.start(group="data", kind="timeout-test", operation=lambda:
            service._call_worker({"op": "refresh", "location": "robot"}, timeout=.5))
        await asyncio.wait_for(jobs._tasks[ident], timeout=6)
        record = jobs.records[ident]
        assert record["status"] == "unknown" and "结果待确认" in record["message"]
        assert Path(record["log_path"]).exists()
        assert not jobs._processes
        (base / "mode").write_text("ok")
        assert (await service.refresh("remote"))["robot"]["error"] is None
    run(fixture, check)


def test_remote_delete_rechecks_fingerprint_and_preserves_local(fixture):
    async def check(base, service, jobs, local, name):
        # Separate session so the browser's fixture remains intact.
        import shutil
        remote = base / "remote" / "delete_fixture"
        shutil.copytree(base / "remote" / name, remote)
        cached = local / "replay/delete_fixture/keep"
        cached.parent.mkdir(parents=True)
        cached.write_text("local cache")
        original = local / "raw/delete_fixture/keep"
        original.parent.mkdir(parents=True)
        original.write_text("local raw")
        try:
            preview = await service.delete_preview("test", "remote", remote.name)
            (remote / "bag/changed").write_text("changed after preview")
            with pytest.raises(RuntimeError):
                await service.delete_confirm("test", preview["token"])
            assert remote.is_dir()
            assert "Data changed after confirmation" in "\n".join(p.read_text() for p in modes.LOG_DIR.glob("*.log"))
            preview = await service.delete_preview("test", "remote", remote.name)
            with pytest.raises(ValueError):
                await service.delete_confirm("other-page", preview["token"])
            await service.delete_confirm("test", preview["token"])
            assert not remote.exists()
            assert cached.read_text() == "local cache" and original.read_text() == "local raw"
            assert (base / "remote/keep_sentinel/sentinel").read_text() == "keep"
            assert (base / "remote" / name).is_dir()
        finally:
            if remote.exists():
                shutil.rmtree(remote)
    run(fixture, check)
