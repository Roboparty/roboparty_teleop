"""Hard guards, safety invariants, and soft-confirmation checks for workflow commands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..config import DEFAULT_ROBOT_SESSIONS
from ..robotlink import CONTROL_BY_ID, NORMAL_GROUP, BoardSessionFact, RobotControlAction
from ..teleop import CHANNEL_LABELS
from .models import ConfirmRequiredError, WorkflowError
from .queries import build_readiness_facts

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine

GuardResult = tuple[str, str] | None
GuardCheck = Callable[[dict[str, Any]], GuardResult]


class WorkflowGuards:
    """Evaluates hard command guards, safety invariants, and confirmation prompts."""

    _BOARD_STOP_BLOCKED_CMDS = frozenset({
        "select_device",
        "batch_start",
        "publish_toggle",
        "follow",
        "record_start",
    })

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine
        self._hard_guards: dict[str, GuardCheck] = {
            "record_start": self._guard_record_start,
            "follow": self._guard_follow,
            "restore": self._guard_restore,
            "stop_save": self._guard_stop_save,
            "wrap_up": self._guard_wrap_up,
            "mark": self._guard_mark,
            "refresh_status": self._guard_refresh_status,
            "calib_open": self._guard_calib,
            "recalibrate": self._guard_calib,
            "change_wearer": self._guard_change_wearer,
            "accept": self._guard_review_action,
            "defer": self._guard_review_action,
            "redo": self._guard_review_action,
            "task_select": self._guard_task_or_trial,
            "trial_select": self._guard_task_or_trial,
            "trial_cancel": self._guard_task_or_trial,
            "batch_start": self._guard_batch_start,
            "select_device": self._guard_select_device,
            "select_robot_mode": self._guard_select_robot_mode,
            "wizard_open": self._guard_wizard_open,
            "wizard_close": self._guard_wizard_close,
            "exit_teleop": self._guard_exit_teleop,
            "board_services_check": self._guard_board_check,
            "board_services_start": self._guard_board_start,
            "board_services_stop": self._guard_board_stop,
            "pico_service_check": self._guard_pico_service,
            "pico_service_start": self._guard_pico_service,
            "orphan_stop": self._guard_orphan_stop,
        }

    def _is_recording_like(self) -> bool:
        return self._engine.state.recording.is_recording_like(
            teleop_status=self._engine.teleop.status,
            teleop_run_id=self._engine.teleop.run_id,
        )

    def board_stop_safety_guard(self, sessions: BoardSessionFact) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        if st.device_ops.robot_controls_inflight:
            return ("BUSY", "板端控制操作正在进行, 请等待完成")
        if (
            self._engine.teleop.active
            or st.activity.pending_cmds.intersection({"select_device", "exit_teleop"})
            or st.batch.applying
        ):
            return ("TELEOP_RUNNING", "请先退出本机遥操, 再停止板端服务")

        recording = self._engine.robot.current_status()
        active_states = ("starting", "recording", "saving")
        if (
            recording.state in active_states
            or rec.fact.state in active_states
            or rec.seg is not None
            or rec.orphan is not None
            or "record_start" in st.activity.pending_cmds
        ):
            return ("RECORDING_ACTIVE", "录制或保存期间不可停止板端服务, 请先停止并保存录制")
        if recording.probe_available and recording.state == "idle":
            return None
        # With the standard deployment, SSH can identify leftovers after capture has
        # exited. A custom list can omit the actual capture session, so require ROS idle.
        if (
            sessions.ssh_ok is True
            and sessions.sessions_known
            and set(sessions.sessions) == set(DEFAULT_ROBOT_SESSIONS)
            and sessions.sessions["capture_session"] is False
        ):
            return None
        return ("RECORD_UNKNOWN", "无法确认板端录制已空闲, 请恢复录制状态探针或在板端核对")

    def assert_board_stop_safe(self, sessions: BoardSessionFact) -> None:
        hard = self.board_stop_safety_guard(sessions)
        if hard is not None:
            code, reason = hard
            raise WorkflowError(code, "停止板端服务", reason, status_code=409)

    def check_hard_guard(self, cmd: str, args: dict[str, Any] | None = None) -> GuardResult:
        """Return (code, reason) if command is hard-blocked, else None."""
        st = self._engine.state
        if cmd in st.activity.pending_cmds:
            return ("BUSY", "处理中, 请等待结果")
        if st.device_ops.board_service_busy_action == "stop" and cmd in self._BOARD_STOP_BLOCKED_CMDS:
            return ("BUSY", "正在停止板端服务, 请等待结果")
        guard = self._hard_guards.get(cmd)
        if guard is None:
            return None
        return guard(args or {})

    def check_confirm_and_preconditions(
        self,
        cmd: str,
        args: dict[str, Any],
        confirm_token: str | None,
    ) -> None:
        """Enforce orphan-resolution prompts, soft-limit confirmations, and robot control checks."""
        st = self._engine.state
        rec = st.recording
        confirm = self._engine.confirm

        if cmd == "record_start":
            if rec.orphan is not None:
                raise ConfirmRequiredError(confirm.orphan_prompt(rec.orphan, cmd, "开录"))
            if st.teleop.phase != "following" and not confirm.consume(confirm_token, cmd, "record_before_follow"):
                raise ConfirmRequiredError(
                    confirm.issue(
                        cmd=cmd,
                        scope_key="record_before_follow",
                        code="RECORD_BEFORE_FOLLOW",
                        title="尚未跟随",
                        text="尚未跟随, 开录后到开始跟随之间录到的是站姿静止数据. 仍要开始录制?",
                        confirm_label="仍要开始录制",
                    )
                )
            return

        if cmd == "follow":
            if not self._engine.teleop.facts.publish and not confirm.consume(confirm_token, cmd, "publish_off"):
                raise ConfirmRequiredError(
                    confirm.issue(
                        cmd=cmd,
                        scope_key="publish_off",
                        code="PUBLISH_OFF",
                        title="发布许可已关闭",
                        text="发布许可已关闭, 目标不会发给机器人. 仍要跟随?",
                        confirm_label="仍要跟随",
                    )
                )
            return

        if cmd == "refresh_status":
            capture = self._engine.capture
            lost = capture.lost_segment(self._engine.robot.current_status())
            if lost is None or not capture.segment_reached_board(lost):
                return
            scope = f"result_lost:{lost.request_id}"
            if not confirm.consume(confirm_token, cmd, scope):
                sid = f" {lost.session_id}" if lost.session_id else ""
                raise ConfirmRequiredError(
                    confirm.issue(
                        cmd=cmd,
                        scope_key=scope,
                        code="SEGMENT_RESULT_LOST",
                        title="本段保存结果无法确认",
                        text=(
                            f"板端录制已空闲, 但没有返回本段{sid}的保存结果 (板端录制进程可能已重启, "
                            "或后端在录制中退出), 该结果不会再返回. 放弃本段后可继续采集; "
                            "板端若留有这段录制, 请到数据页核对."
                        ),
                        confirm_label="放弃本段并恢复",
                    )
                )
            return

        if cmd == "select_device" and rec.orphan is not None:
            raise ConfirmRequiredError(confirm.orphan_prompt(rec.orphan, cmd, "选择输入设备"))

        if cmd == "batch_start":
            restart = st.batch.batch.get("task") != st.teleop.last_task
            wearer_changed = bool(args.get("wearer") and args["wearer"] != st.batch.last_wearer)
            if rec.orphan is not None and (restart or wearer_changed):
                label = "开始体验" if st.batch.batch.get("trial") else "开始本批次"
                raise ConfirmRequiredError(confirm.orphan_prompt(rec.orphan, cmd, label))
            return

        if cmd == "stop_save" and rec.orphan is not None:
            raise ConfirmRequiredError(confirm.orphan_prompt(rec.orphan, cmd, "继续"))

        if cmd == "orphan_stop":
            assert rec.orphan is not None
            if not confirm.consume(confirm_token, cmd, f"orphan:{rec.orphan.session_id}"):
                raise ConfirmRequiredError(confirm.orphan_prompt(rec.orphan, cmd, "继续"))
            return

        if cmd == "board_services_stop":
            if not confirm.consume(confirm_token, cmd, "board_services_stop"):
                raise ConfirmRequiredError(
                    confirm.issue(
                        cmd=cmd,
                        scope_key="board_services_stop",
                        code="BOARD_SERVICES_STOP",
                        title="停止板端服务",
                        text=(
                            "将通过 SSH 在板端执行 ./tools/stop_rp1_teleop.sh, 关闭 WBC 推理, 手柄, 灵巧手与采集会话. "
                            "请先确认机器人已物理支撑并失能; 软件操作不等于急停."
                        ),
                        confirm_label="确认停止板端服务",
                    )
                )
            return

        if cmd == "robot_control":
            self._check_robot_control(args, confirm_token)

    def robot_control_block(self, spec: RobotControlAction) -> WorkflowError | None:
        """Single rule for whether a robot control may run now; shared by the command guard and its button.

        Stop-group actions (stop inference, disable) are safety actions and are never blocked here.
        """
        if spec.group != NORMAL_GROUP:
            return None
        rec = self._engine.state.recording
        ops = self._engine.state.device_ops
        if ops.board_service_busy_action in ("start", "stop"):
            return WorkflowError("BUSY", "板端控制", "板端服务正在启停, 请等待结果.", status_code=409)
        if not rec.fact.probe_available or rec.fact.state == "unknown":
            return WorkflowError(
                "ROBOT_OFFLINE", "机器人链路", "未连接到机器人, 无法下发板端控制.",
                "请先检查机器人连接.", status_code=409,
            )
        if any(CONTROL_BY_ID[action].group == NORMAL_GROUP for action in ops.robot_controls_inflight.values()):
            return WorkflowError(
                "BUSY", "板端控制", "上一个板端操作尚未完成.", "请等待完成后重试.", status_code=409,
            )
        if rec.fact.state != "idle" or rec.review is not None or rec.seg is not None:
            return WorkflowError(
                "RECORDING_ACTIVE", "板端控制", "录制或待验收期间不可执行此板端动作.",
                "请先完成当前录制和段验收.", status_code=409,
            )
        return None

    def _check_robot_control(self, args: dict[str, Any], confirm_token: str | None) -> None:
        action_id = str(args.get("action") or "")
        spec = CONTROL_BY_ID.get(action_id)
        if spec is None:
            raise WorkflowError("UNKNOWN_ACTION", "板端控制", f"未知板端动作: {action_id}", status_code=400)
        blocked = self.robot_control_block(spec)
        if blocked is not None:
            raise blocked
        if spec.requires_confirm and not self._engine.confirm.consume(
            confirm_token, "robot_control", f"robot_control:{spec.id}"
        ):
            raise ConfirmRequiredError(
                self._engine.confirm.issue(
                    cmd="robot_control",
                    scope_key=f"robot_control:{spec.id}",
                    code=f"ROBOT_{spec.id.upper()}",
                    title=spec.confirm_title,
                    text=spec.confirm_text,
                    confirm_label=spec.confirm_label,
                )
            )

    def _check_capture_preconditions(self) -> GuardResult:
        """Shared readiness + open-batch preconditions for starting a new follow or recording."""
        batch_state = self._engine.state.batch
        fail = next(
            (c for c in self._engine.readiness.evaluate(build_readiness_facts(self._engine)) if not c.pass_),
            None,
        )
        if fail is not None:
            return ("NOT_READY", f"尚未就绪: {fail.name}未通过")
        if batch_state.batch["state"] != "open":
            return ("BATCH_NOT_OPEN", "请先开始本批次")
        if batch_state.applying:
            return ("BUSY", batch_state.applying)
        if batch_state.trial_done():
            return ("TRIAL_DONE", "体验批次只含一段, 请结束体验")
        return None

    def _guard_record_start(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        r = rec.fact.state
        if rec.review is not None:
            return ("PENDING_ACCEPT", "请先确认上一段")
        if rec.orphan is not None and r in ("starting", "recording", "saving"):
            return None  # Offer the session-scoped resolver without allowing a new start.
        if rec.result_unknown:
            return ("RESULT_UNKNOWN", "开录结果未知, 只能刷新状态")
        if st.teleop.restore_required and st.teleop.phase != "standby":
            return ("NOT_STANDBY", "上一段尚未复原, 请先复原再开始下一段")
        if rec.seg is not None:
            return ("BUSY", "已有开录请求尚未完成确认")
        if r == "unknown":
            return ("RECORD_UNKNOWN", "无法读取录制状态, 请检查机器人连接")
        if rec.orphan is None:
            if r == "starting":
                return ("BUSY", "正在开始录制")
            if r == "recording":
                return ("RECORDING_ACTIVE", "正在录制中")
            if r == "saving":
                return ("RECORDING_ACTIVE", "正在保存, 请等待最终结果")
        pre = self._check_capture_preconditions()
        if pre is not None:
            return pre
        if rec.orphan is not None:
            return None  # Reach resolve prompt in execute_command.
        if st.teleop.phase == "restoring":
            return ("IN_TRANSITION", "正在复原, 请等待过渡结束")
        if st.teleop.in_transition():
            return ("RECORD_IN_TRANSITION", "跟随过渡中, 请保持站稳, 过渡结束后再开始录制")
        return None

    def _guard_follow(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        teleop_st = st.teleop
        r = rec.fact.state
        if rec.orphan is not None:
            return ("ORPHAN_RECORDING", "请先处理板端进行中的录制")
        if rec.result_unknown:
            return ("RESULT_UNKNOWN", "请先刷新板端录制状态")
        if teleop_st.restore_required and teleop_st.phase != "standby":
            return ("NOT_STANDBY", "上一段尚未复原, 请先复原再开始下一段")
        if self._engine.teleop.status != "running":
            return ("NO_FRESH_INPUT", "尚未连接输入设备")
        if teleop_st.input_fault_channel is not None:
            return ("NO_FRESH_INPUT", f"{CHANNEL_LABELS[teleop_st.input_fault_channel]}输入已超时, 无法开始跟随")
        if teleop_st.phase == "following":
            return ("ALREADY_FOLLOWING", "已在跟随")
        if teleop_st.phase == "restoring":
            return ("IN_TRANSITION", "正在复原, 请等待过渡结束")
        if r == "saving":
            return ("RECORDING_ACTIVE", "正在保存, 请等待最终结果")
        if teleop_st.phase == "standby" and not self._is_recording_like() and r != "starting":
            if rec.review is not None:
                return ("PENDING_ACCEPT", "请先确认上一段")
            if r == "unknown":
                return ("RECORD_UNKNOWN", "无法读取录制状态, 请检查机器人连接")
            return self._check_capture_preconditions()
        return None

    def _guard_restore(self, _args: dict[str, Any]) -> GuardResult:
        phase = self._engine.state.teleop.phase
        if phase == "restoring":
            return ("BUSY", "正在复原")
        if phase == "standby":
            return ("ALREADY_STANDBY", "目标已在站姿")
        return None

    def _guard_stop_save(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        r = rec.fact.state
        if "wrap_up" in st.activity.pending_cmds:
            return ("BUSY", "正在一键收尾")
        if rec.orphan is not None and r in ("starting", "recording"):
            return None
        if r == "starting":
            return ("BUSY", "正在开始录制, 请等待确认")
        if r == "saving":
            return ("BUSY", "正在保存, 请等待最终结果")
        if not self._is_recording_like():
            return ("NOT_RECORDING", "当前没有进行中的录制")
        return None

    def _guard_wrap_up(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        if any(action in st.activity.pending_cmds for action in ("stop_save", "restore")):
            return ("BUSY", "正在停止录制或复原")
        if rec.orphan is not None:
            return ("ORPHAN_RECORDING", "请先单独确认并停止板端录制")
        if rec.fact.state == "saving":
            return ("BUSY", "正在保存, 请等待最终结果")
        if not self._is_recording_like():
            return ("NOT_RECORDING", "当前没有进行中的录制")
        return None

    def _guard_mark(self, _args: dict[str, Any]) -> GuardResult:
        if not self._is_recording_like() or self._engine.state.recording.seg is None:
            return ("NOT_RECORDING", "仅在录制中可标记")
        return None

    def _guard_refresh_status(self, _args: dict[str, Any]) -> GuardResult:
        if "record_start" in self._engine.state.activity.pending_cmds:
            return ("BUSY", "正在下发开录请求")
        return None

    def _guard_idle_no_review(self) -> GuardResult:
        rec = self._engine.state.recording
        if rec.fact.state not in ("idle", "error") or rec.seg is not None:
            return ("RECORDING_ACTIVE", "录制期间不可执行, 请先停止并保存")
        if rec.review is not None:
            return ("PENDING_ACCEPT", "请先确认上一段")
        return None

    def _guard_calib(self, _args: dict[str, Any]) -> GuardResult:
        base = self._guard_idle_no_review()
        if base is not None:
            return base
        if not self._engine.teleop.device:
            return ("NO_DEVICE", "请先选择输入设备")
        return None

    def _guard_change_wearer(self, _args: dict[str, Any]) -> GuardResult:
        base = self._guard_idle_no_review()
        if base is not None:
            return base
        st = self._engine.state
        if st.teleop.phase != "standby":
            return ("NOT_STANDBY", "目标仍在跟随, 请先复原")
        if st.recording.orphan is not None:
            return ("ORPHAN_RECORDING", f"板端有一段进行中的录制 {st.recording.orphan.session_id}, 处理后才能更换穿戴者")
        return None

    def _guard_review_action(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        if st.recording.review is None:
            return ("NO_REVIEW", "没有待验收的段")
        if any(k in st.activity.pending_cmds for k in ("accept", "defer", "redo")):
            return ("BUSY", "处理中, 请等待结果")
        return None

    def _guard_task_or_trial(self, _args: dict[str, Any]) -> GuardResult:
        batch_state = self._engine.state.batch
        if batch_state.batch["state"] != "draft":
            msg = (
                "体验已开始, 不可再选择任务. 结束体验后在新批次中选择"
                if batch_state.batch.get("trial")
                else "本批次已绑定任务, 不可更换"
            )
            return ("BATCH_LOCKED", msg)
        if batch_state.applying:
            return ("BUSY", batch_state.applying)
        return None

    def _guard_batch_start(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        batch_state = st.batch
        if batch_state.batch["state"] != "draft":
            return ("BATCH_ALREADY_OPEN", "本批次已开始")
        if batch_state.applying:
            return ("BUSY", batch_state.applying)
        if "select_device" in st.activity.pending_cmds or (
            self._engine.teleop.device == "pico" and st.device_ops.pico_service_busy_action is not None
        ):
            return ("BUSY", "正在连接输入设备或检查 PC Service, 请等待结果")
        if st.recording.seg is not None:
            return ("BUSY", "请先确认当前录制结果")
        if batch_state.wizard is not None:
            return ("WIZARD_OPEN", "结束批次向导已打开, 请先关闭向导")
        if not batch_state.batch.get("task_id") and not batch_state.batch.get("trial"):
            return ("NO_TASK", "请先在任务栏为本批次选择任务")
        return None

    def _guard_select_device(self, args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        if st.batch.applying or "exit_teleop" in st.activity.pending_cmds:
            return ("BUSY", "正在开始批次或退出遥操, 请等待结果")
        if args.get("device") == "pico" and st.device_ops.pico_service_busy_action is not None:
            return ("BUSY", "PC Service 操作正在进行, 请等待完成")
        if rec.seg is not None and rec.orphan is None:
            return ("BUSY", "已有开录请求尚未完成确认")
        if rec.orphan is not None:
            if rec.review is not None or st.teleop.phase != "standby":
                return ("RECORDING_ACTIVE", "仅在待录制且目标处于站姿时可更换设备")
            return None
        if rec.fact.state != "idle" or rec.review is not None or st.teleop.phase != "standby":
            return ("RECORDING_ACTIVE", "仅在待录制且目标处于站姿时可更换设备")
        return None

    def _guard_select_robot_mode(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        if rec.fact.state != "idle" or rec.review is not None or st.device_ops.robot_control_busy_action() is not None:
            return ("BUSY", "仅在待录制且无板端操作时可更换使能方式")
        return None

    def _guard_wizard_open(self, _args: dict[str, Any]) -> GuardResult:
        if self._engine.state.batch.applying:
            return ("BUSY", self._engine.state.batch.applying)
        return None

    def _guard_wizard_close(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        if "exit_teleop" in st.activity.pending_cmds:
            return ("BUSY", "正在退出遥操, 请等待结果")
        if st.device_ops.board_service_busy_action == "stop":
            return ("BUSY", "正在停止板端服务, 请等待结果")
        return None

    def _guard_exit_teleop(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        if st.batch.applying or "select_device" in st.activity.pending_cmds:
            return ("BUSY", "正在开始批次或连接输入设备, 请等待结果")
        return None

    def _guard_board_check(self, _args: dict[str, Any]) -> GuardResult:
        if self._engine.state.device_ops.board_service_busy_action is not None:
            return ("BUSY", "板端服务操作正在进行, 请等待完成")
        return None

    def _guard_board_start(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        rec = st.recording
        ops = st.device_ops
        r = rec.fact.state
        if ops.board_service_busy_action is not None:
            return ("BUSY", "板端服务操作正在进行, 请等待完成")
        if ops.robot_control_busy_action() is not None:
            return ("BUSY", "板端使能操作正在进行, 请等待完成")
        if self._is_recording_like() or r in ("starting", "saving") or rec.seg is not None or rec.orphan is not None:
            return ("RECORDING_ACTIVE", "录制或保存期间不可启动板端服务")
        if rec.fact.probe_available and r != "unknown":
            return ("ALREADY_RUNNING", "已连接到板端录制服务, 无需重复启动")
        bs = self._engine.robot.board_sessions
        if bs.state == "running":
            return ("SESSIONS_EXIST", "4 个板端 screen 会话已在运行, 拒绝重复启动")
        if bs.state == "partial":
            return ("SESSIONS_EXIST", "检测到残留板端 screen 会话, 拒绝重复启动; 请先停止板端服务")
        if bs.state == "unknown":
            return ("BOARD_UNKNOWN", "板端 SSH/screen 状态未知, 请先点击重新检查")
        return None

    def _guard_board_stop(self, _args: dict[str, Any]) -> GuardResult:
        if self._engine.state.device_ops.board_service_busy_action is not None:
            return ("BUSY", "板端服务操作正在进行, 请等待完成")
        recording = self._engine.robot.current_status()
        probe_connected = recording.probe_available and recording.state != "unknown"
        bs = self._engine.robot.board_sessions
        if bs.state == "stopped" and not probe_connected:
            return ("ALREADY_STOPPED", "当前未发现运行中的板端会话")
        if bs.state == "unknown" and not probe_connected:
            return ("BOARD_UNKNOWN", "板端 SSH/screen 状态未知, 请先点击重新检查")
        return self.board_stop_safety_guard(bs)

    def _guard_pico_service(self, _args: dict[str, Any]) -> GuardResult:
        st = self._engine.state
        if st.device_ops.pico_service_busy_action is not None or st.batch.applying:
            return ("BUSY", "PC Service 操作正在进行, 请等待完成")
        return None

    def _guard_orphan_stop(self, _args: dict[str, Any]) -> GuardResult:
        rec = self._engine.state.recording
        if rec.orphan is None:
            return ("NO_ORPHAN", "板端已无进行中的录制")
        if not rec.orphan.takeover:
            return ("TAKEOVER_UNSUPPORTED", "页面无法接管这段录制, 请在板端处理")
        if rec.fact.state not in ("starting", "recording"):
            return ("RECORD_UNKNOWN", "未能确认板端仍处于可停止的录制状态")
        return None
