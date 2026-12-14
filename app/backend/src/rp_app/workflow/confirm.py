"""Scoped confirmation token management for guarded workflow commands."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any
import uuid

from ..contracts import ConfirmPrompt
from .models import ConfirmRecord, OrphanRecording, WorkflowError

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


class ConfirmManager:
    """Issues, fingerprints, expires, and consumes single-use confirmation tokens."""

    TOKEN_TTL_S = 60.0

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine
        self._tokens: dict[str, ConfirmRecord] = {}

    def issue(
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
        for tok, rec in list(self._tokens.items()):
            if rec.expires_mono <= now:
                self._tokens.pop(tok, None)
        token = uuid.uuid4().hex
        rev = self._engine.get_rev()
        fingerprint = self._fingerprint(cmd, scope_key)
        self._tokens[token] = ConfirmRecord(
            cmd=resolve_cmd or cmd,
            scope_key=scope_key,
            expires_mono=now + self.TOKEN_TTL_S,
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

    def consume(self, token: str | None, cmd: str, scope_key: str) -> bool:
        if not token:
            return False
        rec = self._tokens.pop(token, None)
        if rec is None:
            raise WorkflowError(
                "INVALID_CONFIRM_TOKEN", "确认令牌", "确认令牌无效或已过期.",
                "请重新发起操作并确认.", status_code=409,
            )
        if time.monotonic() > rec.expires_mono:
            raise WorkflowError(
                "EXPIRED_CONFIRM_TOKEN", "确认令牌", "确认已超过 60 秒有效期.",
                "请重新发起操作并确认.", status_code=409,
            )
        if rec.cmd != cmd:
            raise WorkflowError(
                "MISMATCH_CONFIRM_TOKEN", "确认令牌", "确认令牌与当前操作不匹配.",
                "请重新发起操作.", status_code=409,
            )
        if rec.scope_key != scope_key or rec.fingerprint != self._fingerprint(cmd, scope_key):
            raise WorkflowError(
                "STALE_CONFIRM_TOKEN", "确认令牌", "确认期间系统状态已变化.",
                "请核对最新状态后重新操作.", status_code=409,
            )
        return True

    def orphan_prompt(self, orphan: OrphanRecording, cmd: str, action_label: str) -> ConfirmPrompt:
        head = f"板端有一段进行中的录制 {orphan.session_id}, 需先处理才能{action_label}."
        if orphan.takeover:
            return self.issue(
                cmd=cmd,
                scope_key=f"orphan:{orphan.session_id}",
                code="ORPHAN_RECORDING",
                title="板端已有进行中的录制",
                text=f"{head} 这段录制请到数据页补记. 保存完成后, 请再次点击「{action_label}」.",
                confirm_label="停止并保存这段录制",
                resolve_cmd="orphan_stop",
            )
        return self.issue(
            cmd=cmd,
            scope_key=f"orphan:{orphan.session_id}",
            code="ORPHAN_RECORDING",
            title="板端已有进行中的录制",
            text=f"{head} 页面无法接管. 请在板端停止并确认保存结果, 刷新状态后再点击「{action_label}」.",
            confirm_label="已在板端处理, 刷新状态",
            resolve_cmd="orphan_refresh",
        )

    def _fingerprint(self, cmd: str, scope_key: str) -> tuple[Any, ...]:
        st = self._engine.state
        rec = st.recording
        if scope_key.startswith("orphan:"):
            return (rec.fact.session_id, rec.fact.request_id)
        if cmd == "robot_control":
            return (st.device_ops.robot_mode, rec.fact.state, rec.fact.session_id)
        if cmd == "board_services_stop":
            sessions = self._engine.robot.board_sessions
            return (
                self._engine.teleop.status,
                self._engine.robot.current_status().state,
                tuple(sorted(sessions.sessions.items())),
            )
        batch = st.batch.batch
        return (
            batch["id"],
            batch["name"],
            batch.get("task_id"),
            self._engine.teleop.run_id,
            st.teleop.phase,
            self._engine.teleop.facts.publish,
            rec.fact.state,
            rec.fact.session_id,
            st.teleop.input_fault_channel,
        )
