"""Local recording adapter: directory scan, corrupt-file isolation, transfer records and replay cache checks."""

from __future__ import annotations

import json
from pathlib import Path

from rp_app.config import load_config
from rp_app.jobs.runners import write_mock_replay
from rp_app.library.adapter import ReplayVerifier, scan_local
from support.recordings import OPTIONS, session_doc, write_session, write_transfer


def test_scan_reads_each_directory_and_isolates_corrupt_metadata(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s_ok")
    write_session(tmp_path / "raw" / "s_bad", raw_text="{ not json")
    write_session(tmp_path / ".incoming" / "s_part")
    write_transfer(tmp_path, "s_ok")
    (tmp_path / "raw" / ".hidden").mkdir()

    snap = scan_local(tmp_path)

    assert set(snap.recordings) == {"s_ok", "s_bad", "s_part"}
    ok, bad = snap.recordings["s_ok"].raw, snap.recordings["s_bad"].raw
    assert ok is not None and ok.session is not None and ok.bytes > 0
    assert bad is not None and bad.unreadable and "session.json" in (bad.parse_error or "")
    assert snap.recordings["s_part"].incoming_bytes is not None
    assert snap.recordings["s_ok"].transfer["status"] == "complete"


def test_leftover_transferring_record_reads_as_interrupted_unless_a_job_is_active(tmp_path: Path) -> None:
    write_transfer(tmp_path, "s1", status="transferring")
    assert scan_local(tmp_path).recordings["s1"].transfer["status"] == "interrupted"
    assert scan_local(tmp_path, active_transfers=frozenset({"s1"})).recordings["s1"].transfer["status"] == "transferring"


def test_derived_source_comes_from_processing_source_path(tmp_path: Path) -> None:
    out = tmp_path / "processed" / "s1_upper_gaussian60ms"
    write_session(out, {**session_doc("s1_upper_gaussian60ms"), "processing": {"source": "/elsewhere/raw/s1", "sigma_ms": 60}})
    (out / "smoothing_report.json").write_text(json.dumps({"sigma_ms": 60, "gap_ms": 100, "joints": []}))

    derived = scan_local(tmp_path).derived_by_id["s1_upper_gaussian60ms"]

    assert derived.source_session_id == "s1"
    # The derived copy of session.json is not a recording of its own.
    assert "s1_upper_gaussian60ms" not in scan_local(tmp_path).recordings


def _cache(tmp_path: Path, sid: str = "s1") -> Path:
    raw = write_session(tmp_path / "raw" / sid)
    write_mock_replay(tmp_path, sid, json.loads((raw / "session.json").read_text()), OPTIONS, {})
    return raw


def test_full_replay_check_accepts_matching_cache_and_ignores_legacy_source_path(tmp_path: Path) -> None:
    _cache(tmp_path)
    verifier = ReplayVerifier()
    assert verifier.verify(tmp_path, "s1", OPTIONS).valid

    report_path = tmp_path / "replay" / "s1" / "report.json"
    report = json.loads(report_path.read_text())
    report["signature"] = {"source": "/old/path", **dict(reversed(list(report["signature"].items())))}
    report_path.write_text(json.dumps(report))
    assert verifier.verify(tmp_path, "s1", OPTIONS).valid


def test_replay_cache_invalidates_on_source_option_version_and_rrd_changes(tmp_path: Path) -> None:
    raw = _cache(tmp_path)
    verifier = ReplayVerifier()
    assert verifier.verify(tmp_path, "s1", OPTIONS).valid
    for key in OPTIONS:
        assert not verifier.verify(tmp_path, "s1", {**OPTIONS, key: OPTIONS[key] + 1}).valid, key

    (raw / "bag" / "bag_0.mcap").write_bytes(b"different content")
    assert not verifier.verify(tmp_path, "s1", OPTIONS).valid

    _cache(tmp_path, "s2")
    with (tmp_path / "replay" / "s2" / "replay.rrd").open("r+b") as stream:
        stream.write(b"X")  # same size, different SHA256
    assert not verifier.verify(tmp_path, "s2", OPTIONS).valid


def test_list_time_candidate_uses_sizes_only(tmp_path: Path) -> None:
    _cache(tmp_path)
    cache = scan_local(tmp_path).recordings["s1"].replay
    assert cache is not None and cache.candidate(OPTIONS)
    (tmp_path / "replay" / "s1" / "replay.rrd").write_bytes(b"short")
    assert not scan_local(tmp_path).recordings["s1"].replay.candidate(OPTIONS)


def test_local_recordings_dir_follows_rp_teleop_resolution(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("RP_LOCAL_RECORDINGS_DIR", raising=False)
    cfg = load_config(mock_mode=False, data_dir=tmp_path)
    assert cfg.local_recordings_dir == (cfg.teleop_dir / "recordings").resolve()
    assert load_config(mock_mode=True, data_dir=tmp_path).local_recordings_dir == tmp_path.resolve() / "mock_recordings"
    monkeypatch.setenv("RP_LOCAL_RECORDINGS_DIR", str(tmp_path / "custom"))
    assert load_config(mock_mode=False, data_dir=tmp_path).local_recordings_dir == tmp_path / "custom"
