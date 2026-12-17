"""B1 task routes (tasks.md §7): permissions, ownership 404, error codes, snapshot and delta fields."""

from __future__ import annotations

from fastapi.testclient import TestClient

from support.api import Api


def test_me_and_task_list(client: TestClient, api: Api) -> None:
    me = client.get("/api/v1/me").json()
    assert me["state"] == "signed_in" and me["mock"] is True and me["account"]["account_id"] == "op_zhangxiao"
    body = client.get("/api/v1/tasks/mine").json()
    assert body["counts"] == {"todo": 6, "done": 1, "all": 8}
    assert body["sync"]["state"] == "ok"
    ids = {i["id"]: i for i in body["items"]}
    assert set(body["order"]["all"]) == set(ids)
    first = ids[body["order"]["todo"][0]]
    assert first["flags"][0]["id"] == "high"


def test_detail_primary_depends_on_requester(client: TestClient, api: Api) -> None:
    tid = api.task_id("pick_cup")
    op = client.get(f"/api/v1/tasks/{tid}", headers=api.headers()).json()
    assert op["primary"] == {"label": "去采集", "action": "select", "enabled": True, "reason": None, "secondary": None}
    viewer = client.get(f"/api/v1/tasks/{tid}", headers={"X-RP-Client-Id": "someone-else"}).json()
    assert viewer["primary"]["enabled"] is False and viewer["primary"]["secondary"]["label"] == "查看采集页"
    assert [r["key"] for r in op["requirements"]] == [
        "code", "device", "hands", "max_sec", "scene", "due", "priority", "assigned_by", "assigned_at",
    ]
    assert op["references"][0]["host"] == "tasks.example.com"
    missing = client.get("/api/v1/tasks/nope")
    assert missing.status_code == 404 and missing.json()["code"] == "TASK_NOT_FOUND"


def test_select_from_tasks_page_prefills_and_logs(api: Api) -> None:
    tid = api.task_id("pick_cup")
    api.ok("task_select", {"taskId": tid, "from": "tasks"})
    cap = api.capture()
    assert cap["batch"]["task"] == "pick_cup" and cap["batch"]["task_title"] == "抓取水杯放入托盘"
    assert cap["batch"]["plan"] == 36
    pre = cap["precheck"]
    assert pre["meta"]["hands"] == "right" and pre["meta"]["max_sec"] == 60
    assert pre["meta_locked"] == ["instruction", "scene", "hands", "max_sec"]
    assert cap["log"][0]["text"] == "为本批次选择任务 抓取水杯放入托盘 (来自任务页)"
    state = api.state()
    assert state["tasks"]["current_task_id"] == tid and state["tasks"]["home"] == "tasks"
    card = next(i for i in api.client.get("/api/v1/tasks/mine").json()["items"] if i["id"] == tid)
    assert card["current"] and card["flags"][0]["id"] == "current"


def test_task_select_guards(api: Api) -> None:
    for code, expected in (("wipe_table", "TASK_PAUSED"), ("hand_over", "TASK_CANCELLED"), ("stack_blocks", "TASK_COMPLETED")):
        assert api.rejected("task_select", {"taskId": api.task_id(code)})["code"] == expected
    assert api.rejected("task_select", {"taskId": "t_pick_cup"}, status=404)["code"] == "TASK_NOT_FOUND"


def test_capture_options_only_list_selectable_tasks_in_page_order(api: Api) -> None:
    options = api.capture()["batch"]["task_options"]
    assert [o["name"] for o in options] == ["pick_cup", "press_button", "pour_water", "fold_towel", "open_drawer"]
    assert options[0]["title"] == "抓取水杯放入托盘" and options[0]["source"] == "platform"


def test_sync_is_allowed_read_only_and_retry_requires_operator(client: TestClient, api: Api) -> None:
    res = client.post("/api/v1/tasks/sync", headers={"X-RP-Client-Id": "viewer"})
    assert res.status_code == 200 and "state" in res.json()
    denied = client.post("/api/v1/tasks/reports/x/retry", headers={"X-RP-Client-Id": "viewer"})
    assert denied.status_code == 403
    missing = client.post("/api/v1/tasks/reports/x/retry", headers=api.headers())
    assert missing.status_code == 404 and missing.json()["code"] == "REPORT_NOT_FOUND"


def test_task_routes_need_a_login(anon_client: TestClient) -> None:
    # Like every other /api/v1 route (auth.md §4): no session, no task data.
    for method, path in (
        ("GET", "/api/v1/me"),
        ("GET", "/api/v1/tasks/mine"),
        ("POST", "/api/v1/tasks/sync"),
        ("GET", "/api/v1/tasks/anything"),
        ("POST", "/api/v1/tasks/reports/x/retry"),
    ):
        res = anon_client.request(method, path, headers={"X-RP-Client-Id": "anon"})
        assert res.status_code == 401, path


def test_legacy_task_endpoints(client: TestClient, api: Api) -> None:
    legacy = client.get("/api/v1/tasks").json()
    assert {"id", "name", "target", "done"} == set(legacy[0])
    res = client.post(
        "/api/v1/tasks", json={"id": "t_new", "name": "new_code", "target": 5}, headers=api.headers()
    )
    assert res.status_code == 200
    assert "new_code" in [o["name"] for o in api.capture()["batch"]["task_options"]]


def test_stream_carries_tasks_snapshot_and_delta(client: TestClient, api: Api) -> None:
    with client.websocket_connect("/api/v1/stream?client_id=cli-a") as ws:
        hello = ws.receive_json()
        assert hello["data"]["tasks"]["account"]["state"] == "signed_in"
        rev = hello["data"]["tasks"]["rev"]
        api.ok("task_select", {"taskId": api.task_id("pick_cup")})
        for _ in range(20):
            msg = ws.receive_json()
            if msg["type"] == "delta" and msg["topic"] == "tasks":
                assert msg["data"]["rev"] > rev and msg["data"]["current_task_id"]
                break
        else:
            raise AssertionError("no tasks delta after task_select")
