"""Data API end to end in mock mode: list/detail, writes, jobs, QC, redo, cleanup protocol, export and access."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest

from rp_app.config import AppConfig
from rp_app.gateway import create_app
from rp_app.store.database import AppStore
from support.api import Api

H = {"X-RP-Client-Id": "cli-a"}
RO = {"X-RP-Client-Id": "cli-b"}
TERMINAL = {"succeeded", "failed", "interrupted", "cancelled"}


@pytest.fixture
def data(client: TestClient) -> TestClient:
    """Logged in as admin (conftest `client`, data routes need a session) with the operator lease on cli-a."""
    assert client.post("/api/v1/operator/claim", headers=H).status_code == 200
    return client


def rows(client: TestClient, **params: str) -> dict[str, dict[str, Any]]:
    res = client.get("/api/v1/recordings", params={"tab": "all", **params}, headers=H)
    assert res.status_code == 200, res.text
    return {r["session_id"]: r for r in res.json()["rows"]}


def sid(client: TestClient, suffix: str) -> str:
    return next(s for s in rows(client) if s.endswith(f"_{suffix}"))


def wait(client: TestClient, job_id: str, timeout_s: float = 15.0) -> dict[str, Any]:
    end = time.monotonic() + timeout_s
    while True:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["state"] in TERMINAL or time.monotonic() > end:
            return job
        time.sleep(0.05)


def test_list_covers_every_typical_state_and_detail_qc_views_render(data: TestClient) -> None:
    listing = data.get("/api/v1/recordings", params={"tab": "all"}).json()
    stages = {r["stage"] for r in listing["rows"]}
    assert {"pending_transfer", "pending_qc", "pending_archive", "archived", "abnormal", "corrupted"} <= stages
    pills = {r["stage_pill"]["text"] for r in listing["rows"]}
    assert {"未正常收尾", "保存不完整", "回传中断", "孤立缓存", "旧格式", "元数据损坏", "待重采", "待归档 · 有告警"} <= pills
    assert listing["counts"]["total"] == sum(listing["counts"][k] for k in ("transfer", "qc", "deferred", "cleanup"))
    assert listing["tab_counts"]["all"] == len(listing["rows"])
    for row in listing["rows"]:
        assert data.get(f"/api/v1/recordings/{row['session_id']}").status_code == 200
        assert data.get(f"/api/v1/recordings/{row['session_id']}/qc", headers=H).status_code == 200
    pending = data.get("/api/v1/recordings", params={"tab": "pending", "subfilter": "transfer"}).json()["rows"]
    # 待回传 = saved on the robot and no complete local copy (an interrupted download counts too).
    assert pending and all(r["last_known_robot_state"] == "saved" and r["local_state"] != "present" for r in pending)


def test_detail_assembles_timeline_forensics_and_derived_metrics(data: TestClient) -> None:
    d = data.get(f"/api/v1/recordings/{sid(data, 'f9a1')}").json()
    assert [s["key"] for s in d["timeline"]] == ["capture", "transfer", "qc", "post", "archive"]
    assert d["forensic"]["kind"] == "incomplete" and d["forensic"]["missing"] == ["/ego/right/video"]

    smoothed = data.get(f"/api/v1/recordings/{sid(data, 'c03')}").json()
    joints = smoothed["derived_details"][0]["joints"]
    assert len(joints) == 16 and joints[0]["joint"] == "waist_roll_joint"
    assert smoothed["machine"]["duration_s"] == pytest.approx(39.6)


def test_writes_require_the_operator_lease(data: TestClient) -> None:
    target = sid(data, "c03")
    for method, url, body in (
        ("post", f"/api/v1/recordings/{target}/archive", {"confirmed": True, "operator": "x"}),
        ("post", "/api/v1/jobs", {"kind": "transfer", "targets": [target]}),
        ("put", f"/api/v1/recordings/{target}/qc", {"conclusion": "passed", "operator": "x"}),
        ("post", "/api/v1/cleanup/plans", {"scope": "cache", "targets": [target]}),
    ):
        res = getattr(data, method)(url, json=body, headers=RO)
        assert res.status_code == 403 and res.json()["code"] == "NOT_OPERATOR", url
    assert data.get(f"/api/v1/recordings/{target}", headers=RO).status_code == 200


def test_batch_transfer_skips_ineligible_items_and_reports_a_summary(data: TestClient) -> None:
    ok, incomplete = sid(data, "a02c"), sid(data, "f9a1")
    res = data.post("/api/v1/jobs", json={"kind": "transfer", "targets": [ok, incomplete]}, headers=H).json()
    assert res["accepted"] == 1 and res["skipped"][0]["session_id"] == incomplete
    assert wait(data, res["job_id"])["state"] == "succeeded"
    row = rows(data)[ok]
    assert (row["stage"], row["location"]["main"]) == ("pending_qc", "本机 · 下载时已校验")
    notice = data.get("/api/v1/recordings").json()["notices"][0]
    assert notice["succeeded"] == 1 and notice["skipped"][0]["session_id"] == incomplete


def test_interrupted_transfer_resumes_from_incoming(data: TestClient) -> None:
    target = sid(data, "9d2f61")
    assert rows(data)[target]["next_action"]["id"] == "resume_transfer"
    res = data.post("/api/v1/jobs", json={"kind": "transfer", "targets": [target]}, headers=H).json()
    assert wait(data, res["job_id"])["state"] == "succeeded"
    assert rows(data)[target]["local_state"] == "present"


def test_transfer_refused_while_offline(data: TestClient) -> None:
    rt = data.app.state.runtime
    rt.data.mock_robot.online = False
    rt.data.remote.invalidate()
    target = sid(data, "a02c")
    res = data.post("/api/v1/jobs", json={"kind": "transfer", "targets": [target]}, headers=H)
    assert res.status_code == 409 and res.json()["skipped"][0]["reason"] == "未连接到机器人"
    row = rows(data)[target]
    assert row["robot_state"] == "offline" and row["next_action"]["diagnostic_target"] == "robot_ssh"


def test_replay_build_open_and_qc_strict_validation(data: TestClient) -> None:
    target = sid(data, "3be0")
    opened = data.post(f"/api/v1/recordings/{target}/replay/open", headers=H).json()
    assert opened["state"] == "building"
    assert wait(data, opened["job_id"])["state"] == "succeeded"
    ready = data.post(f"/api/v1/recordings/{target}/replay/open", headers=H).json()
    assert ready["state"] == "ready" and ready["rrd_url"].endswith("/recording.rrd")
    assert data.get(ready["rrd_url"]).status_code == 200

    ws = data.get(f"/api/v1/recordings/{target}/qc", headers=H).json()
    assert all(i["passed"] for i in ws["l1"]["items"]) and ws["suggested"] == "passed"
    bad = data.put(f"/api/v1/recordings/{target}/qc", json={"conclusion": "conditional", "ranges": "12-18"}, headers=H)
    assert bad.status_code == 400 and set(bad.json()["fields"]) == {"reason", "ranges", "operator"}
    saved = data.put(f"/api/v1/recordings/{target}/qc", json={"conclusion": "passed", "operator": "赵质检"}, headers=H)
    assert saved.json()["revision"] == 1
    assert data.get("/api/v1/recordings").json()["last_operator"] == "赵质检"


def test_cleanup_blocked_while_viewer_holds_the_recording(data: TestClient) -> None:
    target = sid(data, "c03")
    assert data.post(f"/api/v1/recordings/{target}/replay/open", headers=H).json()["state"] == "ready"
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "cache", "targets": [target]}, headers=H).json()
    assert not plan["items"] and plan["blocked"][0]["reason"] == "该段正在回放质检中, 请先关闭质检工作区"
    data.delete(f"/api/v1/recordings/{target}/replay")
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "cache", "targets": [target]}, headers=H).json()
    assert plan["items"]
    # A viewer acquired after the plan blocks execution too.
    data.post(f"/api/v1/recordings/{target}/replay/open", headers=H)
    res = data.post(f"/api/v1/cleanup/plans/{plan['plan_id']}/execute", json={"ack_risks": [], "confirm_text": "删除"}, headers=H)
    assert res.status_code == 409 and res.json()["code"] == "CLEANUP_BLOCKED"


def test_warning_must_be_acked_before_passed(data: TestClient) -> None:
    target = sid(data, "931f78f7")
    ws = data.get(f"/api/v1/recordings/{target}/qc", headers=H).json()
    assert ws["suggested"] == "conditional"
    warning = ws["l1"]["warnings"][0]
    assert "右手命令" in warning["zh"] and warning["key"].startswith("1-")
    res = data.put(f"/api/v1/recordings/{target}/qc", json={"conclusion": "passed", "operator": "a"}, headers=H)
    assert res.status_code == 400 and "conclusion" in res.json()["fields"]
    data.post(f"/api/v1/recordings/{target}/qc/warnings/{warning['key']}", json={"acked": True}, headers=H)
    assert data.put(f"/api/v1/recordings/{target}/qc", json={"conclusion": "passed", "operator": "a"}, headers=H).status_code == 200

def test_passed_requires_every_l1_check(data: TestClient, mock_cfg: AppConfig) -> None:
    from support.recordings import TOPICS, session_doc, write_session

    missing = TOPICS[0]
    target = "missing_topic"
    write_session(mock_cfg.local_recordings_dir / "raw" / target, session_doc(target, missing=(missing,)))
    ws = data.get(f"/api/v1/recordings/{target}/qc", headers=H).json()
    assert not ws["l1"]["passed"] and ws["suggested"] == "rejected"
    res = data.put(f"/api/v1/recordings/{target}/qc", json={"conclusion": "passed", "operator": "a"}, headers=H)
    assert res.status_code == 400 and "L1" in res.json()["fields"]["conclusion"]
    rejected = {"conclusion": "rejected", "reason": f"缺 {missing}", "operator": "a"}
    assert data.put(f"/api/v1/recordings/{target}/qc", json=rejected, headers=H).status_code == 200

    # Complete data without a replay report: no suggestion, and "passed" still waits for the report.
    healthy = sid(data, "3be0")
    ws = data.get(f"/api/v1/recordings/{healthy}/qc", headers=H).json()
    report = next(i for i in ws["l1"]["items"] if i["key"] == "report")
    assert report["passed"] is not True and ws["suggested"] is None
    res = data.put(f"/api/v1/recordings/{healthy}/qc", json={"conclusion": "passed", "operator": "a"}, headers=H)
    assert res.status_code == 400 and "conclusion" in res.json()["fields"]

def test_archive_requires_qc_and_confirmation(data: TestClient) -> None:
    pending = sid(data, "3be0")
    res = data.post(f"/api/v1/recordings/{pending}/archive", json={"confirmed": True, "operator": "a"}, headers=H)
    assert res.json()["code"] == "QC_REQUIRED"
    passed = sid(data, "c03")
    res = data.post(f"/api/v1/recordings/{passed}/archive", json={"confirmed": False, "operator": ""}, headers=H)
    assert set(res.json()["fields"]) == {"confirmed", "operator"}
    assert data.post(f"/api/v1/recordings/{passed}/archive", json={"confirmed": True, "operator": "a"}, headers=H).status_code == 200
    assert rows(data)[passed]["stage"] == "archived"


def test_redo_is_idempotent_across_restart_and_feeds_batch_count(mock_cfg: AppConfig) -> None:
    with TestClient(create_app(mock_cfg, fast_mock=True)) as client:
        assert Api(client).login().status_code == 200
        client.post("/api/v1/operator/claim", headers=H)
        target = sid(client, "d17")
        first = client.post(f"/api/v1/recordings/{target}/redo", headers=H).json()
        again = client.post(f"/api/v1/recordings/{target}/redo", headers=H).json()
        assert (first["already"], first["redo"], first["batch_closed"]) == (False, 1, True)
        assert (again["already"], again["redo"]) == (True, 1)
        field = client.post(f"/api/v1/recordings/{sid(client, 'c4410')}/redo", headers=H).json()
        assert field["code"] == "NOT_REJECTED"
        cookies = dict(client.cookies)
    # The same browser after a server restart: its session cookie still holds the admin seat.
    with TestClient(create_app(mock_cfg, fast_mock=True), cookies=cookies) as client:
        assert client.post("/api/v1/operator/claim", headers=H).status_code == 200
        assert client.post(f"/api/v1/recordings/{target}/redo", headers=H).json()["already"] is True
        batches = client.get("/api/v1/recordings").json()["batches"]
        redo = {b["name"]: b["redo"] for b in batches}
        # 上午场: one data-page request; 下午场: one field redo.
        assert sorted(redo.values(), reverse=True)[:2] == [1, 1]
        assert rows(client)[target]["next_action"]["label"] == "已安排重采"


def test_supplement_creates_imported_anchor_and_appends_revisions(data: TestClient) -> None:
    target = sid(data, "b08")
    assert rows(data)[target]["capture_outcome"] == "无记录单"
    first = data.post(f"/api/v1/recordings/{target}/acceptance", json={"outcome": "成功", "wearer": "王五"}, headers=H).json()
    second = data.post(f"/api/v1/recordings/{target}/acceptance", json={"outcome": "中断", "wearer": "王五", "note": "改判"}, headers=H).json()
    assert (first["revision"], second["revision"]) == (1, 2)
    detail = data.get(f"/api/v1/recordings/{target}").json()
    assert detail["capture_outcome"] == "中断" and [r["revision"] for r in detail["sheet"]["revisions"]] == [2, 1]
    assert detail["batch_id"] == "imported"
    pending = sid(data, "e7d")
    res = data.post(f"/api/v1/recordings/{pending}/acceptance", json={"outcome": "成功", "wearer": "张三"}, headers=H)
    assert res.json()["code"] == "PENDING_ACCEPT"


def test_cleanup_protocol_risks_confirm_text_and_data_changed(data: TestClient, mock_cfg: AppConfig) -> None:
    unarchived, unfinalized = sid(data, "a02c"), sid(data, "77c2a")
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "robot", "targets": [unarchived, unfinalized]}, headers=H).json()
    assert [i["session_id"] for i in plan["items"]] == [unarchived]
    assert plan["blocked"][0]["session_id"] == unfinalized
    codes = {r["code"] for r in plan["risks"]}
    assert {"NO_LOCAL_COPY", "NOT_ARCHIVED", "NOT_INSPECTED", "PERMANENT_DELETE"} <= codes
    acks = [r["code"] for r in plan["risks"] if r["requires_ack"]]
    url = f"/api/v1/cleanup/plans/{plan['plan_id']}/execute"
    assert data.post(url, json={"ack_risks": acks, "confirm_text": "delete"}, headers=H).json()["code"] == "CONFIRM_TEXT"
    assert data.post(url, json={"ack_risks": [], "confirm_text": "删除"}, headers=H).json()["code"] == "RISK_NOT_ACKED"
    job = data.post(url, json={"ack_risks": acks, "confirm_text": "删除"}, headers=H).json()
    assert wait(data, job["job_id"])["state"] == "succeeded"
    # The record sheet stays; only the copies are gone, and the cleanup shows up in the timeline.
    gone = rows(data)[unarchived]
    assert (gone["stage"], gone["location"]["main"], gone["robot_state"]) == ("gone", "副本已清理", "none")
    timeline = data.get(f"/api/v1/recordings/{unarchived}").json()["timeline"]
    assert "删除板端副本" in timeline[-1]["summary"]
    assert data.post(url, json={"ack_risks": acks, "confirm_text": "删除"}, headers=H).json()["code"] == "PLAN_NOT_FOUND"

    target = sid(data, "c03")
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "cache", "targets": [target]}, headers=H).json()
    (mock_cfg.local_recordings_dir / "replay" / target / "extra.txt").write_text("changed")
    job = data.post(f"/api/v1/cleanup/plans/{plan['plan_id']}/execute", json={"ack_risks": [], "confirm_text": "删除"}, headers=H).json()
    done = wait(data, job["job_id"])
    assert done["items"][0]["error"]["code"] == "DATA_CHANGED"
    assert (mock_cfg.local_recordings_dir / "replay" / target / "replay.rrd").exists()


def test_cleanup_rejects_wildcards_and_empty_selection(data: TestClient) -> None:
    for targets in ([], ["*"], ["../x"]):
        res = data.post("/api/v1/cleanup/plans", json={"scope": "local", "targets": targets}, headers=H)
        assert res.status_code == 400 and res.json()["code"] == "EMPTY_TARGETS"


def test_smooth_creates_registered_derived_row_and_processed_cleanup(data: TestClient) -> None:
    target = sid(data, "3be0")
    job = data.post("/api/v1/jobs", json={"kind": "smooth", "targets": [target], "options": {"sigma_ms": 80, "gap_ms": 100}}, headers=H).json()
    assert wait(data, job["job_id"])["state"] == "succeeded"
    derived = rows(data)[target]["derived"]
    assert [d["derived_id"] for d in derived] == [f"{target}_upper_gaussian80ms"]
    dup = data.post("/api/v1/jobs", json={"kind": "smooth", "targets": [target], "options": {"sigma_ms": 80, "gap_ms": 100}}, headers=H)
    assert dup.json()["code"] == "EXISTS"
    bad = data.post("/api/v1/jobs", json={"kind": "smooth", "targets": [target], "options": {"sigma_ms": -1, "gap_ms": 0}}, headers=H)
    assert set(bad.json()["fields"]) == {"sigma", "gap"}
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "processed", "targets": [derived[0]["derived_id"]]}, headers=H).json()
    assert plan["items"][0]["source_session_id"] == target
    job = data.post(f"/api/v1/cleanup/plans/{plan['plan_id']}/execute", json={"ack_risks": [], "confirm_text": "删除"}, headers=H).json()
    assert wait(data, job["job_id"])["state"] == "succeeded"
    assert rows(data)[target]["derived"] == []


def test_csv_export_has_bom_and_record_sheet_columns(data: TestClient) -> None:
    res = data.get("/api/v1/exports/sheet.csv", params={"tab": "all"})
    assert res.headers["content-type"].startswith("text/csv")
    text = res.content.decode("utf-8")
    assert text.startswith("﻿批次名,任务名,录制编号")
    assert text.count("\r\n") == len(rows(data)) + 1


def test_status_bar_todo_and_snapshot_follow_the_library(data: TestClient) -> None:
    state = data.get("/api/v1/state").json()
    counts = data.get("/api/v1/recordings").json()["counts"]
    assert state["data"]["counts"]["total"] == counts["total"]
    assert state["capture"]["statusbar"]["todo"] == counts["total"]


def test_jobs_left_running_are_interrupted_after_restart(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "app.db")
    try:
        store.records.save_job({"id": "job_old", "kind": "transfer", "state": "running", "options": {},
                                "items": [{"session_id": "s1", "state": "running", "stage_text": "传输中 40%", "progress": 0.4}]})
        from rp_app.jobs.engine import JobEngine

        engine = JobEngine(store.records, on_change=lambda: None)
        engine.recover()
        job = engine.get("job_old")
        assert job is not None and job.state == "interrupted"
        assert job.items[0].state == "interrupted" and job.items[0].resumable
        assert json.loads(json.dumps(engine.view(job).model_dump()))["items"][0]["error"]["code"] == "BACKEND_RESTARTED"
    finally:
        store.close()


def test_data_routes_and_replay_proxy_need_a_login(anon_client: TestClient) -> None:
    for path in ("/api/v1/recordings", "/api/v1/jobs", "/replay/v1/recording.rrd", "/replay/v1/viewer"):
        res = anon_client.get(path, headers=H)
        assert res.status_code == 401 and res.json()["code"] == "AUTH_REQUIRED", path


def test_batch_name_and_id_return_the_same_rows_and_export(data: TestClient) -> None:
    import csv
    import io

    listing = data.get("/api/v1/recordings", params={"tab": "all"}).json()
    batch = next(b for b in listing["batches"] if any(r["batch_id"] == b["id"] for r in listing["rows"]))
    by_id = rows(data, batch=batch["id"])
    by_name = rows(data, batch=batch["name"])
    assert by_id and by_name == by_id
    assert all(r["batch_id"] == batch["id"] for r in by_name.values())
    exports = [data.get("/api/v1/exports/sheet.csv", params={"tab": "all", "batch": value})
               for value in (batch["id"], batch["name"])]
    assert all(r.status_code == 200 for r in exports)
    assert exports[0].content == exports[1].content
    assert len(list(csv.reader(io.StringIO(exports[0].content.decode("utf-8-sig"))))) == len(by_id) + 1


@pytest.mark.parametrize("status,closed", [("recording", False), ("saved", True)])
def test_local_only_metadata_drives_list_and_cleanup(data: TestClient, mock_cfg: AppConfig, status: str, closed: bool) -> None:
    from support.recordings import session_doc, write_session

    target = "local_review"
    path = mock_cfg.local_recordings_dir / "raw" / target
    write_session(path, session_doc(target, status=status, closed=closed))
    row = rows(data)[target]
    assert row["robot_state"] == "none"
    assert row["stage"] == ("abnormal" if status == "recording" else "pending_qc")
    plan = data.post("/api/v1/cleanup/plans", json={"scope": "local", "targets": [target]}, headers=H).json()
    if status == "recording":
        assert plan["items"] == [] and len(plan["blocked"]) == 1
        assert "未收尾" in plan["blocked"][0]["reason"]
        detail = data.get(f"/api/v1/recordings/{target}").json()
        assert str(path) in detail["forensic"]["steps"][0]
    else:
        assert len(plan["items"]) == 1 and not plan["blocked"]
    assert (path / "session.json").is_file()


def test_replay_urls_use_current_request_origin_in_open_and_workspace(data):
    target = sid(data, "931f78f7")
    opened = data.post(f"/api/v1/recordings/{target}/replay/open", headers=H).json()
    workspace = data.get(f"/api/v1/recordings/{target}/qc", headers=H).json()
    for replay in (opened, workspace["replay"]):
        assert replay["rrd_url"].startswith("http://testserver/replay/")

    # Reloading through a different browser-facing proxy must rebuild the URL.
    workspace = data.get(
        f"/api/v1/recordings/{target}/qc",
        headers={**H, "X-Forwarded-Host": "capture.example:8443", "X-Forwarded-Proto": "https"},
    ).json()
    assert workspace["replay"]["viewer_id"] == opened["viewer_id"]
    assert workspace["replay"]["rrd_url"].startswith("https://capture.example:8443/replay/")


def test_typed_corrupt_metadata_is_isolated_at_http_boundary(data, mock_cfg):
    from support.recordings import write_session, session_doc
    root = mock_cfg.local_recordings_dir
    write_session(root / "raw" / "broken_type", {**session_doc("broken_type"), "schema_version": []})
    write_session(root / "processed" / "broken_derived", {"processing": "corrupt"})
    response = data.get("/api/v1/recordings", params={"tab": "all"}, headers=H)
    assert response.status_code == 200
    broken = next(r for r in response.json()["rows"] if r["session_id"] == "broken_type")
    assert broken["stage_pill"]["text"]
    assert data.get("/api/v1/recordings/broken_type", headers=H).status_code == 200
    healthy = sid(data, "931f78f7")
    assert data.get(f"/api/v1/recordings/{healthy}", headers=H).status_code == 200
    assert data.get(f"/api/v1/recordings/{healthy}/qc", headers=H).status_code == 200


@pytest.mark.parametrize("value", [True, "Infinity", "1e309", "NaN"])
def test_smoothing_api_rejects_invalid_numbers_before_creating_job(data, value):
    target = sid(data, "931f78f7")
    before = len(data.get("/api/v1/jobs").json())
    response = data.post("/api/v1/jobs", headers=H, json={"kind": "smooth", "targets": [target], "options": {"sigma_ms": value, "gap_ms": value}})
    assert response.status_code == 400
    assert len(data.get("/api/v1/jobs").json()) == before


@pytest.mark.parametrize(("status", "media_type"), [
    (200, "text/html"), (200, "application/javascript"), (503, "text/html"),
])
def test_replay_proxy_only_patches_successful_viewer_html(data, monkeypatch, status, media_type):
    from fastapi import Response
    from rp_app.gateway import data_routes

    target = sid(data, "931f78f7")
    opened = data.post(f"/api/v1/recordings/{target}/replay/open", headers=H).json()
    viewer = data.app.state.runtime.data.viewers.get(target)
    viewer.port = 12345  # The HTTP proxy below is intercepted, so no socket is used.
    body = b"<html><head></head><body>viewer</body></html>"

    async def upstream(*_args):
        return Response(body, status_code=status, media_type=media_type, headers={"ETag": "upstream"})

    monkeypatch.setattr(data_routes, "proxy_http_preview", upstream)
    response = data.get(f"/replay/{opened['viewer_id']}/viewer/")
    assert response.status_code == status
    if status == 200 and media_type == "text/html":
        assert b"credentials: 'same-origin'" in response.content
        assert b"url.origin === location.origin && url.pathname === rrdPath" in response.content
        assert "etag" not in response.headers
        assert int(response.headers["content-length"]) == len(response.content)
    else:
        assert response.content == body
        assert response.headers["etag"] == "upstream"
