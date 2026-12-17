"""Prototype review regressions exercised against the production rules and cleanup service."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from rp_app.jobs.cleanup import CleanupService, block_reason
from rp_app.jobs.engine import ItemFailed, ItemHandle, Job, JobItem
from rp_app.library import rules, views
from rp_app.library.errors import DataError
from support.recordings import build, context, remote_row, session_doc, sheet, write_session


@pytest.mark.parametrize("copy", ["local", "robot", "both"])
@pytest.mark.parametrize("live,session,online,probe,expected,unknown", [
    ("idle", "", True, True, "unfinalized", False),
    ("error", "s1", True, True, "unfinalized", False),
    ("recording", "other", True, True, "unfinalized", False),
    ("recording", "s1", True, True, "recording", False),
    ("saving", "s1", True, True, "saving", False),
    ("recording", "s1", False, True, "recording", True),
    ("unknown", "s1", True, True, "recording", True),
    ("unknown", "", True, True, "recording", True),
    ("idle", "", False, True, "recording", True),
    ("idle", "", True, False, "recording", True),
])
def test_unfinished_copy_blocks_cleanup(tmp_path, copy, live, session, online, probe, expected, unknown):
    if copy != "robot":
        write_session(tmp_path / "raw/s1", session_doc("s1", status="recording", closed=False))
    ctx = context(local_root=tmp_path, live_state=live, live_session=session,
                  robot_online=online, probe_ok=probe, gate=False)
    x = build(tmp_path, "s1", ctx, remote=remote_row("s1", status="recording", closed=False) if copy != "local" else None)
    assert (x.eff, x.status_unknown) == (expected, unknown)
    for scope in ("local", "robot", "cache"):
        assert block_reason(x, scope)
    assert not rules.guard_cleanup(rules.act("cleanup", "清理"), x).enabled
    assert rules.stage_of(x) == ("abnormal" if expected == "unfinalized" else "in_progress")
    if expected == "unfinalized":
        forensic = views.forensic(x, ctx)
        assert forensic is not None
        expected_path = str(tmp_path / "raw/s1") if copy == "local" else f"{ctx.remote_root}/s1"
        assert expected_path in forensic.steps[0]


@pytest.mark.parametrize("local", [True, False])
def test_unreadable_copy_takes_precedence_over_live_state(tmp_path, local):
    if local:
        write_session(tmp_path / "raw/s1", raw_text="broken")
    ctx = context(live_state="recording", live_session="s1")
    x = build(tmp_path, "s1", ctx, remote=remote_row("s1", status="saved" if local else "unreadable"))
    assert x.eff == "unreadable" and x.unreadable
    assert block_reason(x, "local")


@pytest.mark.parametrize("online,gate", [(True, False), (False, False), (True, True)])
@pytest.mark.parametrize("archived", [False, True])
def test_remote_legacy_offers_guarded_transfer(tmp_path, online, gate, archived):
    x = build(tmp_path, "s1", context(robot_online=online, gate=gate), remote=remote_row("s1", schema=5),
              archive={"operator": "a", "at": ""} if archived else None)
    primary, more = rules.actions_for(x, rules.stage_of(x))
    assert primary.id == "transfer" and primary.primary
    assert primary.enabled == (online and not gate)
    assert any(a.id == "archive" for a in more) == (not archived)
    assert all(not a.enabled for a in more if a.id in ("qc", "smooth"))
    if not online:
        assert primary.diagnostic_target == "robot_ssh"


@pytest.mark.parametrize("value,matched", [("b1", True), ("上午场", True), ("不存在", False)])
def test_batch_filter_accepts_name_or_id(tmp_path, value, matched):
    write_session(tmp_path / "raw/s1")
    x = build(tmp_path, "s1", sheet_row=sheet("s1"))
    assert views.matches(x, views.summarize(x, context()), {"tab": "all", "batch": value}) == matched


def cleanup_service(mock_cfg, monkeypatch, x):
    library = SimpleNamespace(collect=AsyncMock(return_value=SimpleNamespace(facts={"s1": x}, ctx=context())))
    service = CleanupService(mock_cfg, library, Mock())
    # Isolate robot transport and filesystem identity checks, which have their own tests.
    monkeypatch.setattr(service, "_deletion_plan", lambda scope, sid: {"entries": [{"path": "raw/s1", "bytes": 10}]})
    monkeypatch.setattr(service, "_delete", Mock())
    return service, library


@pytest.mark.parametrize("scope", ["local", "robot"])
@pytest.mark.parametrize("archived", [False, True])
async def test_legacy_cleanup_requires_archive_ack(mock_cfg, tmp_path, monkeypatch, scope, archived):
    write_session(tmp_path / "raw/s1", session_doc("s1", schema=5))
    x = build(tmp_path, "s1", remote=remote_row("s1", schema=5),
              archive={"operator": "a", "at": ""} if archived else None)
    service, _ = cleanup_service(mock_cfg, monkeypatch, x)
    plan = await service.create_plan(scope, ["s1"])
    assert len(plan.items) == 1
    risks = {r.code for r in plan.risks}
    assert ("NOT_ARCHIVED" in risks) == (not archived)
    assert "NOT_INSPECTED" not in risks
    if not archived:
        with pytest.raises(DataError) as err:
            await service.execute(plan.plan_id, [], "删除")
        assert err.value.body["code"] == "RISK_NOT_ACKED"
        service.jobs.create.assert_not_called()


@pytest.mark.parametrize("checkpoint", ["plan", "admission", "runner"])
@pytest.mark.parametrize("probe", [True, False])
async def test_local_unfinished_rechecked_at_each_cleanup_checkpoint(mock_cfg, tmp_path, monkeypatch, checkpoint, probe):
    write_session(tmp_path / "raw/s1")
    service, library = cleanup_service(mock_cfg, monkeypatch, build(tmp_path, "s1"))
    plan = await service.create_plan("local", ["s1"])
    assert len(plan.items) == 1
    # The item becomes unfinished while the plan or job is pending, even with the global gate disabled.
    write_session(tmp_path / "raw/s1", session_doc("s1", status="recording", closed=False))
    x = build(tmp_path, "s1", context(probe_ok=probe, gate=False))
    library.collect.return_value.facts["s1"] = x
    if checkpoint == "plan":
        updated = await service.create_plan("local", ["s1"])
        assert not updated.items
        assert len(updated.blocked) == 1
    elif checkpoint == "admission":
        with pytest.raises(DataError) as err:
            await service.execute(plan.plan_id, [r.code for r in plan.risks], "删除")
        assert err.value.body["code"] == "CLEANUP_BLOCKED"
        service.jobs.create.assert_not_called()
    else:
        item = JobItem("s1")
        job = Job("job-test", "cleanup", [item], options={"plan": plan.model_dump(), "expected": service.plans[plan.plan_id].expected})
        with pytest.raises(ItemFailed) as err:
            await service.run(ItemHandle(job, item))
        assert err.value.code == "CLEANUP_BLOCKED"
    service._delete.assert_not_called()
    assert (tmp_path / "raw/s1/session.json").is_file()
