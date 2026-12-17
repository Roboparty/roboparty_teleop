"""Top-level read-only AppSnapshot projection."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from ..config import DEFAULT_MARK_TAGS, RESTORE_NOTE
from ..contracts import (
    AppSnapshot,
    BatchMetaView,
    BatchView,
    BoardServiceView,
    CalibrationView,
    CaptureStateView,
    ChecklistItemView,
    DiskAlertBannerView,
    DiskSummaryView,
    MarkEntryView,
    MoreGuardView,
    MoreMenuView,
    OldBatchNoticeView,
    OperatorView,
    PrecheckView,
    PreviewView,
    PublishSwitchView,
    ReviewView,
    SegmentActiveView,
    StatusPillView,
    StatusbarView,
    TelemetryChannelView,
    WizardStep1View,
    WizardSummaryView,
    WizardView,
)
from ..teleop import DEVICE_LABELS
from .beats import build_beats
from .models import describe_save_issue, format_mmss
from .queries import (
    build_board_service_view,
    build_readiness_facts,
    disk_summary,
    wizard_step1,
)

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


class SnapshotBuilder:
    """Projects immutable AppSnapshot views from workflow state without mutating anything."""

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    def build_snapshot(self, rev: int, operator: OperatorView) -> AppSnapshot:
        st = self._engine.state
        rec = st.recording
        ops = st.device_ops
        batch_st = st.batch

        board_services_view = build_board_service_view(self._engine)
        facts = build_readiness_facts(self._engine, board_services=board_services_view)
        checks = self._engine.readiness.evaluate(facts)
        pass_count = sum(1 for c in checks if c.pass_)
        all_pass = pass_count == len(checks)
        mode = self._page_mode(all_pass)
        first_fail = next((c for c in checks if not c.pass_), None)

        b = batch_st.batch
        segs = b.get("segments", [])
        done = batch_st.done_count()
        # Field redo segments plus data-page redo requests, once per source session (data.md §6.2).
        redo = self._engine.store.records.redo_count(b["id"]) if b.get("id") else sum(1 for s in segs if s.get("status") == "redo")
        deferred = sum(1 for s in segs if s.get("status") == "deferred")
        t_obj = self._engine.tasks.task_info(b.get("task_id")) if b.get("task_id") else None

        disk = disk_summary(self._engine)
        now_epoch_ms = int(time.time() * 1000)
        elapsed_s = rec.current_elapsed_s()
        tele_views = [TelemetryChannelView(**ch) for ch in self._engine.teleop.telemetry_channels()]
        r = rec.fact.state

        capture = CaptureStateView(
            mode=mode,  # type: ignore[arg-type]
            checks=checks,
            pass_count=pass_count,
            focus_preview=(mode == "not_ready" and first_fail is not None and first_fail.id == "preview"),
            device=self._engine.teleop.device,  # type: ignore[arg-type]
            robot_mode=ops.robot_mode,  # type: ignore[arg-type]
            batch=self._build_batch_view(t_obj, done, redo, deferred),
            precheck=self._build_precheck_view(t_obj, disk),
            batch_applying=batch_st.applying,
            disk_alert=self._build_disk_alert(disk),
            beats=build_beats(self._engine),
            seg=(
                SegmentActiveView(
                    seq=rec.seg.seq,
                    trial=rec.seg.trial,
                    session_id=rec.seg.session_id,
                    elapsed_s=elapsed_s,
                    elapsed_at_ms=now_epoch_ms,
                    running=(r == "recording"),
                )
                if rec.seg is not None
                else None
            ),
            marked_tags=[m["tag"] for m in rec.seg.marks] if rec.seg else [],
            rec_unknown=(r == "unknown" and rec.was_recording),
            result_unknown=rec.result_unknown and not (rec.orphan is not None and r in ("starting", "recording", "saving")),
            review=self._build_review_view(),
            statusbar=self._build_statusbar(checks, pass_count, tele_views, elapsed_s, now_epoch_ms),
            telemetry=tele_views,
            preview=self._build_preview_view(),
            log=list(st.activity.log),
            more=MoreMenuView(
                wrap_up=self._more_guard("wrap_up"),
                recalibrate=self._more_guard("calib_open"),
                change_wearer=self._more_guard("change_wearer"),
                stop_board_services=self._more_guard("board_services_stop"),
                recalib_label="重新校准 (头显内)" if self._engine.teleop.device == "pico" else "重新标定",
            ),
            board_services=board_services_view,
            restore_note=RESTORE_NOTE,
            mark_enabled=self._engine.guards.check_hard_guard("mark") is None,
            mark_tags=list(DEFAULT_MARK_TAGS),
            calib=(
                CalibrationView(
                    stage=ops.calib.stage,
                    ready=ops.calib.ready,
                    countdown=ops.calib.countdown,
                    pose=ops.calib.pose,
                    progress=ops.calib.progress,
                    failed=ops.calib.failed,
                )
                if ops.calib is not None
                else None
            ),
            wizard=self._build_wizard_view(board_services_view, redo, deferred),
            wearers=list(batch_st.wearers),
            last_wearer=batch_st.last_wearer,
            shortcuts_enabled=batch_st.shortcuts_enabled,
        )
        return AppSnapshot(
            rev=rev,
            server_time_ms=now_epoch_ms,
            mock_mode=self._engine.config.mock_mode,
            operator=operator,
            capture=capture,
            tasks=self._engine.tasks.summary_view(mode=mode, operator_holder=operator.holder_id),
        )

    # ── Focused section builders ──────────────────────────────────────────

    def _page_mode(self, all_pass: bool) -> str:
        st = self._engine.state
        rec = st.recording
        if rec.review is not None and rec.review.opened:
            return "review"
        if rec.review is not None:
            return "capturing"
        if rec.fact.state == "saving" and (rec.seg is not None or rec.orphan is not None):
            return "saving"
        if rec.seg is not None or rec.orphan is not None or st.teleop.phase != "standby":
            return "capturing"
        return "ready" if all_pass else "not_ready"

    def _more_guard(self, cmd: str) -> MoreGuardView:
        hard = self._engine.guards.check_hard_guard(cmd)
        return MoreGuardView(enabled=hard is None, reason=hard[1] if hard else None)

    def _build_batch_view(
        self,
        t_obj: dict[str, Any] | None,
        done: int,
        redo: int,
        deferred: int,
    ) -> BatchView:
        batch_st = self._engine.state.batch
        b = batch_st.batch
        segs = b.get("segments", [])
        draft = b["state"] == "draft"
        end_hard = self._engine.guards.check_hard_guard("wizard_open")
        return BatchView(
            id=b["id"],
            name=b["name"],
            state=b["state"],
            wearer=b.get("wearer") or batch_st.last_wearer,
            task=b.get("task"),
            task_id=b.get("task_id"),
            trial=bool(b.get("trial")),
            plan=b.get("target"),
            device=DEVICE_LABELS.get(self._engine.teleop.device or "", "—"),
            done=done,
            redo=redo,
            deferred=deferred,
            total=sum(1 for s in segs if s.get("origin") != "external"),
            task_done=min(t_obj["target"], t_obj["done"] + done) if t_obj else None,
            task_target=t_obj["target"] if t_obj else None,
            task_title=(t_obj["title"] if t_obj else (b.get("meta") or {}).get("task_title")),
            task_options=self._engine.tasks.capture_options() if draft else [],
            task_editable=draft and not batch_st.applying,
            task_lock=(
                ("正在开始体验" if b.get("trial") else "正在开始本批次")
                if (draft and batch_st.applying)
                else ""
                if draft
                else "体验批次不绑定任务"
                if b.get("trial")
                else "本批次已绑定该任务, 不可更换"
            ),
            end_blocked=end_hard[1] if end_hard else None,
        )

    def _build_precheck_view(self, t_obj: dict[str, Any] | None, disk: DiskSummaryView) -> PrecheckView | None:
        batch_st = self._engine.state.batch
        b = batch_st.batch
        if not (b["state"] == "draft" and not b.get("trial") and b.get("task_id") and t_obj is not None):
            return None
        meta_raw = b.get("meta") or {}
        return PrecheckView(
            disk=disk,
            old=OldBatchNoticeView(**batch_st.old_batch) if batch_st.old_batch else None,
            task_id=t_obj["id"],
            task=t_obj["name"],
            task_title=t_obj["title"],
            task_done=t_obj["done"],
            task_target=t_obj["target"],
            target=b.get("target"),
            meta=BatchMetaView(
                instruction=str(meta_raw.get("instruction") or ""),
                scene=str(meta_raw.get("scene") or ""),
                hands=meta_raw.get("hands") if meta_raw.get("hands") in ("left", "right", "both") else "both",
                max_sec=meta_raw.get("max_sec"),
                note=str(meta_raw.get("note") or ""),
            ),
            meta_locked=[k for k in (meta_raw.get("meta_locked") or []) if k in ("instruction", "scene", "hands", "max_sec")],
            task_device=(t_obj.get("requirements") or {}).get("device"),
            device_block=self._engine.tasks.device_block(t_obj, self._engine.teleop.device),
            wearer=batch_st.last_wearer,
            wearers=list(batch_st.wearers),
            calib_word="在头显内校准" if self._engine.teleop.device == "pico" else "标定",
            applying=batch_st.applying,
        )

    def _build_disk_alert(self, disk: DiskSummaryView) -> DiskAlertBannerView | None:
        if not self._engine.state.activity.disk_low:
            return None
        segs_txt = f"约可再录 {disk.segs} 段" if disk.segs is not None else "剩余空间偏低"
        board_txt = f"板端剩余 {disk.board_gb} GB, " if disk.board_gb is not None else ""
        return DiskAlertBannerView(
            board_gb=disk.board_gb,
            local_gb=disk.local_gb,
            segs=disk.segs,
            text=f"存储空间偏低: {board_txt}本机剩余 {disk.local_gb} GB ({segs_txt}), 空间不足会导致保存不完整.",
        )

    def _build_statusbar(
        self,
        checks: list[ChecklistItemView],
        pass_count: int,
        tele_views: list[TelemetryChannelView],
        elapsed_s: float,
        now_epoch_ms: int,
    ) -> StatusbarView:
        st = self._engine.state
        teleop_st = st.teleop
        rec = st.recording
        teleop = self._engine.teleop
        failed_cnt = len(checks) - pass_count
        saved_cnt, deferred_cnt = self._engine.store.count_todo_segments()
        in_transition = teleop_st.in_transition()

        if teleop_st.input_fault_channel and teleop_st.phase in ("following", "hold"):
            teleop_pill = StatusPillView(text="输入中断, 保持", tone="warn")
        elif teleop_st.phase == "following":
            teleop_pill = StatusPillView(
                text="启动中" if in_transition else "控制中",
                tone="busy" if in_transition else "primary",
            )
        elif teleop_st.phase == "restoring":
            teleop_pill = StatusPillView(text="复原中", tone="busy")
        elif teleop_st.phase == "hold":
            teleop_pill = StatusPillView(text="保持, 需重新跟随", tone="warn")
        else:
            teleop_pill = StatusPillView(text="待启动", tone="neutral")

        r = rec.fact.state
        if r == "unknown":
            rec_pill = StatusPillView(
                text="状态未知", tone="warn", timer=rec.was_recording, stale=True,
                elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms,
            )
        elif rec.result_unknown:
            rec_pill = StatusPillView(text="结果未知", tone="warn")
        elif r == "starting":
            rec_pill = StatusPillView(text="开始中…", tone="busy")
        elif r == "recording":
            rec_pill = StatusPillView(
                text="录制中", tone="primary", timer=True,
                elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms, running=True,
            )
        elif r == "saving":
            rec_pill = StatusPillView(
                text="保存中…", tone="busy", timer=True,
                elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms,
            )
        elif rec.review is not None:
            if rec.review.result == "saved" and not rec.review.missing_topics:
                rec_pill = StatusPillView(text="上一段已保存", tone="success")
            elif rec.review.result == "saved":
                rec_pill = StatusPillView(text="已保存 · 缺失话题", tone="error")
            else:
                rec_pill = StatusPillView(text="保存不完整", tone="error")
        else:
            rec_pill = StatusPillView(text="待录制", tone="neutral")

        if not teleop.device:
            input_pill = StatusPillView(name="输入设备", text="未连接", tone="neutral")
        elif teleop.status == "starting":
            input_pill = StatusPillView(name=DEVICE_LABELS[teleop.device], text="连接中", tone="busy")
        elif teleop_st.input_fault_channel is not None:
            input_pill = StatusPillView(name=DEVICE_LABELS[teleop.device], text="输入中断", tone="error")
        elif teleop.status == "running":
            input_pill = StatusPillView(name=DEVICE_LABELS[teleop.device], text="已连接", tone="success")
        else:
            input_pill = StatusPillView(name=DEVICE_LABELS[teleop.device], text="连接断开", tone="error")

        aux_pill: StatusPillView | None = None
        if teleop.facts.aux_dj06 != "none":
            connected = teleop.facts.aux_dj06 == "connected"
            aux_pill = StatusPillView(name="DJ06", text="已连接" if connected else "连接断开", tone="success" if connected else "error")
        elif teleop.facts.aux_xbox != "none":
            connected = teleop.facts.aux_xbox == "connected"
            aux_pill = StatusPillView(name="Xbox", text="已连接" if connected else "连接断开", tone="success" if connected else "error")

        if teleop.status != "running":
            tele_pill = StatusPillView(text="数据不可用", tone="neutral")
        elif any(t.state != "live" for t in tele_views):
            tele_pill = StatusPillView(text="数据过期", tone="warn")
        else:
            tele_pill = StatusPillView(text="实时", tone="success")

        robot_connected = rec.fact.probe_available and r != "unknown"
        return StatusbarView(
            ready=StatusPillView(
                text="就绪" if failed_cnt == 0 else f"未就绪 · {failed_cnt} 项",
                tone="success" if failed_cnt == 0 else "warn",
            ),
            robot=StatusPillView(text="已连接" if robot_connected else "连接断开", tone="success" if robot_connected else "error"),
            input=input_pill,
            aux=aux_pill,
            teleop=teleop_pill,
            recording=rec_pill,
            telemetry=tele_pill,
            publish=PublishSwitchView(on=teleop.facts.publish, processing="publish_toggle" in st.activity.pending_cmds),
            todo=data_todo if (data_todo := self._engine.data_todo()) is not None else saved_cnt + deferred_cnt,
        )

    def _build_review_view(self) -> ReviewView | None:
        st = self._engine.state
        rv = st.recording.review
        if rv is None:
            return None
        pending_rv = next((c for c in ("accept", "defer", "redo") if c in st.activity.pending_cmds), None)
        return ReviewView(
            seq=rv.seq,
            trial=rv.trial,
            session_id=rv.session_id,
            duration_s=rv.duration_s,
            duration_text=format_mmss(rv.duration_s),
            result=rv.result,
            counts_final=rv.counts_final,
            missing_topics=list(rv.missing_topics),
            marks=[
                MarkEntryView(
                    tag=m["tag"],
                    at=format_mmss(m["elapsed_s"]),
                    elapsed_s=float(m["elapsed_s"]),
                    note=str(m.get("note") or ""),
                )
                for m in rv.marks
            ],
            opened=rv.opened,
            error=describe_save_issue(rv.result, rv.missing_topics),
            pending=pending_rv,  # type: ignore[arg-type]
            wearer=st.batch.last_wearer,
            trial_batch=bool(st.batch.batch.get("trial")),
            robot_following=st.teleop.phase in ("following", "hold"),
            robot_restoring=st.teleop.phase == "restoring",
        )

    def _build_wizard_view(
        self,
        board_services_view: BoardServiceView,
        redo: int,
        deferred: int,
    ) -> WizardView | None:
        st = self._engine.state
        wizard = st.batch.wizard
        if wizard is None:
            return None
        b = st.batch.batch
        segs = b.get("segments", [])
        s1_ok, s1_text, s1_wrap = wizard_step1(self._engine)

        def count_outcome(val: str) -> int:
            return sum(1 for s in segs if s.get("completion") == val)

        return WizardView(
            step1=WizardStep1View(**{"pass": s1_ok}, text=s1_text, wrap_up=s1_wrap),
            robot_supported=bool(wizard["robot_supported"]),
            exited=bool(wizard["exited"]),
            exiting="exit_teleop" in st.activity.pending_cmds,
            board_closed=bool(wizard["board_closed"]),
            board_services=board_services_view,
            summary=WizardSummaryView(
                batch=b["name"],
                task=b.get("task"),
                trial=bool(b.get("trial")),
                segments=len(segs),
                success=count_outcome("成功"),
                failed=count_outcome("失败"),
                interrupted=count_outcome("中断"),
                deferred=deferred,
                redo=redo,
                upload=sum(1 for s in segs if s.get("result") == "saved"),
                task_progress=self._engine.tasks.wizard_progress(b),
            ),
        )

    def _build_preview_view(self) -> PreviewView:
        teleop_st = self._engine.state.teleop
        teleop = self._engine.teleop
        standby = self._engine.standby_preview
        live_ready = teleop.status == "running" and bool(teleop.facts.preview_url)
        standby_ready = bool(standby.preview_url)
        if live_ready:
            preview_url: str | None = f"/preview/?src={teleop.run_id or 'live'}"
        elif standby_ready:
            preview_url = f"/preview/?src={standby.instance_id or 'standby'}"
        else:
            preview_url = None
        return PreviewView(
            available=live_ready or standby_ready,
            url=preview_url,
            state="running" if live_ready else standby.status,
            error="" if live_ready else standby.last_error,
            human=teleop.status == "running" and teleop.facts.effective_lane_health("body") == "live",
            robot_follow=teleop_st.phase == "following",
            held_ch=teleop_st.input_fault_channel,  # type: ignore[arg-type]
            publish_off=teleop.status == "running" and not teleop.facts.publish,
            device=DEVICE_LABELS.get(teleop.device or ""),
            mock_mode=self._engine.config.mock_mode,
        )
