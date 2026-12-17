"""B7 rules: four-source merge, stage order, unfinalized detection, outcomes, todo predicates and guards."""

from __future__ import annotations

from pathlib import Path

from rp_app.library import rules, views
from support.recordings import context, build, job, remote_row, session_doc, sheet, write_session, write_transfer


def test_unfinalized_depends_on_the_live_probe(tmp_path: Path) -> None:
    row = remote_row("s1", status="recording", closed=False)
    live_same = build(tmp_path, "s1", context(live_state="recording", live_session="s1"), remote=row)
    idle = build(tmp_path, "s1", context(live_state="idle"), remote=row)
    other = build(tmp_path, "s1", context(live_state="recording", live_session="s2"), remote=row)
    offline = build(tmp_path, "s1", context(probe_ok=False, live_state="unknown"), remote=row)

    assert (live_same.eff, rules.stage_of(live_same)) == ("recording", "in_progress")
    assert (idle.eff, rules.stage_of(idle)) == ("unfinalized", "abnormal")
    assert other.eff == "unfinalized"
    assert offline.eff == "recording" and offline.status_unknown and rules.stage_of(offline) == "in_progress"


def test_stage_order_and_primary_actions(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "local")
    write_transfer(tmp_path, "local")
    pending_transfer = build(tmp_path, "remote", remote=remote_row("remote"))
    pending_qc = build(tmp_path, "local", remote=remote_row("local"))
    qc_passed = build(tmp_path, "local", qc=({"revision": 1, "conclusion": "passed", "reason": "", "operator": "a", "at": ""},))
    archived = build(tmp_path, "local", qc=qc_passed.src.qc, archive={"location": "", "operator": "a", "at": ""})

    cases = [(pending_transfer, "pending_transfer", "transfer"), (pending_qc, "pending_qc", "qc"),
             (qc_passed, "pending_archive", "archive"), (archived, "archived", "cleanup")]
    for x, stage, action in cases:
        assert rules.stage_of(x) == stage
        primary, _ = rules.actions_for(x, stage)
        assert primary is not None and primary.id == action and primary.primary, stage


def test_transfer_job_replaces_the_primary_button(tmp_path: Path) -> None:
    write_session(tmp_path / ".incoming" / "s1")
    x = build(tmp_path, "s1", context(jobs={"s1": job("transfer")}), remote=remote_row("s1"))
    assert rules.stage_of(x) == "transferring" and not x.partial
    primary, more = rules.actions_for(x, "transferring")
    assert primary is None and more[0].id == "cancel_transfer"
    assert rules.row_job(x).stage_text == "传输中 40%"

    interrupted = build(tmp_path, "s1", remote=remote_row("s1"))
    assert interrupted.partial and rules.stage_of(interrupted) == "abnormal"
    assert rules.actions_for(interrupted, "abnormal")[0].id == "resume_transfer"


def test_local_verified_requires_matching_host_and_remote_root(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1")
    write_transfer(tmp_path, "s1", remote_root="/other/root")
    x = build(tmp_path, "s1")
    assert x.local_state == "present" and not x.local_verified
    assert rules.location(x).main == "本机存在 · 未经系统回传校验"


def test_capture_outcome_mapping_and_deferred_todo(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1")
    outcomes = {
        "无记录单": build(tmp_path, "s1"),
        "待验收": build(tmp_path, "s1", sheet_row=sheet("s1", status="pending_accept")),
        "待补记": build(tmp_path, "s1", sheet_row=sheet("s1", status="deferred")),
        "失败": build(tmp_path, "s1", sheet_row=sheet("s1", outcome="失败")),
    }
    for expected, x in outcomes.items():
        assert rules.capture_outcome(x) == expected
    assert rules.is_pending_deferred(outcomes["无记录单"]) and rules.is_pending_deferred(outcomes["待补记"])
    assert not rules.is_pending_deferred(outcomes["待验收"])


def test_legacy_schema_is_abnormal_without_qc_todo(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1", session_doc("s1", schema=5))
    x = build(tmp_path, "s1")
    assert x.legacy and rules.is_abnormal(x) and not rules.is_pending_qc(x)
    qc = rules.guard_local(rules.act("qc", "回放质检"), x)
    assert not qc.enabled and "schema v5" in (qc.disabled_reason or "")
    assert rules.actions_for(x, rules.stage_of(x))[0].id == "archive"


def test_guards_recording_gate_offline_and_viewer_lock(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1")
    gated = build(tmp_path, "r1", context(gate=True), remote=remote_row("r1"))
    assert rules.transfer_block(gated) == rules.GATE_TRANSFER
    offline = build(tmp_path, "r1", context(robot_online=False), remote=remote_row("r1"))
    primary, _ = rules.actions_for(offline, "pending_transfer")
    assert primary is not None and not primary.enabled and primary.diagnostic_target == "robot_ssh"
    assert offline.robot_state == "offline"

    (tmp_path / "replay" / "s1").mkdir(parents=True)
    locked = build(tmp_path, "s1", context(viewers=frozenset({"s1"})))
    _, more = rules.actions_for(locked, rules.stage_of(locked))
    cache = next(a for a in more if a.id == "cleanup_cache")
    assert not cache.enabled and cache.disabled_reason == rules.VIEWER_LOCK


def test_unfinalized_never_offers_deletion(tmp_path: Path) -> None:
    x = build(tmp_path, "s1", remote=remote_row("s1", status="recording", closed=False))
    primary, more = rules.actions_for(x, rules.stage_of(x))
    assert primary is not None and primary.id == "forensic"
    cleanup = next(a for a in more if a.id == "cleanup")
    assert not cleanup.enabled and cleanup.disabled_reason == rules.UNFINALIZED_NO_DELETE


def test_redo_action_rules(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1")
    rejected = ({"revision": 1, "conclusion": "rejected", "reason": "bad", "operator": "a", "at": ""},)
    ok = build(tmp_path, "s1", qc=rejected, sheet_row=sheet("s1"))
    assert rules.redo_action(ok).enabled
    field = build(tmp_path, "s1", qc=rejected, sheet_row=sheet("s1", status="redo"))
    assert rules.redo_action(field).disabled_reason == rules.FIELD_REDO
    imported = build(tmp_path, "s1", qc=rejected, sheet_row=sheet("s1", batch="imported"))
    assert rules.redo_action(imported).disabled_reason == rules.NO_BATCH
    assert rules.is_pending_cleanup(ok)


def test_tab_and_search_filters(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "s1")
    x = build(tmp_path, "s1", sheet_row=sheet("s1"))
    row = views.summarize(x, context(local_root=tmp_path))
    assert views.matches(x, row, {"tab": "pending", "subfilter": "qc"})
    assert not views.matches(x, row, {"tab": "pending", "subfilter": "transfer"})
    assert views.matches(x, row, {"tab": "all", "q": "张三"})
    assert not views.matches(x, row, {"tab": "all", "location": "remote"})
    assert views.matches(x, row, {"tab": "all", "batch": "b1"})


def test_progress_cells_tone_only_flags_done_but_needs_attention(tmp_path: Path) -> None:
    write_session(tmp_path / "raw" / "local")
    write_transfer(tmp_path, "local")
    qc = lambda c: ({"revision": 1, "conclusion": c, "reason": "", "operator": "a", "at": ""},)  # noqa: E731
    passed = build(tmp_path, "local", qc=qc("passed"))
    conditional = build(tmp_path, "local", qc=qc("conditional"))
    archived = build(tmp_path, "local", qc=passed.src.qc, archive={"location": "", "operator": "a", "at": ""})

    assert [c.tone for c in rules.progress_cells(passed)] == [None, None, None, None]
    assert rules.progress_cells(conditional)[2].tone == "warn"
    assert [(c.state, c.tone) for c in rules.progress_cells(archived)][3] == ("done", None)
