"""The 7-item capture readiness checklist as a pure function of facts and live manual acks."""

from __future__ import annotations

from collections.abc import Set
from dataclasses import dataclass
from typing import Any

from ..config import RESTORE_NOTE
from ..contracts import (
    ActionSpec,
    AuxDeviceView,
    BoardServiceView,
    ChecklistItemView,
    CheckToggle,
    DeviceSelectView,
    EnableSelectView,
    KeyHint,
    PicoServiceView,
    RobotControlButton,
    RobotControlLastResult,
)
from ..teleop import CHANNELS, DEVICE_LABELS
from .acks import AckItem


@dataclass(frozen=True)
class ReadinessFacts:
    """Everything the checklist needs from the rest of the system, resolved by the workflow."""

    batch: dict[str, Any] | None
    task: dict[str, Any] | None  # the task bound to the batch, if any
    rec_state: str  # unknown | idle | starting | recording | saving | error
    probe_available: bool
    board_services: BoardServiceView | None
    robot_mode: str | None  # web | board
    robot_control_busy_action: str | None
    robot_controls: list[RobotControlButton]  # web-enable buttons, already gated by the workflow guard
    robot_control_last: RobotControlLastResult | None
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
    signed_in: bool = True


# id -> (name, default method); the checklist number follows this order.
_ITEMS: dict[str, tuple[str, str]] = {
    "task": ("任务", "选择"),
    "link": ("机器人链路与录制服务", "自动"),
    "robot": ("机器人使能", "选择 + 确认"),
    "device": ("输入设备", "选择 + 自动"),
    "calib": ("标定", "引导"),
    "preview": ("预览核对", "人工"),
    "publish": ("发布许可与站姿", "自动"),
}
_NO = {item_id: no for no, item_id in enumerate(_ITEMS, start=1)}


def _item(item_id: str, passed: bool, *, method: str | None = None, **fields: Any) -> ChecklistItemView:
    name, default_method = _ITEMS[item_id]
    return ChecklistItemView(
        id=item_id, no=_NO[item_id], name=name, method=method or default_method, pass_=passed, **fields
    )


def evaluate_checklist(facts: ReadinessFacts, checked: Set[AckItem]) -> list[ChecklistItemView]:
    device = _device(facts)
    return [
        _task(facts),
        _link(facts),
        _robot(facts, checked),
        device,
        _calib(facts, checked, device_ok=device.pass_),
        _preview(checked),
        _publish(facts),
    ]


def _task(facts: ReadinessFacts) -> ChecklistItemView:
    b = facts.batch
    if b is None:
        return _item("task", False, blocked="正在创建批次…")
    draft = b["state"] == "draft"
    if b.get("trial"):
        return _item(
            "task",
            True,
            summary=f"体验一段 · {b['task']}",
            hint="不绑定任务, 只录一段, 跳过批次前检查. 录制数据照常进入待回传." if draft else "体验批次只录一段, 验收后结束体验.",
            actions=[ActionSpec(act="cmd", cmd="trial_cancel", label="改为选择任务")] if draft else [],
        )
    if b.get("task_id"):
        task = facts.task
        return _item(
            "task",
            True,
            summary=(
                f"{task['title']} ({task['code']}) · 累计 {task['done']} / {task['target']} 段"
                if task
                else str(b.get("task") or "")
            ),
            hint="开始本批次前可在任务栏改选; 开始后本批次与该任务绑定, 不可更换." if draft else "本批次已绑定该任务, 不可更换.",
            actions=[ActionSpec(act="nav", target=f"/tasks/{b['task_id']}", label="查看任务要求")] if task else [],
        )
    if not facts.signed_in:
        return _item(
            "task",
            False,
            hint="未登录, 无法获取任务. 可以先体验一段.",
            actions=[ActionSpec(act="cmd", cmd="trial_select", label="体验一段 (不绑定任务)")],
        )
    return _item(
        "task",
        False,
        hint="请在上方任务栏为本批次选择任务; 只想体验一遍采集流程时, 可不绑定任务, 只录一段.",
        actions=[
            ActionSpec(act="nav", target="/tasks", label="查看我的任务"),
            ActionSpec(act="cmd", cmd="trial_select", label="体验一段 (不绑定任务)"),
        ],
    )


def _link(facts: ReadinessFacts) -> ChecklistItemView:
    bs = facts.board_services
    services_switching = bs is not None and bs.busy_action in ("start", "stop")
    link_ok = (
        not services_switching
        and facts.probe_available
        and facts.rec_state in ("idle", "recording", "saving", "starting")
    )
    summary = ""
    if link_ok:
        summary = f"已读到录制状态: {'待录制' if facts.rec_state == 'idle' else facts.rec_state}"
    return _item("link", link_ok, summary=summary, board_services=bs)


def _robot(facts: ReadinessFacts, checked: Set[AckItem]) -> ChecklistItemView:
    mode = facts.robot_mode
    busy_action = facts.robot_control_busy_action
    confirmed = "robotReady" in checked
    robot_ok = mode in ("web", "board") and confirmed

    summary = hint = ""
    if mode == "web":
        summary = "网页分步已下发, 已人工确认"
        hint = (
            "按真机顺序执行: 使能并回零双手 → 复位关节 → 开始推理. "
            "服务回执记录在下方最近操作 (非实时状态), 不等于急停; 完成后请现场目视核对再勾选确认."
        )
    elif mode == "board":
        summary = "板端已使能, 已人工确认"
        hint = "请向板端操作员确认口令后勾选. 链路重连, 遥操重启或长时间暂停后自动取消勾选, 需重新确认."

    return _item(
        "robot",
        robot_ok,
        summary=summary if robot_ok else "",
        hint=hint,
        check=CheckToggle(
            field="robotReady",
            label="已使能, 双手已回零, 推理中, 站姿正常, 周围无人",
            checked=confirmed,
            disabled=busy_action is not None,
        )
        if mode in ("web", "board")
        else None,
        enable_select=EnableSelectView(
            value=mode,  # type: ignore[arg-type]
            ok=robot_ok,
            busy=busy_action is not None,
            busy_action=busy_action,  # type: ignore[arg-type]
            locked=facts.rec_state != "idle" or facts.has_review or busy_action is not None,
            lock_reason="仅在待录制且无进行中的板端操作时可更换使能方式",
            controls=facts.robot_controls,
            last_result=facts.robot_control_last,
        ),
    )


def _device(facts: ReadinessFacts) -> ChecklistItemView:
    health = {ch: (facts.lanes.get(ch) or {}).get("health") for ch in CHANNELS}
    pico_svc = facts.pico_service if facts.device == "pico" else None
    dev_ok = (
        facts.device in DEVICE_LABELS
        and facts.device_state == "connected"
        and all(h in ("live", "idle") for h in health.values())
        and (pico_svc is None or pico_svc.state == "running")
    )
    summary = ""
    if dev_ok:
        dev_name = DEVICE_LABELS[facts.device or ""]
        if "idle" in health.values():
            summary = f"{dev_name} 已连接, 身体在线 (手柄静止待机)"
        else:
            summary = f"{dev_name} 已连接, 三路数据有效"
    return _item(
        "device",
        dev_ok,
        summary=summary,
        device_select=DeviceSelectView(
            value=facts.device,  # type: ignore[arg-type]
            state=facts.device_state,  # type: ignore[arg-type]
            ok=dev_ok,
            locked=(facts.rec_state != "idle" and facts.in_segment) or facts.has_review or facts.teleop_phase != "standby",
            lock_reason="仅在待录制且目标处于站姿时可更换设备",
        ),
        pico_service=pico_svc,
        aux=[
            AuxDeviceView(name="DJ06", state=facts.aux_dj06),  # type: ignore[arg-type]
            AuxDeviceView(name="Xbox", state=facts.aux_xbox),  # type: ignore[arg-type]
        ],
    )


def _calib(facts: ReadinessFacts, checked: Set[AckItem], *, device_ok: bool) -> ChecklistItemView:
    calibrated = "calibrated" in checked
    pico = facts.device == "pico"
    method = "人工" if pico else "引导"
    if not device_ok and not calibrated:
        return _item("calib", False, method=method, blocked="请先连接输入设备")
    if pico:
        return _item(
            "calib",
            calibrated,
            method=method,
            summary="已在头显内校准" if calibrated else "",
            check=CheckToggle(field="calibrated", label="已在头显内校准", checked=calibrated),
        )
    keys = [KeyHint(dev="键盘", key="C")]
    if not calibrated:
        return _item(
            "calib",
            False,
            hint="尚未标定. 标定前页面会自动让目标复原.",
            actions=[ActionSpec(act="cmd", cmd="calib_open", label="开始标定", primary=True, keys=keys)],
        )
    return _item(
        "calib",
        True,
        summary="PN-Link 标定完成",
        hint="开始重新标定后原标定作废, 完成后需重新核对预览.",
        actions=[ActionSpec(act="cmd", cmd="calib_open", label="重新标定", keys=keys)],
    )


def _preview(checked: Set[AckItem]) -> ChecklistItemView:
    preview_ok = "previewOk" in checked
    if "calibrated" not in checked and not preview_ok:
        return _item("preview", False, blocked="请先完成标定")
    return _item(
        "preview",
        preview_ok,
        summary="预览正常" if preview_ok else "",
        hint="缓慢活动身体和双手, 在实时预览中确认人体与目标对应且无明显抖动. 出现扭曲请重新标定.",
        check=CheckToggle(field="previewOk", label="预览正常", checked=preview_ok),
        actions=[] if preview_ok else [ActionSpec(act="ui", ui="float-open", label="放大查看预览")],
    )


def _publish(facts: ReadinessFacts) -> ChecklistItemView:
    standby = facts.teleop_phase == "standby"
    if facts.publish and (standby or facts.in_segment):
        summary = "发布许可已开, 目标处于站姿" if standby else "发布许可已开 (跟随开始后不检查站姿)"
        return _item("publish", True, summary=summary)
    if not facts.publish:
        return _item(
            "publish",
            False,
            actions=[
                ActionSpec(
                    act="cmd", cmd="publish_toggle", label="打开发布许可", primary=True, keys=[KeyHint(dev="键盘", key="E")]
                )
            ],
        )
    restoring = facts.teleop_phase == "restoring"
    return _item(
        "publish",
        False,
        actions=[
            ActionSpec(
                act="cmd",
                cmd="restore",
                label="复原中…" if restoring else "复原",
                keys=facts.restore_keys,
                title=RESTORE_NOTE,
                busy=restoring,
                disabled=restoring,
            )
        ],
    )
