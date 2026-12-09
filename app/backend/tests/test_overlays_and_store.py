"""Tests for B10 SQLite WAL store, write buffer, and immutable rp_teleop config overlays."""

from __future__ import annotations

from pathlib import Path
import pytest
import yaml

from rp_app.config import load_config
from rp_app.store.database import AppStore
from rp_app.store.overlays import build_dds_overlay, build_teleop_overlay


@pytest.mark.parametrize("device", ["pnlink", "pico"])
def test_build_teleop_overlay_resolves_all_paths(tmp_path: Path, device: str) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    res = build_teleop_overlay(
        teleop_dir=cfg.teleop_dir,
        overlays_root=tmp_path / "overlays",
        device=device,
        task="pick_cup_v2",
        performance_dir=tmp_path / "perf",
    )
    assert res.config_path.is_file()
    assert res.recording_path.is_file()

    doc = yaml.safe_load(res.config_path.read_text(encoding="utf-8"))
    for key in ("robot", "hands", "body", "controller", "dj06", "gamepad", "recording"):
        val = doc[key]
        assert Path(val).is_absolute()
        assert Path(val).is_file()

    rec_doc = yaml.safe_load(res.recording_path.read_text(encoding="utf-8"))
    assert rec_doc["task"] == "pick_cup_v2"
    assert Path(doc["logging"]["performance_dir"]) == (tmp_path / "perf").resolve()

    # Deterministic immutable hash reuse.
    res2 = build_teleop_overlay(
        teleop_dir=cfg.teleop_dir,
        overlays_root=tmp_path / "overlays",
        device=device,
        task="pick_cup_v2",
        performance_dir=tmp_path / "perf",
    )
    assert res2.config_hash == res.config_hash


def test_build_dds_overlay(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    out = build_dds_overlay(teleop_dir=cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip="192.168.137.42")
    assert out.is_file()
    assert "192.168.137.42" in out.read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        build_dds_overlay(teleop_dir=cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip="not-an-ip")


def test_store_wal_append_only_and_task_rollup(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "app.db", seed_demo_tasks=False)
    try:
        store.upsert_task("t1", "pick_cup", 10, base_done=2)
        store.save_batch(
            {
                "id": "b1",
                "name": "20261208-下午",
                "task_id": "t1",
                "task": "pick_cup",
                "trial": False,
                "device": "pnlink",
                "target": 5,
                "wearer": "张三",
                "meta": {},
                "state": "closed",
                "started_at": "2026-12-08T05:00:00Z",
                "ended_at": "2026-12-08T06:00:00Z",
            }
        )
        store.save_segment(
            {
                "session_id": "20261208_140000_aaaaaaaa",
                "batch_id": "b1",
                "seq": 1,
                "trial": True,
                "origin": "page",
                "result": "saved",
                "counts_final": True,
                "missing_topics": [],
                "duration_s": 12.0,
                "status": "accepted",
            }
        )
        r1 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="成功", wearer="张三", tags=["抖动"], notes="第一次")
        r2 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="失败", wearer="张三", tags=[], notes="修订")
        assert (r1, r2) == (1, 2)

        tasks = store.list_tasks()
        assert tasks[0]["done"] == 3  # base_done(2) + accepted(1)
        segs = store.list_batch_segments("b1")
        assert segs[0]["completion"] == "失败"
        assert segs[0]["notes"] == "修订"
    finally:
        store.close()
