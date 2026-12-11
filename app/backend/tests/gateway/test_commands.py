"""Command executor: concurrent retries of one command id share a single execution."""

from __future__ import annotations

import asyncio

import pytest

from rp_app.contracts import CommandRequest
from rp_app.gateway import AppRuntime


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
