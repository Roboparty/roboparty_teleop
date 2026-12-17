"""Four-step beat bar view model projection for single-segment capture flow."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..contracts import BeatStepView, BeatsView, FlowButtonView
from .queries import keys_for

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


def build_beats(engine: CaptureWorkflowEngine) -> BeatsView:
    """Derive the 4-beat step indicators and primary/alt flow buttons from current state."""
    st = engine.state
    rec = st.recording
    teleop_st = st.teleop
    r = rec.fact.state
    seg = rec.seg
    rv = rec.review
    in_transition = teleop_st.in_transition()
    is_recording_like = rec.is_recording_like(
        teleop_status=engine.teleop.status,
        teleop_run_id=engine.teleop.run_id,
    )

    steps = [
        BeatStepView(n=1, label="跟随", state="pending"),
        BeatStepView(n=2, label="开录", state="pending"),
        BeatStepView(n=3, label="保存", state="pending"),
        BeatStepView(n=4, label="复原", state="pending"),
    ]

    def action_btn(cmd: str, label: str, *, tone: str | None = None) -> FlowButtonView:
        hard = engine.guards.check_hard_guard(cmd)
        return FlowButtonView(
            cmd=cmd,
            label=label,
            enabled=hard is None,
            processing=cmd in st.activity.pending_cmds,
            reason=hard[1] if hard else None,
            tone=tone,  # type: ignore[arg-type]
            keys=keys_for(engine, cmd),
        )

    def busy_btn(
        label: str,
        reason: str | None = None,
        *,
        cmd: str | None = None,
        tone: str | None = None,
    ) -> FlowButtonView:
        return FlowButtonView(
            cmd=cmd,
            label=label,
            enabled=False,
            processing=True,
            reason=reason,
            tone=tone,  # type: ignore[arg-type]
        )

    primary: FlowButtonView | None = None
    alt: FlowButtonView | None = None
    step = 1
    primary_first = False

    if st.batch.trial_done() and rv is None and r == "idle" and seg is None:
        for item in steps:
            item.state = "done"
            item.meta = "完成"
        step = 4
        primary = FlowButtonView(cmd="wizard_open", label="结束体验", enabled=True)
        if teleop_st.phase != "standby":
            steps[3].state = "processing" if teleop_st.phase == "restoring" else "next"
            steps[3].meta = "复原中…" if teleop_st.phase == "restoring" else ""
            if teleop_st.phase != "restoring":
                alt = action_btn("restore", "直接复原")
    elif rv is not None and not rv.opened:
        steps[0].state = steps[1].state = steps[2].state = "done"
        steps[0].meta = steps[1].meta = "完成"
        steps[2].meta = (
            "保存不完整"
            if rv.result == "incomplete"
            else ("已保存 · 缺失话题" if rv.missing_topics else "已保存")
        )
        review_btn = FlowButtonView(cmd="open_review", label="进入验收", enabled=True)
        step = 4
        if teleop_st.phase == "standby":
            steps[3].state = "done"
            steps[3].meta = "完成"
            primary = review_btn
        else:
            steps[3].state = "processing" if teleop_st.phase == "restoring" else "next"
            steps[3].meta = "复原中…" if teleop_st.phase == "restoring" else ""
            steps[3].tone = "warn"
            primary = (
                busy_btn("复原中…", "复原过渡中 (约 2 s)", cmd="restore", tone="warn")
                if teleop_st.phase == "restoring"
                else action_btn("restore", "复原", tone="warn")
            )
            alt = review_btn
            primary_first = True
    elif (
        teleop_st.restore_required
        and rv is None
        and seg is None
        and r == "idle"
        and teleop_st.phase != "standby"
    ):
        step = 4
        steps[3].state = "processing" if teleop_st.phase == "restoring" else "next"
        steps[3].meta = "复原中…" if teleop_st.phase == "restoring" else "下一段开始前请先复原"
        primary = (
            busy_btn("复原中…", "请等待目标回到站姿")
            if teleop_st.phase == "restoring"
            else action_btn("restore", "复原", tone="warn")
        )
    elif r == "saving":
        step = 3
        steps[0].state = steps[1].state = "done"
        steps[0].meta = "完成"
        steps[1].meta = f"完成 · {seg.started_at_hms}" if seg and seg.started_at_hms else "完成"
        steps[2].state = "processing"
        steps[2].meta = "保存中…"
        if teleop_st.phase == "restoring":
            steps[3].state = "processing"
            steps[3].meta = "复原中…"
            primary = busy_btn("复原中…", "复原过渡中 (约 2 s)")
        elif teleop_st.phase == "standby":
            steps[3].state = "done"
            steps[3].meta = "完成"
            primary = busy_btn("保存中…")
        else:
            step = 4
            steps[3].state = "next"
            primary = action_btn("restore", "复原", tone="warn")
    elif rec.orphan is not None and r in ("starting", "recording"):
        step = 3
        steps[1].state = "active"
        primary = action_btn("stop_save", "处理板端录制", tone="warn")
    elif r == "starting" or (seg is not None and not rec.was_recording and not rec.result_unknown):
        step = 2
        steps[0].state = "done"
        steps[0].meta = "完成"
        steps[1].state = "processing"
        steps[1].meta = "开始中…"
        primary = busy_btn("开始中…")
        if teleop_st.phase not in ("standby", "restoring"):
            alt = action_btn("restore", "直接复原")
    elif is_recording_like and seg is not None:
        steps[1].state = "done"
        steps[1].meta = f"完成 · {seg.started_at_hms}" if seg.started_at_hms else "完成"
        if teleop_st.phase == "standby" and not seg.followed:
            step = 1
            steps[0].state = "next"
            steps[0].meta = "录制中 · 尚未跟随"
            primary = action_btn("follow", "开始跟随")
            alt = action_btn("stop_save", "停止并保存")
        elif teleop_st.phase == "following" and in_transition:
            step = 1
            steps[0].state = "processing"
            steps[0].meta = "过渡中 · 请保持站稳"
            primary = busy_btn("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳")
        elif teleop_st.phase == "hold":
            step = 1
            steps[0].state = "active"
            steps[0].meta = "已中断 · 需重新跟随"
            primary = action_btn("follow", "重新跟随")
            alt = action_btn("stop_save", "停止并保存")
        else:
            step = 3
            steps[0].state = "done"
            steps[0].meta = "完成"
            steps[1].state = "active"
            steps[1].meta = "录制中 · 已回站姿" if teleop_st.phase == "standby" else "录制中 · 执行任务"
            steps[2].state = "next"
            if teleop_st.phase == "restoring":
                steps[3].state = "processing"
                steps[3].meta = "复原中…"
            primary = action_btn("stop_save", "停止并保存")
        if r == "unknown":
            primary = action_btn("stop_save", "停止并保存")
            alt = None
    elif teleop_st.phase == "restoring":
        steps[0].state = "processing"
        steps[0].meta = "复原中…"
        primary = busy_btn("复原中…", "复原过渡中 (约 2 s)")
    elif teleop_st.phase == "hold":
        steps[0].state = "active"
        steps[0].meta = "已中断 · 需重新跟随"
        primary = action_btn("follow", "重新跟随")
        alt = action_btn("restore", "直接复原")
    elif teleop_st.phase == "following":
        steps[0].state = "done"
        steps[0].meta = "完成"
        if in_transition:
            steps[0].state = "processing"
            steps[0].meta = "过渡中 · 请保持站稳"
            primary = busy_btn("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳")
        else:
            step = 2
            steps[1].state = "next"
            primary = action_btn("record_start", "开始录制")
            alt = action_btn("restore", "直接复原")
    else:
        steps[0].state = "next"
        primary = action_btn("follow", "开始跟随")

    return BeatsView(
        step=step,
        steps=steps,
        primary=primary,
        alt=alt,
        primary_first=primary_first,
    )
