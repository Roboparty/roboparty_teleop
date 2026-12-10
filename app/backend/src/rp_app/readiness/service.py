"""B5 Readiness evaluation and persisted manual acknowledgements with invalidation rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import RESTORE_NOTE
from ..contracts import (
    ActionSpec,
    AuxDeviceView,
    BoardServiceView,
    ChecklistItemView,
    CheckProblem,
    CheckToggle,
    DeviceSelectView,
    EnableSelectView,
    KeyHint,
    PicoServiceView,
    RobotControlButton,
    RobotControlLastResult,
    RobotControlStepReceipt,
)
from ..robotlink.control import CONTROL_ACTIONS, RobotControlOutcome
from ..store.database import AppStore


DEVICE_LABELS = {"pnlink": "PN-Link", "pico": "PICO"}
CHANNEL_LABELS = {"body": "身体", "left": "左手", "right": "右手"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val)
    except ValueError:
        return None


@dataclass
class ReadinessFacts:
    batch: dict[str, Any] | None
    task_lookup: dict[str, dict[str, Any]]
    rec_state: str
    probe_available: bool
    probe_error: str
    board_services: BoardServiceView | None
    robot_mode: str | None
    robot_control_busy_action: str | None
    robot_control_last: RobotControlOutcome | None
    device: str | None
    device_state: str  # none | connecting | connected | failed
    lanes: dict[str, dict[str, str]]
    aux_dj06: str
    aux_xbox: str
    publish: bool
    teleop_phase: str  # standby | following | restoring | hold
    in_segment: bool
    has_review: bool
    restore_keys: list[KeyHint]
    pico_service: PicoServiceView | None = None


class ReadinessService:
    """Evaluates the 7 readiness checklist items and enforces manual-ack expiry/invalidation."""

    def __init__(self, store: AppStore, *, ack_ttl_s: float = 1800.0) -> None:
        self.store = store
        self.ack_ttl_s = ack_ttl_s
        self._acks: dict[str, dict[str, Any]] = self._load_valid_acks()

    def _load_valid_acks(self) -> dict[str, dict[str, Any]]:
        loaded = self.store.get_acks()
        now = _utc_now()
        out: dict[str, dict[str, Any]] = {}
        for item, row in loaded.items():
            valid_until = _parse_iso(row.get("valid_until"))
            if row.get("checked") and (valid_until is None or valid_until > now):
                out[item] = row
        return out

    def is_checked(self, item: str) -> bool:
        row = self._acks.get(item)
        if not row or not row.get("checked"):
            return False
        valid_until = _parse_iso(row.get("valid_until"))
        if valid_until is not None and valid_until <= _utc_now():
            self.invalidate(item)
            return False
        return True

    def set_ack(self, item: str, checked: bool, *, batch_id: str | None = None, ttl_s: float | None = None) -> None:
        valid_until = None
        if checked and ttl_s is not None:
            valid_until = (_utc_now() + timedelta(seconds=ttl_s)).isoformat(timespec="seconds")
        elif checked and item == "robotReady":
            valid_until = (_utc_now() + timedelta(seconds=self.ack_ttl_s)).isoformat(timespec="seconds")
        self._acks[item] = {"checked": checked, "batch_id": batch_id, "valid_until": valid_until}
        self.store.set_ack(item, checked=checked, batch_id=batch_id, valid_until=valid_until)

    def invalidate(self, *items: str) -> None:
        for item in items:
            if item in self._acks and self._acks[item].get("checked"):
                self._acks[item]["checked"] = False
            self.store.set_ack(item, checked=False, valid_until=None)

    def touch_activity(self) -> None:
        """Extend robotReady validity while the operator is actively capturing."""
        if self.is_checked("robotReady"):
            row = self._acks["robotReady"]
            self.set_ack("robotReady", True, batch_id=row.get("batch_id"), ttl_s=self.ack_ttl_s)

    def evaluate(self, facts: ReadinessFacts) -> list[ChecklistItemView]:
        items: list[ChecklistItemView] = [self._eval_task(facts)]
        items.append(self._eval_link(facts))
        items.append(self._eval_robot(facts))
        dev_item, dev_ok = self._eval_device(facts)
        items.append(dev_item)
        items.append(self._eval_calib(facts, dev_ok))
        items.append(self._eval_preview(facts))
        items.append(self._eval_publish(facts))
        return items

    def all_pass(self, facts: ReadinessFacts) -> bool:
        return all(item.pass_ for item in self.evaluate(facts))

    def _eval_task(self, facts: ReadinessFacts) -> ChecklistItemView:
        b = facts.batch
        if b is None:
            return ChecklistItemView(id="task", no=1, name="任务", method="选择", **{"pass": False}, blocked="正在创建批次…")
        draft = b["state"] == "draft"
        if b.get("trial"):
            actions = [ActionSpec(act="cmd", cmd="trial_cancel", label="改为选择任务")] if draft else []
            hint = (
                "不绑定任务, 只录一段, 跳过批次前检查. 录制数据照常进入待回传."
                if draft
                else "体验批次只录一段, 验收后结束体验."
            )
            return ChecklistItemView(
                id="task",
                no=1,
                name="任务",
                method="选择",
                **{"pass": True},
                summary=f"体验一段 · {b['task']}",
                hint=hint,
                actions=actions,
            )
        if b.get("task_id"):
            task = facts.task_lookup.get(b["task_id"])
            summary = f"{task['name']} · 累计 {task['done']} / {task['target']} 段" if task else str(b.get("task") or "")
            hint = (
                "开始本批次前可在任务栏改选; 开始后本批次与该任务绑定, 不可更换."
                if draft
                else "本批次已绑定该任务, 不可更换."
            )
            return ChecklistItemView(id="task", no=1, name="任务", method="选择", **{"pass": True}, summary=summary, hint=hint)
        return ChecklistItemView(
            id="task",
            no=1,
            name="任务",
            method="选择",
            **{"pass": False},
            problem=CheckProblem(text="请在上方任务栏为本批次选择任务."),
            hint="只想体验一遍采集流程时, 可不绑定任务, 只录一段.",
            actions=[ActionSpec(act="cmd", cmd="trial_select", label="体验一段 (不绑定任务)")],
        )

    def _eval_link(self, facts: ReadinessFacts) -> ChecklistItemView:
        bs = facts.board_services
        starting_or_stopping = bs is not None and bs.busy_action in ("start", "stop")
        link_ok = (
            not starting_or_stopping
            and facts.probe_available
            and facts.rec_state in ("idle", "recording", "saving", "starting")
        )
        if link_ok:
            summary = "已读到录制状态: 待录制" if facts.rec_state == "idle" else f"已读到录制状态: {facts.rec_state}"
            return ChecklistItemView(
                id="link",
                no=2,
                name="机器人链路与录制服务",
                method="自动",
                **{"pass": True},
                summary=summary,
                board_services=bs,
            )

        if bs is not None and bs.busy:
            busy_text = (
                "正在启动板端服务 (可能需要数分钟)…"
                if bs.busy_action == "start"
                else "正在停止板端服务…"
                if bs.busy_action == "stop"
                else "正在检查板端 SSH 与 screen 会话…"
            )
            problem = CheckProblem(object="板端服务", text=busy_text, processing=True)
        elif bs is not None and bs.state == "stopped":
            problem = CheckProblem(
                object="板端服务",
                text="SSH 已连通, 板端服务尚未启动. 可直接点击「启动板端服务」一键拉起 (也兼容板端手动启动).",
            )
        elif bs is not None and bs.state == "partial":
            missing = [s.name for s in bs.sessions if not s.alive]
            missing_desc = f" (缺少: {', '.join(missing)})" if missing else ""
            problem = CheckProblem(
                object="板端服务",
                text=f"检测到部分残留 screen 会话{missing_desc}, 录制服务未就绪. 请查看下方日志或先停止板端服务再重新启动.",
            )
        elif bs is not None and bs.state == "running":
            session_count = len(bs.sessions)
            problem = CheckProblem(
                object="板端服务",
                text=f"{session_count} 个板端 screen 会话已在运行, 等待录制服务上报待录制状态; 若长时间未就绪请查看下方日志或先停止再重启.",
            )
        else:
            detail = (bs.message if bs and bs.message else "") or facts.probe_error or "未连接到机器人. 请检查网线与板端采集服务."
            problem = CheckProblem(object="机器人", text=detail)

        return ChecklistItemView(
            id="link",
            no=2,
            name="机器人链路与录制服务",
            method="自动",
            **{"pass": False},
            problem=problem,
            board_services=bs,
        )

    def _eval_robot(self, facts: ReadinessFacts) -> ChecklistItemView:
        mode = facts.robot_mode
        checked = self.is_checked("robotReady")
        robot_ok = mode in ("web", "board") and checked
        locked = facts.rec_state != "idle" or facts.has_review or facts.robot_control_busy_action is not None
        link_ok = facts.probe_available and facts.rec_state != "unknown"

        controls: list[RobotControlButton] = []
        if mode == "web":
            for spec in CONTROL_ACTIONS:
                is_stop_group = spec.group != "normal"
                busy_this = facts.robot_control_busy_action == spec.id
                busy_normal = facts.robot_control_busy_action in ("enable", "reset", "start_inference")
                reason: str | None = None
                if not link_ok and not is_stop_group:
                    reason = "请先确认机器人链路已连接"
                elif busy_this:
                    reason = "正在执行"
                elif not is_stop_group and facts.board_services and facts.board_services.busy_action in ("start", "stop"):
                    reason = "板端服务正在启停, 请等待结果"
                elif not is_stop_group and busy_normal:
                    reason = "上一个板端操作尚未完成"
                elif not is_stop_group and (facts.rec_state != "idle" or facts.has_review):
                    reason = "录制或待验收期间不可执行"
                controls.append(
                    RobotControlButton(
                        action=spec.id,  # type: ignore[arg-type]
                        label=spec.label,
                        group="stop" if is_stop_group else "normal",
                        enabled=reason is None,
                        busy=busy_this,
                        reason=reason,
                    )
                )

        last_view: RobotControlLastResult | None = None
        if facts.robot_control_last is not None:
            lr = facts.robot_control_last
            last_view = RobotControlLastResult(
                action=lr.action,  # type: ignore[arg-type]
                label=lr.label,
                status=lr.status,  # type: ignore[arg-type]
                message=lr.message,
                updated_at=lr.updated_at,
                steps=[
                    RobotControlStepReceipt(
                        service=s.service,
                        label=s.label,
                        status=s.status,  # type: ignore[arg-type]
                        message=s.message,
                    )
                    for s in lr.steps
                ],
            )

        summary = ""
        if robot_ok:
            summary = "网页分步已下发, 已人工确认" if mode == "web" else "板端已使能, 已人工确认"

        check_toggle: CheckToggle | None = None
        if mode in ("web", "board"):
            check_toggle = CheckToggle(
                field="robotReady",
                label="已使能, 双手已回零, 推理中, 站姿正常, 周围无人",
                checked=checked,
                disabled=facts.robot_control_busy_action is not None,
            )

        hint = ""
        if mode == "web":
            hint = (
                "按真机顺序执行: 使能并回零双手 → 复位关节 → 开始推理. "
                "服务回执记录在下方最近操作 (非实时状态), 不等于急停; 完成后请现场目视核对再勾选确认."
            )
        elif mode == "board":
            hint = "请向板端操作员确认口令后勾选. 链路重连, 遥操重启或长时间暂停后自动取消勾选, 需重新确认."

        return ChecklistItemView(
            id="robot",
            no=3,
            name="机器人使能",
            method="选择 + 确认",
            **{"pass": robot_ok},
            summary=summary,
            hint=hint,
            check=check_toggle,
            enable_select=EnableSelectView(
                value=mode,  # type: ignore[arg-type]
                ok=robot_ok,
                busy=facts.robot_control_busy_action is not None,
                busy_action=facts.robot_control_busy_action,  # type: ignore[arg-type]
                locked=locked,
                lock_reason="仅在待录制且无进行中的板端操作时可更换使能方式",
                controls=controls,
                last_result=last_view,
            ),
        )

    def _eval_device(self, facts: ReadinessFacts) -> tuple[ChecklistItemView, bool]:
        dev_name = DEVICE_LABELS.get(facts.device or "", "")
        bad_channels = [
            ch for ch in ("body", "left", "right")
            if (facts.lanes.get(ch) or {}).get("health") not in ("live", "idle")
        ]
        idle_channels = [
            ch for ch in ("body", "left", "right")
            if (facts.lanes.get(ch) or {}).get("health") == "idle"
        ]
        pico_svc = facts.pico_service if facts.device == "pico" else None
        dev_ok = (
            facts.device in DEVICE_LABELS
            and facts.device_state == "connected"
            and not bad_channels
            and (pico_svc is None or pico_svc.state == "running")
        )

        problem: CheckProblem | None = None
        if not facts.device:
            problem = CheckProblem(text="请选择本批次使用的输入设备.")
        elif pico_svc is not None and (pico_svc.busy_action == "start" or pico_svc.state == "starting"):
            problem = CheckProblem(text="正在启动 XRoboToolkit PC Service…", processing=True)
        elif facts.device_state == "connecting":
            problem = CheckProblem(text=f"正在启动并连接 {dev_name}…", processing=True)
        elif pico_svc is not None and pico_svc.state != "running":
            problem = CheckProblem(
                object="PICO PC Service",
                text=pico_svc.message or "PC Service 未运行, 请先启动后重试.",
            )
        elif facts.device_state == "failed":
            problem = CheckProblem(object=dev_name, text="遥操进程启动失败或已退出. 请检查设备连接后重试.")
        elif bad_channels:
            names = ", ".join(CHANNEL_LABELS[c] for c in bad_channels)
            if facts.device == "pico":
                extra = "请在头显内核对 PC Server 地址、完成校准并开启 Send."
            else:
                extra = "请检查设备连接与数据流."
            problem = CheckProblem(object=f"{dev_name} {names}", text=f"无有效数据. {extra}")

        locked = (
            (facts.rec_state != "idle" and facts.in_segment)
            or facts.has_review
            or facts.teleop_phase != "standby"
        )
        if dev_ok and idle_channels:
            summary = f"{dev_name} 已连接, 身体在线 (手柄静止待机)"
        elif dev_ok:
            summary = f"{dev_name} 已连接, 三路数据有效"
        else:
            summary = ""
        item = ChecklistItemView(
            id="device",
            no=4,
            name="输入设备",
            method="选择 + 自动",
            **{"pass": dev_ok},
            summary=summary,
            problem=problem,
            device_select=DeviceSelectView(
                value=facts.device,  # type: ignore[arg-type]
                state=facts.device_state,  # type: ignore[arg-type]
                ok=dev_ok,
                locked=locked,
                lock_reason="仅在待录制且目标处于站姿时可更换设备",
            ),
            pico_service=pico_svc,
            aux=[
                AuxDeviceView(name="DJ06", state=facts.aux_dj06),  # type: ignore[arg-type]
                AuxDeviceView(name="Xbox", state=facts.aux_xbox),  # type: ignore[arg-type]
            ],
        )
        return item, dev_ok

    def _eval_calib(self, facts: ReadinessFacts, dev_ok: bool) -> ChecklistItemView:
        calibrated = self.is_checked("calibrated")
        method = "人工" if facts.device == "pico" else "引导"
        if not dev_ok and not calibrated:
            return ChecklistItemView(id="calib", no=5, name="标定", method=method, **{"pass": False}, blocked="请先连接输入设备")
        if facts.device == "pico":
            return ChecklistItemView(
                id="calib",
                no=5,
                name="标定",
                method="人工",
                **{"pass": calibrated},
                summary="已在头显内校准" if calibrated else "",
                check=CheckToggle(field="calibrated", label="已在头显内校准", checked=calibrated),
            )
        if not calibrated:
            return ChecklistItemView(
                id="calib",
                no=5,
                name="标定",
                method="引导",
                **{"pass": False},
                problem=CheckProblem(text="尚未标定. 标定前页面会自动让目标复原."),
                actions=[ActionSpec(act="cmd", cmd="calib_open", label="开始标定", primary=True, keys=[KeyHint(dev="键盘", key="C")])],
            )
        return ChecklistItemView(
            id="calib",
            no=5,
            name="标定",
            method="引导",
            **{"pass": True},
            summary="PN-Link 标定完成",
            hint="开始重新标定后原标定作废, 完成后需重新核对预览.",
            actions=[ActionSpec(act="cmd", cmd="calib_open", label="重新标定", keys=[KeyHint(dev="键盘", key="C")])],
        )

    def _eval_preview(self, facts: ReadinessFacts) -> ChecklistItemView:
        calibrated = self.is_checked("calibrated")
        preview_ok = self.is_checked("previewOk")
        if not calibrated and not preview_ok:
            return ChecklistItemView(id="preview", no=6, name="预览核对", method="人工", **{"pass": False}, blocked="请先完成标定")
        actions = [] if preview_ok else [ActionSpec(act="ui", ui="float-open", label="放大查看预览")]
        return ChecklistItemView(
            id="preview",
            no=6,
            name="预览核对",
            method="人工",
            **{"pass": preview_ok},
            summary="预览正常" if preview_ok else "",
            hint="缓慢活动身体和双手, 在实时预览中确认人体与目标对应且无明显抖动. 出现扭曲请重新标定.",
            check=CheckToggle(field="previewOk", label="预览正常", checked=preview_ok),
            actions=actions,
        )

    def _eval_publish(self, facts: ReadinessFacts) -> ChecklistItemView:
        stance_ok = facts.teleop_phase == "standby" or facts.in_segment
        pub_ok = facts.publish and stance_ok
        if pub_ok:
            summary = "发布许可已开, 目标处于站姿" if facts.teleop_phase == "standby" else "发布许可已开 (跟随开始后不检查站姿)"
            return ChecklistItemView(id="publish", no=7, name="发布许可与站姿", method="自动", **{"pass": True}, summary=summary)
        if not facts.publish:
            return ChecklistItemView(
                id="publish",
                no=7,
                name="发布许可与站姿",
                method="自动",
                **{"pass": False},
                problem=CheckProblem(object="发布许可", text="已关闭. 请打开发布许可."),
                actions=[ActionSpec(act="cmd", cmd="publish_toggle", label="打开发布许可", primary=True, keys=[KeyHint(dev="键盘", key="E")])],
            )
        problem = CheckProblem(object="目标", text="正在复原…" if facts.teleop_phase == "restoring" else "不在站姿.")
        actions = [] if facts.teleop_phase == "restoring" else [ActionSpec(act="cmd", cmd="restore", label="复原", keys=facts.restore_keys)]
        hint = "" if facts.teleop_phase == "restoring" else RESTORE_NOTE
        return ChecklistItemView(
            id="publish",
            no=7,
            name="发布许可与站姿",
            method="自动",
            **{"pass": False},
            problem=problem,
            actions=actions,
            hint=hint,
        )
