"""`--mock` fixtures for the data page (backend/docs/data.md §9.2).

Writes synthetic recordings with real v6 `session.json` fields (no `duration_s` / `counts_final`) to a
mock robot root and the isolated local root, real `transfers/*.json` (rp_teleop's `snapshot` hashes),
replay caches that pass the full signature check, a smoothing output, and the matching business
records. Covers every typical state: pending transfer, partial download, pending QC, each conclusion,
archived, incomplete, unfinalized, corrupted metadata, no sheet, orphan cache, legacy schema,
pending acceptance and field redo. Seeding runs once per data directory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
from typing import Any

from ..config import AppConfig
from ..jobs.runners import write_mock_replay, write_mock_smoothing
from ..store.database import AppStore
from .fmt import BJ
from .tools import load_transfer, replay_options

SEEDED_KEY = "data_mock_seeded"
SCALE = 1 / 40  # fixture "MB" → sparse files; sizes on screen are the real (apparent) file sizes

ROBOT_TOPICS = (
    ("/joint_states", 50), ("/imu", 200), ("/action", 50), ("/tracking/current_reference", 50),
    ("/dexhand_left/cmd", 30), ("/dexhand_right/cmd", 30),
)
EGO_TOPICS = (("/ego/left/video", 30), ("/ego/right/video", 30), ("/ego/accel", 200), ("/ego/gyro", 200))
HZ = dict(ROBOT_TOPICS + EGO_TOPICS)
EGO_DEVICE = {
    "serial": "EGO-2406-0187", "name": "RP Ego Stereo", "firmware": "1.4.2", "sdk_version": "0.9.8",
    "width": 1280, "height": 720, "codec": "h264", "fps": 30, "imu_rate": 200,
}

W_RIGHT_GAP = "Timing/sequence gaps: /dexhand_right/cmd"
W_EGO_SEQ = "Timing/sequence gaps: /ego/left/video"
W_META = "metadata.yaml counts differ from MCAP: total=1, files=1, actual=2"

BATCHES = (
    {"id": "b_pm", "name": "下午场", "task": "pick_cup", "trial": False, "wearer": "张三", "device": "pnlink", "run": "r_pm1", "hash": "9f3c1a7e", "ago": 140},
    {"id": "b_am", "name": "上午场", "task": "pick_cup", "trial": False, "wearer": "张三", "device": "pnlink", "run": "r_am3", "hash": "9f3c1a7e", "ago": 330},
    {"id": "trial_am", "name": "体验段", "task": "pick_cup", "trial": True, "wearer": "王五", "device": "pnlink", "run": "r_t1", "hash": "9f3c1a7e", "ago": 420},
    {"id": "b_prev", "name": "昨日下午场", "task": "pour_water", "trial": False, "wearer": "李四", "device": "pico", "run": "r_prev2", "hash": "41be07d2", "ago": 1440},
)


@dataclass
class Fx:
    hex: str
    ago_min: float
    dur: float
    mb: float
    task: str
    ego: bool = False
    status: str = "saved"
    error: str | None = None
    missing: tuple[str, ...] = ()
    queue_dropped: int = 0
    schema: int = 6
    robot: bool = False
    local: bool = False
    local_unreadable: bool = False
    incoming: float | None = None
    transfer: str | None = None
    replay: dict[str, Any] | None = None
    cache_only: bool = False
    batch: str | None = None
    seq: int = 1
    segment: str = "accepted"
    outcome: str = "成功"
    note: str = ""
    marks: tuple[tuple[float, str], ...] = ()
    qc: tuple[dict[str, Any], ...] = ()
    archive: dict[str, Any] | None = None
    events: tuple[dict[str, Any], ...] = ()
    derived: tuple[dict[str, Any], ...] = ()
    gone: bool = False
    rebuild: dict[str, Any] | None = None  # what a (re)built replay cache reports for this fixture
    sid: str = field(default="", init=False)


FIXTURES: tuple[Fx, ...] = (
    # 下午场 (pick_cup)
    Fx("e7d", 6, 36.8, 590, "pick_cup", ego=True, robot=True, batch="b_pm", seq=9, segment="pending_accept"),
    Fx("5b19e", 18, 51.0, 410, "pick_cup", robot=True, batch="b_pm", seq=8, segment="deferred", marks=((33.6, "抓取失败"),)),
    Fx("a02c", 26, 38.5, 610, "pick_cup", ego=True, robot=True, batch="b_pm", seq=7),
    Fx("c4410", 31, 29.8, 470, "pick_cup", ego=True, robot=True, batch="b_pm", seq=6, segment="redo", outcome="失败",
       note="杯子滑落", marks=((21.4, "抓取失败"),)),
    Fx("9d2f61", 45, 47.1, 750, "pick_cup", ego=True, robot=True, batch="b_pm", seq=5, incoming=0.45, transfer="interrupted"),
    Fx("931f78f7", 69, 42.3, 680, "pick_cup", ego=True, robot=True, local=True, transfer="complete", batch="b_pm", seq=4,
       note="抓取瞬间右手轻微抖动", marks=((14.2, "抖动"),),
       replay={"warnings": [W_RIGHT_GAP], "tweaks": {"/dexhand_right/cmd": {"gaps": 3, "max_interval_ms": 412.0}}}),
    Fx("3be0", 85, 33.4, 280, "pick_cup", robot=True, local=True, transfer="complete", batch="b_pm", seq=3),
    Fx("f9a1", 98, 12.1, 95, "pick_cup", ego=True, robot=True, status="incomplete", error="EGO topic /ego/right/video received no messages",
       missing=("/ego/right/video",), batch="b_pm", seq=2, outcome="中断", note="右目相机掉线"),
    Fx("77c2a", 102, 18.0, 260, "pick_cup", ego=True, robot=True, status="recording", batch="b_pm", seq=1, outcome="中断", note="录制中板端断电"),
    # 上午场 (pick_cup)
    Fx("d17", 250, 40.2, 640, "pick_cup", ego=True, robot=True, local=True, transfer="complete", batch="b_am", seq=4, replay={},
       qc=({"conclusion": "rejected", "reason": "段头未进入跟随, 曲线前 3 s 缺失", "after": 140},)),
    Fx("4e8a", 263, 44.7, 705, "pick_cup", ego=True, robot=True, local=True, transfer="complete", batch="b_am", seq=3,
       marks=((13.0, "卡顿"),),
       replay={"warnings": [W_RIGHT_GAP, W_EGO_SEQ], "tweaks": {"/dexhand_right/cmd": {"gaps": 3, "max_interval_ms": 412.0},
                                                               "/ego/left/video": {"seq": 4, "drop_frames": 4}}},
       qc=({"conclusion": "conditional", "reason": "右手命令短时卡顿, 其余正常", "ranges": ["00:12-00:18"], "after": 150},)),
    Fx("c03", 275, 39.6, 620, "pick_cup", ego=True, robot=True, local=True, transfer="complete", batch="b_am", seq=2, replay={},
       qc=({"conclusion": "passed", "after": 160},), derived=({"sigma": 60, "gap": 100, "after": 170},)),
    Fx("ab81", 313, 35.2, 560, "pick_cup", ego=True, local=True, transfer="complete", batch="b_am", seq=1, replay={},
       qc=({"conclusion": "passed", "after": 90},), archive={"after": 120, "location": "NAS /team/rp1/today"},
       events=({"kind": "cleanup", "after": 125, "detail": {"scope": "robot", "bytes": 560 * 1024**2}},)),
    # 体验段
    Fx("5e0", 418, 21.6, 330, "pick_cup", ego=True, robot=True, local=True, transfer="complete", batch="trial_am", seq=1,
       note="体验试采", replay={}, qc=({"conclusion": "passed", "after": 40},), archive={"after": 45, "location": ""}),
    # 昨日下午场 (pour_water, PICO)
    Fx("8a7", 1380, 48.3, 380, "pour_water", batch="b_prev", seq=3, gone=True, qc=({"conclusion": "passed", "after": 50},),
       archive={"after": 70, "location": "移动硬盘 RP-HDD-03"},
       events=({"kind": "transfer_completed", "after": 8, "detail": {}},
               {"kind": "cleanup", "after": 75, "detail": {"scope": "robot", "bytes": 380 * 1024**2}},
               {"kind": "cleanup", "after": 1100, "detail": {"scope": "local", "bytes": 380 * 1024**2}})),
    Fx("2c9d", 1402, 52.0, 410, "pour_water", local=True, transfer="complete", batch="b_prev", seq=2, replay={},
       qc=({"conclusion": "passed", "after": 55},), archive={"after": 80, "location": "移动硬盘 RP-HDD-03"},
       events=({"kind": "cleanup", "after": 85, "detail": {"scope": "robot", "bytes": 410 * 1024**2}},)),
    Fx("0e4", 1417, 30.0, 240, "pour_water", local=True, local_unreadable=True, transfer="complete", batch="b_prev", seq=1),
    # 无记录单: 命令行 ./record 采集或历史遗留
    Fx("b08", 2580, 26.4, 400, "wave_hand", ego=True, robot=True),
    Fx("7f3b", 7200, 31.7, 250, "wave_hand", local=True, rebuild={"warnings": [W_META]}),
    Fx("6d2e", 14400, 28.0, 220, "wave_hand", cache_only=True, replay={}),
    Fx("a1", 60000, 60.5, 520, "pick_cup", schema=5, local=True, transfer="complete"),
)


def _session(fx: Fx, start: datetime, remote_root: str) -> dict[str, Any]:
    topics = [t for t, _ in (EGO_TOPICS if fx.ego else ())] + [t for t, _ in ROBOT_TOPICS]
    start_ns = int(start.timestamp() * 1e9)
    closed = None if fx.status == "recording" else start_ns + int(fx.dur * 1e9)
    rng = random.Random(fx.hex)
    counts = {t: 0 if closed is None or t in fx.missing else round(HZ[t] * fx.dur * (0.995 + rng.random() * 0.004)) for t in topics}
    doc: dict[str, Any] = {
        "schema_version": fx.schema, "session_id": fx.sid, "request_id": f"req_{fx.hex}", "path": f"{remote_root}/{fx.sid}",
        "status": fx.status, "error": fx.error, "start_time_ns": start_ns, "closed_time_ns": closed, "task": fx.task,
        "topics": topics, "ego_enabled": fx.ego, "queue_dropped": fx.queue_dropped, "message_counts": counts,
        "missing_topics": [] if closed is None else list(fx.missing), "timezone": "Asia/Shanghai",
        "timestamp_source": "host_receive_time",
    }
    if fx.ego:
        doc["ego"] = dict(EGO_DEVICE)
    return doc


def _write_recording(directory: Path, session: dict[str, Any], size: int, *, unreadable: bool = False) -> None:
    (directory / "bag").mkdir(parents=True, exist_ok=True)
    if unreadable:
        (directory / "session.json").write_text(json.dumps(session, indent=2)[:-40] + "\n  ,,\n", encoding="utf-8")
    else:
        (directory / "session.json").write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
    total = sum(session["message_counts"].values())
    (directory / "bag" / "metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n  version: 9\n  storage_identifier: mcap\n"
        f"  message_count: {total}\n  files:\n  - path: bag_0.mcap\n    message_count: {total}\n",
        encoding="utf-8",
    )
    with (directory / "bag" / "bag_0.mcap").open("wb") as stream:
        stream.write(b"\x89MCAP0\r\n" + session["session_id"].encode())
        stream.truncate(max(1024, size))


def write_capture(
    config: AppConfig,
    *,
    session_id: str,
    request_id: str,
    task: str,
    duration_s: float,
    result: str,
    missing_topics: list[str],
) -> None:
    """Materialize a newly saved mock capture for the normal transfer/QC/archive flow.

    The bag is a small placeholder understood by the mock replay builder. This helper is
    called only by the hardware-free robot adapter, never by the real recording path.
    """
    duration = max(0.1, duration_s)
    fx = Fx(
        session_id.rsplit("_", 1)[-1], 0, duration, 0.01, task,
        status=result, missing=tuple(missing_topics),
        error="模拟保存不完整" if result == "incomplete" else None,
    )
    fx.sid = session_id
    start = datetime.now(timezone.utc) - timedelta(seconds=duration)
    session = _session(fx, start, config.robot.remote_root)
    session["request_id"] = request_id
    _write_recording(Path(config.robot.remote_root) / session_id, session, 4096)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def seed(config: AppConfig, store: AppStore, *, now: datetime | None = None, force: bool = False) -> bool:
    """Create the fixtures once. Returns True when it wrote anything."""
    if not force and store.get_setting(SEEDED_KEY):
        return False
    transfer = load_transfer(config.teleop_dir)
    now = (now or datetime.now(timezone.utc)).astimezone(BJ).replace(microsecond=0)
    robot_root = Path(config.robot.remote_root)
    local = config.local_recordings_dir
    for sub in ("raw", ".incoming", "transfers", "replay", "processed"):
        (local / sub).mkdir(parents=True, exist_ok=True)
    robot_root.mkdir(parents=True, exist_ok=True)
    options = replay_options(config.teleop_dir)
    host = f"{config.robot.user}@{config.robot.host}"

    batch_rows = {}
    for b in BATCHES:
        started = now - timedelta(minutes=b["ago"])
        batch_rows[b["id"]] = b
        store.save_batch({
            "id": b["id"], "name": f"{started.strftime('%m%d')} {b['name']}", "task_id": None, "task": b["task"],
            "trial": b["trial"], "device": b["device"], "target": 10, "wearer": b["wearer"], "meta": {}, "state": "closed",
            "started_at": _iso(started), "ended_at": _iso(started + timedelta(minutes=110)),
        })
        store.record_run_start(b["run"], b["device"], b["hash"], ["--mock"])

    statements: list[tuple[str, tuple[Any, ...]]] = []
    for fx in FIXTURES:
        start = now - timedelta(minutes=fx.ago_min)
        fx.sid = start.strftime("%Y%m%d_%H%M%S_") + fx.hex
        session = _session(fx, start, str(robot_root))
        size = int(fx.mb * 1024**2 * SCALE)
        closed = start + timedelta(seconds=fx.dur)

        def at(minutes: float) -> str:
            return _iso(closed + timedelta(minutes=minutes))

        if fx.robot:
            _write_recording(robot_root / fx.sid, session, size)
        if fx.local:
            _write_recording(local / "raw" / fx.sid, session, size, unreadable=fx.local_unreadable)
        if fx.incoming is not None:
            # A half-finished rsync: session.json and part of the MCAP in .incoming/.
            part = local / ".incoming" / fx.sid
            _write_recording(part, session, int(size * fx.incoming))
        if fx.transfer:
            source_dir = robot_root / fx.sid if fx.robot else local / "raw" / fx.sid
            try:
                source = transfer.snapshot(source_dir) if not fx.local_unreadable else {"files": {}, "metadata": {}}
            except (OSError, ValueError):
                source = {"files": {}, "metadata": session}
            record: dict[str, Any] = {
                "status": fx.transfer, "host": host,
                "remote_root": str(robot_root), "session": fx.sid, "started_at": at(6), "source": source,
            }
            if fx.transfer == "complete":
                record.update(local_path=str(local / "raw" / fx.sid), completed_at=at(7.5))
            else:
                record["error"] = "Interrupted; rerun the same command to resume"
            (local / "transfers" / f"{fx.sid}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if fx.replay is not None:
            if fx.cache_only:
                tmp = local / "raw" / fx.sid
                _write_recording(tmp, session, size)
                write_mock_replay(local, fx.sid, session, options, fx.replay)
                _remove_tree(tmp)
            else:
                write_mock_replay(local, fx.sid, session, options, fx.replay)
        for d in fx.derived:
            name = f"{fx.sid}_upper_gaussian{d['sigma']}ms"
            write_mock_smoothing(local / "raw" / fx.sid, local / "processed" / name, float(d["sigma"]), float(d["gap"]))
            statements.append((
                "INSERT OR REPLACE INTO derived_sessions (derived_id, source_session_id, kind, rel_path, params_json, created_at) VALUES (?, ?, 'smooth', ?, ?, ?)",
                (name, fx.sid, f"processed/{name}", json.dumps({"sigma_ms": d["sigma"], "gap_ms": d["gap"]}), at(d["after"])),
            ))

        if fx.batch:
            b = batch_rows[fx.batch]
            statements.append((
                """INSERT OR REPLACE INTO segments (session_id, request_id, batch_id, run_id, seq, trial, origin, result, counts_final,
                       missing_topics_json, duration_s, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'page', ?, ?, ?, ?, ?, ?)""",
                (fx.sid, session["request_id"], fx.batch, b["run"], fx.seq, 1 if b["trial"] else 0, fx.status if fx.status != "recording" else "incomplete",
                 0 if fx.status == "recording" else 1, json.dumps(list(fx.missing)), fx.dur, fx.segment, _iso(closed)),
            ))
            if fx.segment not in ("deferred", "pending_accept"):
                statements.append((
                    "INSERT INTO acceptances (session_id, revision, outcome, wearer, tags_json, notes, created_at) VALUES (?, 1, ?, ?, ?, ?, ?)",
                    (fx.sid, fx.outcome, b["wearer"], json.dumps([t for _, t in fx.marks], ensure_ascii=False), fx.note, at(0.4)),
                ))
            for elapsed_s, tag in fx.marks:
                statements.append((
                    "INSERT INTO marks (session_id, tag, note, elapsed_s, wall_time) VALUES (?, ?, '', ?, ?)",
                    (fx.sid, tag, elapsed_s, _iso(start + timedelta(seconds=elapsed_s))),
                ))
        for i, q in enumerate(fx.qc):
            statements.append((
                """INSERT INTO qc_records (session_id, revision, conclusion, reason, ranges_json, l3_checks_json, acked_warnings_json,
                       operator, created_at) VALUES (?, ?, ?, ?, ?, '{}', '[]', ?, ?)""",
                (fx.sid, i + 1, q["conclusion"], q.get("reason", ""), json.dumps(q.get("ranges", [])), q.get("operator", "赵质检"), at(q["after"])),
            ))
        if fx.archive:
            statements.append((
                "INSERT OR REPLACE INTO archive_marks (session_id, location, operator, archived_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (fx.sid, fx.archive.get("location", ""), fx.archive.get("operator", "赵质检"), at(fx.archive["after"]), at(fx.archive["after"])),
            ))
        for e in fx.events:
            detail = dict(e["detail"])
            if e["kind"] == "cleanup":
                detail.setdefault("target", fx.sid)
            statements.append((
                "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, ?, ?, ?)",
                (fx.sid, e["kind"], json.dumps(detail, ensure_ascii=False), at(e["after"])),
            ))
    store.records.execute(statements)
    store.set_setting(SEEDED_KEY, _iso(now))
    return True


def _remove_tree(path: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        for name in filenames:
            os.unlink(os.path.join(dirpath, name))
        for name in dirnames:
            os.rmdir(os.path.join(dirpath, name))
    os.rmdir(path)


def replay_hints() -> dict[str, dict[str, Any]]:
    """Mock replay builds keyed by session-id suffix: rebuilt caches keep the fixture's warnings."""
    return {fx.hex: fx.rebuild or fx.replay or {} for fx in FIXTURES}
