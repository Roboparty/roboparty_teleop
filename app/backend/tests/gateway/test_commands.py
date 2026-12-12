"""Command ID generation, receipt replay, and concurrent execution de-duplication."""

from __future__ import annotations

import asyncio

import pytest

from rp_app.contracts import CommandRequest
from rp_app.gateway import AppRuntime
from support.api import Api


async def test_concurrent_retries_share_one_execution(runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    execute = runtime.workflow.execute_command

    async def blocking_command(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return await execute(*args, **kwargs)

    monkeypatch.setattr(runtime.workflow, "execute_command", blocking_command)
    command = CommandRequest(args={"name": "重试测试"})
    first = asyncio.create_task(runtime.commands.run("operator", "same-id", "batch_rename", command))
    await started.wait()
    second = asyncio.create_task(runtime.commands.run("operator", "same-id", "batch_rename", command))
    await asyncio.sleep(0)
    release.set()
    assert await first == await second
    assert calls == 1

    invalid = CommandRequest(args={"device": "invalid"})
    rejected = await runtime.commands.run("operator", "failed-id", "select_device", invalid)
    replay = await runtime.commands.run("operator", "failed-id", "select_device", invalid)
    assert rejected is replay
    assert calls == 2


@pytest.mark.parametrize("command_fields", [{}, {"command_id": None}, {"command_id": ""}, {"command_id": "   "}])
def test_commands_generate_ids_when_command_id_is_unspecified(api: Api, command_fields: dict[str, str | None]) -> None:
    command_ids: list[str] = []
    for name in ("first batch", "renamed batch"):
        response = api.client.post(
            "/api/v1/commands/batch_rename",
            headers=api.headers(),
            json={**command_fields, "args": {"name": name}},
        )
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert receipt["command"] == "batch_rename"
        assert isinstance(receipt["command_id"], str)
        assert receipt["command_id"].strip()
        command_ids.append(receipt["command_id"])
        assert api.capture()["batch"]["name"] == name
    assert command_ids[0] != command_ids[1]
