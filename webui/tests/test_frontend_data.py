"""Run the real recording-list renderer in Node with a minimal element stub."""
import json
from pathlib import Path
import subprocess

import pytest

from test_frontend_settings import node

WEBUI = Path(__file__).resolve().parents[1]


def render_list(data, location):
    source = (WEBUI / "static/app.js").read_text()
    helpers = source[source.index("const esc"):source.index("// 每个页面")]
    renderer = source[source.index("function renderDataResults"):source.index("function renderManagement")]
    script = (
        "const els = {};\n"
        "const $ = (id) => els[id] ||= { id, classList: { toggle() {} }, removeAttribute() {}, disabled: false };\n"
        f"let dataLocation = {json.dumps(location)};\nlet isController = true;\n"
        + helpers + renderer
        + f"\nrenderDataResults({json.dumps(data)}, false);\nconsole.log($('dataList').innerHTML);"
    )
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("location, expected", [("local", "本机没有录制。"), ("remote", "机器人上没有录制。")])
def test_empty_list_after_refresh_says_no_recordings(location, expected):
    slot = {"rows": [], "updated_at": 1767268800000, "error": None, "stale": False}
    html = render_list({"local": slot, "robot": slot}, location)
    assert expected in html
    assert "请点击" not in html


@pytest.mark.parametrize("label, tone", [("下载时已校验", "ok"), ("未下载", "muted"), ("下载未完成", "warn"),
                                         ("本机存在，未确认", "warn"), ("不可读取", "bad")])
def test_robot_rows_show_local_copy_like_record_cli_with_colour(label, tone):
    slot = {"rows": [{"name": "20261105_112156_608a1b15", "status": "saved", "bytes": 1048576,
                      "duration_s": 47, "local_copy": label}],
            "updated_at": 1767268800000, "error": None, "stale": False}
    html = render_list({"robot": slot}, "remote")
    assert f'已保存 · 1.0 MiB · 00:47<span class="check-item copy-state tone-{tone}">本机副本：{label}</span>' in html


def preview_summary(result):
    source = (WEBUI / "static/app.js").read_text()
    helpers = source[source.index("const esc"):source.index("const pad")]
    function = source[source.index("function previewSummary"):source.index("async function submitManagement")]
    script = helpers + function + f"\nconsole.log(previewSummary({json.dumps(result)}));"
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_robot_delete_confirmation_shows_local_copy_not_rechecked():
    plan = {"name": "20261105_112156_608a1b15", "cache_only": False,
            "entries": [{"path": "20261105_112156_608a1b15", "bytes": 1048576}]}
    robot = preview_summary({"location": "robot", "plan": plan, "local_copy": "未下载"})
    assert "<b>位置：</b>机器人" in robot and "<b>本机副本：</b>未下载（本次未重新校验）" in robot
    assert "本机副本" not in preview_summary({"location": "local", "plan": plan})


def recent_jobs(jobs, device_view):
    source = (WEBUI / "static/app.js").read_text()
    function = source[source.index("function recentJobs"):source.index("function renderManagement")]
    script = function + f"\nconsole.log(JSON.stringify(recentJobs({json.dumps(jobs)}, {json.dumps(device_view)}).map((j) => j.id)));"
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_data_cards_keep_only_latest_refresh_but_every_download():
    jobs = [  # oldest first, as the server lists them
        {"id": 1, "group": "listing-remote", "kind": "刷新机器人录制列表"},
        {"id": 2, "group": "data", "kind": "下载录制"},
        {"id": 3, "group": "data", "kind": "下载录制"},
        {"id": 4, "group": "listing-remote", "kind": "刷新机器人录制列表"},
        {"id": 5, "group": "device", "kind": "检查设备"},
    ]
    assert recent_jobs(jobs, False) == [4, 3, 2]
    stops = [{"id": 6, "group": "replay-stop", "kind": "停止回放"}, {"id": 7, "group": "replay-stop", "kind": "停止回放"}]
    assert recent_jobs(jobs + stops, False) == [7, 4, 3]


def test_device_cards_keep_latest_of_each_kind():
    jobs = [
        {"id": 1, "group": "device", "kind": "检查设备"},
        {"id": 2, "group": "device", "kind": "启动机器人程序"},
        {"id": 3, "group": "device", "kind": "检查设备"},
        {"id": 4, "group": "listing-local", "kind": "刷新本机录制列表"},
    ]
    assert recent_jobs(jobs, True) == [3, 2]


def job_card(job):
    source = (WEBUI / "static/app.js").read_text()
    helpers = source[source.index("const esc"):source.index("const pad")]
    function = source[source.index("function jobCard"):source.index("function renderManagement")]
    script = helpers + function + f"\nconsole.log(jobCard({json.dumps(job)}));"
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_job_card_shows_log_path_once():
    log = "/logs/data-replay_20261117.log"
    inline = job_card({"kind": "准备回放", "status": "failed", "message": f"数据正在操作；日志：{log}", "log_path": log})
    assert inline.count(log) == 1 and "<small>" not in inline
    separate = job_card({"kind": "下载录制", "status": "done", "message": "已下载到本机并通过 SHA256 校验：x", "log_path": log})
    assert f"<small>日志：{log}</small>" in separate
    assert "<small>" not in job_card({"kind": "刷新本机录制列表", "status": "done", "message": "已刷新本机录制列表：没有录制"})


def test_list_never_refreshed_or_failed_still_asks_for_refresh():
    never = {"rows": [], "updated_at": None, "error": None, "stale": True}
    assert "请点击“刷新列表”" in render_list({"local": never}, "local")
    failed = {"rows": [], "updated_at": 1767268800000, "error": "SSH 连接失败", "stale": True}
    html = render_list({"robot": failed}, "remote")
    assert "SSH 连接失败（当前为上次结果）" in html
    assert "请点击“刷新列表”" in html and "没有录制" not in html
