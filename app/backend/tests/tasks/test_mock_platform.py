"""Mock task platform: fixture generation, idempotent accumulation, rejection, offline, corruption."""

from __future__ import annotations

from pathlib import Path

import pytest

from rp_app.platform import MockTaskPlatform, PlatformProtocolError, PlatformRejected, PlatformUnavailable
from support.tasks import Fixture


def report(report_id: str = "r1", task_id: str = "t_pick_cup", code: str = "pick_cup", valid: int = 4) -> dict:
    return {"report_id": report_id, "task_id": task_id, "code": code, "valid_count": valid, "segments": []}


async def test_missing_fixture_is_generated_with_demo_tasks(tmp_path: Path) -> None:
    platform = MockTaskPlatform(tmp_path / "platform" / "fixture.json")
    page = await platform.list_assignments(None, {})
    codes = {cp.task.code for cp in page.items}
    assert {"pick_cup", "fold_towel", "pour_water"} <= codes and len(codes) == 8
    assert page.full and (tmp_path / "platform" / "fixture.json").is_file()
    assert (await platform.get_me()).account_id == "op_zhangxiao"


async def test_report_accumulates_once_and_bumps_revision(tmp_path: Path) -> None:
    path = tmp_path / "fixture.json"
    platform = MockTaskPlatform(path)
    platform.ensure_fixture()
    before = Fixture(path).task("t_pick_cup")
    ack = await platform.report_batch(report(), ["r1"])
    again = await platform.report_batch(report(), ["r1"])  # retry after a lost response
    after = Fixture(path).task("t_pick_cup")
    assert after["platform_done"] == before["platform_done"] + 4
    assert after["revision"] == before["revision"] + 1
    assert ack.checkpoint.accepted_report_ids == ("r1",) == again.checkpoint.accepted_report_ids
    assert again.checkpoint.task.revision == after["revision"]


async def test_same_id_with_different_payload_is_a_protocol_error(tmp_path: Path) -> None:
    platform = MockTaskPlatform(tmp_path / "fixture.json")
    platform.ensure_fixture()
    await platform.report_batch(report(valid=4), ["r1"])
    with pytest.raises(PlatformProtocolError):
        await platform.report_batch(report(valid=5), ["r1"])


async def test_rejection_is_not_recorded_and_accepted_report_survives_cancellation(tmp_path: Path) -> None:
    path = tmp_path / "fixture.json"
    platform = MockTaskPlatform(path)
    platform.ensure_fixture()
    with pytest.raises(PlatformRejected) as exc:
        await platform.report_batch(report(code="wrong"), ["r1"])
    assert exc.value.code == "CODE_MISMATCH"
    assert "r1" not in Fixture(path).read()["reports"]
    # Platform fixed: the same id and payload validates again.
    await platform.report_batch(report(), ["r1"])
    Fixture(path).edit("t_pick_cup", status="cancelled")
    ack = await platform.report_batch(report(), ["r1"])  # already accepted: no late rejection
    assert ack.checkpoint.accepted_report_ids == ("r1",)
    with pytest.raises(PlatformRejected) as cancelled:
        await platform.report_batch(report("r2"), ["r2"])
    assert cancelled.value.code == "TASK_CANCELLED"


async def test_withdrawn_task_still_answers_report_checks(tmp_path: Path) -> None:
    path = tmp_path / "fixture.json"
    platform = MockTaskPlatform(path)
    platform.ensure_fixture()
    await platform.report_batch(report(), ["r1"])
    Fixture(path).edit("t_pick_cup", assigned=False)
    page = await platform.list_assignments(None, {"t_pick_cup": ["r1", "r9"]})
    assert "t_pick_cup" in page.removed
    assert all(cp.task.task_id != "t_pick_cup" for cp in page.items)
    (check,) = page.report_checks
    assert check.checked_report_ids == ("r1", "r9") and check.accepted_report_ids == ("r1",)


async def test_offline_switch_and_corrupt_fixture(tmp_path: Path) -> None:
    path = tmp_path / "fixture.json"
    with pytest.raises(PlatformUnavailable):
        await MockTaskPlatform(path, offline=True).list_assignments(None, {})
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(PlatformProtocolError, match="fixture.json"):
        await MockTaskPlatform(path).list_assignments(None, {})
    assert path.read_text(encoding="utf-8") == "{not json"  # never overwritten


async def test_account_override(tmp_path: Path) -> None:
    platform = MockTaskPlatform(tmp_path / "fixture.json", account_id="op_b", account_name="小王")
    me = await platform.get_me()
    assert (me.account_id, me.display_name) == ("op_b", "小王")
