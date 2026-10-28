from types import SimpleNamespace
import time

from rp_teleop.visualization.viser import ViserBackend


def render(recording="idle", states=("跟随输出",) * 3, age=0, permission="E on", extra=()):
    snapshot = SimpleNamespace(
        created_monotonic_ns=time.monotonic_ns() - age,
        status=(f"recording: {recording}; pending=-; elapsed=23.0s", *extra),
        links=tuple(SimpleNamespace(channel=c, state=s)
                    for c, s in zip(("body", "left", "right"), states)),
    )
    return ViserBackend._status_banners(snapshot, "follow", permission)


def test_permission_does_not_imply_publication():
    assert "正在发布" in render()
    blocked = render(states=("跟随输出", "输入 / 结果不可用", "等待发布"))
    assert "输出受阻" in blocked and "左手：输入 / 结果不可用" in blocked
    assert "正在发布" not in blocked
    assert "发布已关闭" in render(permission="E off")
    assert "ROS 未启用" in render(states=("ROS 未启用",) * 3)


def test_recording_unknown_and_stale_never_look_idle():
    for output in (render("unknown"), render("recording", age=2_000_000_000)):
        assert "录制状态未知" in output
        assert "未录制" not in output
    assert "录制中 · 00:23" in render("recording")
    assert "正在保存" in render("saving")
    assert "已保存" in render("saved")


def test_recording_errors_are_visible_and_escaped():
    output = render("incomplete", extra=("recording error: <script>bad</script>",
                                         "recording missing topics: /camera"))
    assert "保存不完整" in output and "缺失话题：/camera" in output
    assert "&lt;script&gt;" in output and "<script>" not in output
