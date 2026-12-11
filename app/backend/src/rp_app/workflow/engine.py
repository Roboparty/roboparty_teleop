"""B6 Capture orchestration engine: batches, segments, beats, guards, review, calibration, wizard."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import time
from typing import Any, Callable
import uuid

from ..config import AppConfig, DEFAULT_MARK_TAGS, DEFAULT_ROBOT_SESSIONS, RESTORE_NOTE
from ..contracts import (
    ActivityLogEntryView,
    AppSnapshot,
    BatchMetaView,
    BatchView,
    BeatStepView,
    BeatsView,
    BoardServiceLastResult,
    BoardServiceView,
    BoardSessionView,
    CalibrationView,
    CaptureStateView,
    ConfirmPrompt,
    DiskAlertBannerView,
    DiskSummaryView,
    ErrorDetail,
    FlowButtonView,
    KeyHint,
    MarkEntryView,
    MoreGuardView,
    MoreMenuView,
    OldBatchNoticeView,
    OperatorView,
    PicoServiceView,
    PrecheckView,
    PreviewView,
    PublishSwitchView,
    ReviewErrorView,
    ReviewView,
    SegmentActiveView,
    StatusPillView,
    StatusbarView,
    TaskOptionView,
    TelemetryChannelView,
    WizardStep1View,
    WizardSummaryView,
    WizardView,
)
from ..readiness.service import CHANNEL_LABELS, DEVICE_LABELS, ReadinessFacts, ReadinessService
from ..robotlink.board_services import BoardServiceOutcome, BoardSessionFact, validate_password
from ..robotlink.control import CONTROL_BY_ID, RobotControlOutcome
from ..robotlink.service import BaseRobotLinkService, MockRobotLinkService, RecordingStatusFact
from ..store.database import AppStore
from ..teleop.pico_service import BasePicoPcServiceManager, MockPicoPcServiceManager, PicoPcServiceManager, PicoServiceFact
from ..teleop.preview import BaseStandbyPreviewService
from ..teleop.service import BaseTeleopService, MockTeleopService


KEYS: dict[str, dict[str, str]] = {
    "record_start": {"keyboard": "B", "dj06": "右滑", "xbox": "B", "pico": "右 B"},
    "follow": {"keyboard": "A", "dj06": "实体 A", "xbox": "A", "pico": "右 A"},
    "restore": {"keyboard": "X", "dj06": "实体 B 短按", "xbox": "X", "pico": "左 X"},
    "stop_save": {"keyboard": "S", "dj06": "左滑", "xbox": "Y", "pico": "左 Y"},
}
AUX_LABELS = {"dj06": "DJ06", "xbox": "Xbox", "pico": "PICO 手柄"}
SOURCE_LABELS = {
    "keyboard": "操作员 (键盘)",
    "dj06": "穿戴者 (DJ06)",
    "gamepad": "穿戴者 (Xbox)",
    "pico": "穿戴者 (PICO)",
}


def _mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _clock_hms() -> str:
    return time.strftime("%H:%M:%S")


def _default_batch_name() -> str:
    now = datetime.now()
    slot = "上午" if now.hour < 12 else "下午" if now.hour < 18 else "晚上"
    return f"{now.strftime('%Y%m%d')}-{slot}"


def _trial_task_name() -> str:
    return "trial_" + time.strftime("%H%M%S")


class WorkflowError(Exception):
    def __init__(
        self,
        code: str,
        obj: str,
        problem: str,
        next_step: str = "",
        *,
        status_code: int = 400,
    ) -> None:
        super().__init__(problem)
        self.status_code = status_code
        self.detail = ErrorDetail(code=code, object=obj, problem=problem, next_step=next_step)


class ConfirmRequiredError(Exception):
    def __init__(self, prompt: ConfirmPrompt) -> None:
        super().__init__(prompt.text)
        self.prompt = prompt


@dataclass
class _ConfirmRecord:
    cmd: str
    scope_key: str
    expires_mono: float
    fingerprint: tuple[Any, ...]


@dataclass
class _ActiveSegment:
    seq: int
    trial: bool
    request_id: str
    run_id: str | None = None
    session_id: str = ""
    origin: str = "page"
    followed: bool = False
    started_at_hms: str = ""
    started_mono: float = field(default_factory=time.monotonic)
    marks: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _PendingReview:
    seq: int
    trial: bool
    session_id: str
    duration_s: float
    result: str
    counts_final: bool
    missing_topics: list[str]
    marks: list[dict[str, Any]]
    opened: bool = False


@dataclass
class _CalibrationState:
    stage: int = 1  # 1 ready | 2 countdown | 3 collecting | 4 waiting | 5 done/failed
    ready: bool = False
    countdown: int | None = None
    pose: str = "V-Pose"
    progress: int = 0
    failed: str | None = None


@dataclass
class _OrphanRecording:
    session_id: str
    takeover: bool


class CaptureWorkflowEngine:
    """Domain orchestrator for capture readiness, batches, single-segment flow, review, and wizard."""

    def __init__(
        self,
        *,
        config: AppConfig,
        store: AppStore,
        readiness: ReadinessService,
        teleop: BaseTeleopService,
        robot: BaseRobotLinkService,
        on_change: Callable[[], None],
        get_rev: Callable[[], int],
        pico_service: BasePicoPcServiceManager | None = None,
        standby_preview: BaseStandbyPreviewService | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.readiness = readiness
        self.teleop = teleop
        self.robot = robot
        self.standby_preview = standby_preview
        self.pico_service: BasePicoPcServiceManager = pico_service or (
            MockPicoPcServiceManager(config.pico_service_dir)
            if config.mock_mode
            else PicoPcServiceManager(
                config.pico_service_dir, config.data_dir / "logs",
                robot_host=config.robot.host, preferred_ip=config.pico_pc_server_ip,
            )
        )
        self._on_change = on_change
        self._get_rev = get_rev

        self._wearers: list[str] = list(store.get_setting("wearers", list(config.default_wearers)))
        self._last_wearer: str = str(store.get_setting("last_wearer", self._wearers[0] if self._wearers else "操作员"))
        self._shortcuts_enabled: bool = bool(store.get_setting("shortcuts_enabled", True))
        self._robot_mode: str | None = store.get_setting("robot_mode", None)
        self._robot_controls_inflight: dict[object, str] = {}
        self._robot_control_last: RobotControlOutcome | None = None
        self._board_service_busy_action: str | None = None
        self._board_service_last: BoardServiceOutcome | None = None
        self._pico_service_busy_action: str | None = None

        self._teleop_phase: str = "standby"  # standby | following | restoring | hold
        self._transition_until_mono: float = 0.0
        self._transition_timer: asyncio.Task[None] | None = None
        self._start_timeout_timer: asyncio.Task[None] | None = None

        self._rec_fact = RecordingStatusFact()
        self._was_recording = False
        self._last_finished_session_id = ""
        self._orphan: _OrphanRecording | None = None

        self._batch: dict[str, Any] = self._load_or_create_batch()
        self._old_batch: dict[str, Any] | None = self._load_old_batch()
        self._batch_applying: str | None = None
        self._seg = self._load_active_segment()
        self._result_unknown = self._seg is not None
        self._early_finish: RecordingStatusFact | None = None
        self._review = self._load_pending_review()
        self._calib: _CalibrationState | None = None
        self._wizard: dict[str, Any] | None = self.store.get_wizard(self._batch["id"]) if self._batch else None

        self._pending_cmds: set[str] = set()
        self._confirm_tokens: dict[str, _ConfirmRecord] = {}
        self._disk_low = False
        self._disk_checked_once = False
        self._prev_ready = False
        self._prev_link_ok = False
        self._log_seq = 0
        self._log: list[ActivityLogEntryView] = []
        self._active_alerts: set[str] = set()
        self._input_fault_channel: str | None = None
        self._last_teleop_task: str | None = None
        self._desired_hw_unlocked: bool = False
        self._hw_gate_task: asyncio.Task[None] | None = None
        self._hw_restore_task: asyncio.Task[None] | None = None

    # -- lifecycle & restoration ------------------------------------------------

    def _load_active_segment(self) -> _ActiveSegment | None:
        saved = self.store.get_setting("active_segment", None)
        if not isinstance(saved, dict) or saved.get("batch_id") != self._batch["id"]:
            return None
        segment = _ActiveSegment(**saved["segment"])
        if segment.session_id and self.store.has_segment(segment.session_id):
            # The segment row may have committed before its marks during finalization.
            if any(s["session_id"] == segment.session_id and s["status"] == "pending_accept"
                   for s in self._batch["segments"]):
                self.store.replace_segment_marks(segment.session_id, segment.marks)
            self.store.set_setting("active_segment", None)
            return None
        segment.started_mono = time.monotonic()
        return segment

    def _persist_active_segment(self) -> None:
        saved = {"batch_id": self._batch["id"], "segment": asdict(self._seg)} if self._seg else None
        self.store.set_setting("active_segment", saved)

    def _load_pending_review(self) -> _PendingReview | None:
        for segment in self._batch.get("segments", []):
            if segment["status"] == "pending_accept":
                marks = self.store.list_segment_marks(segment["session_id"])
                return _PendingReview(
                    seq=segment["seq"],
                    trial=segment["trial"],
                    session_id=segment["session_id"],
                    duration_s=segment["duration_s"],
                    result=segment["result"],
                    counts_final=segment["counts_final"],
                    missing_topics=segment["missing_topics"],
                    marks=marks,
                )
        return None

    def _load_or_create_batch(self) -> dict[str, Any]:
        active = self.store.get_active_batch()
        if active is not None:
            return active
        batch = {
            "id": f"b_{uuid.uuid4().hex[:8]}",
            "name": _default_batch_name(),
            "task_id": None,
            "task": None,
            "trial": False,
            "device": None,
            "target": None,
            "wearer": self._last_wearer,
            "meta": {},
            "state": "draft",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ended_at": None,
            "segments": [],
        }
        self.store.save_batch(batch)
        return batch

    def _load_old_batch(self) -> dict[str, Any] | None:
        closed = self.store.get_latest_closed_batch()
        if closed is None:
            return None
        saved = sum(1 for s in closed.get("segments", []) if s.get("result") == "saved")
        if saved <= 0:
            return None
        return {"name": closed["name"], "pending": saved}

    def shutdown_timers(self) -> None:
        for timer in (self._transition_timer, self._start_timeout_timer, self._hw_gate_task, self._hw_restore_task):
            if timer is not None and not timer.done():
                timer.cancel()

    # -- logging & deduplicated alerts ------------------------------------------

    def append_log(self, who: str, text: str, level: str = "info") -> None:
        if self._log and self._log[0].who == who and self._log[0].text == text and self._log[0].level == level:
            return
        self._log_seq += 1
        self._log.insert(
            0,
            ActivityLogEntryView(
                id=self._log_seq,
                time=_clock_hms(),
                who=who,
                text=text,
                level=level,  # type: ignore[arg-type]
            ),
        )
        del self._log[30:]

    def _sync_alerts(self) -> None:
        alerts: list[tuple[str, str, str]] = []
        if self._orphan is not None:
            key = "orphan-takeover" if self._orphan.takeover else "orphan-board"
            msg = (
                f"进行中的录制: 发现一段进行中的录制 {self._orphan.session_id}, 不是本页发起的. "
                + (
                    "采集操作受阻时, 可按弹窗提示停止并保存."
                    if self._orphan.takeover
                    else "页面无法接管. 请在板端停止并确认保存结果, 再按弹窗提示刷新状态."
                )
            )
            alerts.append((key, "error", msg))
        if self._rec_fact.state == "unknown" and self._was_recording:
            alerts.append(
                (
                    "rec-unknown",
                    "warn",
                    "录制状态: 超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制. 检查机器人网线与连接, 恢复后读取状态再决定, 不要重启采集.",
                )
            )
        bs = self._build_board_service_view()
        link_ok = (
            self._board_service_busy_action not in ("start", "stop")
            and self._rec_fact.probe_available
            and self._rec_fact.state in ("idle", "recording", "saving", "starting")
        )
        if not link_ok and not bs.busy and not self._was_recording:
            if bs.state == "stopped":
                alerts.append(
                    (
                        "board-stopped",
                        "warn",
                        "板端服务: SSH 已连通, 板端服务尚未启动. 点击「启动板端服务」一键拉起 (也兼容板端手动启动).",
                    )
                )
            elif bs.state == "partial":
                missing = [s.name for s in bs.sessions if not s.alive]
                missing_desc = f" (缺少: {', '.join(missing)})" if missing else ""
                alerts.append(
                    (
                        "board-partial",
                        "warn",
                        f"板端服务: 检测到部分残留 screen 会话{missing_desc}, 录制服务未就绪. 请先停止板端服务再重新启动.",
                    )
                )
            elif bs.state == "running" or (not bs.checked_at and not bs.message and self._rec_fact.probe_error):
                detail = self._rec_fact.probe_error or self._rec_fact.error
                board_context = "板端会话正在运行, 但" if bs.state == "running" else ""
                diagnostic = f" {detail}" if detail else ""
                alerts.append(
                    (
                        "recording-probe-error" if detail else "recording-probe-unavailable",
                        "warn",
                        f"录制状态: {board_context}未收到有效录制状态.{diagnostic} "
                        "请检查本机 ROS 2 环境与录制服务, 再点击「重新检查」.",
                    )
                )
            elif bs.state == "unknown" and (bs.checked_at or bs.message):
                detail = bs.message or self._rec_fact.probe_error or self._rec_fact.error or "未连接到机器人."
                alerts.append(
                    (
                        "board-unknown",
                        "error",
                        f"板端服务: {detail} 请检查网线与供电后点击「重新检查」.",
                    )
                )
        if self.teleop.device == "pico":
            ps = self._build_pico_service_view()
            if not ps.busy and ps.state in ("stopped", "failed", "not_installed"):
                is_err = ps.state in ("failed", "not_installed")
                log_hint = f" 日志: {ps.log_path}." if is_err and ps.log_path and ps.log_path not in (ps.message or "") else ""
                nxt = "请先安装 XRoboToolkit PC Service 后重新检查." if ps.state == "not_installed" else "点击「启动 PC Service」或排查后重新检查."
                alerts.append(
                    (
                        f"pico-{ps.state}",
                        "error" if is_err else "warn",
                        f"PICO PC Service: {ps.message or 'PC Service 未运行.'}{log_hint} {nxt}",
                    )
                )
            elif self.teleop.status == "running" and ps.state == "running" and self._input_fault_channel is None:
                bad_pico = [
                    CHANNEL_LABELS[ch]
                    for ch in ("body", "left", "right")
                    if self.teleop.facts.effective_lane_health(ch) not in ("live", "idle")
                ]
                if bad_pico:
                    alerts.append(
                        (
                            "pico-lanes",
                            "warn",
                            f"PICO {', '.join(bad_pico)}: 无有效数据. 请在头显内核对 PC Server 地址, 完成校准并开启 Send.",
                        )
                    )
        if self._input_fault_channel is not None and self.teleop.device:
            dev_name = DEVICE_LABELS.get(self.teleop.device, self.teleop.device)
            ch_name = CHANNEL_LABELS.get(self._input_fault_channel, self._input_fault_channel)
            nxt = (
                "检查设备连接. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾."
                if self._is_recording_like()
                else "检查设备连接. 恢复后点击「重新跟随」, 长时间不恢复则复原."
            )
            alerts.append(
                (
                    f"input-{self._input_fault_channel}",
                    "error",
                    f"{dev_name} {ch_name}: 输入已中断. {nxt}",
                )
            )
        if self.teleop.status == "running" and not self.teleop.facts.publish:
            alerts.append(("publish-off", "warn", "发布许可: 已关闭, 目标不会发给机器人. 预览, 计时, 录制照常. 需要机器人跟随时打开发布许可."))
        if self.teleop.facts.aux_dj06 == "disconnected":
            nxt = (
                "如有进行中的录制, 先用页面停止并保存, 再重连设备."
                if self._is_recording_like()
                else "重连设备后重启遥操."
            )
            alerts.append(("dj06-lost", "warn", f"DJ06: 连接断开. 页面按钮和键盘快捷键仍可用. {nxt}"))
        if self._disk_low:
            disk = self._disk_summary()
            segs_txt = f"约可再录 {disk.segs} 段" if disk.segs is not None else "请核对磁盘空间"
            alerts.append(("disk-low", "warn", f"磁盘空间: 剩余空间偏低 ({segs_txt}). 空间不足会导致保存不完整. 先去数据页回传并清理, 再继续采集."))
        if self.store.write_degraded:
            alerts.append(("db-degraded", "warn", "记录单存储: 本地数据库暂不可写, 已转入缓冲队列, 不阻塞录制. 请检查磁盘权限与剩余空间."))

        now_keys = {k for k, _, _ in alerts}
        for key, level, text in reversed(alerts):
            if key not in self._active_alerts:
                self.append_log("系统", text, level)
        self._active_alerts = now_keys

    # -- inbound events from B3 & B4 --------------------------------------------

    def on_teleop_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "teleop_status":
            status = data.get("status")
            if status == "running":
                self._input_fault_channel = None
                self.append_log("系统", f"{DEVICE_LABELS.get(self.teleop.device or '', '遥操')} 已启动并就绪", "ok")
            elif status == "failed":
                self._teleop_phase = "standby"
                self.readiness.invalidate("robotReady", "previewOk")
                if self.teleop.device == "pico":
                    self.readiness.invalidate("calibrated")
                self.append_log("系统", str(data.get("error") or "遥操进程异常退出"), "error")
            elif status == "stopped":
                self._teleop_phase = "standby"
                if self.teleop.run_id:
                    self.store.record_run_end(self.teleop.run_id)
            if status in ("failed", "stopped") and self._seg is not None:
                self.on_robot_status(self.robot.current_status())
        elif kind == "teleop_state":
            ch = data.get("channel")
            if ch in ("body", "left", "right"):
                eff = self.teleop.facts.effective_lane_health(ch)
                if eff not in ("live", "idle"):
                    if self._teleop_phase == "following":
                        self._input_fault_channel = ch
                        self._teleop_phase = "hold"
                    elif self.teleop.facts.lane_seen_live.get(ch, False):
                        self._input_fault_channel = ch
                    else:
                        self._input_fault_channel = self._first_fault_channel()
                else:
                    self._input_fault_channel = self._first_fault_channel()
        elif kind == "teleop_control":
            source = str(data.get("source") or "keyboard")
            action = str(data.get("action") or "")
            ok = bool(data.get("ok"))
            who = SOURCE_LABELS.get(source, f"设备 ({source})")
            if ok:
                if action == "A" and data.get("mode") == "follow":
                    if (
                        source != "keyboard"
                        and self._teleop_phase == "standby"
                        and not self._hardware_controls_should_be_unlocked()
                    ):
                        self.append_log(who, "准备清单未通过或批次未开始, 已忽略跟随按键", "warn")
                        self._schedule_guard_restore()
                    else:
                        self._enter_following(who if source != "keyboard" else None)
                elif action == "X" and data.get("mode") == "stand":
                    if self._teleop_phase != "standby":
                        self._enter_restoring(who if source != "keyboard" else None)
                elif action == "RECORD_START" and (request_id := str(data.get("request_id") or "")):
                    if source == "keyboard" and self._seg and self._seg.origin == "page" and not self._seg.request_id:
                        self._seg.request_id = request_id
                        self._persist_active_segment()
                        self._reconcile_start_status()
                    elif (source != "keyboard" and self._seg is None and self._review is None
                          and self._batch["state"] == "open" and not self._trial_done()):
                        seq = self._next_segment_seq()
                        self._seg = _ActiveSegment(
                            seq=seq,
                            trial=(seq == 1 and not self._batch["trial"]),
                            request_id=request_id,
                            run_id=self.teleop.run_id,
                            origin=f"device:{source}",
                            followed=(self._teleop_phase == "following"),
                            started_at_hms=_clock_hms(),
                        )
                        self._persist_active_segment()
                        self._schedule_start_timeout()
                        self._reconcile_start_status()
                        self.append_log(who, "开始录制")
                elif action == "RECORD_STOP" and source != "keyboard":
                    self.append_log(who, "停止并保存")
            elif source != "keyboard" and "hardware controls locked" in str(data.get("result") or ""):
                self.append_log(who, "准备清单未通过或当前阶段不可操作, 已忽略手柄按键", "warn")
        elif kind == "teleop_pn_calib":
            self._handle_calib_event(data)
        elif kind == "teleop_aux":
            if data.get("device") == "dj06" and data.get("state") == "disconnected":
                self.append_log("系统", "DJ06 蓝牙连接断开", "warn")

        self._check_readiness_transition()
        self._sync_alerts()
        self._on_change()

    def _handle_calib_event(self, data: dict[str, Any]) -> None:
        phase = data.get("phase")
        if self._calib is None:
            if phase in ("countdown", "collecting", "waiting"):
                self._calib = _CalibrationState(stage=2, ready=True)
            else:
                return
        if phase == "countdown":
            self._calib.stage = 2
            self._calib.pose = str(data.get("pose") or self._calib.pose or "V-Pose")
            self._calib.countdown = data.get("countdown")
        elif phase == "collecting":
            self._calib.stage = 3
            self._calib.pose = str(data.get("pose") or "B-Pose")
            self._calib.countdown = None
            self._calib.progress = int(data.get("progress") or 0)
        elif phase == "waiting":
            self._calib.stage = 4
            self._calib.progress = 100
        elif phase == "done":
            self._calib.stage = 5
            self._calib.failed = None
            self.readiness.set_ack("calibrated", True, batch_id=self._batch["id"])
            self.readiness.invalidate("previewOk")
            self.append_log("系统", "PN-Link 标定完成, 请核对预览", "ok")
        elif phase == "failed":
            self._calib.stage = 5
            self._calib.failed = str(data.get("error") or "标定失败")
            self.readiness.invalidate("calibrated", "previewOk")
            self.append_log("系统", f"标定失败: {self._calib.failed}", "error")

    def on_robot_status(self, fact: RecordingStatusFact) -> None:
        prev_link_ok = self._prev_link_ok
        link_ok = fact.probe_available and fact.state != "unknown"
        if not prev_link_ok and link_ok and self._prev_link_ok is False and self.readiness.is_checked("robotReady"):
            # Invalidate robotReady across reconnects (5.7 / design.md 5.1).
            self.readiness.invalidate("robotReady")
            self.append_log("系统", "机器人链路已重连, 请重新确认机器人已就绪", "warn")
        self._prev_link_ok = link_ok

        self._rec_fact = fact

        # Detect orphan recording (active on robot, not owned by this workflow's active segment).
        if fact.state in ("starting", "recording", "saving"):
            segment = self._matching_segment(fact)
            if segment is not None:
                if fact.state in ("recording", "saving"):
                    self._was_recording = True
                    self._cancel_start_timeout()
                    self._result_unknown = False
                if fact.session_id and not segment.session_id:
                    segment.session_id = fact.session_id
                    segment.started_at_hms = segment.started_at_hms or _clock_hms()
                    segment.started_mono = time.monotonic()
                    self._persist_active_segment()
                    self.append_log("系统", f"开始录制 · {fact.session_id}", "ok")
            if segment is not None and self._segment_has_live_owner(segment):
                self._orphan = None
            else:
                sid = fact.session_id or fact.request_id or "unknown"
                self._orphan = _OrphanRecording(session_id=sid, takeover=bool(fact.session_id and self.robot.takeover_supported))
        elif fact.state in ("idle", "error"):
            self._orphan = None
            if fact.result in ("saved", "incomplete") and fact.session_id:
                if self._seg is not None and not self._seg.request_id and "record_start" in self._pending_cmds:
                    self._early_finish = fact
                else:
                    self._handle_recording_finished(fact)
            elif self._matching_segment(fact) is not None:
                self._was_recording = False
                self._cancel_start_timeout()
                self._result_unknown = False
                self._seg = None
                self._persist_active_segment()
                self.append_log("系统", fact.error or "录制已结束, 板端未返回保存结果.", "warn")
            elif self._seg is not None and self._was_recording:
                self._result_unknown = True
        elif self._seg is not None and not self._segment_has_live_owner(self._seg):
            self._result_unknown = True

        self._check_readiness_transition()
        self._sync_alerts()
        self._on_change()

    def _matching_segment(self, fact: RecordingStatusFact) -> _ActiveSegment | None:
        seg = self._seg
        if seg and seg.request_id and seg.request_id == fact.request_id:
            if not seg.session_id or not fact.session_id or seg.session_id == fact.session_id:
                return seg
        return None

    def _segment_has_live_owner(self, segment: _ActiveSegment) -> bool:
        return bool(segment.run_id and self.teleop.status == "running" and segment.run_id == self.teleop.run_id)

    def _reconcile_start_status(self) -> None:
        early_finish, self._early_finish = self._early_finish, None
        if early_finish is not None:
            self._handle_recording_finished(early_finish)
        if self._matching_segment(self._rec_fact) is not None:
            self.on_robot_status(self._rec_fact)

    def _handle_recording_finished(self, fact: RecordingStatusFact) -> None:
        if fact.session_id == self._last_finished_session_id or self.store.has_segment(fact.session_id):
            return
        seg = self._matching_segment(fact)
        if seg is None:
            if self._seg is not None and self._was_recording:
                self._result_unknown = True
            self._handle_external_recording_finished(fact)
            return
        self._last_finished_session_id = fact.session_id
        self._was_recording = False
        self._cancel_start_timeout()
        self._result_unknown = False
        self.readiness.touch_activity()

        seg.session_id = fact.session_id
        self._persist_active_segment()
        seg_doc = {
            "session_id": fact.session_id,
            "request_id": seg.request_id,
            "batch_id": self._batch["id"],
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
        self.store.save_segment(seg_doc, insert_only=True)
        if seg.marks:
            self.store.replace_segment_marks(fact.session_id, seg.marks)
        self.store.append_segment_event(fact.session_id, "recording_finished", {"result": fact.result, "missing": fact.missing_topics})
        self._seg = None
        self._persist_active_segment()

        self._review = _PendingReview(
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
        issue = self._save_issue(fact.result, fact.missing_topics)
        if issue is not None:
            self.append_log("系统", f"{issue.title}: {issue.reason} {issue.advice}", "error")
        else:
            self.append_log("系统", f"录制已保存 · {fact.session_id} ({_mmss(fact.elapsed_seconds)})", "ok")
        if self._teleop_phase in ("following", "hold"):
            self.append_log("系统", "本段已保存, 机器人仍在跟随, 建议先复原再进入验收 (下一段从站姿开始)", "warn")
        elif self._teleop_phase == "restoring":
            self.append_log("系统", "本段已保存, 机器人正在复原中…")

        # Post-save disk check (all batches including trial, design.md #磁盘空间告警).
        asyncio.create_task(self._run_disk_check_async())

    def _handle_external_recording_finished(self, fact: RecordingStatusFact) -> None:
        self._last_finished_session_id = fact.session_id
        self.store.save_segment({
            "session_id": fact.session_id, "request_id": fact.request_id,
            "batch_id": self._batch["id"],
            "seq": 0, "trial": False, "origin": "external", "result": fact.result,
            "counts_final": fact.counts_final, "missing_topics": list(fact.missing_topics),
            "duration_s": fact.elapsed_seconds, "status": "deferred",
        }, insert_only=True)
        self.store.append_segment_event(fact.session_id, "external_saved", {"result": fact.result})
        self._batch["segments"] = self.store.list_batch_segments(self._batch["id"])
        self.append_log("系统", f"录制 {fact.session_id} 已保存, 请在数据页补记", "ok")

    async def _run_disk_check_async(self) -> None:
        await self.robot.refresh_disk()
        self._evaluate_disk_low()
        self._sync_alerts()
        self._on_change()

    def _evaluate_disk_low(self) -> None:
        self._disk_checked_once = True
        disk = self._disk_summary()
        if disk.segs is None:
            self._disk_low = False
            return
        plan = self._batch.get("target")
        done = self._batch_done(self._batch)
        remaining = max(0, int(plan) - done) if plan else 0
        self._disk_low = disk.segs < 3 or (remaining > 0 and disk.segs < remaining)

    def _first_fault_channel(self) -> str | None:
        for ch in ("body", "left", "right"):
            eff = self.teleop.facts.effective_lane_health(ch)
            if eff not in ("live", "idle") and (
                self._teleop_phase in ("following", "hold")
                or self.teleop.facts.lane_seen_live.get(ch, False)
            ):
                return ch
        return None

    def _hardware_controls_should_be_unlocked(self, *, all_pass: bool | None = None) -> bool:
        if self.teleop.status != "running":
            return False
        if self._batch["state"] != "open":
            return False
        if self._batch_applying is not None:
            return False
        if self._wizard is not None or self._calib is not None:
            return False
        if self._review is not None or self._trial_done():
            return False
        if self._orphan is not None or self._result_unknown:
            return False
        if all_pass is None:
            all_pass = self.readiness.all_pass(self._readiness_facts())
        return all_pass

    def _sync_hardware_gate(self, *, all_pass: bool | None = None) -> None:
        desired = self._hardware_controls_should_be_unlocked(all_pass=all_pass)
        self._desired_hw_unlocked = desired
        if self.teleop.status != "running":
            return
        if self.teleop.facts.hardware_controls_unlocked == desired:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._hw_gate_task is None or self._hw_gate_task.done():
            self._hw_gate_task = loop.create_task(self._apply_hardware_gate())

    async def _apply_hardware_gate(self) -> None:
        while (
            self.teleop.status == "running"
            and self.teleop.facts.hardware_controls_unlocked != self._desired_hw_unlocked
        ):
            target = self._desired_hw_unlocked
            res = await self.teleop.set_hardware_controls(target)
            if not res.ok:
                break

    def _schedule_guard_restore(self) -> None:
        if self.teleop.status != "running":
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._hw_restore_task is None or self._hw_restore_task.done():
            self._hw_restore_task = loop.create_task(self._run_guard_restore())

    async def _run_guard_restore(self) -> None:
        if self.teleop.status == "running" and self.teleop.facts.mode != "stand":
            await self.teleop.send_command("restore")

    def _check_readiness_transition(self) -> None:
        now_ready = self.readiness.all_pass(self._readiness_facts())
        if not self._prev_ready and now_ready:
            self._evaluate_disk_low()
        self._prev_ready = now_ready
        self._sync_hardware_gate(all_pass=now_ready)

    # -- timing helpers ---------------------------------------------------------

    def _in_transition(self) -> bool:
        return self._teleop_phase == "following" and time.monotonic() < self._transition_until_mono

    def _enter_following(self, log_who: str | None) -> None:
        was_hold = self._teleop_phase == "hold"
        self._teleop_phase = "following"
        margin_ms = 300 if not self.config.mock_mode else 40
        duration_s = (self.teleop.transition_ms + margin_ms) / 1000.0
        self._transition_until_mono = time.monotonic() + duration_s
        if self._seg is not None:
            self._seg.followed = True
        if log_who:
            self.append_log(log_who, f"{'重新跟随' if was_hold else '开始跟随'} (过渡约 2 s, 请保持站稳)")
        self._schedule_transition_wake(duration_s)

    def _enter_restoring(self, log_who: str | None) -> None:
        self._teleop_phase = "restoring"
        duration_s = self.teleop.transition_ms / 1000.0
        self._transition_until_mono = time.monotonic() + duration_s
        if log_who:
            self.append_log(log_who, f"复原 — 正在回到站姿 ({RESTORE_NOTE})")
        self._schedule_restore_complete(duration_s)

    def _schedule_transition_wake(self, delay_s: float) -> None:
        if self._transition_timer is not None and not self._transition_timer.done():
            self._transition_timer.cancel()

        async def _wake() -> None:
            await asyncio.sleep(max(0.01, delay_s))
            self._on_change()

        self._transition_timer = asyncio.create_task(_wake())

    def _schedule_restore_complete(self, delay_s: float) -> None:
        if self._transition_timer is not None and not self._transition_timer.done():
            self._transition_timer.cancel()

        async def _finish() -> None:
            await asyncio.sleep(max(0.01, delay_s))
            if self._teleop_phase == "restoring":
                self._teleop_phase = "standby"
                self.append_log("系统", "目标已回站姿", "ok")
                self._check_readiness_transition()
                self._sync_alerts()
                self._on_change()

        self._transition_timer = asyncio.create_task(_finish())

    def _schedule_start_timeout(self) -> None:
        self._cancel_start_timeout()
        segment = self._seg

        async def _timeout() -> None:
            await asyncio.sleep(self.config.record_start_timeout_s)
            if segment is not None and self._seg is segment and not self._was_recording and not self._result_unknown:
                self._result_unknown = True
                self.append_log(
                    "系统",
                    "开录请求超过 45 秒无结果, 结果未知: 请穿戴者保持站稳, 不要重试开录; 请点击「刷新状态」确认板端状态, 或直接复原.",
                    "warn",
                )
                self._on_change()

        self._start_timeout_timer = asyncio.create_task(_timeout())

    def _cancel_start_timeout(self) -> None:
        if self._start_timeout_timer is not None and not self._start_timeout_timer.done():
            self._start_timeout_timer.cancel()
        self._start_timeout_timer = None

    # -- confirm token helper ---------------------------------------------------

    def _issue_confirm(
        self,
        *,
        cmd: str,
        scope_key: str,
        code: str,
        title: str,
        text: str,
        confirm_label: str,
        resolve_cmd: str | None = None,
    ) -> ConfirmPrompt:
        now = time.monotonic()
        # Prune expired tokens.
        for tok, rec in list(self._confirm_tokens.items()):
            if rec.expires_mono <= now:
                self._confirm_tokens.pop(tok, None)
        token = uuid.uuid4().hex
        rev = self._get_rev()
        fingerprint = self._confirmation_fingerprint(cmd, scope_key)
        self._confirm_tokens[token] = _ConfirmRecord(
            cmd=resolve_cmd or cmd,
            scope_key=scope_key,
            expires_mono=now + 60.0,
            fingerprint=fingerprint,
        )
        return ConfirmPrompt(
            code=code,
            title=title,
            text=text,
            confirm_label=confirm_label,
            token=token,
            rev=rev,
            resolve_cmd=resolve_cmd,
        )

    def _consume_confirm(self, token: str | None, cmd: str, scope_key: str) -> bool:
        if not token:
            return False
        rec = self._confirm_tokens.pop(token, None)
        if rec is None:
            raise WorkflowError("INVALID_CONFIRM_TOKEN", "确认令牌", "确认令牌无效或已过期.", "请重新发起操作并确认.", status_code=409)
        if time.monotonic() > rec.expires_mono:
            raise WorkflowError("EXPIRED_CONFIRM_TOKEN", "确认令牌", "确认已超过 60 秒有效期.", "请重新发起操作并确认.", status_code=409)
        if rec.cmd != cmd:
            raise WorkflowError("MISMATCH_CONFIRM_TOKEN", "确认令牌", "确认令牌与当前操作不匹配.", "请重新发起操作.", status_code=409)
        if rec.scope_key != scope_key or rec.fingerprint != self._confirmation_fingerprint(cmd, scope_key):
            raise WorkflowError("STALE_CONFIRM_TOKEN", "确认令牌", "确认期间系统状态已变化.", "请核对最新状态后重新操作.", status_code=409)
        return True

    def _confirmation_fingerprint(self, cmd: str, scope_key: str) -> tuple[Any, ...]:
        if scope_key.startswith("orphan:"):
            return (self._rec_fact.session_id, self._rec_fact.request_id)
        if cmd == "robot_control":
            return (self._robot_mode, self._rec_fact.state, self._rec_fact.session_id)
        if cmd == "board_services_stop":
            sessions = self.robot.board_sessions
            return (self.teleop.status, self.robot.current_status().state, tuple(sorted(sessions.sessions.items())))
        return (
            self._batch["id"], self._batch["name"], self._batch.get("task_id"),
            self.teleop.run_id, self._teleop_phase, self.teleop.facts.publish,
            self._rec_fact.state, self._rec_fact.session_id,
            self._input_fault_channel,
        )

    # -- guards -----------------------------------------------------------------

    def _next_segment_seq(self) -> int:
        last_seq = max((s["seq"] for s in self._batch["segments"] if s.get("origin") != "external"), default=0)
        return max(last_seq, self._seg.seq if self._seg else 0) + 1

    def _is_recording_like(self) -> bool:
        return self._seg is not None and self._segment_has_live_owner(self._seg) and self._orphan is None and (
            (self._rec_fact.state == "recording" and self._matching_segment(self._rec_fact) is not None)
            or (self._rec_fact.state == "unknown" and self._was_recording)
        )

    def _trial_done(self) -> bool:
        return bool(self._batch.get("trial") and any(
            segment.get("origin") != "external" for segment in self._batch["segments"]
        ))

    def _orphan_confirm_prompt(self, cmd: str, action_label: str) -> ConfirmPrompt:
        assert self._orphan is not None
        o = self._orphan
        head = f"板端有一段进行中的录制 {o.session_id}, 需先处理才能{action_label}."
        if o.takeover:
            return self._issue_confirm(
                cmd=cmd,
                scope_key=f"orphan:{o.session_id}",
                code="ORPHAN_RECORDING",
                title="板端已有进行中的录制",
                text=f"{head} 这段录制请到数据页补记. 保存完成后, 请再次点击「{action_label}」.",
                confirm_label="停止并保存这段录制",
                resolve_cmd="orphan_stop",
            )
        return self._issue_confirm(
            cmd=cmd,
            scope_key=f"orphan:{o.session_id}",
            code="ORPHAN_RECORDING",
            title="板端已有进行中的录制",
            text=f"{head} 页面无法接管. 请在板端停止并确认保存结果, 刷新状态后再点击「{action_label}」.",
            confirm_label="已在板端处理, 刷新状态",
            resolve_cmd="orphan_refresh",
        )

    @property
    def _robot_control_busy_action(self) -> str | None:
        return next(reversed(self._robot_controls_inflight.values()), None)

    def _board_stop_safety_guard(self, sessions: BoardSessionFact) -> tuple[str, str] | None:
        if self._robot_controls_inflight:
            return ("BUSY", "板端控制操作正在进行, 请等待完成")
        if self.teleop.active or self._pending_cmds.intersection({"select_device", "exit_teleop"}) or self._batch_applying:
            return ("TELEOP_RUNNING", "请先退出本机遥操, 再停止板端服务")

        recording = self.robot.current_status()
        active_states = ("starting", "recording", "saving")
        if (recording.state in active_states or self._rec_fact.state in active_states
                or self._seg is not None or self._orphan is not None or "record_start" in self._pending_cmds):
            return ("RECORDING_ACTIVE", "录制或保存期间不可停止板端服务, 请先停止并保存录制")
        if recording.probe_available and recording.state == "idle":
            return None
        # With the standard deployment, SSH can identify leftovers after capture has
        # exited. A custom list can omit the actual capture session, so require ROS idle.
        if (sessions.ssh_ok is True and sessions.sessions_known
                and set(sessions.sessions) == set(DEFAULT_ROBOT_SESSIONS)
                and sessions.sessions["capture_session"] is False):
            return None
        return ("RECORD_UNKNOWN", "无法确认板端录制已空闲, 请恢复录制状态探针或在板端核对")

    def _assert_board_stop_safe(self, sessions: BoardSessionFact) -> None:
        hard = self._board_stop_safety_guard(sessions)
        if hard is not None:
            code, reason = hard
            raise WorkflowError(code, "停止板端服务", reason, status_code=409)

    def _check_hard_guard(self, cmd: str, args: dict[str, Any] | None = None) -> tuple[str, str] | None:
        """Return (code, reason) if command is hard-blocked, else None."""
        args = args or {}
        r = self._rec_fact.state
        if cmd in self._pending_cmds:
            return ("BUSY", "处理中, 请等待结果")

        if self._board_service_busy_action == "stop" and cmd in (
            "select_device", "batch_start", "publish_toggle", "follow", "record_start",
        ):
            return ("BUSY", "正在停止板端服务, 请等待结果")

        if cmd == "record_start":
            if self._review is not None:
                return ("PENDING_ACCEPT", "请先确认上一段")
            if self._orphan is not None and self._rec_fact.state in ("starting", "recording", "saving"):
                return None  # Offer the session-scoped resolver without allowing a new start.
            if self._result_unknown:
                return ("RESULT_UNKNOWN", "开录结果未知, 只能刷新状态")
            if self._seg is not None:
                return ("BUSY", "已有开录请求尚未完成确认")
            if r == "unknown":
                return ("RECORD_UNKNOWN", "无法读取录制状态, 请检查机器人连接")
            if self._orphan is None:
                if r == "starting":
                    return ("BUSY", "正在开始录制")
                if r == "recording":
                    return ("RECORDING_ACTIVE", "正在录制中")
                if r == "saving":
                    return ("RECORDING_ACTIVE", "正在保存, 请等待最终结果")
            fail = next((c for c in self.readiness.evaluate(self._readiness_facts()) if not c.pass_), None)
            if fail is not None:
                return ("NOT_READY", f"尚未就绪: {fail.name}未通过")
            if self._batch["state"] != "open":
                return ("BATCH_NOT_OPEN", "请先开始本批次")
            if self._batch_applying:
                return ("BUSY", self._batch_applying)
            if self._trial_done():
                return ("TRIAL_DONE", "体验批次只含一段, 请结束体验")
            if self._orphan is not None:
                return None  # Reach resolve prompt in execute_command.
            if self._teleop_phase == "restoring":
                return ("IN_TRANSITION", "正在复原, 请等待过渡结束")
            if self._in_transition():
                return ("RECORD_IN_TRANSITION", "跟随过渡中, 请保持站稳, 过渡结束后再开始录制")
            return None

        if cmd == "follow":
            if self._orphan is not None:
                return ("ORPHAN_RECORDING", "请先处理板端进行中的录制")
            if self._result_unknown:
                return ("RESULT_UNKNOWN", "请先刷新板端录制状态")
            if self.teleop.status != "running":
                return ("NO_FRESH_INPUT", "尚未连接输入设备")
            if self._input_fault_channel is not None:
                return ("NO_FRESH_INPUT", f"{CHANNEL_LABELS[self._input_fault_channel]}输入已超时, 无法开始跟随")
            if self._teleop_phase == "following":
                return ("ALREADY_FOLLOWING", "已在跟随")
            if self._teleop_phase == "restoring":
                return ("IN_TRANSITION", "正在复原, 请等待过渡结束")
            if r == "saving":
                return ("RECORDING_ACTIVE", "正在保存, 请等待最终结果")
            if self._teleop_phase == "standby" and not self._is_recording_like() and r != "starting":
                if self._review is not None:
                    return ("PENDING_ACCEPT", "请先确认上一段")
                if r == "unknown":
                    return ("RECORD_UNKNOWN", "无法读取录制状态, 请检查机器人连接")
                fail = next((c for c in self.readiness.evaluate(self._readiness_facts()) if not c.pass_), None)
                if fail is not None:
                    return ("NOT_READY", f"尚未就绪: {fail.name}未通过")
                if self._batch["state"] != "open":
                    return ("BATCH_NOT_OPEN", "请先开始本批次")
                if self._batch_applying:
                    return ("BUSY", self._batch_applying)
                if self._trial_done():
                    return ("TRIAL_DONE", "体验批次只含一段, 请结束体验")
            return None

        if cmd == "restore":
            if self._teleop_phase == "restoring":
                return ("BUSY", "正在复原")
            if self._teleop_phase == "standby":
                return ("ALREADY_STANDBY", "目标已在站姿")
            return None

        if cmd == "stop_save":
            if "wrap_up" in self._pending_cmds:
                return ("BUSY", "正在一键收尾")
            if self._orphan is not None and r in ("starting", "recording"):
                return None
            if r == "starting":
                return ("BUSY", "正在开始录制, 请等待确认")
            if r == "saving":
                return ("BUSY", "正在保存, 请等待最终结果")
            if not self._is_recording_like():
                return ("NOT_RECORDING", "当前没有进行中的录制")
            return None

        if cmd == "wrap_up":
            if any(action in self._pending_cmds for action in ("stop_save", "restore")):
                return ("BUSY", "正在停止录制或复原")
            if self._orphan is not None:
                return ("ORPHAN_RECORDING", "请先单独确认并停止板端录制")
            if r == "saving":
                return ("BUSY", "正在保存, 请等待最终结果")
            if not self._is_recording_like():
                return ("NOT_RECORDING", "当前没有进行中的录制")
            return None

        if cmd == "mark":
            if not self._is_recording_like() or self._seg is None:
                return ("NOT_RECORDING", "仅在录制中可标记")
            return None

        if cmd == "refresh_status" and "record_start" in self._pending_cmds:
            return ("BUSY", "正在下发开录请求")

        if cmd in ("calib_open", "recalibrate", "change_wearer"):
            if r not in ("idle", "error") or self._seg is not None:
                return ("RECORDING_ACTIVE", "录制期间不可执行, 请先停止并保存")
            if self._review is not None:
                return ("PENDING_ACCEPT", "请先确认上一段")
            if cmd == "change_wearer":
                if self._teleop_phase != "standby":
                    return ("NOT_STANDBY", "目标仍在跟随, 请先复原")
                if self._orphan is not None:
                    return ("ORPHAN_RECORDING", f"板端有一段进行中的录制 {self._orphan.session_id}, 处理后才能更换穿戴者")
            else:
                if not self.teleop.device:
                    return ("NO_DEVICE", "请先选择输入设备")
            return None

        if cmd in ("accept", "defer", "redo"):
            if self._review is None:
                return ("NO_REVIEW", "没有待验收的段")
            if any(k in self._pending_cmds for k in ("accept", "defer", "redo")):
                return ("BUSY", "处理中, 请等待结果")
            return None

        if cmd in ("task_select", "trial_select", "trial_cancel"):
            if self._batch["state"] != "draft":
                msg = (
                    "体验已开始, 不可再选择任务. 结束体验后在新批次中选择"
                    if self._batch.get("trial")
                    else "本批次已绑定任务, 不可更换"
                )
                return ("BATCH_LOCKED", msg)
            if self._batch_applying:
                return ("BUSY", self._batch_applying)
            return None

        if cmd == "batch_start":
            if self._batch["state"] != "draft":
                return ("BATCH_ALREADY_OPEN", "本批次已开始")
            if self._batch_applying:
                return ("BUSY", self._batch_applying)
            if "select_device" in self._pending_cmds or (
                self.teleop.device == "pico" and self._pico_service_busy_action is not None
            ):
                return ("BUSY", "正在连接输入设备或检查 PC Service, 请等待结果")
            if self._seg is not None:
                return ("BUSY", "请先确认当前录制结果")
            if self._wizard is not None:
                return ("WIZARD_OPEN", "结束批次向导已打开, 请先关闭向导")
            if not self._batch.get("task_id") and not self._batch.get("trial"):
                return ("NO_TASK", "请先在任务栏为本批次选择任务")
            return None

        if cmd == "select_device":
            if self._batch_applying or "exit_teleop" in self._pending_cmds:
                return ("BUSY", "正在开始批次或退出遥操, 请等待结果")
            if args.get("device") == "pico" and self._pico_service_busy_action is not None:
                return ("BUSY", "PC Service 操作正在进行, 请等待完成")
            if self._seg is not None and self._orphan is None:
                return ("BUSY", "已有开录请求尚未完成确认")
            if self._orphan is not None:
                if self._review is not None or self._teleop_phase != "standby":
                    return ("RECORDING_ACTIVE", "仅在待录制且目标处于站姿时可更换设备")
                return None
            if r != "idle" or self._review is not None or self._teleop_phase != "standby":
                return ("RECORDING_ACTIVE", "仅在待录制且目标处于站姿时可更换设备")
            return None

        if cmd == "select_robot_mode":
            if r != "idle" or self._review is not None or self._robot_control_busy_action is not None:
                return ("BUSY", "仅在待录制且无板端操作时可更换使能方式")
            return None

        if cmd == "wizard_open":
            if self._batch_applying:
                return ("BUSY", self._batch_applying)
            return None

        if cmd == "wizard_close":
            if "exit_teleop" in self._pending_cmds:
                return ("BUSY", "正在退出遥操, 请等待结果")
            if self._board_service_busy_action == "stop":
                return ("BUSY", "正在停止板端服务, 请等待结果")
            return None

        if cmd == "exit_teleop" and (self._batch_applying or "select_device" in self._pending_cmds):
            return ("BUSY", "正在开始批次或连接输入设备, 请等待结果")

        if cmd == "board_services_check":
            if self._board_service_busy_action is not None:
                return ("BUSY", "板端服务操作正在进行, 请等待完成")
            return None

        if cmd == "board_services_start":
            if self._board_service_busy_action is not None:
                return ("BUSY", "板端服务操作正在进行, 请等待完成")
            if self._robot_control_busy_action is not None:
                return ("BUSY", "板端使能操作正在进行, 请等待完成")
            if self._is_recording_like() or r in ("starting", "saving") or self._seg is not None or self._orphan is not None:
                return ("RECORDING_ACTIVE", "录制或保存期间不可启动板端服务")
            if self._rec_fact.probe_available and r != "unknown":
                return ("ALREADY_RUNNING", "已连接到板端录制服务, 无需重复启动")
            bs = self.robot.board_sessions
            if bs.state == "running":
                return ("SESSIONS_EXIST", "4 个板端 screen 会话已在运行, 拒绝重复启动")
            if bs.state == "partial":
                return ("SESSIONS_EXIST", "检测到残留板端 screen 会话, 拒绝重复启动; 请先停止板端服务")
            if bs.state == "unknown":
                return ("BOARD_UNKNOWN", "板端 SSH/screen 状态未知, 请先点击重新检查")
            return None

        if cmd == "board_services_stop":
            if self._board_service_busy_action is not None:
                return ("BUSY", "板端服务操作正在进行, 请等待完成")
            recording = self.robot.current_status()
            probe_connected = recording.probe_available and recording.state != "unknown"
            bs = self.robot.board_sessions
            if bs.state == "stopped" and not probe_connected:
                return ("ALREADY_STOPPED", "当前未发现运行中的板端会话")
            if bs.state == "unknown" and not probe_connected:
                return ("BOARD_UNKNOWN", "板端 SSH/screen 状态未知, 请先点击重新检查")
            return self._board_stop_safety_guard(bs)

        if cmd in ("pico_service_check", "pico_service_start"):
            if self._pico_service_busy_action is not None or self._batch_applying:
                return ("BUSY", "PC Service 操作正在进行, 请等待完成")
            return None

        if cmd == "orphan_stop":
            if self._orphan is None:
                return ("NO_ORPHAN", "板端已无进行中的录制")
            if not self._orphan.takeover:
                return ("TAKEOVER_UNSUPPORTED", "页面无法接管这段录制, 请在板端处理")
            if r not in ("starting", "recording"):
                return ("RECORD_UNKNOWN", "未能确认板端仍处于可停止的录制状态")
            return None

        return None

    # -- command execution ------------------------------------------------------

    async def execute_command(
        self,
        cmd: str,
        args: dict[str, Any] | None = None,
        *,
        confirm_token: str | None = None,
        who: str | None = None,
    ) -> dict[str, Any]:
        args = dict(args or {})
        actor = who or "操作员 (页面)"

        hard = self._check_hard_guard(cmd, args)
        if hard is not None:
            code, reason = hard
            raise WorkflowError(code, "采集控制", reason, "请先满足前置条件后重试.", status_code=409)

        # Resolve-blocking checks (orphan recording) & soft-limit confirmation checks.
        if cmd == "record_start":
            if self._orphan is not None:
                raise ConfirmRequiredError(self._orphan_confirm_prompt(cmd, "开录"))
            if self._teleop_phase != "following":
                if not self._consume_confirm(confirm_token, cmd, "record_before_follow"):
                    raise ConfirmRequiredError(
                        self._issue_confirm(
                            cmd=cmd,
                            scope_key="record_before_follow",
                            code="RECORD_BEFORE_FOLLOW",
                            title="尚未跟随",
                            text="尚未跟随, 开录后到开始跟随之间录到的是站姿静止数据. 仍要开始录制?",
                            confirm_label="仍要开始录制",
                        )
                    )

        elif cmd == "follow":
            if not self.teleop.facts.publish:
                if not self._consume_confirm(confirm_token, cmd, "publish_off"):
                    raise ConfirmRequiredError(
                        self._issue_confirm(
                            cmd=cmd,
                            scope_key="publish_off",
                            code="PUBLISH_OFF",
                            title="发布许可已关闭",
                            text="发布许可已关闭, 目标不会发给机器人. 仍要跟随?",
                            confirm_label="仍要跟随",
                        )
                    )

        elif cmd == "select_device" and self._orphan is not None:
            raise ConfirmRequiredError(self._orphan_confirm_prompt(cmd, "选择输入设备"))

        elif cmd == "batch_start":
            restart = self._batch.get("task") != self._last_teleop_task
            wearer_changed = bool(args.get("wearer") and args["wearer"] != self._last_wearer)
            if self._orphan is not None and (restart or wearer_changed):
                label = "开始体验" if self._batch.get("trial") else "开始本批次"
                raise ConfirmRequiredError(self._orphan_confirm_prompt(cmd, label))

        elif cmd == "stop_save" and self._orphan is not None:
            raise ConfirmRequiredError(self._orphan_confirm_prompt(cmd, "继续"))

        elif cmd == "orphan_stop":
            assert self._orphan is not None
            if not self._consume_confirm(confirm_token, cmd, f"orphan:{self._orphan.session_id}"):
                raise ConfirmRequiredError(self._orphan_confirm_prompt(cmd, "继续"))

        elif cmd == "board_services_stop":
            if not self._consume_confirm(confirm_token, cmd, "board_services_stop"):
                raise ConfirmRequiredError(
                    self._issue_confirm(
                        cmd=cmd,
                        scope_key="board_services_stop",
                        code="BOARD_SERVICES_STOP",
                        title="停止板端服务",
                        text="将通过 SSH 在板端执行 ./tools/stop_rp1_teleop.sh, 关闭 WBC 推理, 手柄, 灵巧手与采集会话. 请先确认机器人已物理支撑并失能; 软件操作不等于急停.",
                        confirm_label="确认停止板端服务",
                    )
                )

        elif cmd == "robot_control":
            action_id = str(args.get("action") or "")
            spec = CONTROL_BY_ID.get(action_id)
            if spec is None:
                raise WorkflowError("UNKNOWN_ACTION", "板端控制", f"未知板端动作: {action_id}", status_code=400)
            if spec.group == "normal":
                if self._board_service_busy_action in ("start", "stop"):
                    raise WorkflowError("BUSY", "板端控制", "板端服务正在启停, 请等待结果.", status_code=409)
                if not self._rec_fact.probe_available or self._rec_fact.state == "unknown":
                    raise WorkflowError("ROBOT_OFFLINE", "机器人链路", "未连接到机器人, 无法下发板端控制.", "请先检查机器人连接.", status_code=409)
                if any(CONTROL_BY_ID[action].group == "normal" for action in self._robot_controls_inflight.values()):
                    raise WorkflowError("BUSY", "板端控制", "上一个板端操作尚未完成.", "请等待完成后重试.", status_code=409)
                if self._rec_fact.state != "idle" or self._review is not None or self._seg is not None:
                    raise WorkflowError("RECORDING_ACTIVE", "板端控制", "录制或待验收期间不可执行此板端动作.", "请先完成当前录制和段验收.", status_code=409)
            if spec.requires_confirm and not self._consume_confirm(confirm_token, cmd, f"robot_control:{spec.id}"):
                raise ConfirmRequiredError(
                    self._issue_confirm(
                        cmd=cmd,
                        scope_key=f"robot_control:{spec.id}",
                        code=f"ROBOT_{spec.id.upper()}",
                        title=spec.confirm_title,
                        text=spec.confirm_text,
                        confirm_label=spec.confirm_label,
                    )
                )

        # Dispatch command.
        handler = getattr(self, f"_cmd_{cmd}", None)
        if handler is None:
            raise WorkflowError("UNKNOWN_COMMAND", "命令", f"未知命令: {cmd}", status_code=404)
        self.readiness.touch_activity()
        result = await handler(args, actor)
        self._check_readiness_transition()
        self._sync_alerts()
        self._on_change()
        return result

    # -- individual commands ----------------------------------------------------

    async def _cmd_board_services_check(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        wizard = self._wizard
        self._board_service_busy_action = "check"
        self._on_change()
        try:
            fact = await self.robot.check_board_services()
            await self.robot.refresh_disk()
        finally:
            self._board_service_busy_action = None
        outcome = BoardServiceOutcome(
            action="check",
            label="检查板端会话",
            status="succeeded" if fact.ssh_ok and fact.sessions_known else "failed",
            message=fact.message,
            updated_at=fact.checked_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            log_path=fact.log_path,
            sessions=dict(fact.sessions),
        )
        self._board_service_last = outcome
        if (
            wizard is not None
            and wizard is self._wizard
            and wizard.get("exited")
            and not wizard.get("board_closed")
            and outcome.status == "succeeded"
            and fact.state == "stopped"
        ):
            wizard["board_closed"] = True
            self.store.save_wizard(self._batch["id"], wizard)
        level = "ok" if outcome.status == "succeeded" else "warn"
        log_msg = fact.message
        if fact.log_path and fact.log_path not in log_msg:
            log_msg = f"{log_msg}; 日志: {fact.log_path}"
        self.append_log(who, f"检查板端会话: {log_msg}", level)
        return {"action": "check", "state": fact.state, "ssh_ok": fact.ssh_ok, "message": fact.message}

    async def _cmd_board_services_start(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        ego_raw = args.get("ego", False)
        if not isinstance(ego_raw, bool):
            raise WorkflowError("INVALID_EGO", "启动板端服务", "ego 参数必须为布尔值.")
        raw_pw = args.get("password")
        password: str | None = None
        if raw_pw is not None and raw_pw != "":
            try:
                password = validate_password(raw_pw)
            except ValueError as exc:
                raise WorkflowError("INVALID_PASSWORD", "启动板端服务", str(exc)) from exc
        if not self.config.mock_mode and password is None and args.get("require_password"):
            raise WorkflowError("PASSWORD_REQUIRED", "启动板端服务", "请输入机器人 SSH 用户密码以完成 sudo 验证.")

        self._board_service_busy_action = "start"
        self.readiness.invalidate("robotReady")
        target = f"{self.config.robot.user}@{self.config.robot.host}"
        script_args = "--capture --ego" if ego_raw else "--capture"
        self.append_log(
            who,
            f"启动板端服务 ({'带 EGO 相机' if ego_raw else '不含 EGO 相机'}): "
            f"将通过 SSH 在 {target} 执行 ./tools/start_rp1_teleop.sh {script_args}, "
            f"拉起 WBC 推理, 手柄, 灵巧手与录制采集服务; 启动可能需要数分钟. "
            f"推理的实时隔离程序需要 sudo 验证, 密码仅用于本次启动, 不保存, 不写入日志.",
        )
        self._on_change()
        try:
            outcome = await self.robot.start_board_services(ego=ego_raw, password=password)
        finally:
            self._board_service_busy_action = None
            self._on_change()
        self._board_service_last = outcome
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        log_msg = outcome.message
        if outcome.log_path and outcome.log_path not in log_msg:
            log_msg = f"{log_msg}; 日志: {outcome.log_path}"
        self.append_log("系统", f"{outcome.label}: {log_msg}", level)
        self._on_change()
        if outcome.status == "succeeded":
            try:
                await self.robot.refresh_disk()
            except Exception:
                pass
        return {
            "action": "start",
            "status": outcome.status,
            "message": outcome.message,
            "log_path": outcome.log_path,
            "ego": ego_raw,
        }

    async def _cmd_board_services_stop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self.readiness.invalidate("robotReady")
        self._board_service_busy_action = "stop"
        self.append_log(who, "停止板端服务")
        self._on_change()
        try:
            outcome = await self.robot.stop_board_services(before_stop=self._assert_board_stop_safe)
        finally:
            self._board_service_busy_action = None
            self._on_change()
        self._board_service_last = outcome
        if self._wizard is not None and self._wizard.get("exited") and outcome.status == "succeeded":
            self._wizard["board_closed"] = True
            self.store.save_wizard(self._batch["id"], self._wizard)
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        log_msg = outcome.message
        if outcome.log_path and outcome.log_path not in log_msg:
            log_msg = f"{log_msg}; 日志: {outcome.log_path}"
        self.append_log("系统", f"{outcome.label}: {log_msg}", level)
        return {
            "action": "stop",
            "status": outcome.status,
            "message": outcome.message,
            "log_path": outcome.log_path,
        }

    async def _cmd_select_robot_mode(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        mode = str(args.get("mode") or "")
        if mode not in ("web", "board"):
            raise WorkflowError("INVALID_MODE", "使能方式", "使能方式仅支持 web 或 board.")
        if self._robot_mode == mode:
            return {"mode": mode}
        self._robot_mode = mode
        self.store.set_setting("robot_mode", mode)
        self.readiness.invalidate("robotReady")
        self.append_log(who, f"选择使能方式: {'网页使能' if mode == 'web' else '板端人工使能'}")
        return {"mode": mode}

    async def _cmd_robot_control(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        action_id = str(args["action"])
        spec = CONTROL_BY_ID[action_id]
        if spec.group != "normal":
            # Stop inference or disable immediately invalidates manual readiness confirmation.
            self.readiness.invalidate("robotReady")
        operation = object()
        self._robot_controls_inflight[operation] = action_id
        self.append_log(who, f"下发板端控制: {spec.label}")
        self._on_change()
        try:
            outcome = await self.robot.execute_control(action_id)
        finally:
            self._robot_controls_inflight.pop(operation)
        self._robot_control_last = outcome
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        step_details = "; ".join(f"{s.label}: {s.message}" for s in outcome.steps if s.message)
        log_text = f"{outcome.label} (服务回执, 非实时状态): {outcome.message}"
        if step_details:
            log_text = f"{log_text} [{step_details}]"
        self.append_log("系统", log_text, level)
        if outcome.status != "succeeded" and spec.group == "normal":
            self.readiness.invalidate("robotReady")
        return {"action": outcome.action, "status": outcome.status, "message": outcome.message}

    async def _cmd_set_check(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        field = str(args.get("field") or "")
        value = bool(args.get("value"))
        if field not in ("robotReady", "calibrated", "previewOk"):
            raise WorkflowError("INVALID_FIELD", "确认项", f"不支持的人工确认项: {field}")
        self.readiness.set_ack(field, value, batch_id=self._batch["id"])
        if field == "calibrated" and not value:
            self.readiness.invalidate("previewOk")
        labels = {"robotReady": "机器人已就绪", "calibrated": "头显内已校准", "previewOk": "预览正常"}
        self.append_log(who, f"{'确认' if value else '取消确认'}: {labels[field]}")
        return {"field": field, "value": value}

    async def _cmd_pico_service_check(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._pico_service_busy_action = "check"
        self._on_change()
        try:
            fact = await self.pico_service.check()
        finally:
            self._pico_service_busy_action = None
        level = "ok" if fact.state == "running" else "error" if fact.state in ("failed", "not_installed") else "warn"
        log_msg = fact.message
        if fact.state != "running" and fact.log_path and fact.log_path not in log_msg:
            log_msg = f"{log_msg}; 日志: {fact.log_path}"
        self.append_log(who, f"检查 PICO PC Service: {log_msg}", level)
        return {
            "action": "check",
            "state": fact.state,
            "installed": fact.installed,
            "message": fact.message,
            "pc_server_ips": list(fact.pc_server_ips),
        }

    async def _ensure_pico_service(self, who: str) -> PicoServiceFact:
        self._pico_service_busy_action = "start"
        self._on_change()
        try:
            fact = await self.pico_service.ensure_running()
        except Exception as exc:
            message = f"检查或启动 PC Service 失败: {exc}"
            self.append_log(who, message, "error")
            raise WorkflowError(
                "PICO_SERVICE_FAILED", "PICO PC Service", message,
                "请检查 XRoboToolkit PC Service 安装与状态后点击重试.", status_code=500,
            ) from exc
        finally:
            self._pico_service_busy_action = None
            self._on_change()

        log_msg = fact.message
        if fact.log_path and fact.log_path not in log_msg:
            log_msg = f"{log_msg}; 日志: {fact.log_path}"
        self.append_log(who, f"启动 PICO PC Service: {log_msg}", "ok" if fact.state == "running" else "error")
        return fact

    async def _cmd_pico_service_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        fact = await self._ensure_pico_service(who)
        ok = fact.state == "running"
        message = fact.message
        teleop_retried = False
        if (
            ok
            and self.teleop.device == "pico"
            and self.teleop.status in ("failed", "stopped")
            and self._orphan is None
            and self._wizard is None
            and self._check_hard_guard("select_device", {"device": "pico"}) is None
        ):
            teleop_retried = True
            self._pending_cmds.add("select_device")
            self._on_change()
            try:
                await self._start_teleop_for_device("pico")
            except Exception as exc:
                ok = False
                message = f"PC Service 已运行，重连 PICO 遥操失败: {exc}"
                self.append_log("系统", message, "error")
            finally:
                self._pending_cmds.discard("select_device")
                self._on_change()

        return {
            "action": "start",
            "status": "succeeded" if ok else "failed",
            "state": fact.state,
            "installed": fact.installed,
            "message": message,
            "log_path": fact.log_path,
            "teleop_retried": teleop_retried,
        }

    async def _start_teleop_for_device(self, device: str) -> None:
        task_name = str(self._batch.get("task") or "teleop")
        publish = self.readiness.is_checked("robotReady")
        try:
            overlay = await self.teleop.start(device=device, task=task_name, publish=publish)
        except Exception as exc:
            if device == "pico" and self.teleop.status != "running":
                self.teleop.status = "failed"
                self.teleop.last_error = str(exc)
            raise
        self._last_teleop_task = task_name
        self._batch["device"] = device
        self.store.save_batch(self._batch)
        if self.teleop.run_id:
            self.store.record_run_start(
                self.teleop.run_id,
                device,
                overlay.config_hash if overlay else (self.teleop.config_hash or ""),
                ["--recording", "--hardware-gate", *(["--publish"] if publish else [])],
            )

    async def _cmd_select_device(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        device = str(args.get("device") or "")
        if device not in DEVICE_LABELS:
            raise WorkflowError("INVALID_DEVICE", "输入设备", f"不支持的输入设备: {device}")
        same_active_device = self.teleop.device == device and self.teleop.status in ("starting", "running")
        if same_active_device and device != "pico":
            return {"device": device}

        self._pending_cmds.add("select_device")
        try:
            if not same_active_device:
                had = self.teleop.device is not None
                self.readiness.invalidate("calibrated", "previewOk")
                self.append_log(who, f"选择输入设备 {DEVICE_LABELS[device]}" + (" (需重新标定并核对预览)" if had else ""))
                self._on_change()

            if device == "pico":
                if not same_active_device:
                    if self.teleop.active:
                        await self.teleop.stop(force=True)
                    self.teleop.device = "pico"
                try:
                    await self._require_pico_service(who)
                except WorkflowError as exc:
                    if not same_active_device:
                        self.teleop.status = "failed"
                        self.teleop.last_error = exc.detail.problem
                    raise
                if self._orphan is not None:
                    raise ConfirmRequiredError(self._orphan_confirm_prompt("select_device", "选择输入设备"))

            if not same_active_device:
                await self._start_teleop_for_device(device)
        except (WorkflowError, ConfirmRequiredError):
            raise
        except Exception as exc:
            self.append_log("系统", f"启动 {DEVICE_LABELS[device]} 失败: {exc}", "error")
            raise WorkflowError("TELEOP_START_FAILED", DEVICE_LABELS[device], str(exc), "请检查设备连接与环境配置.", status_code=500) from exc
        finally:
            self._pending_cmds.discard("select_device")
            self._on_change()
        return {"device": device}

    async def _require_pico_service(self, who: str) -> None:
        fact = await self._ensure_pico_service(who)
        if fact.state != "running":
            raise WorkflowError(
                "PICO_SERVICE_FAILED", "PICO PC Service", fact.message,
                "请检查 XRoboToolkit PC Service 安装与状态后点击重试.", status_code=500,
            )

    async def _cmd_publish_toggle(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        if self.teleop.status != "running":
            raise WorkflowError("TELEOP_NOT_RUNNING", "发布许可", "遥操进程未运行, 无法切换发布许可.", "请先连接输入设备.", status_code=409)
        target = bool(args["enabled"]) if "enabled" in args else (not self.teleop.facts.publish)
        self._pending_cmds.add("publish_toggle")
        self._on_change()
        try:
            res = await self.teleop.publish_set(target)
        finally:
            self._pending_cmds.discard("publish_toggle")
        if not res.ok:
            raise WorkflowError(res.code or "COMMAND_FAILED", "发布许可", res.message, "请检查遥操进程状态.", status_code=500)
        self.append_log(who, "打开发布许可" if self.teleop.facts.publish else "关闭发布许可", "info" if self.teleop.facts.publish else "warn")
        return {"enabled": self.teleop.facts.publish}

    async def _cmd_follow(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._pending_cmds.add("follow")
        self._on_change()
        try:
            res = await self.teleop.send_command("follow")
        finally:
            self._pending_cmds.discard("follow")
        if not res.ok:
            raise WorkflowError(res.code or "FOLLOW_FAILED", "遥操作控制", res.message, "请检查输入设备数据流后重试.", status_code=409)
        self._enter_following(who)
        return {"mode": "follow"}

    async def _cmd_restore(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._pending_cmds.add("restore")
        self._on_change()
        try:
            res = await self.teleop.send_command("restore")
        finally:
            self._pending_cmds.discard("restore")
        if not res.ok:
            raise WorkflowError(res.code or "RESTORE_FAILED", "遥操作控制", res.message, "请检查遥操进程状态.", status_code=409)
        self._enter_restoring(who)
        return {"mode": "stand"}

    async def _cmd_record_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._pending_cmds.add("record_start")
        seq = self._next_segment_seq()
        segment = _ActiveSegment(
            seq=seq,
            trial=(seq == 1 and not self._batch.get("trial")),
            request_id="",
            run_id=self.teleop.run_id,
            origin="page",
            followed=(self._teleop_phase == "following"),
            started_at_hms=_clock_hms(),
        )
        self._seg = segment
        self._was_recording = False
        self._persist_active_segment()
        self._schedule_start_timeout()
        self._on_change()
        try:
            res = await self.teleop.send_command("record_start")
            if not res.ok:
                if res.code != "TIMEOUT" and self._seg is segment and not segment.request_id:
                    self._seg = None
                    self._result_unknown = False
                    self._cancel_start_timeout()
                    self._persist_active_segment()
                    self._reconcile_start_status()
                next_step = ("请等待板端状态确认, 结果未知时刷新状态." if res.code == "TIMEOUT"
                             else "请检查机器人录制服务后重试.")
                raise WorkflowError(res.code or "RECORD_START_FAILED", "录制", res.message, next_step, status_code=409)
            self.append_log(who, f"发起开始录制 (第 {seq} 段)")
            if self._teleop_phase == "standby":
                self.append_log("系统", "尚未跟随, 当前录到的是站姿静止数据, 请尽快开始跟随", "warn")
            if isinstance(self.robot, MockRobotLinkService) and segment.request_id:
                asyncio.create_task(self.robot.simulate_start_recording(segment.request_id))
        finally:
            self._pending_cmds.discard("record_start")
        return {"request_id": segment.request_id or None, "seq": seq}

    async def _cmd_stop_save(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._pending_cmds.add("stop_save")
        self._on_change()
        try:
            res = await self.teleop.send_command("record_stop")
            if not res.ok:
                raise WorkflowError(res.code or "RECORD_STOP_FAILED", "录制", res.message, "请确认录制状态后重试.", status_code=409)
            self.append_log(who, "停止并保存")
            if self._teleop_phase not in ("standby", "restoring"):
                self.append_log("系统", "正在等待保存结果; 停止录制不会停止跟随, 无需等待保存结果, 可直接复原")
            if isinstance(self.robot, MockRobotLinkService):
                asyncio.create_task(self.robot.simulate_stop_recording())
        finally:
            self._pending_cmds.discard("stop_save")
        return {"stopped": True}

    async def _cmd_wrap_up(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self.append_log(who, "一键收尾 (停止并保存 → 复原)")
        stop_err: str | None = None
        restore_err: str | None = None
        self._pending_cmds.add("wrap_up")
        try:
            try:
                await self._cmd_stop_save({}, "系统 (一键收尾)")
            except WorkflowError as exc:
                stop_err = exc.detail.problem
            if self._teleop_phase not in ("standby", "restoring") and "restore" not in self._pending_cmds:
                try:
                    await self._cmd_restore({}, "系统 (一键收尾)")
                except WorkflowError as exc:
                    restore_err = exc.detail.problem
        finally:
            self._pending_cmds.discard("wrap_up")
        if stop_err or restore_err:
            problems = []
            if stop_err:
                problems.append(f"停止并保存失败: {stop_err}")
            if restore_err:
                problems.append(f"复原失败: {restore_err}")
            self.append_log("系统", f"一键收尾: {'；'.join(problems)}", "error")
        return {"stop_error": stop_err, "restore_error": restore_err}

    async def _cmd_open_review(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        if self._review is None:
            raise WorkflowError("NO_REVIEW", "段验收", "没有待验收的段.", status_code=409)
        self._review.opened = True
        if self._review.trial:
            self.append_log("系统", "首段试采: 建议先去数据页回传并回放首段, 确认质检无误再继续正式采集")
        if self._teleop_phase == "restoring":
            self.append_log("系统", "机器人正在复原中, 请等待目标回到站姿")
        elif self._teleop_phase in ("following", "hold"):
            self.append_log("系统", f"机器人仍在跟随, 建议复原 (可按 X 或在右上角「更多」菜单复原). {RESTORE_NOTE}", "warn")
        return {"session_id": self._review.session_id}

    async def _cmd_refresh_status(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        fact = self.robot.current_status()
        self.on_robot_status(fact)
        if (self._result_unknown and self._seg is not None and fact.state == "idle"
                and not self._was_recording and not self._seg.session_id
                and fact.received_mono is not None and fact.received_mono >= self._seg.started_mono):
            self._result_unknown = False
            self._seg = None
            self._was_recording = False
            self._cancel_start_timeout()
            self._persist_active_segment()
            self._reconcile_start_status()
            self.append_log("系统", "刷新状态: 板端当前待录制, 未确认到本次录制", "info")
        return {"recording_state": fact.state}

    async def _cmd_mark(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        assert self._seg is not None
        tag = str(args.get("tag") or "").strip()
        if not tag:
            raise WorkflowError("INVALID_TAG", "标记异常", "异常标签不能为空.")
        off = bool(args.get("off"))
        existing = [m for m in self._seg.marks if m["tag"] == tag]
        if off:
            if existing:
                self._seg.marks = [m for m in self._seg.marks if m["tag"] != tag]
                self._persist_active_segment()
                self.append_log(who, f"取消标记: {tag} (录制内 {_mmss(existing[0]['elapsed_s'])})")
            return {"tag": tag, "off": True}
        if existing:
            return {"tag": tag, "at": _mmss(existing[0]["elapsed_s"])}
        elapsed_s = self._current_elapsed_s()
        self._seg.marks.append({
            "tag": tag, "elapsed_s": elapsed_s, "note": str(args.get("note") or ""),
            "wall_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        self._persist_active_segment()
        self.append_log(who, f"标记异常: {tag} (录制内 {_mmss(elapsed_s)})", "warn")
        return {"tag": tag, "at": _mmss(elapsed_s)}

    async def _cmd_calib_open(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        if self.teleop.device == "pico":
            self.readiness.invalidate("calibrated", "previewOk")
            self.append_log(who, "需在头显内重新校准, 并重新核对预览", "warn")
            return {"device": "pico"}
        self._calib = _CalibrationState(stage=1, ready=False, pose="V-Pose")
        if self._teleop_phase != "standby":
            await self._cmd_restore({}, "系统 (标定前)")
        else:
            self.append_log("系统", "标定前确认目标处于复原状态")
        return {"stage": 1}

    async def _cmd_recalibrate(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._cmd_calib_open(args, who)

    async def _cmd_calib_ready(self, args: dict[str, Any], _who: str) -> dict[str, Any]:
        if self._calib is None:
            raise WorkflowError("NO_CALIB", "标定", "当前未打开标定引导.", status_code=409)
        self._calib.ready = bool(args.get("value"))
        return {"ready": self._calib.ready}

    async def _cmd_calib_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        if self._calib is None or not self._calib.ready:
            raise WorkflowError("CALIB_NOT_READY", "标定", "请先勾选确认传感器已固定并站到标定位置.", status_code=409)
        self.readiness.invalidate("calibrated", "previewOk")
        self._calib.stage = 2
        self._calib.failed = None
        self.append_log(who, "开始 PN-Link 标定")
        res = await self.teleop.send_command("pn_calibrate")
        if not res.ok:
            self._calib.stage = 5
            self._calib.failed = res.message
            self.append_log("系统", f"标定启动失败: {res.message}", "error")
            raise WorkflowError("CALIB_FAILED", "标定", res.message, "请重试标定.", status_code=500)
        return {"stage": self._calib.stage}

    async def _cmd_calib_retry(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        self._calib = _CalibrationState(stage=1, ready=False, pose="V-Pose")
        return {"stage": 1}

    async def _cmd_calib_close(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        if self._calib is not None and 1 < self._calib.stage < 5:
            self.append_log(who, "取消标定, 本次标定作废, 需重新标定", "warn")
        self._calib = None
        return {"closed": True}

    async def _cmd_change_wearer(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        wearer = str(args.get("wearer") or "").strip()
        if not wearer:
            raise WorkflowError("INVALID_WEARER", "穿戴者", "穿戴者名称不能为空.")
        if wearer not in self._wearers:
            self._wearers.append(wearer)
            self.store.set_setting("wearers", self._wearers)
        self._last_wearer = wearer
        self.store.set_setting("last_wearer", wearer)
        self._batch["wearer"] = wearer
        self.store.save_batch(self._batch)
        self.readiness.invalidate("calibrated", "previewOk")
        word = "在头显内校准" if self.teleop.device == "pico" else "标定"
        self.append_log(who, f"更换穿戴者为 {wearer}, 需重新{word}并核对预览", "warn")
        return {"wearer": wearer}

    async def _cmd_batch_rename(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()[:40]
        if not name:
            raise WorkflowError("INVALID_NAME", "批次名称", "批次名不能为空.")
        if name != self._batch["name"]:
            self._batch["name"] = name
            self.store.save_batch(self._batch)
            self.append_log(who, f"批次名改为 {name}")
        return {"name": self._batch["name"]}

    async def _cmd_task_select(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        task_id = str(args.get("taskId") or args.get("task_id") or "")
        tasks = {t["id"]: t for t in self.store.list_tasks()}
        task = tasks.get(task_id)
        if task is None:
            raise WorkflowError("TASK_NOT_FOUND", "任务", "该任务不存在或已下线.", status_code=404)
        if task["done"] >= task["target"]:
            raise WorkflowError("TASK_COMPLETED", "任务", f"任务 {task['name']} 已采完.", status_code=409)
        if self._batch.get("task_id") == task_id and not self._batch.get("trial"):
            return {"task_id": task_id}
        self._batch["task_id"] = task["id"]
        self._batch["task"] = task["name"]
        self._batch["trial"] = False
        self._batch["target"] = max(1, task["target"] - task["done"])
        self.store.save_batch(self._batch)
        self.append_log(who, f"为本批次选择任务 {task['name']}")
        return {"task_id": task["id"], "task": task["name"]}

    async def _cmd_trial_select(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        name = _trial_task_name()
        self._batch["task_id"] = None
        self._batch["task"] = name
        self._batch["trial"] = True
        self._batch["target"] = 1
        self.store.save_batch(self._batch)
        self.append_log(who, f"体验一段, 不绑定任务 (任务名 {name})")
        return {"task": name, "trial": True}

    async def _cmd_trial_cancel(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        self._batch["task_id"] = None
        self._batch["task"] = None
        self._batch["trial"] = False
        self._batch["target"] = None
        self.store.save_batch(self._batch)
        self.append_log(who, "取消体验, 请在任务栏为本批次选择任务")
        return {"trial": False}

    async def _cmd_batch_start(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        b = self._batch
        target = b.get("target")
        batch_meta = b["meta"]
        if "target" in args and not b.get("trial"):
            raw = str(args.get("target") or "").strip()
            if raw == "":
                target = None
            elif raw.isdigit():
                val = int(raw)
                target = val if val > 0 else None
            else:
                raise WorkflowError("INVALID_TARGET", "计划段数", "计划段数需为不小于 0 的整数, 留空为不限.")

        meta = args.get("meta")
        if isinstance(meta, dict):
            max_raw = str(meta.get("maxSec", meta.get("max_sec", "")) or "").strip()
            if max_raw and not max_raw.isdigit():
                raise WorkflowError("INVALID_MAX_SEC", "单段上限", "单段上限需为不小于 0 的整数秒, 留空为不限.")
            batch_meta = {
                "instruction": str(meta.get("instruction") or "").strip(),
                "scene": str(meta.get("scene") or "").strip(),
                "hands": meta.get("hands") if meta.get("hands") in ("left", "right", "both") else "both",
                "max_sec": int(max_raw) if max_raw and int(max_raw) > 0 else None,
                "note": str(meta.get("note") or "").strip(),
            }

        restart = bool(self.teleop.device and b.get("task") != self._last_teleop_task)
        wearer = str(args.get("wearer") or "").strip()
        what = "体验" if b.get("trial") else "本批次"
        self._batch_applying = "正在应用任务名并重启遥操…" if restart else f"正在开始{what}…"
        self._on_change()
        try:
            await self.robot.refresh_disk()
            if restart and self.teleop.device == "pico" and self._orphan is None:
                await self._require_pico_service(who)
            if self._orphan is not None and (restart or (wearer and wearer != self._last_wearer)):
                raise ConfirmRequiredError(self._orphan_confirm_prompt("batch_start", f"开始{what}"))
            if restart and self.teleop.device:
                publish = self.teleop.facts.publish
                overlay = await self.teleop.start(device=self.teleop.device, task=str(b["task"]), publish=publish)
                self._last_teleop_task = str(b["task"])
                if self.teleop.run_id:
                    self.store.record_run_start(
                        self.teleop.run_id,
                        self.teleop.device,
                        overlay.config_hash if overlay else (self.teleop.config_hash or ""),
                        ["--recording", "--hardware-gate", *(["--publish"] if publish else [])],
                    )
            else:
                self._last_teleop_task = str(b.get("task") or self._last_teleop_task or "teleop")
        except (ConfirmRequiredError, WorkflowError):
            raise
        except Exception as exc:
            self.append_log("系统", f"应用任务名重启遥操失败: {exc}", "error")
            raise WorkflowError("TELEOP_RESTART_FAILED", "遥操服务", f"重启遥操失败: {exc}", "批次保持草稿状态, 请检查遥操后重试.", status_code=500) from exc
        finally:
            self._batch_applying = None
            self._on_change()

        b.update(state="open", target=target, meta=batch_meta)
        self._evaluate_disk_low()
        self.store.save_batch(b)
        self.append_log(
            who,
            f"开始体验 {b['name']}, 任务 {b['task']} (只录一段)"
            if b.get("trial")
            else f"开始本批次 {b['name']}, 绑定任务 {b['task']}",
            "ok",
        )
        if wearer and wearer != self._last_wearer:
            await self._cmd_change_wearer({"wearer": wearer}, who)
        return {"batch_id": b["id"], "state": b["state"]}

    async def _cmd_accept(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("accept", "accepted", args, who)

    async def _cmd_defer(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("defer", "deferred", args, who)

    async def _cmd_redo(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("redo", "redo", args, who)

    async def _finish_review(self, cmd: str, status: str, args: dict[str, Any], who: str) -> dict[str, Any]:
        assert self._review is not None
        completion = args.get("completion")
        if cmd == "accept" and completion not in ("成功", "失败", "中断"):
            raise WorkflowError("COMPLETION_REQUIRED", "段验收", "请先选择任务完成情况.", "选择成功, 失败或中断后再确认.")

        self._pending_cmds.add(cmd)
        self._on_change()
        try:
            r = self._review
            tags = [str(t) for t in (args.get("tags") or [])]
            note = str(args.get("note") or "").strip()
            kept_marks = [m for m in r.marks if m["tag"] in tags] if tags else []
            self.store.save_segment(
                {
                    "session_id": r.session_id,
                    "batch_id": self._batch["id"],
                    "run_id": self.teleop.run_id,
                    "seq": r.seq,
                    "trial": r.trial,
                    "origin": "page",
                    "result": r.result,
                    "counts_final": r.counts_final,
                    "missing_topics": r.missing_topics,
                    "duration_s": r.duration_s,
                    "status": status,
                }
            )
            self.store.replace_segment_marks(r.session_id, kept_marks)
            rev_no = self.store.append_acceptance(
                r.session_id,
                outcome=completion,
                wearer=self._last_wearer,
                tags=tags,
                notes=note,
            )
            self.store.append_segment_event(r.session_id, f"review_{status}", {"revision": rev_no, "completion": completion})
            self._batch["segments"] = self.store.list_batch_segments(self._batch["id"])
            self._review = self._load_pending_review()

            msg_map = {
                "accept": (f"确认第 {r.seq} 段", "ok"),
                "defer": (f"第 {r.seq} 段稍后补记", "info"),
                "redo": (f"第 {r.seq} 段标记需重采", "warn"),
            }
            text, lv = msg_map[cmd]
            self.append_log(who, text, lv)

            if self._batch.get("trial") and self._review is None:
                self._open_wizard()
            return {"session_id": r.session_id, "status": status, "revision": rev_no}
        finally:
            self._pending_cmds.discard(cmd)

    def _open_wizard(self) -> None:
        if self._wizard is None:
            self._wizard = {"robot_supported": False, "exited": False, "board_closed": False}
            self.store.save_wizard(self._batch["id"], self._wizard)

    async def _cmd_wizard_open(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        self._open_wizard()
        return {"opened": True}

    async def _cmd_wizard_set(self, args: dict[str, Any], _who: str) -> dict[str, Any]:
        if self._wizard is None:
            raise WorkflowError("NO_WIZARD", "结束批次向导", "向导未打开.", status_code=409)
        field = str(args.get("field") or "")
        value = bool(args.get("value"))
        if field in ("robotSupported", "robot_supported"):
            if not self._wizard_step1()[0]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "请先完成第 1 步录制核对.", status_code=409)
            if self._wizard["exited"]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "已退出遥操, 不可取消第 2 步确认.", status_code=409)
            self._wizard["robot_supported"] = value
        elif field in ("boardClosed", "board_closed"):
            if not self._wizard["exited"]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "请先在第 3 步退出遥操.", status_code=409)
            self._wizard["board_closed"] = value
        else:
            raise WorkflowError("INVALID_FIELD", "结束批次向导", f"不支持的向导字段: {field}")
        self.store.save_wizard(self._batch["id"], self._wizard)
        return dict(self._wizard)

    async def _cmd_exit_teleop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        if self._wizard is None:
            raise WorkflowError("NO_WIZARD", "退出遥操", "请在结束批次向导中退出遥操.", status_code=409)
        if not self._wizard_step1()[0] or not self._wizard["robot_supported"]:
            raise WorkflowError("WIZARD_STEP_LOCKED", "退出遥操", "请先完成前置核对并确认机器人已支撑失能.", status_code=409)
        recording_active = self._is_recording_like() or self._rec_fact.state in ("starting", "saving")
        if recording_active:
            raise WorkflowError("RECORDING_ACTIVE", "退出遥操", "录制期间不可退出遥操, 退出遥操不会停止板端录制.", "请先停止并保存.", status_code=409)
        self._pending_cmds.add("exit_teleop")
        self._on_change()
        try:
            await self.teleop.stop(recording_active=False)
            self._teleop_phase = "standby"
            self._wizard["exited"] = True
            self.store.save_wizard(self._batch["id"], self._wizard)
            self.append_log(who, "退出遥操", "ok")
        finally:
            self._pending_cmds.discard("exit_teleop")
        return {"exited": True}

    async def _cmd_wizard_close(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        if self._wizard is None:
            return {"finished": False}
        finished = bool(self._wizard.get("exited"))
        old_id = self._batch["id"]
        if finished:
            self._batch["state"] = "closed"
            self._batch["ended_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.store.save_batch(self._batch)
            self.store.save_wizard(old_id, None)
            self.append_log(who, f"结束体验 {self._batch['name']}" if self._batch.get("trial") else f"结束批次 {self._batch['name']}", "ok")
            saved = sum(1 for s in self._batch.get("segments", []) if s.get("result") == "saved")
            if saved > 0:
                self._old_batch = {"name": self._batch["name"], "pending": saved}
            self.readiness.invalidate("robotReady", "calibrated", "previewOk")
            self.teleop.device = None
            self._last_teleop_task = None
            self._wizard = None
            self._batch = self._load_or_create_batch()
        else:
            self.store.save_wizard(old_id, None)
            self._wizard = None
        return {"finished": finished}

    async def _cmd_orphan_stop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        assert self._orphan is not None
        sid = self._orphan.session_id
        request_id = self._rec_fact.request_id
        self._pending_cmds.add("orphan_stop")
        self._on_change()
        try:
            ok, msg = await self.robot.takeover_stop(sid, request_id)
        finally:
            self._pending_cmds.discard("orphan_stop")
        if not ok:
            self.append_log("系统", f"接管停止 {sid} 失败: {msg}", "error")
            raise WorkflowError("TAKEOVER_FAILED", "孤立录制", msg, "请在板端停止后点击刷新状态.", status_code=500)
        self.store.append_segment_event(sid, "takeover", {"by": who})
        self.append_log(who, f"接管并停止录制 {sid}", "ok")
        return {"session_id": sid, "stopped": True}

    async def _cmd_orphan_refresh(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        fact = self.robot.current_status()
        self.on_robot_status(fact)
        if fact.state in ("idle", "error"):
            self._orphan = None
            self.append_log("系统", "刷新状态: 板端已无进行中的录制", "ok")
            return {"cleared": True}
        self.append_log("系统", f"刷新状态: 板端仍处于 {fact.state}", "warn")
        return {"cleared": False, "state": fact.state}

    async def _cmd_note(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        text = str(args.get("text") or "").strip()
        level = str(args.get("level") or "info")
        if level not in ("info", "ok", "warn", "error"):
            level = "info"
        if text:
            self.append_log(who, text, level)
        return {"logged": bool(text)}

    # -- view model assembly (frontend renders strictly from this) --------------

    def _keys_for(self, cmd: str) -> list[KeyHint]:
        mapping = KEYS.get(cmd)
        if not mapping:
            return []
        out = [KeyHint(dev="键盘", key=mapping["keyboard"])]
        if self.teleop.facts.aux_dj06 == "connected" and "dj06" in mapping:
            out.append(KeyHint(dev=AUX_LABELS["dj06"], key=mapping["dj06"]))
        elif self.teleop.facts.aux_xbox == "connected" and "xbox" in mapping:
            out.append(KeyHint(dev=AUX_LABELS["xbox"], key=mapping["xbox"]))
        elif self.teleop.device == "pico" and "pico" in mapping:
            out.append(KeyHint(dev=AUX_LABELS["pico"], key=mapping["pico"]))
        return out

    def _build_board_service_view(self) -> BoardServiceView:
        fact = self.robot.board_sessions
        session_names = tuple(self.config.robot.sessions)
        sessions = [BoardSessionView(name=s, alive=bool(fact.sessions.get(s, False))) for s in session_names]
        start_hard = self._check_hard_guard("board_services_start")
        stop_hard = self._check_hard_guard("board_services_stop")
        last_view: BoardServiceLastResult | None = None
        if self._board_service_last is not None:
            lr = self._board_service_last
            last_view = BoardServiceLastResult(
                action=lr.action,  # type: ignore[arg-type]
                label=lr.label,
                status=lr.status,  # type: ignore[arg-type]
                message=lr.message,
                updated_at=lr.updated_at,
                log_path=lr.log_path,
            )
        return BoardServiceView(
            ssh_ok=fact.ssh_ok,
            state=fact.state,  # type: ignore[arg-type]
            sessions=sessions,
            busy=self._board_service_busy_action is not None,
            busy_action=self._board_service_busy_action,  # type: ignore[arg-type]
            checked_at=fact.checked_at,
            message=fact.message,
            can_start=start_hard is None,
            start_reason=start_hard[1] if start_hard else None,
            can_stop=stop_hard is None,
            stop_reason=stop_hard[1] if stop_hard else None,
            default_ego=False,
            requires_password=not self.config.mock_mode,
            robot_user=self.config.robot.user,
            robot_host=self.config.robot.host,
            last_result=last_view,
        )

    def _build_pico_service_view(self) -> PicoServiceView:
        fact = self.pico_service.current_fact()
        busy = self._pico_service_busy_action is not None
        can_start = (not busy) and (fact.state != "running")
        start_reason = (
            "PC Service 操作正在进行, 请等待完成"
            if busy
            else "PC Service 已在运行"
            if fact.state == "running"
            else None
        )
        return PicoServiceView(
            installed=fact.installed,
            state="starting" if self._pico_service_busy_action == "start" else fact.state,
            managed_by_app=fact.managed_by_app,
            busy=busy,
            busy_action=self._pico_service_busy_action,  # type: ignore[arg-type]
            pc_server_ips=list(fact.pc_server_ips),
            checked_at=fact.checked_at,
            message=fact.message,
            log_path=fact.log_path,
            can_start=can_start,
            start_reason=start_reason,
        )

    def _readiness_facts(self) -> ReadinessFacts:
        tasks = {t["id"]: t for t in self.store.list_tasks()}
        dev_state = (
            "none"
            if not self.teleop.device
            else "connecting"
            if self.teleop.status == "starting"
            else "connected"
            if self.teleop.status == "running"
            else "failed"
            if self.teleop.status == "failed"
            else "none"
        )
        in_seg = (
            self._teleop_phase != "standby"
            or self._is_recording_like()
            or self._rec_fact.state in ("starting", "saving")
        )
        return ReadinessFacts(
            batch=self._batch,
            task_lookup=tasks,
            rec_state=self._rec_fact.state,
            probe_available=self._rec_fact.probe_available,
            probe_error=self._rec_fact.probe_error,
            board_services=self._build_board_service_view(),
            robot_mode=self._robot_mode,
            robot_control_busy_action=self._robot_control_busy_action,
            robot_control_last=self._robot_control_last,
            device=self.teleop.device,
            device_state=dev_state,
            lanes=self.teleop.facts.effective_lanes(),
            aux_dj06=self.teleop.facts.aux_dj06,
            aux_xbox=self.teleop.facts.aux_xbox,
            publish=self.teleop.facts.publish,
            teleop_phase=self._teleop_phase,
            in_segment=in_seg,
            has_review=self._review is not None,
            restore_keys=self._keys_for("restore"),
            pico_service=self._build_pico_service_view(),
        )

    def _page_mode(self, all_pass: bool) -> str:
        if self._review is not None and self._review.opened:
            return "review"
        if self._review is not None:
            return "capturing"
        if self._rec_fact.state == "saving" and (self._seg is not None or self._orphan is not None):
            return "saving"
        if (
            self._seg is not None
            or self._orphan is not None
            or self._teleop_phase != "standby"
        ):
            return "capturing"
        return "ready" if all_pass else "not_ready"

    @staticmethod
    def _batch_done(batch: dict[str, Any]) -> int:
        return sum(
            1 for s in batch.get("segments", [])
            if s.get("origin") != "external" and s.get("status") in ("accepted", "deferred")
        )

    @staticmethod
    def _save_issue(result: str, missing_topics: list[str]) -> ReviewErrorView | None:
        if result == "incomplete":
            return ReviewErrorView(
                title="保存不完整",
                reason="板端录制未能完整写入 (incomplete), 数据已保留但默认不直接使用.",
                advice="建议记录原因并标记需重采.",
            )
        if missing_topics:
            return ReviewErrorView(
                title="缺失话题",
                reason=f"结果已保存, 但缺少话题: {', '.join(missing_topics)}.",
                advice="该段通常需要重采.",
            )
        return None

    def _disk_summary(self) -> DiskSummaryView:
        d = self.robot.last_disk
        per_seg = self.config.per_seg_gb
        avail = min(d.board_gb, d.local_gb) if d.board_gb is not None else d.local_gb
        segs = int(avail // per_seg) if per_seg > 0 else None
        return DiskSummaryView(
            board_gb=d.board_gb,
            local_gb=d.local_gb,
            per_seg_gb=per_seg,
            segs=segs,
            low=self._disk_low,
            message="空间不足会导致保存不完整, 建议先回传并清理." if self._disk_low else "",
        )

    def _current_elapsed_s(self) -> float:
        if self._rec_fact.state in ("recording", "saving") and self._rec_fact.elapsed_seconds > 0:
            return self._rec_fact.elapsed_seconds
        if self._seg is not None:
            return max(0.0, time.monotonic() - self._seg.started_mono)
        return 0.0

    def _wizard_step1(self) -> tuple[bool, str, bool]:
        r = self._rec_fact.state
        s1_pass = r == "idle" and self._review is None and self._seg is None and self._teleop_phase == "standby"
        if self._is_recording_like() or r == "starting":
            return False, "仍在录制. 请先停止并保存, 再复原 (可用一键收尾).", True
        if r == "saving":
            return False, "正在保存, 等待最终结果…", False
        if self._orphan is not None or self._seg is not None or r != "idle":
            return False, "请先核对板端录制状态和保存结果.", False
        if self._review is not None:
            return False, "上一段尚未验收. 请先确认或选择稍后补记.", False
        if self._teleop_phase != "standby":
            return False, "机器人仍在跟随. 请先复原.", False
        return s1_pass, "已确认: 没有进行中或待完成的录制, 末段结果已记录.", False

    def _build_beats(self) -> BeatsView:
        r = self._rec_fact.state
        seg = self._seg
        rv = self._review
        b = self._batch

        steps = [
            BeatStepView(n=1, label="跟随", state="pending"),
            BeatStepView(n=2, label="开录", state="pending"),
            BeatStepView(n=3, label="保存", state="pending"),
            BeatStepView(n=4, label="复原", state="pending"),
        ]

        def action_btn(cmd: str, label: str, *, tone: str | None = None) -> FlowButtonView:
            hard = self._check_hard_guard(cmd)
            return FlowButtonView(
                cmd=cmd,
                label=label,
                enabled=hard is None,
                processing=cmd in self._pending_cmds,
                reason=hard[1] if hard else None,
                tone=tone,  # type: ignore[arg-type]
                keys=self._keys_for(cmd),
            )

        def busy_btn(label: str, reason: str | None = None, *, cmd: str | None = None, tone: str | None = None) -> FlowButtonView:
            return FlowButtonView(cmd=cmd, label=label, enabled=False, processing=True, reason=reason, tone=tone)  # type: ignore[arg-type]

        primary: FlowButtonView | None = None
        alt: FlowButtonView | None = None
        step = 1
        note: str | None = None
        note_warn = False
        primary_first = False

        if self._trial_done() and rv is None and r == "idle" and self._seg is None:
            for st in steps:
                st.state = "done"
                st.meta = "完成"
            step = 4
            primary = FlowButtonView(cmd="wizard_open", label="结束体验", enabled=True)
            if self._teleop_phase != "standby":
                steps[3].state = "processing" if self._teleop_phase == "restoring" else "next"
                steps[3].meta = "复原中…" if self._teleop_phase == "restoring" else ""
                if self._teleop_phase != "restoring":
                    alt = action_btn("restore", "直接复原")
            note = "体验批次只含一段, 已录完. 结束体验后, 可在任务栏选择任务开始正式批次."
        elif rv is not None and not rv.opened:
            ok = rv.result == "saved" and not rv.missing_topics
            steps[0].state = steps[1].state = steps[2].state = "done"
            steps[0].meta = steps[1].meta = "完成"
            steps[2].meta = "保存不完整" if rv.result == "incomplete" else ("已保存 · 缺失话题" if rv.missing_topics else "已保存")
            review_btn = FlowButtonView(cmd="open_review", label="进入验收", enabled=True)
            step = 4
            if self._teleop_phase == "standby":
                steps[3].state = "done"
                steps[3].meta = "完成"
                primary = review_btn
                note = "本段已保存, 机器人已回站姿. 进入验收, 补充任务完成情况." if ok else "保存结果有异常, 进入验收查看原因并决定是否重采."
            else:
                steps[3].state = "processing" if self._teleop_phase == "restoring" else "next"
                steps[3].meta = "复原中…" if self._teleop_phase == "restoring" else ""
                steps[3].tone = "warn"
                primary = (
                    busy_btn("复原中…", "复原过渡中 (约 2 s)", cmd="restore", tone="warn")
                    if self._teleop_phase == "restoring"
                    else action_btn("restore", "复原", tone="warn")
                )
                alt = review_btn
                primary_first = True
                note_warn = True
                note = "已保存. 机器人仍在跟随, 建议先复原再验收, 下一段从站姿开始."
        elif r == "saving":
            step = 3
            steps[0].state = steps[1].state = "done"
            steps[0].meta = "完成"
            steps[1].meta = f"完成 · {seg.started_at_hms}" if seg and seg.started_at_hms else "完成"
            steps[2].state = "processing"
            steps[2].meta = "保存中…"
            saving_note = "正在等待最终保存结果, 期间锁定开始录制和更换设备; 结束批次向导会等保存完成后再继续."
            if self._teleop_phase == "restoring":
                steps[3].state = "processing"
                steps[3].meta = "复原中…"
                primary = busy_btn("复原中…", "复原过渡中 (约 2 s)")
                note = saving_note
            elif self._teleop_phase == "standby":
                steps[3].state = "done"
                steps[3].meta = "完成"
                primary = busy_btn("保存中…")
                note = saving_note
            else:
                step = 4
                steps[3].state = "next"
                primary = action_btn("restore", "复原", tone="warn")
                note = "停止录制不会停止跟随. 无需等待保存结果, 可以现在复原."
        elif self._orphan is not None and r in ("starting", "recording"):
            step = 3
            steps[1].state = "active"
            primary = action_btn("stop_save", "处理板端录制", tone="warn")
            note = f"板端录制 {self._orphan.session_id} 需要单独确认后处理."
        elif r == "starting" or (seg is not None and not self._was_recording and not self._result_unknown):
            step = 2
            steps[0].state = "done"
            steps[0].meta = "完成"
            steps[1].state = "processing"
            steps[1].meta = "开始中…"
            primary = busy_btn("开始中…")
            if self._teleop_phase not in ("standby", "restoring"):
                alt = action_btn("restore", "直接复原")
        elif self._is_recording_like() and seg is not None:
            steps[1].state = "done"
            steps[1].meta = f"完成 · {seg.started_at_hms}" if seg.started_at_hms else "完成"
            if self._teleop_phase == "standby" and not seg.followed:
                step = 1
                steps[0].state = "next"
                steps[0].meta = "录制中 · 尚未跟随"
                primary = action_btn("follow", "开始跟随")
                alt = action_btn("stop_save", "停止并保存")
                note = "尚未跟随, 当前录到的是站姿静止数据. 请尽快开始跟随."
            elif self._teleop_phase == "following" and self._in_transition():
                step = 1
                steps[0].state = "processing"
                steps[0].meta = "过渡中 · 请保持站稳"
                primary = busy_btn("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳")
            elif self._teleop_phase == "hold":
                step = 1
                steps[0].state = "active"
                steps[0].meta = "已中断 · 需重新跟随"
                primary = action_btn("follow", "重新跟随")
                alt = action_btn("stop_save", "停止并保存")
                note = "输入已恢复, 需要重新跟随."
            else:
                step = 3
                steps[0].state = "done"
                steps[0].meta = "完成"
                steps[1].state = "active"
                steps[1].meta = "录制中 · 已回站姿" if self._teleop_phase == "standby" else "录制中 · 执行任务"
                steps[2].state = "next"
                if self._teleop_phase == "restoring":
                    steps[3].state = "processing"
                    steps[3].meta = "复原中…"
                primary = action_btn("stop_save", "停止并保存")
                note = "目标已回站姿, 仍在录制. 请停止并保存." if self._teleop_phase == "standby" else "执行任务中. 任务做完再点停止并保存, 之后复原."
            if r == "unknown":
                primary = action_btn("stop_save", "停止并保存")
                alt = None
                note = "录制状态未知, 板端可能仍在录制. 停止入口保持可用; 恢复连接后读取状态再决定, 不要重启采集."
        elif self._teleop_phase == "restoring":
            steps[0].state = "processing"
            steps[0].meta = "复原中…"
            primary = busy_btn("复原中…", "复原过渡中 (约 2 s)")
        elif self._teleop_phase == "hold":
            steps[0].state = "active"
            steps[0].meta = "已中断 · 需重新跟随"
            primary = action_btn("follow", "重新跟随")
            alt = action_btn("restore", "直接复原")
            note = "输入已恢复, 需要重新跟随."
        elif self._teleop_phase == "following":
            steps[0].state = "done"
            steps[0].meta = "完成"
            if self._in_transition():
                steps[0].state = "processing"
                steps[0].meta = "过渡中 · 请保持站稳"
                primary = busy_btn("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳")
            else:
                step = 2
                steps[1].state = "next"
                primary = action_btn("record_start", "开始录制")
                alt = action_btn("restore", "直接复原")
                note = "已跟随, 过渡已结束. 请保持站稳; 开始录制后再从小幅, 缓慢的动作开始."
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

    def build_snapshot(self, rev: int, operator: OperatorView) -> AppSnapshot:
        facts = self._readiness_facts()
        checks = self.readiness.evaluate(facts)
        pass_count = sum(1 for c in checks if c.pass_)
        all_pass = pass_count == len(checks)
        mode = self._page_mode(all_pass)
        first_fail = next((c for c in checks if not c.pass_), None)

        tasks = self.store.list_tasks()
        task_map = {t["id"]: t for t in tasks}
        b = self._batch
        segs = b.get("segments", [])
        done = self._batch_done(b)
        redo = sum(1 for s in segs if s.get("status") == "redo")
        deferred = sum(1 for s in segs if s.get("status") == "deferred")
        draft = b["state"] == "draft"
        t_obj = task_map.get(b["task_id"]) if b.get("task_id") else None

        end_hard = self._check_hard_guard("wizard_open")
        batch_view = BatchView(
            id=b["id"],
            name=b["name"],
            state=b["state"],
            wearer=b.get("wearer") or self._last_wearer,
            task=b.get("task"),
            task_id=b.get("task_id"),
            trial=bool(b.get("trial")),
            plan=b.get("target"),
            device=DEVICE_LABELS.get(self.teleop.device or "", "—"),
            done=done,
            redo=redo,
            deferred=deferred,
            total=sum(1 for s in segs if s.get("origin") != "external"),
            task_done=min(t_obj["target"], t_obj["done"] + done) if t_obj else None,
            task_target=t_obj["target"] if t_obj else None,
            task_options=[
                TaskOptionView(id=t["id"], name=t["name"], done=t["done"], target=t["target"])
                for t in tasks
                if t["done"] < t["target"]
            ]
            if draft
            else [],
            task_editable=draft and not self._batch_applying,
            task_lock=(
                ("正在开始体验" if b.get("trial") else "正在开始本批次")
                if (draft and self._batch_applying)
                else ""
                if draft
                else "体验批次不绑定任务"
                if b.get("trial")
                else "本批次已绑定该任务, 不可更换"
            ),
            end_blocked=end_hard[1] if end_hard else None,
        )

        disk = self._disk_summary()
        precheck_view: PrecheckView | None = None
        if draft and not b.get("trial") and b.get("task_id") and t_obj is not None:
            meta_raw = b.get("meta") or {}
            precheck_view = PrecheckView(
                disk=disk,
                old=OldBatchNoticeView(**self._old_batch) if self._old_batch else None,
                task_id=t_obj["id"],
                task=t_obj["name"],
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
                wearer=self._last_wearer,
                wearers=list(self._wearers),
                calib_word="在头显内校准" if self.teleop.device == "pico" else "标定",
                applying=self._batch_applying,
            )

        disk_alert: DiskAlertBannerView | None = None
        if self._disk_low:
            segs_txt = f"约可再录 {disk.segs} 段" if disk.segs is not None else "剩余空间偏低"
            board_txt = f"板端剩余 {disk.board_gb} GB, " if disk.board_gb is not None else ""
            disk_alert = DiskAlertBannerView(
                board_gb=disk.board_gb,
                local_gb=disk.local_gb,
                segs=disk.segs,
                text=f"存储空间偏低: {board_txt}本机剩余 {disk.local_gb} GB ({segs_txt}), 空间不足会导致保存不完整.",
            )

        # Statusbar pills
        failed_cnt = len(checks) - pass_count
        saved_cnt, deferred_cnt = self.store.count_todo_segments()
        now_epoch_ms = int(time.time() * 1000)

        if self._input_fault_channel and self._teleop_phase in ("following", "hold"):
            teleop_pill = StatusPillView(text="输入中断, 保持", tone="warn")
        elif self._teleop_phase == "following":
            teleop_pill = StatusPillView(text="启动中" if self._in_transition() else "控制中", tone="busy" if self._in_transition() else "primary")
        elif self._teleop_phase == "restoring":
            teleop_pill = StatusPillView(text="复原中", tone="busy")
        elif self._teleop_phase == "hold":
            teleop_pill = StatusPillView(text="保持, 需重新跟随", tone="warn")
        else:
            teleop_pill = StatusPillView(text="待启动", tone="neutral")

        r = self._rec_fact.state
        elapsed_s = self._current_elapsed_s()
        if r == "unknown":
            rec_pill = StatusPillView(text="状态未知", tone="warn", timer=self._was_recording, stale=True, elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms)
        elif self._result_unknown:
            rec_pill = StatusPillView(text="结果未知", tone="warn")
        elif r == "starting":
            rec_pill = StatusPillView(text="开始中…", tone="busy")
        elif r == "recording":
            rec_pill = StatusPillView(text="录制中", tone="primary", timer=True, elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms, running=True)
        elif r == "saving":
            rec_pill = StatusPillView(text="保存中…", tone="busy", timer=True, elapsed_s=elapsed_s, elapsed_at_ms=now_epoch_ms)
        elif self._review is not None:
            if self._review.result == "saved" and not self._review.missing_topics:
                rec_pill = StatusPillView(text="上一段已保存", tone="success")
            elif self._review.result == "saved":
                rec_pill = StatusPillView(text="已保存 · 缺失话题", tone="error")
            else:
                rec_pill = StatusPillView(text="保存不完整", tone="error")
        else:
            rec_pill = StatusPillView(text="待录制", tone="neutral")

        if not self.teleop.device:
            input_pill = StatusPillView(name="输入设备", text="未连接", tone="neutral")
        elif self.teleop.status == "starting":
            input_pill = StatusPillView(name=DEVICE_LABELS[self.teleop.device], text="连接中", tone="busy")
        elif self._input_fault_channel is not None:
            input_pill = StatusPillView(name=DEVICE_LABELS[self.teleop.device], text="输入中断", tone="error")
        elif self.teleop.status == "running":
            input_pill = StatusPillView(name=DEVICE_LABELS[self.teleop.device], text="已连接", tone="success")
        else:
            input_pill = StatusPillView(name=DEVICE_LABELS[self.teleop.device], text="连接断开", tone="error")

        aux_pill: StatusPillView | None = None
        if self.teleop.facts.aux_dj06 != "none":
            aux_pill = StatusPillView(
                name="DJ06",
                text="已连接" if self.teleop.facts.aux_dj06 == "connected" else "连接断开",
                tone="success" if self.teleop.facts.aux_dj06 == "connected" else "error",
            )
        elif self.teleop.facts.aux_xbox != "none":
            aux_pill = StatusPillView(
                name="Xbox",
                text="已连接" if self.teleop.facts.aux_xbox == "connected" else "连接断开",
                tone="success" if self.teleop.facts.aux_xbox == "connected" else "error",
            )

        tele_raw = self.teleop.telemetry_channels()
        tele_views = [TelemetryChannelView(**ch) for ch in tele_raw]
        if self.teleop.status != "running":
            tele_pill = StatusPillView(text="数据不可用", tone="neutral")
        elif any(t.state != "live" for t in tele_views):
            tele_pill = StatusPillView(text="数据过期", tone="warn")
        else:
            tele_pill = StatusPillView(text="实时", tone="success")

        robot_connected = self._rec_fact.probe_available and r != "unknown"
        statusbar = StatusbarView(
            ready=StatusPillView(text="就绪" if failed_cnt == 0 else f"未就绪 · {failed_cnt} 项", tone="success" if failed_cnt == 0 else "warn"),
            robot=StatusPillView(text="已连接" if robot_connected else "连接断开", tone="success" if robot_connected else "error"),
            input=input_pill,
            aux=aux_pill,
            teleop=teleop_pill,
            recording=rec_pill,
            telemetry=tele_pill,
            publish=PublishSwitchView(on=self.teleop.facts.publish, processing="publish_toggle" in self._pending_cmds),
            todo=saved_cnt + deferred_cnt,
        )

        # Review view (including formal 7034cfe restore banner state!)
        review_view: ReviewView | None = None
        if self._review is not None:
            rv = self._review
            pending_rv = next((c for c in ("accept", "defer", "redo") if c in self._pending_cmds), None)
            review_view = ReviewView(
                seq=rv.seq,
                trial=rv.trial,
                session_id=rv.session_id,
                duration_s=rv.duration_s,
                duration_text=_mmss(rv.duration_s),
                result=rv.result,
                counts_final=rv.counts_final,
                missing_topics=list(rv.missing_topics),
                marks=[
                    MarkEntryView(tag=m["tag"], at=_mmss(m["elapsed_s"]), elapsed_s=float(m["elapsed_s"]), note=str(m.get("note") or ""))
                    for m in rv.marks
                ],
                opened=rv.opened,
                error=self._save_issue(rv.result, rv.missing_topics),
                pending=pending_rv,  # type: ignore[arg-type]
                wearer=self._last_wearer,
                trial_batch=bool(b.get("trial")),
                robot_following=self._teleop_phase in ("following", "hold"),
                robot_restoring=self._teleop_phase == "restoring",
            )

        board_services_view = self._build_board_service_view()

        # Wizard view
        wizard_view: WizardView | None = None
        if self._wizard is not None:
            s1_ok, s1_text, s1_wrap = self._wizard_step1()
            by_outcome = lambda val: sum(1 for s in segs if s.get("completion") == val)
            wizard_view = WizardView(
                step1=WizardStep1View(**{"pass": s1_ok}, text=s1_text, wrap_up=s1_wrap),
                robot_supported=bool(self._wizard["robot_supported"]),
                exited=bool(self._wizard["exited"]),
                exiting="exit_teleop" in self._pending_cmds,
                board_closed=bool(self._wizard["board_closed"]),
                board_services=board_services_view,
                summary=WizardSummaryView(
                    batch=b["name"],
                    task=b.get("task"),
                    trial=bool(b.get("trial")),
                    segments=len(segs),
                    success=by_outcome("成功"),
                    failed=by_outcome("失败"),
                    interrupted=by_outcome("中断"),
                    deferred=deferred,
                    redo=redo,
                    upload=sum(1 for s in segs if s.get("result") == "saved"),
                ),
            )

        def _more_guard(cmd: str) -> MoreGuardView:
            hard = self._check_hard_guard(cmd)
            return MoreGuardView(enabled=hard is None, reason=hard[1] if hard else None)

        live_preview_ready = self.teleop.status == "running" and bool(self.teleop.facts.preview_url)
        standby_preview_ready = bool(self.standby_preview and self.standby_preview.preview_url)
        preview_available = live_preview_ready or standby_preview_ready
        if live_preview_ready:
            preview_src = self.teleop.run_id or "live"
            preview_url: str | None = f"/preview/?src={preview_src}"
        elif standby_preview_ready:
            assert self.standby_preview is not None
            preview_src = self.standby_preview.instance_id or "standby"
            preview_url = f"/preview/?src={preview_src}"
        else:
            preview_url = None
        has_human = (
            self.teleop.status == "running"
            and self.teleop.facts.effective_lane_health("body") == "live"
        )
        preview = PreviewView(
            available=preview_available,
            url=preview_url,
            state=(
                "running" if live_preview_ready else
                self.standby_preview.status if self.standby_preview is not None else "stopped"
            ),
            error=(
                self.standby_preview.last_error
                if not live_preview_ready and self.standby_preview is not None
                else ""
            ),
            human=has_human,
            robot_follow=self._teleop_phase == "following",
            held_ch=self._input_fault_channel,  # type: ignore[arg-type]
            publish_off=self.teleop.status == "running" and not self.teleop.facts.publish,
            device=DEVICE_LABELS.get(self.teleop.device or ""),
            mock_mode=self.config.mock_mode,
        )

        seg_view = (
            SegmentActiveView(
                seq=self._seg.seq,
                trial=self._seg.trial,
                session_id=self._seg.session_id,
                elapsed_s=elapsed_s,
                elapsed_at_ms=now_epoch_ms,
                running=(r == "recording"),
            )
            if self._seg is not None
            else None
        )

        capture = CaptureStateView(
            mode=mode,  # type: ignore[arg-type]
            checks=checks,
            pass_count=pass_count,
            focus_preview=(mode == "not_ready" and first_fail is not None and first_fail.id == "preview"),
            device=self.teleop.device,  # type: ignore[arg-type]
            robot_mode=self._robot_mode,  # type: ignore[arg-type]
            batch=batch_view,
            precheck=precheck_view,
            batch_applying=self._batch_applying,
            disk_alert=disk_alert,
            beats=self._build_beats(),
            seg=seg_view,
            marked_tags=[m["tag"] for m in self._seg.marks] if self._seg else [],
            rec_unknown=(r == "unknown" and self._was_recording),
            result_unknown=self._result_unknown and not (
                self._orphan is not None and r in ("starting", "recording", "saving")
            ),
            review=review_view,
            statusbar=statusbar,
            telemetry=tele_views,
            preview=preview,
            log=list(self._log),
            more=MoreMenuView(
                wrap_up=_more_guard("wrap_up"),
                recalibrate=_more_guard("calib_open"),
                change_wearer=_more_guard("change_wearer"),
                stop_board_services=_more_guard("board_services_stop"),
                recalib_label="重新校准 (头显内)" if self.teleop.device == "pico" else "重新标定",
            ),
            board_services=board_services_view,
            restore_note=RESTORE_NOTE,
            mark_enabled=self._check_hard_guard("mark") is None,
            mark_tags=list(DEFAULT_MARK_TAGS),
            calib=(
                CalibrationView(
                    stage=self._calib.stage,
                    ready=self._calib.ready,
                    countdown=self._calib.countdown,
                    pose=self._calib.pose,
                    progress=self._calib.progress,
                    failed=self._calib.failed,
                )
                if self._calib is not None
                else None
            ),
            wizard=wizard_view,
            wearers=list(self._wearers),
            last_wearer=self._last_wearer,
            shortcuts_enabled=self._shortcuts_enabled,
        )
        return AppSnapshot(
            rev=rev,
            server_time_ms=now_epoch_ms,
            mock_mode=self.config.mock_mode,
            operator=operator,
            capture=capture,
        )
