"""Exercise the real recording worker on disposable data, never SSH or robots."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from rp_webui import modes

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires POSIX file locks")
WORKER = Path(__file__).resolve().parents[1] / "rp_webui" / "data_worker.py"


@pytest.fixture
def worker(tmp_path):
    root = tmp_path / "recordings with spaces"
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    session = root / "raw" / "linux_test"
    (session / "bag").mkdir(parents=True)
    (session / "session.json").write_text(json.dumps({
        "status": "saved", "start_time_ns": 1_000_000_000,
        "closed_time_ns": 3_000_000_000,
    }), encoding="utf-8")
    # Opaque transfer fixture, NOT a valid MCAP replay sample.
    (session / "bag" / "fixture.mcap").write_bytes(b"synthetic transfer fixture")
    (session / "bag" / "metadata.yaml").write_text("rosbag2_bagfile_information: {}\n")
    cache = root / "replay" / session.name
    cache.mkdir(parents=True)
    (cache / "fixture").write_bytes(b"cache")
    counter = 0

    def invoke(op, *, success=True, **extra):
        nonlocal counter
        counter += 1
        request_path = runtime / f"request-{counter}.json"
        result_path = runtime / f"result-{counter}.json"
        request = {
            "op": op, "location": "local", "name": session.name,
            "teleop_dir": str(modes.TELEOP_DIR),
            "config": str(modes.TELEOP_DIR / "configs/recording_transfer.json"),
            "local_root": str(root), **extra,
        }
        request_path.write_text(json.dumps(request), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", str(WORKER), "--input", str(request_path),
             "--result", str(result_path)],
            capture_output=True, text=True, timeout=10,
        )
        if success:
            assert result.returncode == 0, result.stderr
            assert not result_path.with_name(result_path.name + ".tmp").exists()
            return json.loads(result_path.read_text(encoding="utf-8"))
        assert result.returncode != 0
        assert not result_path.exists(), "failure must not publish a successful result"
        return result.stderr

    return root, session, cache, invoke


def test_real_worker_list_and_cache_only_delete(worker):
    root, session, cache, invoke = worker
    listed = invoke("refresh")
    assert listed["root"] == str(root)
    assert any(row["name"] == session.name for row in listed["rows"])
    preview = invoke("preview", cache_only=True)
    deleted = invoke("delete", plan=preview["plan"], config_id=preview["config_id"])
    assert deleted == {"deleted": session.name}
    assert session.is_dir() and not cache.exists()


def test_real_worker_delete_rejects_changed_files(worker):
    _, session, cache, invoke = worker
    preview = invoke("preview")
    (session / "bag" / "added-file").write_bytes(b"changed since preview")
    error = invoke("delete", success=False, plan=preview["plan"], config_id=preview["config_id"])
    assert "Data changed after confirmation" in error
    assert session.is_dir() and cache.is_dir()


def test_real_worker_delete_rejects_changed_configuration(worker):
    _, session, cache, invoke = worker
    preview = invoke("preview")
    identity = {**preview["config_id"], "host": "changed-test-host"}
    error = invoke("delete", success=False, plan=preview["plan"], config_id=identity)
    assert "Transfer configuration changed" in error
    assert session.is_dir() and cache.is_dir()


def test_real_worker_full_delete_is_scoped(worker):
    root, session, cache, invoke = worker
    sibling = root / "raw" / "do_not_delete"
    sibling.mkdir()
    (sibling / "sentinel").write_bytes(b"keep")
    preview = invoke("preview")
    invoke("delete", plan=preview["plan"], config_id=preview["config_id"])
    assert not session.exists() and not cache.exists()
    assert (sibling / "sentinel").read_bytes() == b"keep"


def load_transfer():
    spec = importlib.util.spec_from_file_location(
        "linux_test_transfer", modes.TELEOP_DIR / "src/rp_teleop/recording/transfer.py")
    transfer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transfer)
    return transfer


def test_real_worker_honors_existing_transfer_lock(worker):
    root, session, _, invoke = worker
    transfer = load_transfer()
    with transfer.transfer_lock(root):
        error = invoke("preview", success=False)
        assert "Another transfer" in error
    assert invoke("preview")["plan"]["name"] == session.name


def test_robot_rows_get_record_cli_local_copy_labels(tmp_path):
    """The worker reuses ./record's backup_label for the robot list's "本机副本"."""
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location("webui_data_worker_under_test", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cli = module.load(modes.TELEOP_DIR / "src/rp_teleop/recording/cli.py", "rp_recording_cli_under_test")
    root = tmp_path / "recordings"
    remote = SimpleNamespace(host="robo@robot.test", root="/robot/recordings/raw")
    name = "20261105_112156_608a1b15"

    def label(session=name):
        return module.local_copy(cli, root, {"name": session}, remote)

    assert label() == "未下载"
    (root / ".incoming" / name).mkdir(parents=True)
    assert label() == "下载未完成"
    (root / "raw" / name).mkdir(parents=True)
    assert label() == "本机存在，未确认"
    report = root / "transfers" / f"{name}.json"
    report.parent.mkdir()
    report.write_text(json.dumps({"status": "complete", "host": remote.host, "remote_root": remote.root}))
    assert label() == "下载时已校验"
    report.write_text(json.dumps({"status": "complete", "host": "robo@other.test", "remote_root": remote.root}))
    assert label() == "本机存在，未确认"
    assert label("../../outside") == "不可读取"


def test_service_explains_terminal_lock_for_preview_and_replay(worker, tmp_path, monkeypatch):
    """Real DataService -> JobManager -> worker while e.g. a terminal ./record holds the lock."""
    import asyncio
    from rp_webui.data import DataService
    from rp_webui.jobs import JobManager

    root, session, cache, _ = worker
    runtime = tmp_path / "service-runtime"
    monkeypatch.setattr(modes, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    real_request = DataService._request
    # Only the recording root is redirected to the disposable fixture.
    monkeypatch.setattr(DataService, "_request",
                        lambda self, path, payload: real_request(self, path, {**payload, "local_root": str(root)}))
    transfer = load_transfer()

    async def check():
        jobs = JobManager(lambda *_: None)
        service = DataService(jobs, lambda *_: None)
        try:
            await service.refresh("local")  # listing takes no transfer lock
            with transfer.transfer_lock(root):
                with pytest.raises(RuntimeError, match="^数据正在操作：另一个程序（例如终端里的 ./record）"):
                    await service.delete_preview("page", "local", session.name)
                with pytest.raises(RuntimeError, match="^数据正在操作：另一个程序（例如终端里的 ./record）"):
                    await service.replay_start(session.name)
            state = service.snapshot()
            assert not state["busy"] and state["replay"] == {"status": "stopped", "url": None, "name": None}
            assert not list(runtime.iterdir()), "worker request/results must be cleaned"
            # Once the other program finishes, the same operation works again.
            assert (await service.delete_preview("page", "local", session.name))["plan"]["name"] == session.name
        finally:
            await service.shutdown()
            await jobs.shutdown()

    asyncio.run(check())
    assert session.is_dir() and cache.is_dir()
