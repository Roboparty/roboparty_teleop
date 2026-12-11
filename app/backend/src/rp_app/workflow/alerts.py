"""Pure system alert derivation from current workflow state."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..contracts import BoardServiceView
from ..readiness.service import CHANNEL_LABELS, DEVICE_LABELS
from .queries import build_board_service_view, build_pico_service_view, disk_summary

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


def collect_alerts(engine: CaptureWorkflowEngine) -> list[tuple[str, str, str]]:
    """Derive active (key, level, text) system alerts without mutating workflow state."""
    st = engine.state
    rec = st.recording
    teleop_st = st.teleop
    teleop = engine.teleop
    is_recording_like = rec.is_recording_like(teleop_status=teleop.status, teleop_run_id=teleop.run_id)
    alerts: list[tuple[str, str, str]] = []

    if rec.orphan is not None:
        key = "orphan-takeover" if rec.orphan.takeover else "orphan-board"
        suffix = (
            "采集操作受阻时, 可按弹窗提示停止并保存."
            if rec.orphan.takeover
            else "页面无法接管. 请在板端停止并确认保存结果, 再按弹窗提示刷新状态."
        )
        alerts.append((key, "error", f"进行中的录制: 发现一段进行中的录制 {rec.orphan.session_id}, 不是本页发起的. {suffix}"))

    if rec.fact.state == "unknown" and rec.was_recording:
        alerts.append((
            "rec-unknown",
            "warn",
            "录制状态: 超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制. 检查机器人网线与连接, 恢复后读取状态再决定, 不要重启采集.",
        ))

    bs = build_board_service_view(engine)
    link_ok = (
        st.device_ops.board_service_busy_action not in ("start", "stop")
        and rec.fact.probe_available
        and rec.fact.state in ("idle", "recording", "saving", "starting")
    )
    if not link_ok and not bs.busy and not rec.was_recording:
        _append_board_alert(engine, alerts, bs)

    if teleop.device == "pico":
        _append_pico_alert(engine, alerts)

    if teleop_st.input_fault_channel is not None and teleop.device:
        dev_name = DEVICE_LABELS.get(teleop.device, teleop.device)
        ch_name = CHANNEL_LABELS.get(teleop_st.input_fault_channel, teleop_st.input_fault_channel)
        nxt = (
            "检查设备连接. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾."
            if is_recording_like
            else "检查设备连接. 恢复后点击「重新跟随」, 长时间不恢复则复原."
        )
        alerts.append((f"input-{teleop_st.input_fault_channel}", "error", f"{dev_name} {ch_name}: 输入已中断. {nxt}"))

    if teleop.status == "running" and not teleop.facts.publish:
        alerts.append((
            "publish-off",
            "warn",
            "发布许可: 已关闭, 目标不会发给机器人. 预览, 计时, 录制照常. 需要机器人跟随时打开发布许可.",
        ))

    if teleop.facts.aux_dj06 == "disconnected":
        nxt = (
            "如有进行中的录制, 先用页面停止并保存, 再重连设备."
            if is_recording_like
            else "重连设备后重启遥操."
        )
        alerts.append(("dj06-lost", "warn", f"DJ06: 连接断开. 页面按钮和键盘快捷键仍可用. {nxt}"))

    if st.activity.disk_low:
        disk = disk_summary(engine)
        segs_txt = f"约可再录 {disk.segs} 段" if disk.segs is not None else "请核对磁盘空间"
        alerts.append((
            "disk-low",
            "warn",
            f"磁盘空间: 剩余空间偏低 ({segs_txt}). 空间不足会导致保存不完整. 先去数据页回传并清理, 再继续采集.",
        ))

    if engine.store.write_degraded or engine.store.write_buffer_overflow_count:
        overflow_count = engine.store.write_buffer_overflow_count
        message = "记录单存储: 本地数据库暂不可写, 写入已转入缓冲队列, 不阻塞录制. 请检查磁盘权限与剩余空间."
        if overflow_count:
            message = (
                f"记录单存储: 缓冲队列已满, 有 {overflow_count} 组写入未能排队并可能丢失. "
                "请立即检查磁盘权限与剩余空间, 并核对本地记录."
            )
        alerts.append(("db-degraded", "warn", message))

    return alerts


def _append_board_alert(
    engine: CaptureWorkflowEngine,
    alerts: list[tuple[str, str, str]],
    bs: BoardServiceView,
) -> None:
    rec = engine.state.recording.fact
    if bs.state == "stopped":
        alerts.append((
            "board-stopped",
            "warn",
            "板端服务: SSH 已连通, 板端服务尚未启动. 点击「启动板端服务」一键拉起 (也兼容板端手动启动).",
        ))
    elif bs.state == "partial":
        missing = [s.name for s in bs.sessions if not s.alive]
        missing_desc = f" (缺少: {', '.join(missing)})" if missing else ""
        alerts.append((
            "board-partial",
            "warn",
            f"板端服务: 检测到部分残留 screen 会话{missing_desc}, 录制服务未就绪. 请先停止板端服务再重新启动.",
        ))
    elif bs.state == "running" or (not bs.checked_at and not bs.message and rec.probe_error):
        detail = rec.probe_error or rec.error
        board_context = "板端会话正在运行, 但" if bs.state == "running" else ""
        diagnostic = f" {detail}" if detail else ""
        alerts.append((
            "recording-probe-error" if detail else "recording-probe-unavailable",
            "warn",
            f"录制状态: {board_context}未收到有效录制状态.{diagnostic} 请检查本机 ROS 2 环境与录制服务, 再点击「重新检查」.",
        ))
    elif bs.state == "unknown" and (bs.checked_at or bs.message):
        detail = bs.message or rec.probe_error or rec.error or "未连接到机器人."
        alerts.append(("board-unknown", "error", f"板端服务: {detail} 请检查网线与供电后点击「重新检查」."))


def _append_pico_alert(
    engine: CaptureWorkflowEngine,
    alerts: list[tuple[str, str, str]],
) -> None:
    teleop_st = engine.state.teleop
    teleop = engine.teleop
    ps = build_pico_service_view(engine)
    if not ps.busy and ps.state in ("stopped", "failed", "not_installed"):
        is_err = ps.state in ("failed", "not_installed")
        log_hint = (
            f" 日志: {ps.log_path}."
            if is_err and ps.log_path and ps.log_path not in (ps.message or "")
            else ""
        )
        nxt = (
            "请先安装 XRoboToolkit PC Service 后重新检查."
            if ps.state == "not_installed"
            else "点击「启动 PC Service」或排查后重新检查."
        )
        alerts.append((
            f"pico-{ps.state}",
            "error" if is_err else "warn",
            f"PICO PC Service: {ps.message or 'PC Service 未运行.'}{log_hint} {nxt}",
        ))
    elif teleop.status == "running" and ps.state == "running" and teleop_st.input_fault_channel is None:
        bad_pico = [
            CHANNEL_LABELS[ch]
            for ch in ("body", "left", "right")
            if teleop.facts.effective_lane_health(ch) not in ("live", "idle")
        ]
        if bad_pico:
            alerts.append((
                "pico-lanes",
                "warn",
                f"PICO {', '.join(bad_pico)}: 无有效数据. 请在头显内核对 PC Server 地址, 完成校准并开启 Send.",
            ))
