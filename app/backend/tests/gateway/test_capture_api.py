"""End-to-end capture flows driven through the HTTP command API and state stream."""

from __future__ import annotations

from dataclasses import replace
import time

from fastapi.testclient import TestClient

from rp_app.robotlink import DiskUsage
from support.api import Api
from support.robot import foreign_recording, publish_status


def test_full_capture_lifecycle_with_web_enable_and_review_restore_notice(client: TestClient, api: Api) -> None:
    with client.websocket_connect("/api/v1/stream?client_id=cli-a") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "snapshot"
        assert hello["data"]["capture"]["mode"] == "not_ready"

    # 1. Select task.
    api.ok("task_select", {"taskId": api.task_id("pick_cup")})

    # 2. Robot enable via web mode: step-by-step Triggers do NOT auto-pass item #3.
    api.ok("select_robot_mode", {"mode": "web"})
    for action in ("enable", "reset", "start_inference"):
        api.confirm("robot_control", {"action": action})
    robot_check = api.check("robot")
    assert robot_check["pass"] is False  # Safety contract: manual confirmation still required!
    assert robot_check["enable_select"]["last_result"]["action"] == "start_inference"

    # Confirm robotReady manually -> passes item #3.
    api.ok("set_check", {"field": "robotReady", "value": True})

    # stop_inference runs without confirm and immediately invalidates robotReady.
    api.ok("robot_control", {"action": "stop_inference"})
    assert api.check("robot")["pass"] is False

    # Re-start inference and re-confirm robotReady.
    api.confirm("robot_control", {"action": "start_inference"})
    api.ok("set_check", {"field": "robotReady", "value": True})

    # 3. Select input device PN-Link (starts with publish=True since robotReady is confirmed).
    api.ok("select_device", {"device": "pnlink"})

    # 4. Run PN-Link calibration wizard.
    api.ok("calib_open")
    api.ok("calib_ready", {"value": True})
    api.ok("calib_start")
    api.wait(lambda c: next(i for i in c["checks"] if i["id"] == "calib")["pass"] is True)
    api.ok("calib_close")

    # 5. Confirm preview -> all 7 checks pass -> ready!
    api.ok("set_check", {"field": "previewOk", "value": True})
    st = api.capture()
    assert st["mode"] == "ready"
    assert st["pass_count"] == 7

    # 6. Start batch from precheck.
    api.ok("batch_start", {"target": "2", "wearer": "张三", "meta": {"instruction": "拿起杯子", "hands": "both"}})

    # 7. Follow -> wait transition -> Record -> Mark -> Stop & Save.
    api.ok("follow")
    api.wait(lambda c: c["beats"]["primary"]["cmd"] == "record_start")
    api.ok("record_start")
    api.wait(lambda c: c["statusbar"]["recording"]["text"] == "录制中")

    api.ok("mark", {"tag": "抖动"})
    assert "抖动" in api.capture()["marked_tags"]

    api.ok("stop_save")
    st = api.wait(lambda c: c["review"] is not None)
    assert st["mode"] == "capturing"  # Manual entry into review (not auto-switched).

    # Open review BEFORE restoring -> formal 7034cfe requirement: robot_following is True and restore is allowed!
    api.ok("open_review")
    st = api.capture()
    assert st["mode"] == "review"
    assert st["review"]["robot_following"] is True

    # Restore from review card, wait standby, then accept segment.
    api.ok("restore")
    api.wait(lambda c: c["review"]["robot_following"] is False and c["review"]["robot_restoring"] is False)
    api.ok("accept", {"completion": "成功", "tags": ["抖动"], "note": "首段正常"})

    st = api.capture()
    assert st["mode"] == "ready"
    assert st["batch"]["done"] == 1
    assert st["batch"]["task_done"] == 25  # 24 base + 1 current batch

    # 8. End batch wizard enforces strict 5-step lock order.
    api.ok("wizard_open")
    api.rejected("exit_teleop")  # Step 2 not checked yet.
    api.ok("wizard_set", {"field": "robotSupported", "value": True})
    api.ok("exit_teleop")
    api.ok("wizard_set", {"field": "boardClosed", "value": True})
    assert api.ok("wizard_close")["data"]["finished"] is True

    # New draft batch auto-created, cumulative task done persisted as 25.
    st = api.capture()
    assert st["batch"]["state"] == "draft"
    assert st["batch"]["task"] is None
    pick_opt = next(o for o in st["batch"]["task_options"] if o["name"] == "pick_cup")
    assert pick_opt["done"] == 25


def test_trial_batch_single_segment_and_stale_confirm_rejection(api: Api) -> None:
    # Select trial mode (skips precheck), complete readiness.
    api.ok("trial_select")
    api.ok("select_robot_mode", {"mode": "board"})
    api.ok("set_check", {"field": "robotReady", "value": True})
    api.ok("select_device", {"device": "pico"})
    api.ok("set_check", {"field": "calibrated", "value": True})
    api.ok("set_check", {"field": "previewOk", "value": True})
    api.ok("batch_start")

    # Request soft-limit confirm for RECORD_BEFORE_FOLLOW, then mutate rev so the token becomes stale.
    token = api.rejected("record_start")["confirm"]["token"]
    api.ok("batch_rename", {"name": "20261208-体验"})
    assert api.rejected("record_start", confirm_token=token)["code"] == "STALE_CONFIRM_TOKEN"

    # Normal single segment in trial batch -> accept auto-opens end wizard.
    api.ok("follow")
    api.wait(lambda c: c["beats"]["primary"]["cmd"] == "record_start")
    api.ok("record_start")
    api.wait(lambda c: c["statusbar"]["recording"]["text"] == "录制中")
    api.ok("stop_save")
    api.wait(lambda c: c["review"] is not None)
    api.ok("restore")
    api.wait(lambda c: c["review"]["robot_following"] is False and c["review"]["robot_restoring"] is False)
    api.ok("open_review")
    api.ok("accept", {"completion": "成功"})

    st = api.capture()
    assert st["wizard"] is not None
    assert st["wizard"]["summary"]["trial"] is True

    # Closing wizard early leaves main CTA as "结束体验", and follow/record_start are hard-blocked (TRIAL_DONE).
    api.ok("wizard_close")
    st = api.capture()
    assert st["beats"]["primary"]["cmd"] == "wizard_open"
    assert st["beats"]["primary"]["label"] == "结束体验"
    assert api.rejected("follow")["code"] == "TRIAL_DONE"


def test_disk_alert_and_orphan_recording_resolution(api: Api) -> None:
    rt = api.runtime
    # Simulate low board disk space (< 3 segs at 0.6 GB/seg).
    rt.robot.last_disk = DiskUsage(board_gb=1.0, local_gb=40.0, checked_mono=time.monotonic())
    rt.workflow.capture.evaluate_disk_low()
    rt.hub.publish_state_change("capture")
    disk_alert = api.capture()["disk_alert"]
    assert disk_alert is not None
    assert disk_alert["segs"] == 1

    # Simulate orphan recording on robot while in draft batch -> select_device prompts resolve.
    publish_status(rt, foreign_recording("first-session", "foreign-req"))
    rt.hub.publish_state_change("capture")
    confirm = api.rejected("select_device", {"device": "pnlink"})["confirm"]
    assert confirm["code"] == "ORPHAN_RECORDING"
    assert confirm["resolve_cmd"] == "orphan_stop"

    api.rejected("orphan_stop")
    publish_status(rt, replace(rt.robot.status, request_id="other-req"))
    stale = api.rejected("orphan_stop", confirm_token=confirm["token"])
    assert stale["code"] == "STALE_CONFIRM_TOKEN"
    assert rt.robot.status.state == "recording"

    publish_status(rt, replace(rt.robot.status, session_id="replacement-session"))
    stopped = api.confirm("orphan_stop")
    assert stopped["data"]["session_id"] == "replacement-session"
    assert api.capture()["rec_unknown"] is False


def test_robot_confirmation_survives_unrelated_state_updates(api: Api) -> None:
    rt = api.runtime
    api.ok("select_robot_mode", {"mode": "web"})
    args = {"action": "reset"}
    token = api.confirm_prompt("robot_control", args)["token"]
    rev = api.state()["rev"]
    rt.workflow.on_robot_status(replace(rt.robot.status, received_mono=time.monotonic()))
    api.ok("batch_rename", {"name": "名称已更新"})
    assert api.state()["rev"] > rev
    assert api.ok("robot_control", args, confirm_token=token)["data"]["status"] == "succeeded"


def test_defer_keeps_every_field_mark_for_the_data_page(client: TestClient, api: Api) -> None:
    """"Decide later" with no tags keeps the marks (data.md §1.3 item 2); accept/redo keep selected tags only."""
    api.ok("task_select", {"taskId": api.task_id("pick_cup")})
    api.ok("select_robot_mode", {"mode": "web"})
    for action in ("enable", "reset", "start_inference"):
        api.confirm("robot_control", {"action": action})
    api.ok("set_check", {"field": "robotReady", "value": True})
    api.ok("select_device", {"device": "pnlink"})
    api.ok("calib_open")
    api.ok("calib_ready", {"value": True})
    api.ok("calib_start")
    api.wait(lambda c: next(i for i in c["checks"] if i["id"] == "calib")["pass"] is True)
    api.ok("calib_close")
    api.ok("set_check", {"field": "previewOk", "value": True})
    api.ok("batch_start", {"target": "2", "wearer": "张三"})
    api.ok("follow")
    api.wait(lambda c: c["beats"]["primary"]["cmd"] == "record_start")
    api.ok("record_start")
    api.wait(lambda c: c["statusbar"]["recording"]["text"] == "录制中")
    api.ok("mark", {"tag": "抖动"})
    api.ok("mark", {"tag": "手滑"})
    api.ok("stop_save")
    api.wait(lambda c: c["review"] is not None)
    api.ok("open_review")
    api.ok("restore")
    api.wait(lambda c: c["review"]["robot_following"] is False and c["review"]["robot_restoring"] is False)
    session_id = api.capture()["review"]["session_id"]
    api.ok("defer", {"tags": [], "note": ""})

    store = api.runtime.store
    assert sorted(m["tag"] for m in store.list_segment_marks(session_id)) == ["手滑", "抖动"]
    sheet = store.records.sheets()[session_id]
    assert sheet["status"] == "deferred" and len(sheet["marks"]) == 2
