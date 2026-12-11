"""B6 Capture orchestration engine facade composing focused domain controllers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

from ..config import AppConfig
from ..contracts import ActivityLogEntryView, AppSnapshot, OperatorView
from ..readiness.service import ReadinessService
from ..robotlink.service import BaseRobotLinkService, RecordingStatusFact
from ..store.database import AppStore
from ..teleop.pico_service import BasePicoPcServiceManager, MockPicoPcServiceManager, PicoPcServiceManager
from ..teleop.preview import BaseStandbyPreviewService
from ..teleop.service import BaseTeleopService
from .alerts import collect_alerts
from .batch import BatchController
from .capture import CaptureController
from .confirm import ConfirmManager
from .devices import DeviceController
from .guards import WorkflowGuards
from .models import (
    ActiveSegment,
    BatchState,
    ConfirmRequiredError,
    DeviceOpsState,
    OrphanRecording,
    PendingReview,
    WorkflowError,
    WorkflowState,
    clock_hms,
)
from .snapshot import SnapshotBuilder

CommandHandler = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]

__all__ = ["CaptureWorkflowEngine", "ConfirmRequiredError", "WorkflowError"]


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
                config.pico_service_dir,
                config.data_dir / "logs",
                robot_host=config.robot.host,
                preferred_ip=config.pico_pc_server_ip,
            )
        )
        self._on_change = on_change
        self._get_rev = get_rev

        wearers = list(store.get_setting("wearers", list(config.default_wearers)))
        last_wearer = str(store.get_setting("last_wearer", wearers[0] if wearers else "操作员"))
        self.state = WorkflowState(
            batch=BatchState(
                wearers=wearers,
                last_wearer=last_wearer,
                shortcuts_enabled=bool(store.get_setting("shortcuts_enabled", True)),
            ),
            device_ops=DeviceOpsState(
                robot_mode=store.get_setting("robot_mode", None),
            ),
        )

        self.confirm = ConfirmManager(self)
        self.guards = WorkflowGuards(self)
        self.capture = CaptureController(self)
        self.batch = BatchController(self)
        self.devices = DeviceController(self)
        self.snapshot = SnapshotBuilder(self)

        self.state.batch.batch = self.batch.load_or_create_batch()
        self.state.batch.old_batch = self.batch.load_old_batch()
        self.state.batch.wizard = store.get_wizard(self.state.batch.batch["id"]) if self.state.batch.batch else None
        self.state.recording.seg = self.capture.load_active_segment()
        self.state.recording.result_unknown = self.state.recording.seg is not None
        self.state.recording.review = self.batch.load_pending_review()

        self._commands: dict[str, CommandHandler] = {
            # Board services, robot controls, PICO service, devices & calibration
            "board_services_check": self.devices.cmd_board_services_check,
            "board_services_start": self.devices.cmd_board_services_start,
            "board_services_stop": self.devices.cmd_board_services_stop,
            "select_robot_mode": self.devices.cmd_select_robot_mode,
            "robot_control": self.devices.cmd_robot_control,
            "set_check": self.devices.cmd_set_check,
            "pico_service_check": self.devices.cmd_pico_service_check,
            "pico_service_start": self.devices.cmd_pico_service_start,
            "select_device": self.devices.cmd_select_device,
            "publish_toggle": self.devices.cmd_publish_toggle,
            "calib_open": self.devices.cmd_calib_open,
            "recalibrate": self.devices.cmd_recalibrate,
            "calib_ready": self.devices.cmd_calib_ready,
            "calib_start": self.devices.cmd_calib_start,
            "calib_retry": self.devices.cmd_calib_retry,
            "calib_close": self.devices.cmd_calib_close,
            # Single-segment capture & orphan handling
            "follow": self.capture.cmd_follow,
            "restore": self.capture.cmd_restore,
            "record_start": self.capture.cmd_record_start,
            "stop_save": self.capture.cmd_stop_save,
            "wrap_up": self.capture.cmd_wrap_up,
            "refresh_status": self.capture.cmd_refresh_status,
            "mark": self.capture.cmd_mark,
            "orphan_stop": self.capture.cmd_orphan_stop,
            "orphan_refresh": self.capture.cmd_orphan_refresh,
            # Batch, task, wearer, review & wizard
            "change_wearer": self.batch.cmd_change_wearer,
            "batch_rename": self.batch.cmd_batch_rename,
            "task_select": self.batch.cmd_task_select,
            "trial_select": self.batch.cmd_trial_select,
            "trial_cancel": self.batch.cmd_trial_cancel,
            "batch_start": self.batch.cmd_batch_start,
            "open_review": self.batch.cmd_open_review,
            "accept": self.batch.cmd_accept,
            "defer": self.batch.cmd_defer,
            "redo": self.batch.cmd_redo,
            "wizard_open": self.batch.cmd_wizard_open,
            "wizard_set": self.batch.cmd_wizard_set,
            "exit_teleop": self.batch.cmd_exit_teleop,
            "wizard_close": self.batch.cmd_wizard_close,
            # Activity log note
            "note": self._cmd_note,
        }

    # ── Public orchestrator API ───────────────────────────────────────────

    def on_teleop_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "teleop_pn_calib":
            self.devices.handle_calib_event(data)
        else:
            self.capture.handle_teleop_event(kind, data)
        self.capture.check_readiness_transition()
        self.sync_alerts()
        self.notify_change()

    def on_robot_status(self, fact: RecordingStatusFact) -> None:
        self.capture.on_robot_status(fact)

    async def execute_command(
        self,
        cmd: str,
        args: dict[str, Any] | None = None,
        *,
        confirm_token: str | None = None,
        who: str | None = None,
    ) -> dict[str, Any]:
        payload = dict(args or {})
        actor = who or "操作员 (页面)"

        hard = self.guards.check_hard_guard(cmd, payload)
        if hard is not None:
            code, reason = hard
            raise WorkflowError(code, "采集控制", reason, "请先满足前置条件后重试.", status_code=409)

        self.guards.check_confirm_and_preconditions(cmd, payload, confirm_token)

        handler = self._commands.get(cmd)
        if handler is None:
            raise WorkflowError("UNKNOWN_COMMAND", "命令", f"未知命令: {cmd}", status_code=404)

        self.readiness.touch_activity()
        result = await handler(payload, actor)
        self.capture.check_readiness_transition()
        self.sync_alerts()
        self.notify_change()
        return result

    def build_snapshot(self, rev: int, operator: OperatorView) -> AppSnapshot:
        return self.snapshot.build_snapshot(rev, operator)

    def shutdown_timers(self) -> None:
        self.capture.shutdown_timers()

    # ── Shared coordination primitives used by collaborators ──────────────

    def get_rev(self) -> int:
        return self._get_rev()

    def notify_change(self) -> None:
        self._on_change()

    @contextmanager
    def pending_command(
        self,
        cmd: str,
        *,
        notify_on_enter: bool = True,
        notify_on_exit: bool = False,
    ) -> Iterator[None]:
        self.state.activity.pending_cmds.add(cmd)
        if notify_on_enter:
            self.notify_change()
        try:
            yield
        finally:
            self.state.activity.pending_cmds.discard(cmd)
            if notify_on_exit:
                self.notify_change()

    def append_log(self, who: str, text: str, level: str = "info") -> None:
        act = self.state.activity
        if act.log and act.log[0].who == who and act.log[0].text == text and act.log[0].level == level:
            return
        act.log_seq += 1
        act.log.insert(
            0,
            ActivityLogEntryView(
                id=act.log_seq,
                time=clock_hms(),
                who=who,
                text=text,
                level=level,  # type: ignore[arg-type]
            ),
        )
        del act.log[30:]

    def sync_alerts(self) -> None:
        alerts = collect_alerts(self)
        now_keys = {key for key, _, _ in alerts}
        for key, level, text in reversed(alerts):
            if key not in self.state.activity.active_alerts:
                self.append_log("系统", text, level)
        self.state.activity.active_alerts = now_keys

    async def _cmd_note(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        text = str(args.get("text") or "").strip()
        level = str(args.get("level") or "info")
        if level not in ("info", "ok", "warn", "error"):
            level = "info"
        if text:
            self.append_log(who, text, level)
        return {"logged": bool(text)}

    # ── Compatibility accessors for white-box workflow tests ──────────────

    @property
    def _batch(self) -> dict[str, Any]:
        return self.state.batch.batch

    @property
    def _teleop_phase(self) -> str:
        return self.state.teleop.phase

    @_teleop_phase.setter
    def _teleop_phase(self, value: str) -> None:
        self.state.teleop.phase = value

    @property
    def _seg(self) -> ActiveSegment | None:
        return self.state.recording.seg

    @property
    def _review(self) -> PendingReview | None:
        return self.state.recording.review

    @property
    def _orphan(self) -> OrphanRecording | None:
        return self.state.recording.orphan

    @property
    def _result_unknown(self) -> bool:
        return self.state.recording.result_unknown

    @property
    def _start_timeout_timer(self) -> asyncio.Task[None] | None:
        return self.state.recording.start_timeout_timer

    @property
    def _log(self) -> list[ActivityLogEntryView]:
        return self.state.activity.log

    @property
    def _input_fault_channel(self) -> str | None:
        return self.state.teleop.input_fault_channel

    @property
    def _board_service_busy_action(self) -> str | None:
        return self.state.device_ops.board_service_busy_action

    def _is_recording_like(self) -> bool:
        return self.state.recording.is_recording_like(
            teleop_status=self.teleop.status,
            teleop_run_id=self.teleop.run_id,
        )

    def _evaluate_disk_low(self) -> None:
        self.capture.evaluate_disk_low()

    async def _cmd_record_start(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self.capture.cmd_record_start(args, who)
