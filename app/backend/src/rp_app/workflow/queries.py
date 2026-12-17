"""Shared read-only domain queries used by guards, controllers, and top-level projections."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..contracts import (
    BoardServiceLastResult,
    BoardServiceView,
    BoardSessionView,
    DiskSummaryView,
    KeyHint,
    PicoServiceView,
    RobotControlButton,
    RobotControlLastResult,
    RobotControlStepReceipt,
)
from ..readiness import ReadinessFacts
from ..robotlink import CONTROL_ACTIONS, NORMAL_GROUP
from .models import AUX_LABELS, KEYS

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


def keys_for(engine: CaptureWorkflowEngine, cmd: str) -> list[KeyHint]:
    mapping = KEYS.get(cmd)
    if not mapping:
        return []
    facts = engine.teleop.facts
    out = [KeyHint(dev="键盘", key=mapping["keyboard"])]
    if facts.aux_dj06 == "connected" and "dj06" in mapping:
        out.append(KeyHint(dev=AUX_LABELS["dj06"], key=mapping["dj06"]))
    elif facts.aux_xbox == "connected" and "xbox" in mapping:
        out.append(KeyHint(dev=AUX_LABELS["xbox"], key=mapping["xbox"]))
    elif engine.teleop.device == "pico" and "pico" in mapping:
        out.append(KeyHint(dev=AUX_LABELS["pico"], key=mapping["pico"]))
    return out


def disk_summary(engine: CaptureWorkflowEngine) -> DiskSummaryView:
    d = engine.robot.last_disk
    per_seg = engine.config.per_seg_gb
    avail = min(d.board_gb, d.local_gb) if d.board_gb is not None else d.local_gb
    segs = int(avail // per_seg) if per_seg > 0 else None
    low = engine.state.activity.disk_low
    return DiskSummaryView(
        board_gb=d.board_gb,
        local_gb=d.local_gb,
        per_seg_gb=per_seg,
        segs=segs,
        low=low,
        message="空间不足会导致保存不完整, 建议先回传并清理." if low else "",
    )


def build_board_service_view(engine: CaptureWorkflowEngine) -> BoardServiceView:
    ops = engine.state.device_ops
    fact = engine.robot.board_sessions
    session_names = tuple(engine.config.robot.sessions)
    sessions = [BoardSessionView(name=s, alive=bool(fact.sessions.get(s, False))) for s in session_names]
    start_hard = engine.guards.check_hard_guard("board_services_start")
    stop_hard = engine.guards.check_hard_guard("board_services_stop")
    last_view: BoardServiceLastResult | None = None
    if ops.board_service_last is not None:
        lr = ops.board_service_last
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
        busy=ops.board_service_busy_action is not None,
        busy_action=ops.board_service_busy_action,  # type: ignore[arg-type]
        checked_at=fact.checked_at,
        message=fact.message,
        can_start=start_hard is None,
        start_reason=start_hard[1] if start_hard else None,
        can_stop=stop_hard is None,
        stop_reason=stop_hard[1] if stop_hard else None,
        default_ego=False,
        requires_password=not engine.config.mock_mode,
        robot_user=engine.config.robot.user,
        robot_host=engine.config.robot.host,
        last_result=last_view,
    )


def build_pico_service_view(engine: CaptureWorkflowEngine) -> PicoServiceView:
    busy_action = engine.state.device_ops.pico_service_busy_action
    fact = engine.pico_service.current_fact()
    busy = busy_action is not None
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
        state="starting" if busy_action == "start" else fact.state,
        managed_by_app=fact.managed_by_app,
        busy=busy,
        busy_action=busy_action,  # type: ignore[arg-type]
        pc_server_ips=list(fact.pc_server_ips),
        checked_at=fact.checked_at,
        message=fact.message,
        log_path=fact.log_path,
        can_start=can_start,
        start_reason=start_reason,
    )


def build_robot_control_buttons(engine: CaptureWorkflowEngine) -> list[RobotControlButton]:
    """Web-enable buttons; availability is the same guard rule the `robot_control` command enforces."""
    ops = engine.state.device_ops
    if ops.robot_mode != "web":
        return []
    inflight = set(ops.robot_controls_inflight.values())
    buttons: list[RobotControlButton] = []
    for spec in CONTROL_ACTIONS:
        busy = spec.id in inflight
        blocked = engine.guards.robot_control_block(spec)
        reason = "正在执行" if busy else blocked.detail.problem if blocked else None
        buttons.append(
            RobotControlButton(
                action=spec.id,  # type: ignore[arg-type]
                label=spec.label,
                group="normal" if spec.group == NORMAL_GROUP else "stop",
                enabled=reason is None,
                busy=busy,
                reason=reason,
            )
        )
    return buttons


def build_robot_control_last_view(engine: CaptureWorkflowEngine) -> RobotControlLastResult | None:
    lr = engine.state.device_ops.robot_control_last
    if lr is None:
        return None
    return RobotControlLastResult(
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


def build_readiness_facts(
    engine: CaptureWorkflowEngine,
    *,
    board_services: BoardServiceView | None = None,
) -> ReadinessFacts:
    st = engine.state
    rec = st.recording
    ops = st.device_ops
    teleop = engine.teleop
    task_id = st.batch.batch.get("task_id") if st.batch.batch else None
    task = engine.tasks.task_info(task_id) if task_id else None
    dev_state = (
        "none"
        if not teleop.device
        else "connecting"
        if teleop.status == "starting"
        else "connected"
        if teleop.status == "running"
        else "failed"
        if teleop.status == "failed"
        else "none"
    )
    in_seg = (
        (st.teleop.phase != "standby" and not st.teleop.restore_required)
        or rec.is_recording_like(teleop_status=teleop.status, teleop_run_id=teleop.run_id)
        or rec.fact.state in ("starting", "saving")
    )
    return ReadinessFacts(
        batch=st.batch.batch,
        task=task,
        rec_state=rec.fact.state,
        probe_available=rec.fact.probe_available,
        board_services=board_services or build_board_service_view(engine),
        robot_mode=ops.robot_mode,
        robot_control_busy_action=ops.robot_control_busy_action(),
        robot_controls=build_robot_control_buttons(engine),
        robot_control_last=build_robot_control_last_view(engine),
        device=teleop.device,
        device_state=dev_state,
        lanes=teleop.facts.effective_lanes(),
        aux_dj06=teleop.facts.aux_dj06,
        aux_xbox=teleop.facts.aux_xbox,
        publish=teleop.facts.publish,
        teleop_phase=st.teleop.phase,
        in_segment=in_seg,
        has_review=rec.review is not None,
        restore_keys=keys_for(engine, "restore"),
        pico_service=build_pico_service_view(engine),
        signed_in=engine.tasks.session.state != "signed_out",
    )


def wizard_step1(engine: CaptureWorkflowEngine) -> tuple[bool, str, bool]:
    st = engine.state
    rec = st.recording
    r = rec.fact.state
    s1_pass = r == "idle" and rec.review is None and rec.seg is None and st.teleop.phase == "standby"
    if rec.is_recording_like(teleop_status=engine.teleop.status, teleop_run_id=engine.teleop.run_id) or r == "starting":
        return False, "仍在录制. 请先停止并保存, 再复原 (可用一键收尾).", True
    if r == "saving":
        return False, "正在保存, 等待最终结果…", False
    if rec.orphan is not None or rec.seg is not None or r != "idle":
        return False, "请先核对板端录制状态和保存结果.", False
    if rec.review is not None:
        return False, "上一段尚未验收. 请先确认或选择稍后补记.", False
    if st.teleop.phase != "standby":
        return False, "机器人仍在跟随. 请先复原.", False
    return s1_pass, "已确认: 没有进行中或待完成的录制, 末段结果已记录.", False
