"""Single-segment capture state machine, teleop/robot event ingestion, timers, and commands."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import time
from typing import TYPE_CHECKING, Any

from ..config import RESTORE_NOTE
from ..robotlink import MockRobotLinkService, RecordingStatusFact
from ..teleop import DEVICE_LABELS
from .models import (
    ActiveSegment,
    OrphanRecording,
    PendingReview,
    SOURCE_LABELS,
    WorkflowError,
    clock_hms,
    describe_save_issue,
    format_mmss,
)
from .queries import build_readiness_facts, disk_summary

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


class CaptureController:
    """Owns teleop/robot event handling, active-segment persistence, hardware gating, and capture commands."""

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    # ── Active-segment persistence ────────────────────────────────────────

    def load_active_segment(self) -> ActiveSegment | None:
        batch = self._engine.state.batch.batch
        saved = self._engine.store.get_setting("active_segment", None)
        if not isinstance(saved, dict) or saved.get("batch_id") != batch["id"]:
            return None
        segment = ActiveSegment(**saved["segment"])
        if segment.session_id and self._engine.store.has_segment(segment.session_id):
            # The segment row may have committed before its marks during finalization.
            if any(
                s["session_id"] == segment.session_id and s["status"] == "pending_accept"
                for s in batch["segments"]
            ):
                self._engine.store.replace_segment_marks(segment.session_id, segment.marks)
            self._engine.store.set_setting("active_segment", None)
            return None
        segment.started_mono = time.monotonic()
        return segment

    def persist_active_segment(self) -> None:
        st = self._engine.state
        saved = {"batch_id": st.batch.batch["id"], "segment": asdict(st.recording.seg)} if st.recording.seg else None
        self._engine.store.set_setting("active_segment", saved)

    # ── Event ingestion ───────────────────────────────────────────────────

    def handle_teleop_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "teleop_status":
            self._on_teleop_status(data)
        elif kind == "teleop_state":
            self._on_teleop_state(data)
        elif kind == "teleop_control":
            self._on_teleop_control(data)
        elif kind == "teleop_aux":
            if data.get("device") == "dj06" and data.get("state") == "disconnected":
                self._engine.append_log("系统", "DJ06 蓝牙连接断开", "warn")

    def _on_teleop_status(self, data: dict[str, Any]) -> None:
        st = self._engine.state
        teleop = self._engine.teleop
        status = data.get("status")
        if status == "running":
            st.teleop.input_fault_channel = None
            self._engine.append_log("系统", f"{DEVICE_LABELS.get(teleop.device or '', '遥操')} 已启动并就绪", "ok")
        elif status == "failed":
            st.teleop.phase = "standby"
            st.teleop.restore_required = False
            self._engine.readiness.invalidate("robotReady", "previewOk")
            if teleop.device == "pico":
                self._engine.readiness.invalidate("calibrated")
            self._engine.append_log("系统", str(data.get("error") or "遥操进程异常退出"), "error")
        elif status == "stopped":
            st.teleop.phase = "standby"
            st.teleop.restore_required = False
            if teleop.run_id:
                self._engine.store.record_run_end(teleop.run_id)
        if status in ("failed", "stopped") and st.recording.seg is not None:
            self.on_robot_status(self._engine.robot.current_status())

    def _on_teleop_state(self, data: dict[str, Any]) -> None:
        teleop_st = self._engine.state.teleop
        ch = data.get("channel")
        if ch not in ("body", "left", "right"):
            return
        eff = self._engine.teleop.facts.effective_lane_health(ch)
        if eff not in ("live", "idle"):
            if teleop_st.phase == "following":
                teleop_st.input_fault_channel = ch
                teleop_st.phase = "hold"
            elif self._engine.teleop.facts.lane_seen_live.get(ch, False):
                teleop_st.input_fault_channel = ch
            else:
                teleop_st.input_fault_channel = self._first_fault_channel()
        else:
            teleop_st.input_fault_channel = self._first_fault_channel()

    def _on_teleop_control(self, data: dict[str, Any]) -> None:
        st = self._engine.state
        rec = st.recording
        teleop_st = st.teleop
        source = str(data.get("source") or "keyboard")
        action = str(data.get("action") or "")
        ok = bool(data.get("ok"))
        who = SOURCE_LABELS.get(source, f"设备 ({source})")
        if not ok:
            if source != "keyboard" and "hardware controls locked" in str(data.get("result") or ""):
                self._engine.append_log(who, "准备清单未通过或当前阶段不可操作, 已忽略手柄按键", "warn")
            return

        if action == "A" and data.get("mode") == "follow":
            if source != "keyboard" and not self.hardware_controls_should_be_unlocked():
                self._engine.append_log(who, "准备清单未通过或批次未开始, 已忽略跟随按键", "warn")
                self._schedule_guard_restore()
            else:
                self.enter_following(who if source != "keyboard" else None)
        elif action == "X" and data.get("mode") == "stand":
            if teleop_st.phase != "standby":
                self.enter_restoring(who if source != "keyboard" else None)
        elif action == "RECORD_START" and (request_id := str(data.get("request_id") or "")):
            if source == "keyboard" and rec.seg and rec.seg.origin == "page" and not rec.seg.request_id:
                rec.seg.request_id = request_id
                self.persist_active_segment()
                self.reconcile_start_status()
            elif (
                source != "keyboard"
                and rec.seg is None
                and rec.review is None
                and not teleop_st.restore_required
                and st.batch.batch["state"] == "open"
                and not st.batch.trial_done()
            ):
                seq = self.next_segment_seq()
                rec.seg = ActiveSegment(
                    seq=seq,
                    trial=(seq == 1 and not st.batch.batch["trial"]),
                    request_id=request_id,
                    run_id=self._engine.teleop.run_id,
                    origin=f"device:{source}",
                    followed=(teleop_st.phase == "following"),
                    started_at_hms=clock_hms(),
                )
                self.persist_active_segment()
                self._schedule_start_timeout()
                self.reconcile_start_status()
                self._engine.append_log(who, "开始录制")
        elif action == "RECORD_STOP" and source != "keyboard":
            self._engine.append_log(who, "停止并保存")

    def on_robot_status(self, fact: RecordingStatusFact) -> None:
        st = self._engine.state
        rec = st.recording
        act = st.activity
        prev_link_ok = act.prev_link_ok
        link_ok = fact.probe_available and fact.state != "unknown"
        if not prev_link_ok and link_ok and self._engine.readiness.is_checked("robotReady"):
            # Invalidate robotReady across reconnects (5.7 / design.md 5.1).
            self._engine.readiness.invalidate("robotReady")
            self._engine.append_log("系统", "机器人链路已重连, 请重新确认机器人已就绪", "warn")
        act.prev_link_ok = link_ok
        if fact.state in ("saving", "unknown"):
            if rec.frozen_elapsed_s is None or rec.fact.state != fact.state:
                rec.frozen_elapsed_s = rec.current_elapsed_s()
        else:
            rec.frozen_elapsed_s = None
        rec.fact = fact

        teleop = self._engine.teleop
        # Detect orphan recording (active on robot, not owned by this workflow's active segment).
        if fact.state in ("starting", "recording", "saving"):
            segment = rec.matching_segment(fact)
            if segment is not None:
                if fact.state in ("recording", "saving"):
                    rec.was_recording = True
                    self._cancel_start_timeout()
                    rec.result_unknown = False
                if fact.session_id and not segment.session_id:
                    segment.session_id = fact.session_id
                    segment.started_at_hms = segment.started_at_hms or clock_hms()
                    segment.started_mono = time.monotonic()
                    self.persist_active_segment()
                    self._engine.append_log("系统", f"开始录制 · {fact.session_id}", "ok")
            if segment is not None and rec.segment_has_live_owner(
                segment, teleop_status=teleop.status, teleop_run_id=teleop.run_id
            ):
                rec.orphan = None
            else:
                sid = fact.session_id or fact.request_id or "unknown"
                rec.orphan = OrphanRecording(
                    session_id=sid,
                    takeover=bool(fact.session_id and self._engine.robot.takeover_supported),
                )
        elif fact.state in ("idle", "error"):
            rec.orphan = None
            if fact.result in ("saved", "incomplete") and fact.session_id:
                if rec.seg is not None and not rec.seg.request_id and "record_start" in act.pending_cmds:
                    rec.early_finish = fact
                else:
                    self._handle_recording_finished(fact)
            elif rec.matching_segment(fact) is not None:
                rec.was_recording = False
                self._cancel_start_timeout()
                rec.result_unknown = False
                rec.seg = None
                st.teleop.restore_required = st.teleop.phase != "standby"
                self.persist_active_segment()
                self._engine.append_log("系统", fact.error or "录制已结束, 板端未返回保存结果.", "warn")
            elif rec.seg is not None and rec.was_recording:
                rec.result_unknown = True
        elif rec.seg is not None and not rec.segment_has_live_owner(
            rec.seg, teleop_status=teleop.status, teleop_run_id=teleop.run_id
        ):
            rec.result_unknown = True

        self.check_readiness_transition()
        self._engine.sync_alerts()
        self._engine.notify_change()

    # ── Recording reconciliation & disk checks ────────────────────────────

    def next_segment_seq(self) -> int:
        st = self._engine.state
        last_seq = max((s["seq"] for s in st.batch.batch["segments"] if s.get("origin") != "external"), default=0)
        return max(last_seq, st.recording.seg.seq if st.recording.seg else 0) + 1

    def reconcile_start_status(self) -> None:
        rec = self._engine.state.recording
        early_finish, rec.early_finish = rec.early_finish, None
        if early_finish is not None:
            self._handle_recording_finished(early_finish)
        if rec.matching_segment(rec.fact) is not None:
            self.on_robot_status(rec.fact)

    def _handle_recording_finished(self, fact: RecordingStatusFact) -> None:
        st = self._engine.state
        rec = st.recording
        if fact.session_id == rec.last_finished_session_id or self._engine.store.has_segment(fact.session_id):
            return
        seg = rec.matching_segment(fact)
        if seg is None:
            if rec.seg is not None and rec.was_recording:
                rec.result_unknown = True
            self._handle_external_recording_finished(fact)
            return
        rec.last_finished_session_id = fact.session_id
        rec.was_recording = False
        self._cancel_start_timeout()
        rec.result_unknown = False
        self._engine.readiness.touch_activity()

        seg.session_id = fact.session_id
        self.persist_active_segment()
        seg_doc = {
            "session_id": fact.session_id,
            "request_id": seg.request_id,
            "batch_id": st.batch.batch["id"],
            "run_id": seg.run_id,
            "seq": seg.seq,
            "trial": seg.trial,
            "origin": seg.origin,
            "result": fact.result,
            "counts_final": fact.counts_final,
            "missing_topics": list(fact.missing_topics),
            "duration_s": fact.elapsed_seconds,
            "status": "pending_accept",
        }
        self._engine.store.save_segment(seg_doc, insert_only=True)
        if seg.marks:
            self._engine.store.replace_segment_marks(fact.session_id, seg.marks)
        self._engine.store.append_segment_event(
            fact.session_id, "recording_finished", {"result": fact.result, "missing": fact.missing_topics}
        )
        rec.seg = None
        self.persist_active_segment()

        rec.review = PendingReview(
            seq=seg.seq,
            trial=seg.trial,
            session_id=fact.session_id,
            duration_s=fact.elapsed_seconds,
            result=fact.result,
            counts_final=fact.counts_final,
            missing_topics=list(fact.missing_topics),
            marks=list(seg.marks),
            opened=False,
        )
        issue = describe_save_issue(fact.result, fact.missing_topics)
        if issue is not None:
            self._engine.append_log("系统", f"{issue.title}: {issue.reason} {issue.advice}", "error")
        else:
            self._engine.append_log("系统", f"录制已保存 · {fact.session_id} ({format_mmss(fact.elapsed_seconds)})", "ok")
        if st.teleop.phase in ("following", "hold"):
            self._engine.append_log("系统", "本段已保存, 机器人仍在跟随, 建议先复原再进入验收 (下一段从站姿开始)", "warn")
        elif st.teleop.phase == "restoring":
            self._engine.append_log("系统", "本段已保存, 机器人正在复原中…")

        # Post-save disk check (all batches including trial, design.md #磁盘空间告警).
        asyncio.create_task(self._run_disk_check_async())

    def _handle_external_recording_finished(self, fact: RecordingStatusFact) -> None:
        st = self._engine.state
        batch = st.batch.batch
        st.recording.last_finished_session_id = fact.session_id
        self._engine.store.save_segment(
            {
                "session_id": fact.session_id,
                "request_id": fact.request_id,
                "batch_id": batch["id"],
                "seq": 0,
                "trial": False,
                "origin": "external",
                "result": fact.result,
                "counts_final": fact.counts_final,
                "missing_topics": list(fact.missing_topics),
                "duration_s": fact.elapsed_seconds,
                "status": "deferred",
            },
            insert_only=True,
        )
        self._engine.store.append_segment_event(fact.session_id, "external_saved", {"result": fact.result})
        batch["segments"] = self._engine.store.list_batch_segments(batch["id"])
        self._engine.append_log("系统", f"录制 {fact.session_id} 已保存, 请在数据页补记", "ok")

    async def _run_disk_check_async(self) -> None:
        await self._engine.robot.refresh_disk()
        self.evaluate_disk_low()
        self._engine.sync_alerts()
        self._engine.notify_change()

    def evaluate_disk_low(self) -> None:
        st = self._engine.state
        st.activity.disk_checked_once = True
        disk = disk_summary(self._engine)
        if disk.segs is None:
            st.activity.disk_low = False
            return
        plan = st.batch.batch.get("target")
        done = st.batch.done_count()
        remaining = max(0, int(plan) - done) if plan else 0
        st.activity.disk_low = disk.segs < 3 or (remaining > 0 and disk.segs < remaining)

    # ── Teleop phase, hardware gate, and timers ───────────────────────────

    def _first_fault_channel(self) -> str | None:
        phase = self._engine.state.teleop.phase
        facts = self._engine.teleop.facts
        for ch in ("body", "left", "right"):
            eff = facts.effective_lane_health(ch)
            if eff not in ("live", "idle") and (
                phase in ("following", "hold") or facts.lane_seen_live.get(ch, False)
            ):
                return ch
        return None

    def hardware_controls_should_be_unlocked(self, *, all_pass: bool | None = None) -> bool:
        st = self._engine.state
        if self._engine.teleop.status != "running":
            return False
        if st.batch.batch["state"] != "open" or st.batch.applying is not None:
            return False
        if st.batch.wizard is not None or st.device_ops.calib is not None:
            return False
        if st.recording.review is not None or st.batch.trial_done():
            return False
        if st.recording.orphan is not None or st.recording.result_unknown:
            return False
        if all_pass is None:
            all_pass = self._engine.readiness.all_pass(build_readiness_facts(self._engine))
        return all_pass

    def _sync_hardware_gate(self, *, all_pass: bool | None = None) -> None:
        teleop_st = self._engine.state.teleop
        desired = self.hardware_controls_should_be_unlocked(all_pass=all_pass)
        teleop_st.desired_hw_unlocked = desired
        if self._engine.teleop.status != "running":
            return
        if self._engine.teleop.facts.hardware_controls_unlocked == desired:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if teleop_st.hw_gate_task is None or teleop_st.hw_gate_task.done():
            teleop_st.hw_gate_task = loop.create_task(self._apply_hardware_gate())

    async def _apply_hardware_gate(self) -> None:
        teleop_st = self._engine.state.teleop
        while (
            self._engine.teleop.status == "running"
            and self._engine.teleop.facts.hardware_controls_unlocked != teleop_st.desired_hw_unlocked
        ):
            target = teleop_st.desired_hw_unlocked
            res = await self._engine.teleop.set_hardware_controls(target)
            if not res.ok:
                break

    def _schedule_guard_restore(self) -> None:
        if self._engine.teleop.status != "running":
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        teleop_st = self._engine.state.teleop
        if teleop_st.hw_restore_task is None or teleop_st.hw_restore_task.done():
            teleop_st.hw_restore_task = loop.create_task(self._run_guard_restore())

    async def _run_guard_restore(self) -> None:
        if self._engine.teleop.status == "running" and self._engine.teleop.facts.mode != "stand":
            await self._engine.teleop.send_command("restore")

    def check_readiness_transition(self) -> None:
        act = self._engine.state.activity
        now_ready = self._engine.readiness.all_pass(build_readiness_facts(self._engine))
        if not act.prev_ready and now_ready:
            self.evaluate_disk_low()
        act.prev_ready = now_ready
        self._sync_hardware_gate(all_pass=now_ready)

    def enter_following(self, log_who: str | None) -> None:
        st = self._engine.state
        teleop_st = st.teleop
        was_hold = teleop_st.phase == "hold"
        teleop_st.phase = "following"
        teleop_st.restore_required = False
        margin_ms = 300 if not self._engine.config.mock_mode else 40
        duration_s = (self._engine.teleop.transition_ms + margin_ms) / 1000.0
        teleop_st.transition_until_mono = time.monotonic() + duration_s
        if st.recording.seg is not None:
            st.recording.seg.followed = True
        if log_who:
            self._engine.append_log(log_who, f"{'重新跟随' if was_hold else '开始跟随'} (过渡约 2 s, 请保持站稳)")
        self._schedule_transition_wake(duration_s)

    def enter_restoring(self, log_who: str | None) -> None:
        teleop_st = self._engine.state.teleop
        teleop_st.phase = "restoring"
        duration_s = self._engine.teleop.transition_ms / 1000.0
        teleop_st.transition_until_mono = time.monotonic() + duration_s
        if log_who:
            self._engine.append_log(log_who, f"复原 — 正在回到站姿 ({RESTORE_NOTE})")
        self._schedule_restore_complete(duration_s)

    def _schedule_transition_wake(self, delay_s: float) -> None:
        teleop_st = self._engine.state.teleop
        if teleop_st.transition_timer is not None and not teleop_st.transition_timer.done():
            teleop_st.transition_timer.cancel()

        async def _wake() -> None:
            await asyncio.sleep(max(0.01, delay_s))
            self._engine.notify_change()

        teleop_st.transition_timer = asyncio.create_task(_wake())

    def _schedule_restore_complete(self, delay_s: float) -> None:
        teleop_st = self._engine.state.teleop
        if teleop_st.transition_timer is not None and not teleop_st.transition_timer.done():
            teleop_st.transition_timer.cancel()

        async def _finish() -> None:
            await asyncio.sleep(max(0.01, delay_s))
            if teleop_st.phase == "restoring":
                teleop_st.phase = "standby"
                teleop_st.restore_required = False
                self._engine.append_log("系统", "目标已回站姿", "ok")
                self.check_readiness_transition()
                self._engine.sync_alerts()
                self._engine.notify_change()

        teleop_st.transition_timer = asyncio.create_task(_finish())

    def _schedule_start_timeout(self) -> None:
        self._cancel_start_timeout()
        rec = self._engine.state.recording
        segment = rec.seg

        async def _timeout() -> None:
            await asyncio.sleep(self._engine.config.record_start_timeout_s)
            if segment is not None and rec.seg is segment and not rec.was_recording and not rec.result_unknown:
                rec.result_unknown = True
                self._engine.append_log(
                    "系统",
                    "开录请求超过 45 秒无结果, 结果未知: 请穿戴者保持站稳, 不要重试开录; 请点击「刷新状态」确认板端状态, 或直接复原.",
                    "warn",
                )
                self._engine.notify_change()

        rec.start_timeout_timer = asyncio.create_task(_timeout())

    def _cancel_start_timeout(self) -> None:
        rec = self._engine.state.recording
        if rec.start_timeout_timer is not None and not rec.start_timeout_timer.done():
            rec.start_timeout_timer.cancel()
        rec.start_timeout_timer = None

    def shutdown_timers(self) -> None:
        st = self._engine.state
        timers = (
            st.teleop.transition_timer,
            st.recording.start_timeout_timer,
            st.teleop.hw_gate_task,
            st.teleop.hw_restore_task,
        )
        for timer in timers:
            if timer is not None and not timer.done():
                timer.cancel()

    # ── Single-segment & orphan commands ──────────────────────────────────

    async def cmd_follow(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        with self._engine.pending_command("follow"):
            res = await self._engine.teleop.send_command("follow")
        if not res.ok:
            raise WorkflowError(
                res.code or "FOLLOW_FAILED", "遥操作控制", res.message,
                "请检查输入设备数据流后重试.", status_code=409,
            )
        self.enter_following(who)
        return {"mode": "follow"}

    async def cmd_restore(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        with self._engine.pending_command("restore"):
            res = await self._engine.teleop.send_command("restore")
        if not res.ok:
            raise WorkflowError(
                res.code or "RESTORE_FAILED", "遥操作控制", res.message,
                "请检查遥操进程状态.", status_code=409,
            )
        self.enter_restoring(who)
        return {"mode": "stand"}

    async def cmd_record_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        rec = st.recording
        with self._engine.pending_command("record_start", notify_on_enter=False):
            seq = self.next_segment_seq()
            segment = ActiveSegment(
                seq=seq,
                trial=(seq == 1 and not st.batch.batch.get("trial")),
                request_id="",
                run_id=self._engine.teleop.run_id,
                origin="page",
                followed=(st.teleop.phase == "following"),
                started_at_hms=clock_hms(),
            )
            rec.seg = segment
            rec.was_recording = False
            self.persist_active_segment()
            self._schedule_start_timeout()
            self._engine.notify_change()

            res = await self._engine.teleop.send_command("record_start")
            if not res.ok:
                if res.code != "TIMEOUT" and rec.seg is segment and not segment.request_id:
                    rec.seg = None
                    rec.result_unknown = False
                    self._cancel_start_timeout()
                    self.persist_active_segment()
                    self.reconcile_start_status()
                next_step = (
                    "请等待板端状态确认, 结果未知时刷新状态."
                    if res.code == "TIMEOUT"
                    else "请检查机器人录制服务后重试."
                )
                raise WorkflowError(
                    res.code or "RECORD_START_FAILED", "录制", res.message, next_step, status_code=409
                )
            self._engine.append_log(who, f"发起开始录制 (第 {seq} 段)")
            if st.teleop.phase == "standby":
                self._engine.append_log("系统", "尚未跟随, 当前录到的是站姿静止数据, 请尽快开始跟随", "warn")
            if isinstance(self._engine.robot, MockRobotLinkService) and segment.request_id:
                asyncio.create_task(self._engine.robot.simulate_start_recording(
                    segment.request_id, task=st.batch.batch.get("task") or "teleop",
                ))
        return {"request_id": segment.request_id or None, "seq": seq}

    async def cmd_stop_save(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        with self._engine.pending_command("stop_save"):
            res = await self._engine.teleop.send_command("record_stop")
            if not res.ok:
                raise WorkflowError(
                    res.code or "RECORD_STOP_FAILED", "录制", res.message,
                    "请确认录制状态后重试.", status_code=409,
                )
            self._engine.append_log(who, "停止并保存")
            if self._engine.state.teleop.phase not in ("standby", "restoring"):
                self._engine.append_log("系统", "正在等待保存结果; 停止录制不会停止跟随, 无需等待保存结果, 可直接复原")
            if isinstance(self._engine.robot, MockRobotLinkService):
                asyncio.create_task(self._engine.robot.simulate_stop_recording())
        return {"stopped": True}

    async def cmd_wrap_up(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        self._engine.append_log(who, "一键收尾 (停止并保存 → 复原)")
        stop_err: str | None = None
        restore_err: str | None = None
        with self._engine.pending_command("wrap_up", notify_on_enter=False):
            try:
                await self.cmd_stop_save({}, "系统 (一键收尾)")
            except WorkflowError as exc:
                stop_err = exc.detail.problem
            if st.teleop.phase not in ("standby", "restoring") and "restore" not in st.activity.pending_cmds:
                try:
                    await self.cmd_restore({}, "系统 (一键收尾)")
                except WorkflowError as exc:
                    restore_err = exc.detail.problem
        if stop_err or restore_err:
            problems = []
            if stop_err:
                problems.append(f"停止并保存失败: {stop_err}")
            if restore_err:
                problems.append(f"复原失败: {restore_err}")
            self._engine.append_log("系统", f"一键收尾: {'；'.join(problems)}", "error")
        return {"stop_error": stop_err, "restore_error": restore_err}

    def lost_segment(self, fact: RecordingStatusFact) -> ActiveSegment | None:
        """The active segment whose result is unknown while a fresh board idle does not report it.

        The board recorder keeps a single status, so a fresh idle that does not match the segment means
        its result will never arrive (recorder restarted, or the app died before the save was reported).
        """
        rec = self._engine.state.recording
        seg = rec.seg
        if (
            rec.result_unknown
            and seg is not None
            and fact.state == "idle"
            and fact.probe_available
            and fact.received_mono is not None
            and fact.received_mono >= seg.started_mono
            and rec.matching_segment(fact) is None
        ):
            return seg
        return None

    def segment_reached_board(self, seg: ActiveSegment) -> bool:
        """Whether the board ever confirmed this segment, so dropping it discards a real recording."""
        return self._engine.state.recording.was_recording or bool(seg.session_id)

    async def cmd_refresh_status(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        rec = self._engine.state.recording
        fact = self._engine.robot.current_status()
        # Evaluated before re-applying the fact so it agrees with the confirmation guard.
        lost = self.lost_segment(fact)
        self.on_robot_status(fact)
        if lost is not None and rec.seg is lost and rec.result_unknown:
            self._drop_lost_segment(lost, who)
        return {"recording_state": fact.state}

    def _drop_lost_segment(self, seg: ActiveSegment, who: str) -> None:
        rec = self._engine.state.recording
        reached = self.segment_reached_board(seg)
        rec.result_unknown = False
        rec.seg = None
        teleop_st = self._engine.state.teleop
        teleop_st.restore_required = teleop_st.phase != "standby"
        rec.was_recording = False
        self._cancel_start_timeout()
        self.persist_active_segment()
        if seg.session_id:
            self._engine.store.append_segment_event(
                seg.session_id, "result_lost", {"by": who, "request_id": seg.request_id, "seq": seg.seq}
            )
        self.reconcile_start_status()
        if reached:
            self._engine.append_log(
                who,
                f"已放弃本段 {seg.session_id or seg.request_id}: 板端已空闲且未返回保存结果. "
                "板端若留有这段录制, 请到数据页核对.",
                "warn",
            )
        else:
            self._engine.append_log("系统", "刷新状态: 板端当前待录制, 未确认到本次录制", "info")

    async def cmd_mark(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        rec = self._engine.state.recording
        assert rec.seg is not None
        tag = str(args.get("tag") or "").strip()
        if not tag:
            raise WorkflowError("INVALID_TAG", "标记异常", "异常标签不能为空.")
        off = bool(args.get("off"))
        existing = [m for m in rec.seg.marks if m["tag"] == tag]
        if off:
            if existing:
                rec.seg.marks = [m for m in rec.seg.marks if m["tag"] != tag]
                self.persist_active_segment()
                self._engine.append_log(who, f"取消标记: {tag} (录制内 {format_mmss(existing[0]['elapsed_s'])})")
            return {"tag": tag, "off": True}
        if existing:
            return {"tag": tag, "at": format_mmss(existing[0]["elapsed_s"])}
        elapsed_s = rec.current_elapsed_s()
        rec.seg.marks.append({
            "tag": tag,
            "elapsed_s": elapsed_s,
            "note": str(args.get("note") or ""),
            "wall_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        self.persist_active_segment()
        self._engine.append_log(who, f"标记异常: {tag} (录制内 {format_mmss(elapsed_s)})", "warn")
        return {"tag": tag, "at": format_mmss(elapsed_s)}

    async def cmd_orphan_stop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        rec = self._engine.state.recording
        assert rec.orphan is not None
        sid = rec.orphan.session_id
        request_id = rec.fact.request_id
        with self._engine.pending_command("orphan_stop"):
            ok, msg = await self._engine.robot.takeover_stop(sid, request_id)
        if not ok:
            self._engine.append_log("系统", f"接管停止 {sid} 失败: {msg}", "error")
            raise WorkflowError(
                "TAKEOVER_FAILED", "孤立录制", msg, "请在板端停止后点击刷新状态.", status_code=500
            )
        self._engine.store.append_segment_event(sid, "takeover", {"by": who})
        self._engine.append_log(who, f"接管并停止录制 {sid}", "ok")
        return {"session_id": sid, "stopped": True}

    async def cmd_orphan_refresh(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        fact = self._engine.robot.current_status()
        self.on_robot_status(fact)
        if fact.state in ("idle", "error"):
            self._engine.state.recording.orphan = None
            self._engine.append_log("系统", "刷新状态: 板端已无进行中的录制", "ok")
            return {"cleared": True}
        self._engine.append_log("系统", f"刷新状态: 板端仍处于 {fact.state}", "warn")
        return {"cleared": False, "state": fact.state}
