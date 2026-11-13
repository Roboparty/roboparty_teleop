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


def test_real_worker_honors_existing_transfer_lock(worker):
    root, session, _, invoke = worker
    spec = importlib.util.spec_from_file_location(
        "linux_test_transfer", modes.TELEOP_DIR / "src/rp_teleop/recording/transfer.py")
    transfer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transfer)
    with transfer.transfer_lock(root):
        error = invoke("preview", success=False)
        assert "Another transfer" in error
    assert invoke("preview")["plan"]["name"] == session.name
