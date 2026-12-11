"""Board services, robot controls, PICO PC service, input devices, and calibration controller."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from ..readiness.service import DEVICE_LABELS
from ..robotlink.board_services import BoardServiceOutcome, validate_password
from ..robotlink.control import CONTROL_BY_ID
from ..teleop.pico_service import PicoServiceFact
from .models import CalibrationState, ConfirmRequiredError, WorkflowError, with_log_path

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


class DeviceController:
    """Owns board service lifecycle, robot control, PICO service, input device startup, and calibration."""

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    # ── Shared teleop / PICO helpers ──────────────────────────────────────

    async def start_teleop(
        self,
        device: str,
        *,
        task_name: str,
        publish: bool,
        save_batch_device: bool = False,
        mark_pico_failed_on_error: bool = False,
    ) -> None:
        teleop = self._engine.teleop
        try:
            overlay = await teleop.start(device=device, task=task_name, publish=publish)
        except Exception as exc:
            if mark_pico_failed_on_error and device == "pico" and teleop.status != "running":
                teleop.status = "failed"
                teleop.last_error = str(exc)
            raise
        st = self._engine.state
        st.teleop.last_task = task_name
        if save_batch_device:
            st.batch.batch["device"] = device
            self._engine.store.save_batch(st.batch.batch)
        if teleop.run_id:
            self._engine.store.record_run_start(
                teleop.run_id,
                device,
                overlay.config_hash if overlay else (teleop.config_hash or ""),
                ["--recording", "--hardware-gate", *(["--publish"] if publish else [])],
            )

    async def _ensure_pico_service(self, who: str) -> PicoServiceFact:
        ops = self._engine.state.device_ops
        ops.pico_service_busy_action = "start"
        self._engine.notify_change()
        try:
            fact = await self._engine.pico_service.ensure_running()
        except Exception as exc:
            message = f"检查或启动 PC Service 失败: {exc}"
            self._engine.append_log(who, message, "error")
            raise WorkflowError(
                "PICO_SERVICE_FAILED", "PICO PC Service", message,
                "请检查 XRoboToolkit PC Service 安装与状态后点击重试.", status_code=500,
            ) from exc
        finally:
            ops.pico_service_busy_action = None
            self._engine.notify_change()

        level = "ok" if fact.state == "running" else "error"
        self._engine.append_log(who, f"启动 PICO PC Service: {with_log_path(fact.message, fact.log_path)}", level)
        return fact

    async def require_pico_service(self, who: str) -> None:
        fact = await self._ensure_pico_service(who)
        if fact.state != "running":
            raise WorkflowError(
                "PICO_SERVICE_FAILED", "PICO PC Service", fact.message,
                "请检查 XRoboToolkit PC Service 安装与状态后点击重试.", status_code=500,
            )

    # ── Board service & robot control commands ────────────────────────────

    async def cmd_board_services_check(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        ops = st.device_ops
        wizard = st.batch.wizard
        ops.board_service_busy_action = "check"
        self._engine.notify_change()
        try:
            fact = await self._engine.robot.check_board_services()
            await self._engine.robot.refresh_disk()
        finally:
            ops.board_service_busy_action = None
        outcome = BoardServiceOutcome(
            action="check",
            label="检查板端会话",
            status="succeeded" if fact.ssh_ok and fact.sessions_known else "failed",
            message=fact.message,
            updated_at=fact.checked_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            log_path=fact.log_path,
            sessions=dict(fact.sessions),
        )
        ops.board_service_last = outcome
        if (
            wizard is not None
            and wizard is st.batch.wizard
            and wizard.get("exited")
            and not wizard.get("board_closed")
            and outcome.status == "succeeded"
            and fact.state == "stopped"
        ):
            wizard["board_closed"] = True
            self._engine.store.save_wizard(st.batch.batch["id"], wizard)
        level = "ok" if outcome.status == "succeeded" else "warn"
        self._engine.append_log(who, f"检查板端会话: {with_log_path(fact.message, fact.log_path)}", level)
        return {"action": "check", "state": fact.state, "ssh_ok": fact.ssh_ok, "message": fact.message}

    async def cmd_board_services_start(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        ops = self._engine.state.device_ops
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
        if not self._engine.config.mock_mode and password is None and args.get("require_password"):
            raise WorkflowError("PASSWORD_REQUIRED", "启动板端服务", "请输入机器人 SSH 用户密码以完成 sudo 验证.")

        ops.board_service_busy_action = "start"
        self._engine.readiness.invalidate("robotReady")
        target = f"{self._engine.config.robot.user}@{self._engine.config.robot.host}"
        script_args = "--capture --ego" if ego_raw else "--capture"
        self._engine.append_log(
            who,
            f"启动板端服务 ({'带 EGO 相机' if ego_raw else '不含 EGO 相机'}): "
            f"将通过 SSH 在 {target} 执行 ./tools/start_rp1_teleop.sh {script_args}, "
            f"拉起 WBC 推理, 手柄, 灵巧手与录制采集服务; 启动可能需要数分钟. "
            f"推理的实时隔离程序需要 sudo 验证, 密码仅用于本次启动, 不保存, 不写入日志.",
        )
        self._engine.notify_change()
        try:
            outcome = await self._engine.robot.start_board_services(ego=ego_raw, password=password)
        finally:
            ops.board_service_busy_action = None
            self._engine.notify_change()
        ops.board_service_last = outcome
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        self._engine.append_log("系统", f"{outcome.label}: {with_log_path(outcome.message, outcome.log_path)}", level)
        self._engine.notify_change()
        if outcome.status == "succeeded":
            try:
                await self._engine.robot.refresh_disk()
            except Exception:
                pass
        return {
            "action": "start",
            "status": outcome.status,
            "message": outcome.message,
            "log_path": outcome.log_path,
            "ego": ego_raw,
        }

    async def cmd_board_services_stop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        ops = st.device_ops
        self._engine.readiness.invalidate("robotReady")
        ops.board_service_busy_action = "stop"
        self._engine.append_log(who, "停止板端服务")
        self._engine.notify_change()
        try:
            outcome = await self._engine.robot.stop_board_services(
                before_stop=self._engine.guards.assert_board_stop_safe
            )
        finally:
            ops.board_service_busy_action = None
            self._engine.notify_change()
        ops.board_service_last = outcome
        if st.batch.wizard is not None and st.batch.wizard.get("exited") and outcome.status == "succeeded":
            st.batch.wizard["board_closed"] = True
            self._engine.store.save_wizard(st.batch.batch["id"], st.batch.wizard)
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        self._engine.append_log("系统", f"{outcome.label}: {with_log_path(outcome.message, outcome.log_path)}", level)
        return {
            "action": "stop",
            "status": outcome.status,
            "message": outcome.message,
            "log_path": outcome.log_path,
        }

    async def cmd_select_robot_mode(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        ops = self._engine.state.device_ops
        mode = str(args.get("mode") or "")
        if mode not in ("web", "board"):
            raise WorkflowError("INVALID_MODE", "使能方式", "使能方式仅支持 web 或 board.")
        if ops.robot_mode == mode:
            return {"mode": mode}
        ops.robot_mode = mode
        self._engine.store.set_setting("robot_mode", mode)
        self._engine.readiness.invalidate("robotReady")
        self._engine.append_log(who, f"选择使能方式: {'网页使能' if mode == 'web' else '板端人工使能'}")
        return {"mode": mode}

    async def cmd_robot_control(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        ops = self._engine.state.device_ops
        action_id = str(args["action"])
        spec = CONTROL_BY_ID[action_id]
        if spec.group != "normal":
            # Stop inference or disable immediately invalidates manual readiness confirmation.
            self._engine.readiness.invalidate("robotReady")
        operation = object()
        ops.robot_controls_inflight[operation] = action_id
        self._engine.append_log(who, f"下发板端控制: {spec.label}")
        self._engine.notify_change()
        try:
            outcome = await self._engine.robot.execute_control(action_id)
        finally:
            ops.robot_controls_inflight.pop(operation)
        ops.robot_control_last = outcome
        level = "ok" if outcome.status == "succeeded" else "warn" if outcome.status == "unknown" else "error"
        step_details = "; ".join(f"{s.label}: {s.message}" for s in outcome.steps if s.message)
        log_text = f"{outcome.label} (服务回执, 非实时状态): {outcome.message}"
        if step_details:
            log_text = f"{log_text} [{step_details}]"
        self._engine.append_log("系统", log_text, level)
        if outcome.status != "succeeded" and spec.group == "normal":
            self._engine.readiness.invalidate("robotReady")
        return {"action": outcome.action, "status": outcome.status, "message": outcome.message}

    async def cmd_set_check(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        field = str(args.get("field") or "")
        value = bool(args.get("value"))
        if field not in ("robotReady", "calibrated", "previewOk"):
            raise WorkflowError("INVALID_FIELD", "确认项", f"不支持的人工确认项: {field}")
        self._engine.readiness.set_ack(field, value, batch_id=self._engine.state.batch.batch["id"])
        if field == "calibrated" and not value:
            self._engine.readiness.invalidate("previewOk")
        labels = {"robotReady": "机器人已就绪", "calibrated": "头显内已校准", "previewOk": "预览正常"}
        self._engine.append_log(who, f"{'确认' if value else '取消确认'}: {labels[field]}")
        return {"field": field, "value": value}

    # ── PICO service, input device & publish commands ─────────────────────

    async def cmd_pico_service_check(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        ops = self._engine.state.device_ops
        ops.pico_service_busy_action = "check"
        self._engine.notify_change()
        try:
            fact = await self._engine.pico_service.check()
        finally:
            ops.pico_service_busy_action = None
        level = "ok" if fact.state == "running" else "error" if fact.state in ("failed", "not_installed") else "warn"
        log_msg = fact.message if fact.state == "running" else with_log_path(fact.message, fact.log_path)
        self._engine.append_log(who, f"检查 PICO PC Service: {log_msg}", level)
        return {
            "action": "check",
            "state": fact.state,
            "installed": fact.installed,
            "message": fact.message,
            "pc_server_ips": list(fact.pc_server_ips),
        }

    async def cmd_pico_service_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        fact = await self._ensure_pico_service(who)
        ok = fact.state == "running"
        message = fact.message
        teleop_retried = False
        if (
            ok
            and self._engine.teleop.device == "pico"
            and self._engine.teleop.status in ("failed", "stopped")
            and st.recording.orphan is None
            and st.batch.wizard is None
            and self._engine.guards.check_hard_guard("select_device", {"device": "pico"}) is None
        ):
            teleop_retried = True
            with self._engine.pending_command("select_device", notify_on_exit=True):
                try:
                    await self.start_teleop(
                        "pico",
                        task_name=str(st.batch.batch.get("task") or "teleop"),
                        publish=self._engine.readiness.is_checked("robotReady"),
                        save_batch_device=True,
                        mark_pico_failed_on_error=True,
                    )
                except Exception as exc:
                    ok = False
                    message = f"PC Service 已运行，重连 PICO 遥操失败: {exc}"
                    self._engine.append_log("系统", message, "error")

        return {
            "action": "start",
            "status": "succeeded" if ok else "failed",
            "state": fact.state,
            "installed": fact.installed,
            "message": message,
            "log_path": fact.log_path,
            "teleop_retried": teleop_retried,
        }

    async def cmd_select_device(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        teleop = self._engine.teleop
        device = str(args.get("device") or "")
        if device not in DEVICE_LABELS:
            raise WorkflowError("INVALID_DEVICE", "输入设备", f"不支持的输入设备: {device}")
        same_active_device = teleop.device == device and teleop.status in ("starting", "running")
        if same_active_device and device != "pico":
            return {"device": device}

        with self._engine.pending_command("select_device", notify_on_enter=False, notify_on_exit=True):
            try:
                if not same_active_device:
                    had = teleop.device is not None
                    self._engine.readiness.invalidate("calibrated", "previewOk")
                    self._engine.append_log(
                        who, f"选择输入设备 {DEVICE_LABELS[device]}" + (" (需重新标定并核对预览)" if had else "")
                    )
                    self._engine.notify_change()

                if device == "pico":
                    if not same_active_device:
                        if teleop.active:
                            await teleop.stop(force=True)
                        teleop.device = "pico"
                    try:
                        await self.require_pico_service(who)
                    except WorkflowError as exc:
                        if not same_active_device:
                            teleop.status = "failed"
                            teleop.last_error = exc.detail.problem
                        raise
                    if st.recording.orphan is not None:
                        raise ConfirmRequiredError(
                            self._engine.confirm.orphan_prompt(st.recording.orphan, "select_device", "选择输入设备")
                        )

                if not same_active_device:
                    await self.start_teleop(
                        device,
                        task_name=str(st.batch.batch.get("task") or "teleop"),
                        publish=self._engine.readiness.is_checked("robotReady"),
                        save_batch_device=True,
                        mark_pico_failed_on_error=True,
                    )
            except (WorkflowError, ConfirmRequiredError):
                raise
            except Exception as exc:
                self._engine.append_log("系统", f"启动 {DEVICE_LABELS[device]} 失败: {exc}", "error")
                raise WorkflowError(
                    "TELEOP_START_FAILED", DEVICE_LABELS[device], str(exc),
                    "请检查设备连接与环境配置.", status_code=500,
                ) from exc
        return {"device": device}

    async def cmd_publish_toggle(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        teleop = self._engine.teleop
        if teleop.status != "running":
            raise WorkflowError(
                "TELEOP_NOT_RUNNING", "发布许可", "遥操进程未运行, 无法切换发布许可.",
                "请先连接输入设备.", status_code=409,
            )
        target = bool(args["enabled"]) if "enabled" in args else (not teleop.facts.publish)
        with self._engine.pending_command("publish_toggle"):
            res = await teleop.publish_set(target)
        if not res.ok:
            raise WorkflowError(
                res.code or "COMMAND_FAILED", "发布许可", res.message,
                "请检查遥操进程状态.", status_code=500,
            )
        self._engine.append_log(
            who,
            "打开发布许可" if teleop.facts.publish else "关闭发布许可",
            "info" if teleop.facts.publish else "warn",
        )
        return {"enabled": teleop.facts.publish}

    # ── PN-Link calibration events & commands ─────────────────────────────

    def handle_calib_event(self, data: dict[str, Any]) -> None:
        st = self._engine.state
        ops = st.device_ops
        phase = data.get("phase")
        if ops.calib is None:
            if phase in ("countdown", "collecting", "waiting"):
                ops.calib = CalibrationState(stage=2, ready=True)
            else:
                return
        if phase == "countdown":
            ops.calib.stage = 2
            ops.calib.pose = str(data.get("pose") or ops.calib.pose or "V-Pose")
            ops.calib.countdown = data.get("countdown")
        elif phase == "collecting":
            ops.calib.stage = 3
            ops.calib.pose = str(data.get("pose") or "B-Pose")
            ops.calib.countdown = None
            ops.calib.progress = int(data.get("progress") or 0)
        elif phase == "waiting":
            ops.calib.stage = 4
            ops.calib.progress = 100
        elif phase == "done":
            ops.calib.stage = 5
            ops.calib.failed = None
            self._engine.readiness.set_ack("calibrated", True, batch_id=st.batch.batch["id"])
            self._engine.readiness.invalidate("previewOk")
            self._engine.append_log("系统", "PN-Link 标定完成, 请核对预览", "ok")
        elif phase == "failed":
            ops.calib.stage = 5
            ops.calib.failed = str(data.get("error") or "标定失败")
            self._engine.readiness.invalidate("calibrated", "previewOk")
            self._engine.append_log("系统", f"标定失败: {ops.calib.failed}", "error")

    async def cmd_calib_open(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        if self._engine.teleop.device == "pico":
            self._engine.readiness.invalidate("calibrated", "previewOk")
            self._engine.append_log(who, "需在头显内重新校准, 并重新核对预览", "warn")
            return {"device": "pico"}
        st.device_ops.calib = CalibrationState(stage=1, ready=False, pose="V-Pose")
        if st.teleop.phase != "standby":
            await self._engine.capture.cmd_restore({}, "系统 (标定前)")
        else:
            self._engine.append_log("系统", "标定前确认目标处于复原状态")
        return {"stage": 1}

    async def cmd_recalibrate(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self.cmd_calib_open(args, who)

    async def cmd_calib_ready(self, args: dict[str, Any], _who: str) -> dict[str, Any]:
        calib = self._engine.state.device_ops.calib
        if calib is None:
            raise WorkflowError("NO_CALIB", "标定", "当前未打开标定引导.", status_code=409)
        calib.ready = bool(args.get("value"))
        return {"ready": calib.ready}

    async def cmd_calib_start(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        calib = self._engine.state.device_ops.calib
        if calib is None or not calib.ready:
            raise WorkflowError("CALIB_NOT_READY", "标定", "请先勾选确认传感器已固定并站到标定位置.", status_code=409)
        self._engine.readiness.invalidate("calibrated", "previewOk")
        calib.stage = 2
        calib.failed = None
        self._engine.append_log(who, "开始 PN-Link 标定")
        res = await self._engine.teleop.send_command("pn_calibrate")
        if not res.ok:
            calib.stage = 5
            calib.failed = res.message
            self._engine.append_log("系统", f"标定启动失败: {res.message}", "error")
            raise WorkflowError("CALIB_FAILED", "标定", res.message, "请重试标定.", status_code=500)
        return {"stage": calib.stage}

    async def cmd_calib_retry(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        self._engine.state.device_ops.calib = CalibrationState(stage=1, ready=False, pose="V-Pose")
        return {"stage": 1}

    async def cmd_calib_close(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        ops = self._engine.state.device_ops
        if ops.calib is not None and 1 < ops.calib.stage < 5:
            self._engine.append_log(who, "取消标定, 本次标定作废, 需重新标定", "warn")
        ops.calib = None
        return {"closed": True}
