import asyncio
from types import SimpleNamespace

import pytest

from rp_webui.devices import DeviceService
from rp_webui import modes


@pytest.fixture(autouse=True)
def isolated_device_tests(monkeypatch, tmp_path):
    monkeypatch.setattr(DeviceService, "_tcp_check", staticmethod(lambda host, port: True))
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")


class FakeJobs:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.calls = []

    async def run_command(self, argv, *, timeout=30, cwd=None, env=None, log_name="device"):
        self.calls.append((argv, timeout, cwd, env, log_name))
        if not self.results:
            raise AssertionError("unexpected command")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def emit(*args):
    pass


def result(code=0, stdout=""):
    return SimpleNamespace(returncode=code, stdout=stdout, log_path="test.log")


def test_mock_check_and_environment_never_run_commands():
    async def run():
        jobs = FakeJobs()
        service = DeviceService(jobs, emit, mock=True)
        answer = await service.check("pnlink")
        assert answer["checks"]["pnlink"]["status"] == "ok"
        assert service.prepare_environment("pnlink", {"ROS_DOMAIN_ID": "99"}) == {}
        assert service.prepare_environment("pn_demo", {"ROS_DOMAIN_ID": "9"}) == {}
        real = DeviceService(jobs, emit, mock=False)
        await real.check("pn_demo")
        assert jobs.calls == []
    asyncio.run(run())


def test_check_result_card_counts_item_states():
    from rp_webui.devices import _check_summary
    checks = {"pnlink": {"status": "failed"}, "robot": {"status": "ok"}, "runtime_route": {"status": "ok"},
              "ros": {"status": "unknown"}, "pc_service": {"status": "disabled"}}
    assert _check_summary(checks) == "检查完成：通过 2 项、失败 1 项、待确认 1 项、未启用 1 项"
    assert _check_summary({}) == "检查完成：没有检查项"

    async def run():
        answer = await DeviceService(FakeJobs(), emit, mock=True).check("pnlink")
        assert answer["message"] == _check_summary(answer["checks"])
        assert answer["message"].startswith("检查完成：通过")
    asyncio.run(run())


def test_mock_robot_actions_and_one_shot_recovery_token():
    async def run():
        service = DeviceService(FakeJobs(), emit, mock=True)
        await service.check("pnlink")
        assert (await service.robot_start(ego=True))["mock"] is True
        with pytest.raises(RuntimeError, match="拒绝重复启动"):
            await service.robot_start()
        service._mock_recording = {"session_id": "mock-session-1", "state": "recording"}
        assert (await service.robot_stop())["capture_preserved"] is False
        preview = await service.recovery_preview("page-a")
        assert preview["token"]
        done = await service.recovery_stop("page-a", preview["token"])
        assert done["session_id"] == "mock-session-1"
        with pytest.raises(ValueError):
            await service.recovery_stop("page-a", preview["token"])
        service._mock_recording = {"session_id": "mock-session-1", "state": "recording"}
        with pytest.raises(ValueError):
            await service.recovery_stop("other-page", (await service.recovery_preview("page-a"))["token"])
        changed = await service.recovery_preview("page-a")
        service._mock_recording["session_id"] = "mock-session-2"
        with pytest.raises(RuntimeError, match="session 已变化"):
            await service.recovery_stop("page-a", changed["token"])
        service._mock_recording["session_id"] = "mock-session-3"
        expired = await service.recovery_preview("page-a")
        service._recovery_tokens[expired["token"]]["expires"] = asyncio.get_running_loop().time() - 1
        with pytest.raises(ValueError, match="过期"):
            await service.recovery_stop("page-a", expired["token"])
    asyncio.run(run())


def test_real_check_uses_config_route_and_strict_ssh(monkeypatch):
    async def run():
        jobs = FakeJobs([
            result(stdout="192.168.137.250 dev enp0s1 src 192.168.137.10 uid 1000\n"),
            result(stdout="__WEBUI_DISK__\n/dev/mmcblk0 100000 50000 50000 50% /home\n"
                          "__WEBUI_SCREEN__\nThere are screens on:\n\t123.inference_session (Detached)\n"),
        ])
        service = DeviceService(jobs, emit, mock=False)
        answer = await service.check("pnlink")
        assert answer["checks"]["runtime_route"]["source_ip"] == "192.168.137.10"
        assert answer["robot"]["sessions"]["inference_session"] is True
        assert jobs.calls[0][0] == ["ip", "-4", "route", "get", "192.168.137.250"]
        ssh_argv = jobs.calls[1][0]
        assert ssh_argv[:8] == ["ssh", "-p", "22", "-o", "BatchMode=yes", "-o",
                                "StrictHostKeyChecking=yes", "-o"]
        assert "bash" not in ssh_argv
        assert service.prepare_environment(__import__("rp_webui.modes", fromlist=["MODES_BY_ID"]).MODES_BY_ID["pnlink"],
                                           {"VIRTUAL_ENV": "ignored", "PYTHONPATH": "ignored"}) == {
            "ROS_DOMAIN_ID": "0", "ROS_LOCALHOST_ONLY": "0",
            "RMW_IMPLEMENTATION": "rmw_fastrtps_cpp",
            "FASTRTPS_DEFAULT_PROFILES_FILE": service.prepare_environment(
                "pnlink", {})["FASTRTPS_DEFAULT_PROFILES_FILE"]}
        assert service.snapshot()["updated_at"] == service.snapshot()["updated_at"]
    asyncio.run(run())


def test_start_refetches_sessions_and_blocks_duplicate():
    async def run():
        no_session = "__WEBUI_DISK__\n/dev/sda 1000 10 990 1% /recordings\n" \
                     "__WEBUI_SCREEN__\nNo Sockets found in /run/screen/S-user.\n"
        existing = "__WEBUI_DISK__\n/dev/sda 1000 10 990 1% /recordings\n" \
                   "__WEBUI_SCREEN__\n123.inference_session (Detached)\n"
        jobs = FakeJobs([result(stdout="192.168.137.250 dev e src 192.168.137.10\n"),
                         result(stdout=no_session), result(stdout=existing)])
        service = DeviceService(jobs, emit, mock=False)
        await service.check("pnlink")
        with pytest.raises(RuntimeError, match="已有机器人 screen"):
            await service.robot_start()
        assert len(jobs.calls) == 3  # check route, check SSH, start-time SSH refresh
        assert "df -Pk /home/robo/rp1_deploy_wbc/recordings/raw" in jobs.calls[1][0][-1]
        assert service.snapshot()["pc_service"]["supported"] is False
    asyncio.run(run())


def test_mock_duplicate_start_and_check_preserves_running_state():
    async def run():
        service = DeviceService(FakeJobs(), emit, mock=True)
        await service.check("pnlink")
        await service.robot_start()
        await service.check("pnlink")
        with pytest.raises(RuntimeError, match="拒绝重复启动"):
            await service.robot_start()
        assert service.snapshot()["robot"]["status"] == "running"
    asyncio.run(run())


def test_dds_output_scope_environment_and_freshness(tmp_path):
    import time
    service = DeviceService(FakeJobs(), emit, mock=False)
    service._checks["runtime_route"] = {"source_ip": "192.168.137.10"}
    service._route_checked_monotonic = time.monotonic()
    env = service.prepare_environment(modes.MODES_BY_ID["pico_controller"],
        {"ROS_DOMAIN_ID": "9", "ROS_LOCALHOST_ONLY": "1", "VIRTUAL_ENV": "do-not-forward"})
    assert env["ROS_DOMAIN_ID"] == "9" and env["ROS_LOCALHOST_ONLY"] == "1"
    assert "VIRTUAL_ENV" not in env
    assert __import__("pathlib").Path(env["FASTRTPS_DEFAULT_PROFILES_FILE"]).is_relative_to(modes.RUNTIME_DIR)
    original = modes.TELEOP_DIR / "configs/ros/fastdds_robot_link.xml"
    original_text = original.read_text()
    explicit = service.prepare_environment("pnlink", {"FASTRTPS_DEFAULT_PROFILES_FILE": str(original)})
    assert explicit["FASTRTPS_DEFAULT_PROFILES_FILE"] == str(original.resolve())
    assert original.read_text() == original_text
    service.config["dds"]["runtime"] = "../outside.xml"
    with pytest.raises(ValueError, match="只能写入"):
        service.prepare_environment("pnlink", {})
    service._route_checked_monotonic -= 121
    with pytest.raises(ValueError, match="120"):
        service.prepare_environment("pnlink", {})


def test_check_accepts_original_dds_file_and_does_not_modify(monkeypatch):
    async def run():
        path = modes.TELEOP_DIR / "configs/ros/fastdds_robot_link.xml"
        before = path.read_bytes()
        monkeypatch.setenv("FASTRTPS_DEFAULT_PROFILES_FILE", str(path))
        jobs = FakeJobs([result(stdout="192.168.137.250 dev e src 192.168.137.10\n"),
                         result(stdout="__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\nNo Sockets found\n")])
        service = DeviceService(jobs, emit, mock=False)
        answer = await service.check("pnlink")
        assert answer["checks"]["runtime_route"]["explicit_ip"] == "192.168.137.10"
        assert path.read_bytes() == before
    asyncio.run(run())


def test_robot_start_timeout_is_unknown_without_retry():
    async def run():
        from rp_webui.jobs import CommandTimeout
        jobs = FakeJobs([result(stdout="192.168.137.250 dev e src 192.168.137.10\n"),
                         result(stdout="__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\nNo Sockets found\n"),
                         result(stdout="__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\nNo Sockets found\n"),
                         CommandTimeout("start.log")])
        service = DeviceService(jobs, emit, mock=False)
        await service.check("pnlink")
        with pytest.raises(CommandTimeout):
            await service.robot_start()
        assert service.snapshot()["robot"]["status"] == "unknown"
        assert len(jobs.calls) == 4
    asyncio.run(run())


def test_real_recovery_is_disabled():
    async def run():
        service = DeviceService(FakeJobs(), emit, mock=False)
        with pytest.raises(RuntimeError, match="保持禁用"):
            await service.recovery_preview("client")
        with pytest.raises(RuntimeError, match="保持禁用"):
            await service.recovery_stop("client", "token")
    asyncio.run(run())


SSH_OK = "__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\nNo Sockets found\n"


def test_gateway_route_fails_route_item_without_hiding_other_checks(monkeypatch):
    # Field case: only Wi-Fi connected, robot subnet reached through the default gateway.
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = FakeJobs([result(stdout="192.168.137.250 via 10.43.16.1 dev wlx0 src 10.43.23.229 uid 1000\n"),
                         result(code=255, stdout="")])
        service = DeviceService(jobs, emit, mock=False)
        answer = await service.check("pnlink")
        route = answer["checks"]["runtime_route"]
        assert route["status"] == "failed" and route["source_ip"] is None
        assert "网关 10.43.16.1" in route["message"] and "wlx0" in route["message"]
        assert answer["checks"]["ros"]["items"] and answer["checks"]["pnlink"]["status"] == "ok"
        with pytest.raises(ValueError, match="新鲜机器人路由"):
            service.prepare_environment("pnlink", {})
    asyncio.run(run())


def test_direct_route_reports_interface_and_address(monkeypatch):
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.23 uid 1000\n"),
                         result(stdout=SSH_OK)])
        service = DeviceService(jobs, emit, mock=False)
        route = (await service.check("pnlink"))["checks"]["runtime_route"]
        assert route["status"] == "ok" and route["source_ip"] == "192.168.137.23"
        assert "enp3s0" in route["message"] and "192.168.137.23" in route["message"]
        env = service.prepare_environment("pnlink", {})
        generated = __import__("pathlib").Path(env["FASTRTPS_DEFAULT_PROFILES_FILE"])
        assert "<address>192.168.137.23</address>" in generated.read_text()
    asyncio.run(run())


def test_explicit_dds_conflict_is_item_failure_not_aborted_check(monkeypatch):
    async def run():
        path = modes.TELEOP_DIR / "configs/ros/fastdds_robot_link.xml"
        monkeypatch.setenv("FASTRTPS_DEFAULT_PROFILES_FILE", str(path))
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.23\n"),
                         result(stdout=SSH_OK)])
        service = DeviceService(jobs, emit, mock=False)
        answer = await service.check("pnlink")
        route = answer["checks"]["runtime_route"]
        assert route["status"] == "failed"
        assert "192.168.137.10" in route["message"] and "192.168.137.23" in route["message"]
        assert answer["checks"]["robot"]["status"] == "ok" and answer["checks"]["ros"]["items"]
        with pytest.raises(ValueError):
            service.prepare_environment("pnlink", {"FASTRTPS_DEFAULT_PROFILES_FILE": str(path)})
    asyncio.run(run())


def test_demo_check_marks_robot_items_not_applicable():
    async def run():
        service = DeviceService(FakeJobs(), emit, mock=False)
        answer = await service.check("pn_demo")
        assert answer["checks"]["runtime_route"]["status"] == "not_applicable"
        assert answer["checks"]["robot"]["status"] == "not_applicable"
        assert answer["robot"]["message"] == "演示模式不连接机器人"
    asyncio.run(run())


def test_start_script_leaves_dds_file_to_generated_copy():
    script = (__import__("pathlib").Path(__file__).parents[1] / "start.sh").read_text(encoding="utf-8")
    assert "export FASTRTPS_DEFAULT_PROFILES_FILE" not in script


def test_generated_dds_keeps_template_markup(monkeypatch):
    # Fast DDS (tinyxml2) is not namespace-aware; "ns0:dds" is rejected and silently ignored.
    import time
    service = DeviceService(FakeJobs(), emit, mock=False)
    service._checks["runtime_route"] = {"source_ip": "192.168.137.23"}
    service._route_checked_monotonic = time.monotonic()
    generated = __import__("pathlib").Path(service.prepare_environment("pnlink", {})["FASTRTPS_DEFAULT_PROFILES_FILE"])
    template = (modes.TELEOP_DIR / "configs/ros/fastdds_robot_link.xml").read_text(encoding="utf-8")
    assert generated.read_text(encoding="utf-8") == template.replace("192.168.137.10", "192.168.137.23")
    assert "ns0:" not in generated.read_text(encoding="utf-8")


def test_failed_ssh_leaves_sessions_unknown_and_explains(monkeypatch):
    # Field case: robot unreachable. Sessions must not be reported as "not found".
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.23\n"),
                         result(code=255, stdout="ssh: connect to host 192.168.137.250 port 22: Connection timed out\n")])
        service = DeviceService(jobs, emit, mock=False)
        answer = await service.check("pnlink")
        robot = answer["checks"]["robot"]
        assert robot["status"] == "failed" and robot["sessions"] == {}
        assert "Connection timed out" in robot["message"]
        assert answer["robot"]["status"] == "unknown"
    asyncio.run(run())


@pytest.mark.parametrize("stderr, expected", [
    ("No ED25519 host key is known for 192.168.137.250 and you have requested strict checking.\n"
     "Host key verification failed.\n", "执行 ssh robo@192.168.137.250"),
    ("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\nHost key verification failed.\n", "不一致"),
    ("robo@192.168.137.250: Permission denied (publickey,password).\n", "免密登录未配置"),
    ("ssh: connect to host 192.168.137.250 port 22: Connection refused\n", "SSH 服务"),
])
def test_ssh_failures_explained_in_chinese(monkeypatch, stderr, expected):
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.10\n"),
                         result(code=255, stdout=stderr)])
        message = (await DeviceService(jobs, emit, mock=False).check("pnlink"))["checks"]["robot"]["message"]
        assert expected in message and stderr.strip().splitlines()[-1] in message
    asyncio.run(run())


ALL_SESSIONS = ("__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\n"
                "1.inference_session (Detached)\n2.joy_session (Detached)\n"
                "3.dexhand_session (Detached)\n4.capture_session (Detached)\n")
ONLY_CAPTURE = "__WEBUI_DISK__\n/dev/sda 100 10 90 10% /\n__WEBUI_SCREEN__\n4.capture_session (Detached)\n"


@pytest.mark.parametrize("after, remaining, preserved, status", [
    (SSH_OK, [], False, "stopped"),               # robot script default: capture closed too
    (ONLY_CAPTURE, ["capture_session"], True, "running"),
])
def test_real_stop_reports_sessions_seen_after_script(monkeypatch, after, remaining, preserved, status):
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.10\n"),
                         result(stdout=ALL_SESSIONS), result(stdout=ALL_SESSIONS),
                         result(stdout="已请求关闭 teleop 和 capture 会话。\n"), result(stdout=after)])
        service = DeviceService(jobs, emit, mock=False)
        await service.check("pnlink")
        answer = await service.robot_stop()
        assert "stop_rp1_teleop.sh" in jobs.calls[3][0][-1]
        assert answer["remaining_sessions"] == remaining and answer["capture_preserved"] is preserved
        assert service.snapshot()["robot"]["status"] == status
        rows = service.snapshot()["checks"]["robot"]["sessions"]
        assert [name for name, alive in rows.items() if alive] == remaining
    asyncio.run(run())


def test_robot_start_failure_explains_sudo_requirement(monkeypatch):
    # Field case: inference realtime manager uses `sudo -n` when started without a TTY.
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        output = ("无交互终端，隔离管理程序将使用 sudo 非交互授权\n"
                  "\x1b[0;31minference_session 启动失败！未检测到 inference_node 节点。\x1b[0m\n"
                  "启动日志: /home/robo/rp1_deploy_wbc/log/teleop/inference_session.log\n")
        jobs = FakeJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.10\n"),
                         result(stdout=SSH_OK), result(stdout=SSH_OK), result(code=1, stdout=output)])
        service = DeviceService(jobs, emit, mock=False)
        await service.check("pnlink")
        with pytest.raises(RuntimeError) as error:
            await service.robot_start()
        message = str(error.value)
        assert "inference_session 启动失败" in message and "免密 sudo" in message
        assert "日志：test.log" in message and "\x1b" not in message
    asyncio.run(run())


class InteractiveJobs(FakeJobs):
    """Replays remote terminal output chunks through the start responder."""
    def __init__(self, results, screens, code=0):
        super().__init__(results)
        self.screens, self.code, self.replies, self.interactive = screens, code, [], None

    async def run_interactive(self, argv, *, responder, timeout=30, log_name="job", redact=()):
        self.interactive = (argv, timeout, redact)
        text = ""
        for chunk in self.screens:
            text += chunk
            reply = responder(text)
            if reply:
                self.replies.append(reply)
        return result(code=self.code, stdout=text)


def _checked_service(jobs):
    async def ready():
        service = DeviceService(jobs, emit, mock=False)
        await service.check("pnlink")
        return service
    return ready()


def test_robot_start_answers_sudo_prompt_once_over_terminal(monkeypatch):
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = InteractiveJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.10\n"),
                                result(stdout=SSH_OK), result(stdout=SSH_OK), result(stdout=ONLY_CAPTURE)],
                               ["启动 inference_session ...\r\n", "[sudo] robo 的密码：",
                                "\r\n[detached from 123.inference_session]\r\n", "RP1 teleop 组件已启动\r\n"])
        service = await _checked_service(jobs)
        answer = await service.robot_start(password="pw")
        argv, timeout, redact = jobs.interactive
        assert "-tt" in argv and "TERM=xterm" in argv[-1] and "start_rp1_teleop.sh --capture" in argv[-1]
        assert "pw" not in " ".join(argv) and redact == ("pw",)
        assert jobs.replies == [b"pw\n"] and answer["status"] == "succeeded"
        # The post-start check is what the page shows, so a session that died is visible.
        assert "未发现会话：inference_session、joy_session、dexhand_session" in answer["message"]
        assert service.snapshot()["checks"]["robot"]["sessions"]["capture_session"] is True
    asyncio.run(run())


def test_robot_start_wrong_password_aborts_and_explains(monkeypatch):
    async def run():
        monkeypatch.delenv("FASTRTPS_DEFAULT_PROFILES_FILE", raising=False)
        jobs = InteractiveJobs([result(stdout="192.168.137.250 dev enp3s0 src 192.168.137.10\n"),
                                result(stdout=SSH_OK), result(stdout=SSH_OK)],
                               ["[sudo] password for robo: ", "\r\nSorry, try again.\r\n[sudo] password for robo: ",
                                "inference_session 启动失败！未检测到 inference_node 节点。\r\n"], code=1)
        service = await _checked_service(jobs)
        with pytest.raises(RuntimeError, match="密码错误"):
            await service.robot_start(password="bad")
        assert jobs.replies == [b"bad\n", b"\x03"]
        assert service.snapshot()["robot"]["status"] == "unknown"
    asyncio.run(run())


def test_robot_start_rejects_password_with_newline():
    async def run():
        with pytest.raises(ValueError, match="密码格式"):
            await DeviceService(FakeJobs(), emit, mock=False).robot_start(password="a\nb")
    asyncio.run(run())
