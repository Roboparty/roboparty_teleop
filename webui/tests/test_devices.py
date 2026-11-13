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


def test_mock_robot_actions_and_one_shot_recovery_token():
    async def run():
        service = DeviceService(FakeJobs(), emit, mock=True)
        await service.check("pnlink")
        assert (await service.robot_start(ego=True))["mock"] is True
        with pytest.raises(RuntimeError, match="拒绝重复启动"):
            await service.robot_start()
        service._mock_recording = {"session_id": "mock-session-1", "state": "recording"}
        assert (await service.robot_stop())["capture_preserved"] is True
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
