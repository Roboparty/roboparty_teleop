"""Opt-in, hardware-free checks of the REAL replay/cache path (no Viewer).

Run from the repository root after installing the locked replay extra + dev group:
    RP_WEBUI_REPLAY_INTEGRATION=1 rp_teleop/.venv-replay/bin/python -I -m pytest \
        -c webui/pyproject.toml webui/tests/test_replay_cache_integration.py -v -ra

No ROS, SSH, downloads, or existing recordings are used. Missing optional
prerequisites skip; an explicitly enabled run must use .venv-replay Python 3.12.
CLI cache policy remains characterized without changing rp_teleop. WebUI tests
also require actionable diagnostics and decoder preflight. SDK incompatibility is
injected into a real RRD header, not generated with an actual historical SDK.
"""

import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[2]
TELEOP = REPO / "rp_teleop"
REPLAY_ENV = TELEOP / ".venv-replay"
SCRIPT = TELEOP / "scripts/replay_recording.sh"
pytestmark = pytest.mark.skipif(
    os.environ.get("RP_WEBUI_REPLAY_INTEGRATION") != "1" or sys.platform != "linux",
    reason="opt-in Ubuntu replay checks: set RP_WEBUI_REPLAY_INTEGRATION=1 on Linux",
)


@pytest.fixture(scope="module")
def replay_tools():
    for module in ("numpy", "av", "rerun", "mcap", "mcap_ros2", "yaml", "pyarrow", "rp_teleop"):
        pytest.importorskip(module)
    if not shutil.which("uv") or not (REPLAY_ENV / "bin/rerun").is_file():
        pytest.skip("requires uv and the locked .venv-replay environment")
    assert sys.version_info[:2] == (3, 12), "run with rp_teleop/.venv-replay/bin/python (3.12)"
    assert Path(sys.prefix).resolve() == REPLAY_ENV.resolve(), "use the dedicated replay interpreter"
    from rp_teleop.recording import replay

    assert Path(replay.__file__).resolve() == TELEOP / "src/rp_teleop/recording/replay.py"
    spec = importlib.util.spec_from_file_location("cache_integration_sample", TELEOP / "tests/test_replay.py")
    sample = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sample)
    return sample


def fingerprint(directory):
    """Include contents and mtimes, so silent rewrites/rebuilds cannot pass."""
    return {
        str(path.relative_to(directory)): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in directory.rglob("*") if path.is_file()
    }


def run(command):
    env = os.environ.copy()
    # The production wrapper still selects/syncs its locked environment, offline.
    env.update(UV_OFFLINE="1", RERUN_ANALYTICS_ENABLED="false", NO_COLOR="1")
    return subprocess.run(list(map(str, command)), cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=60)


def replay_save(session, cache):
    return run([SCRIPT, session, "--output", cache, "--save-only"])


def diagnostics(result):
    return result.stdout + result.stderr


def write_report(cache, report):
    (cache / "report.json").write_text(json.dumps(report), encoding="utf-8")


@pytest.fixture
def recording(tmp_path, replay_tools):
    root = tmp_path / "recordings with spaces"
    source, _ = replay_tools.make_session(tmp_path / "generator")
    session = root / "raw" / "cache_integration"
    session.parent.mkdir(parents=True)
    source.rename(session)
    cache = root / "replay" / session.name
    original = fingerprint(session)
    result = replay_save(session, cache)
    assert result.returncode == 0, diagnostics(result)
    assert "Saved " in result.stdout and "Viewer:" not in diagnostics(result)
    report = json.loads((cache / "report.json").read_text())
    assert report["status"] == "complete" and report["message_count"] == 6
    assert report["videos"]["/ego/left/video"]["frames"] == 3
    yield root, session, cache, report
    assert fingerprint(session) == original, "raw MCAP/session metadata must remain untouched"


def test_valid_cache_is_reused_without_rewrite(recording):
    _, session, cache, _ = recording
    before = fingerprint(cache)
    result = replay_save(session, cache)
    assert result.returncode == 0, diagnostics(result)
    assert "Using cache:" in result.stdout
    assert "Saved " not in result.stdout and "Viewer:" not in diagnostics(result)
    assert fingerprint(cache) == before
    verified = run([REPLAY_ENV / "bin/rerun", "rrd", "verify", cache / "replay.rrd"])
    assert verified.returncode == 0, diagnostics(verified)


def test_legacy_signature_source_path_is_ignored_not_rebuilt(recording):
    _, session, cache, report = recording
    report["signature"]["source"] = "/old-machine/moved-recording"
    write_report(cache, report)
    before = fingerprint(cache)
    result = replay_save(session, cache)
    assert result.returncode == 0, diagnostics(result)
    assert "Using cache:" in result.stdout
    assert fingerprint(cache) == before


@pytest.mark.parametrize("mismatch", ["cache_version", "preview_width", "rrd_digest"])
def test_cache_mismatch_errors_repeatedly_instead_of_auto_rebuild(recording, mismatch):
    _, session, cache, report = recording
    if mismatch == "rrd_digest":
        rrd = cache / "replay.rrd"
        content = rrd.read_bytes()
        rrd.write_bytes(b"BAD!" + content[4:])  # same size, stale hash
    else:
        report["signature"][mismatch] -= 1
        write_report(cache, report)
    before = fingerprint(cache)
    for _ in range(2):
        result = replay_save(session, cache)
        assert result.returncode == 1, diagnostics(result)
        assert "Replay failed: Output exists but is incomplete or has different inputs/options:" in result.stderr
        assert "choose --output NEW_DIR" in result.stderr
        assert "Using cache:" not in result.stdout and "Saved " not in result.stdout
        assert "Viewer:" not in diagnostics(result)
        assert fingerprint(cache) == before
    # The advertised recovery works without deleting either cache or raw input.
    recovered = replay_save(session, cache.with_name("fresh_cache"))
    assert recovered.returncode == 0, diagnostics(recovered)
    assert "Saved " in recovered.stdout
    assert fingerprint(cache) == before


@pytest.mark.parametrize("sdk_version", [(0, 1, 0, 0), (99, 0, 0, 0)], ids=["incompatible-old", "newer-warning"])
def test_sdk_version_not_validated_by_cache_signature(recording, sdk_version):
    _, session, cache, report = recording
    rrd = cache / "replay.rrd"
    data = bytearray(rrd.read_bytes())
    assert data[:4] == b"RRF2", "revisit the version-header fixture if RRD format changes"
    data[4:8] = bytes(sdk_version)
    rrd.write_bytes(data)
    # An internally consistent cache produced elsewhere: byte integrity passes.
    # Without updating the hash this would test corruption, not compatibility.
    report.update(rrd_bytes=len(data), rrd_sha256=hashlib.sha256(data).hexdigest())
    write_report(cache, report)
    before = fingerprint(cache)
    for _ in range(2):
        result = replay_save(session, cache)
        assert result.returncode == 0, diagnostics(result)
        assert "Using cache:" in result.stdout
        assert "incompatible" not in diagnostics(result).lower()
        assert "Viewer:" not in diagnostics(result)
        # The actual installed Rerun decoder, without starting a server/viewer.
        verified = run([REPLAY_ENV / "bin/rerun", "rrd", "verify", rrd])
        text = diagnostics(verified)
        if sdk_version[0] == 0:
            assert verified.returncode == 1, text
            assert "Data from Rerun version 0.1.0" in text
            assert "incompatible with the local Rerun version" in text
        else:
            assert verified.returncode == 0, text
            assert "newer than the local Rerun version" in text
            assert "Consider updating Rerun" in text
        assert fingerprint(cache) == before


@pytest.mark.parametrize("failure", ["signature", "sdk", "schema"])
def test_worker_failure_logs_and_releases_service_and_file_locks(recording, tmp_path, monkeypatch, failure):
    """Real DataService -> JobManager -> worker -> wrapper -> replay subprocess.

    Only inject the disposable local_root/runtime/log paths. A stale signature
    fails BEFORE Viewer launch; success/SDK cases use --save-only above instead.
    """
    from rp_webui import modes
    from rp_webui.data import DataService
    from rp_webui.jobs import JobManager

    root, session, cache, report = recording
    if failure == "signature":
        report["signature"]["cache_version"] -= 1
    elif failure == "schema":
        # A disposable metadata mismatch, not a claim of recording real schema-5 data.
        # Copy so the recording fixture's original-input invariant still applies.
        legacy = session.with_name("legacy_schema")
        shutil.copytree(session, legacy)
        session = legacy
        metadata = json.loads((session / "session.json").read_text())
        metadata["schema_version"] = 5
        (session / "session.json").write_text(json.dumps(metadata))
    else:
        rrd = cache / "replay.rrd"
        content = bytearray(rrd.read_bytes())
        content[4:8] = bytes((0, 1, 0, 0))
        rrd.write_bytes(content)
        report.update(rrd_bytes=len(content), rrd_sha256=hashlib.sha256(content).hexdigest())
    write_report(cache, report)
    before = fingerprint(cache)
    raw_before = fingerprint(session)
    runtime, logs = tmp_path / "runtime", tmp_path / "logs"
    monkeypatch.setattr(modes, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(modes, "LOG_DIR", logs)
    monkeypatch.setattr(modes, "TELEOP_DIR", TELEOP)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("RERUN_ANALYTICS_ENABLED", "false")
    real_request = DataService._request

    def temporary_request(self, path, payload):
        real_request(self, path, {**payload, "local_root": str(root)})

    monkeypatch.setattr(DataService, "_request", temporary_request)

    async def check():
        jobs = JobManager(lambda *_: None)
        service = DataService(jobs, lambda *_: None, mock=False)
        try:
            await service.refresh("local")
            for _ in range(2):
                previous_logs = set(logs.glob("data-replay_*.log"))
                ident = jobs.start(group="data", kind="replay",
                                   operation=lambda: service.replay_start(session.name))
                await asyncio.wait_for(jobs._tasks[ident], timeout=45)
                row = jobs.records[ident]
                assert row["status"] == "failed", row
                expected = {"signature": "回放缓存与当前数据或选项不匹配",
                            "sdk": "回放缓存无法由当前 Rerun 解码",
                            "schema": "回放准备失败：请检查录制格式"}[failure]
                assert expected in row["message"]
                assert Path(row["log_path"]).is_file()
                state = service.snapshot()
                assert not state["busy"] and state["operation"] is None
                assert state["replay"] == {"status": "stopped", "url": None, "name": None}
                assert service._replay_worker is None
                assert not list(runtime.iterdir()), "worker request/results must be cleaned"
                new_logs = set(logs.glob("data-replay_*.log")) - previous_logs
                assert len(new_logs) == 1
                text = new_logs.pop().read_text()
                if failure == "signature":
                    assert "Replay failed: Output exists but is incomplete or has different inputs/options:" in text
                    assert "choose --output NEW_DIR" in text
                elif failure == "schema":
                    assert "Expected WBC capture schema_version=6" in text
                    assert not (root / "replay" / session.name).exists()
                else:
                    assert "incompatible with the local Rerun version" in text
                assert "Viewer did not become ready before timeout" not in text
                assert "Viewer:" not in text
                assert fingerprint(cache) == before
                assert fingerprint(session) == raw_before
                # A second real worker acquires the same flock, proving release.
                preview = await service.delete_preview("integration", "local", cache.name, cache_only=True)
                assert preview["plan"]["name"] == cache.name
                await service.refresh("local")
                assert not list(runtime.iterdir())
        finally:
            await service.shutdown()
            await jobs.shutdown()

    asyncio.run(check())
