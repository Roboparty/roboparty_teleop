"""Recording fixtures on disk: v6 session dirs, transfer records and the facts/context builders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rp_app.library.adapter import scan_local
from rp_app.library.rules import Context, Facts, JobRef, Sources, facts

ROBOT_HOST = "robo@192.168.137.250"
REMOTE_ROOT = "/home/robo/rp1_deploy_wbc/recordings/raw"
OPTIONS = {"cache_version": 4, "preview_width": 960, "stale_ms": 100, "hand_stale_ms": 250}
TOPICS = ["/joint_states", "/imu", "/action", "/tracking/current_reference", "/dexhand_left/cmd", "/dexhand_right/cmd"]


def session_doc(sid: str, *, status: str = "saved", schema: int = 6, closed: bool = True, task: str = "pick_cup",
                missing: tuple[str, ...] = (), ego: bool = False, start_ns: int = 1_765_700_000_000_000_000) -> dict[str, Any]:
    return {
        "schema_version": schema, "session_id": sid, "request_id": f"req-{sid}", "path": f"{REMOTE_ROOT}/{sid}",
        "status": status, "error": None, "start_time_ns": start_ns,
        "closed_time_ns": start_ns + 30_000_000_000 if closed else None, "task": task, "topics": list(TOPICS),
        "ego_enabled": ego, "queue_dropped": 0,
        "message_counts": {t: 0 if t in missing or not closed else 1500 for t in TOPICS},
        "missing_topics": list(missing) if closed else [], "timezone": "Asia/Shanghai", "timestamp_source": "host_receive_time",
    }


def write_session(directory: Path, doc: dict[str, Any] | None = None, *, raw_text: str | None = None, payload: bytes = b"mcap" * 512) -> Path:
    (directory / "bag").mkdir(parents=True, exist_ok=True)
    text = raw_text if raw_text is not None else json.dumps(doc or session_doc(directory.name))
    (directory / "session.json").write_text(text, encoding="utf-8")
    (directory / "bag" / "metadata.yaml").write_text("rosbag2_bagfile_information: {}\n", encoding="utf-8")
    (directory / "bag" / "bag_0.mcap").write_bytes(payload)
    return directory


def write_transfer(root: Path, sid: str, *, status: str = "complete", host: str = ROBOT_HOST, remote_root: str = REMOTE_ROOT) -> None:
    (root / "transfers").mkdir(parents=True, exist_ok=True)
    record = {"status": status, "host": host, "remote_root": remote_root, "session": sid,
              "started_at": "2026-12-14T06:00:00+00:00", "source": {"files": {}, "metadata": {}}}
    if status == "complete":
        record["completed_at"] = "2026-12-14T06:01:00+00:00"
    (root / "transfers" / f"{sid}.json").write_text(json.dumps(record), encoding="utf-8")


def context(**overrides: Any) -> Context:
    base: dict[str, Any] = dict(
        robot_online=True, robot_host=ROBOT_HOST, remote_root=REMOTE_ROOT, local_root=Path("/tmp/none"),
        live_state="idle", live_session="", probe_ok=True, gate=False, jobs={}, viewers=frozenset(),
        replay_options=OPTIONS, batches={"b1": {"id": "b1", "name": "上午场", "task": "pick_cup", "trial": False,
                                                "device": "pnlink", "wearer": "张三", "state": "closed",
                                                "started_at": "", "imported": False},
                                         "imported": {"id": "imported", "name": "无记录单 (导入)", "task": None, "trial": False,
                                                      "device": None, "wearer": None, "state": "closed", "started_at": "",
                                                      "imported": True}},
        redo_requests={}, now_ms=1_765_700_100_000,
    )
    base.update(overrides)
    return Context(**base)


def remote_row(sid: str, *, status: str = "saved", closed: bool = True, schema: int = 6) -> dict[str, Any]:
    return {"name": sid, "status": status, "start_time_ns": 1_765_700_000_000_000_000, "duration_s": 30.0 if closed else None,
            "bytes": 4096, "schema_version": schema, "task": "pick_cup", "ego_enabled": False,
            "closed_time_ns": 1_765_700_030_000_000_000 if closed else None, "recorder_error": None,
            "missing_topics": [], "queue_dropped": 0}


def sheet(sid: str, *, status: str = "accepted", outcome: str | None = "成功", batch: str = "b1") -> dict[str, Any]:
    accs = [] if status in ("deferred", "pending_accept") else [
        {"revision": 1, "outcome": outcome, "wearer": "张三", "tags": [], "note": "", "at": "2026-12-14T06:00:00+00:00"}]
    return {"session_id": sid, "batch_id": batch, "run_id": None, "config_hash": None, "seq": 1, "trial": False,
            "origin": "page", "status": status, "result": "saved", "duration_s": 30.0, "created_at": "",
            "acceptances": accs, "marks": []}


def build(root: Path, sid: str, ctx: Context | None = None, *, remote: dict[str, Any] | None = None,
          qc: tuple[dict[str, Any], ...] = (), archive: dict[str, Any] | None = None, sheet_row: dict[str, Any] | None = None,
          replay_valid: bool = False) -> Facts:
    local = scan_local(root).recordings.get(sid)
    src = Sources(session_id=sid, remote=remote, local=local, sheet=sheet_row, qc=qc, archive=archive, replay_valid=replay_valid)
    return facts(src, ctx or context(local_root=root))


def job(kind: str, state: str = "running") -> JobRef:
    return JobRef(job_id="job_1", kind=kind, state=state, stage_text="传输中 40%", progress=0.4)
