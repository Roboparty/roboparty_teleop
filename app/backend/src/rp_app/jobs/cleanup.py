"""Two-phase cleanup (backend/docs/data.md §5.5): scope preview → frozen plan → confirm → per-item delete.

Robot, cache and local scopes use rp_teleop's own `deletion_plan` / `delete_recording` (path checks,
symlink refusal, identity fingerprints, `.transfer.lock`). Processed outputs are limited to directories
registered in B10 under `processed/`, fingerprinted the same way. Every item is rechecked against live
state right before deletion; deleted items are never rolled back.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

from ..config import AppConfig
from ..contracts.data import (
    BlockedItemView,
    CleanupPlanView,
    CleanupScopeView,
    DataCommandResult,
    PlanItemView,
    PlanObjectView,
    RiskView,
)
from ..library import fmt
from ..library.errors import DataError
from ..library.rules import GATE_CLEANUP, OFFLINE, UNFINALIZED_NO_DELETE, VIEWER_LOCK, Facts, lock_reason
from ..library.tools import load_transfer
from .engine import ItemFailed, ItemHandle, Job, JobItem, RetryLater

if TYPE_CHECKING:
    from ..library.service import DataLibrary
    from .engine import JobEngine

SCOPES: dict[str, dict[str, str]] = {
    "robot": {"label": "删除板端副本", "desc": "板端释放空间, 本机不受影响", "location": "板端"},
    "cache": {"label": "仅清理回放缓存", "desc": "可随时重新生成", "location": "本机"},
    "local": {"label": "删除本机录制及缓存", "desc": "清理本机原始数据, 回放缓存, 暂存与传输记录; 板端不受影响", "location": "本机"},
    "processed": {"label": "清理派生后处理", "desc": "仅清理平滑派生产物, 原始数据不变", "location": "本机"},
}
PERMANENT = "下载时已校验不是备份. 删除永久, 没有回收站"
CONFIRM_TEXT = "删除"


@dataclass
class StoredPlan:
    view: CleanupPlanView
    expected: dict[str, Any]  # item session_id → deletion_plan dict frozen at plan time


def block_reason(x: Facts, scope: str) -> str | None:
    """Why an item may not enter (or stay in) a plan; same rules as `transfer.deletion_plan` plus live guards."""
    if x.in_progress:
        if x.status_unknown:
            return "录制状态未知, 不可清理"
        return "保存中, 不可清理" if x.eff == "saving" else "录制中, 不可清理"
    if x.eff == "unfinalized":
        return UNFINALIZED_NO_DELETE
    if x.unreadable:
        return "元数据损坏, 不可清理"
    if x.active:
        return lock_reason(x)
    if x.gate:
        return GATE_CLEANUP
    if scope == "robot" and not x.robot:
        return "板端无该录制"
    if scope == "robot" and not x.robot_online:
        return OFFLINE
    if scope in ("cache", "local") and x.viewer_locked:
        return VIEWER_LOCK
    if scope == "cache" and not x.replay:
        return "无回放缓存"
    if scope == "local" and not (x.raw or x.incoming or x.replay or x.transfer is not None):
        return "本机无该录制"
    return None


def processed_plan(root: Path, derived_id: str, transfer: Any) -> dict[str, Any]:
    """deletion_plan-style frozen identity for one processed/<derived_id> directory."""
    path = transfer.checked_path(root, "processed", transfer.session_name(derived_id))
    if not path.is_dir():
        raise ValueError(f"No matching data: {derived_id}")
    files = transfer.files_in(path)
    identities = []
    for node in sorted([path, *path.rglob("*")]):
        st = node.stat()
        identities.append([str(node.relative_to(root)), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])
    return {
        "name": derived_id, "cache_only": False,
        "entries": [{"path": str(path.relative_to(root)), "bytes": sum(p.stat().st_size for p in files),
                     "fingerprint": hashlib.sha256(json.dumps(identities).encode()).hexdigest()}],
    }


class CleanupService:
    def __init__(self, config: AppConfig, library: DataLibrary, jobs: JobEngine) -> None:
        self.config = config
        self.library = library
        self.jobs = jobs
        self.transfer = load_transfer(config.teleop_dir)
        self.plans: dict[str, StoredPlan] = {}

    @property
    def root(self) -> Path:
        return self.config.local_recordings_dir

    # -- step 1: scope availability -------------------------------------------------

    async def scopes(self, targets: list[str], derived: list[str]) -> list[CleanupScopeView]:
        if derived:
            return [CleanupScopeView(id="processed", **SCOPES["processed"], available=len(derived), total=len(derived))]
        c = await self.library.collect()
        out = []
        for scope in ("robot", "cache", "local"):
            available, first = 0, None
            for sid in targets:
                x = c.facts.get(sid)
                reason = block_reason(x, scope) if x else "录制不存在, 请刷新列表"
                if reason is None:
                    available += 1
                else:
                    first = first or reason
            out.append(CleanupScopeView(id=scope, **SCOPES[scope], available=available, total=len(targets),  # type: ignore[arg-type]
                                        reason=None if available else first))
        return out

    # -- step 2: frozen plan ---------------------------------------------------------------

    async def create_plan(self, scope: str, targets: list[str]) -> CleanupPlanView:
        if scope not in SCOPES:
            raise DataError(400, "BAD_SCOPE", "清理范围", "未知的清理范围", "重新选择")
        if not targets or any(not t or "*" in t or "/" in t or t.startswith(".") for t in targets) or len(set(targets)) != len(targets):
            raise DataError(400, "EMPTY_TARGETS", "清理计划", "未选择录制或包含非法编号", "请在列表中逐条勾选要清理的录制")
        self._expire()
        c = await self.library.collect(refresh=scope == "robot")
        items: list[PlanItemView] = []
        blocked: list[BlockedItemView] = []
        expected: dict[str, Any] = {}
        risk: dict[str, list[str]] = {"NO_LOCAL_COPY": [], "NOT_ARCHIVED": [], "NOT_INSPECTED": [], "INCOMPLETE_NOT_FORENSIC": []}
        derived_source = {d.derived_id: sid for sid, x in c.facts.items() for d in x.src.derived if d.registered}

        for target in targets:
            if scope == "processed":
                source = derived_source.get(target)
                x = c.facts.get(source) if source else None
                if x is None:
                    blocked.append(BlockedItemView(session_id=target, reason="未在本系统登记的派生目录"))
                    continue
            else:
                source, x = target, c.facts.get(target)
                if x is None:
                    blocked.append(BlockedItemView(session_id=target, reason="录制不存在, 请刷新列表"))
                    continue
            reason = block_reason(x, scope)
            if reason:
                blocked.append(BlockedItemView(session_id=target, reason=reason))
                continue
            try:
                plan = await asyncio.to_thread(self._deletion_plan, scope, target)
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                blocked.append(BlockedItemView(session_id=target, reason=_plan_error(exc)))
                continue
            base = self.config.robot.remote_root.rstrip("/") if scope == "robot" else str(self.root)
            objects = [PlanObjectView(path=f"{base}/{e['path']}", bytes=int(e["bytes"])) for e in plan["entries"]]
            items.append(PlanItemView(session_id=target, source_session_id=source if scope == "processed" else None,
                                      objects=objects, bytes=sum(o.bytes for o in objects)))
            expected[target] = plan
            deletes_raw = scope == "robot" or (scope == "local" and x.raw)
            if scope == "robot" and x.local_state != "present":
                risk["NO_LOCAL_COPY"].append(target)
            if deletes_raw and not x.archived and not x.legacy:
                risk["NOT_ARCHIVED"].append(target)
            if deletes_raw and x.qc_latest is None and not x.legacy and x.eff != "incomplete":
                risk["NOT_INSPECTED"].append(target)
            if scope == "robot" and x.eff == "incomplete":
                risk["INCOMPLETE_NOT_FORENSIC"].append(target)

        risks: list[RiskView] = []
        texts = {
            "NO_LOCAL_COPY": ("danger", "本机没有副本: 删除板端副本后, 系统内将不再有这些录制", "我已知晓这是该录制唯一的副本"),
            "NOT_ARCHIVED": ("warn", "尚未标记已归档 (推荐顺序: 回传 → 质检 → 归档 → 清理)", "我确认在归档前删除"),
            "NOT_INSPECTED": ("warn", "尚未完成回放质检", "我确认在质检前删除"),
            "INCOMPLETE_NOT_FORENSIC": ("danger", "保存不完整 (incomplete) 的录制", "已取证或确认废弃"),
        }
        for code, ids in risk.items():
            if ids:
                level, message, ack = texts[code]
                risks.append(RiskView(code=code, level=level, requires_ack=True, session_ids=ids, message=message, ack=ack))  # type: ignore[arg-type]
        risks.append(RiskView(code="PERMANENT_DELETE", level="info", requires_ack=False, message=PERMANENT))

        now = fmt.ms_now()
        view = CleanupPlanView(
            plan_id=f"plan_{uuid.uuid4().hex[:10]}", scope=scope, scope_label=SCOPES[scope]["label"],  # type: ignore[arg-type]
            target_location=SCOPES[scope]["location"], remote_root=c.ctx.remote_root, robot_host=c.ctx.robot_host,
            created_at=now, expires_at=now + int(self.config.cleanup_plan_ttl_s * 1000),
            items=items, blocked=blocked, risks=risks, total_bytes=sum(i.bytes for i in items),
        )
        self.plans[view.plan_id] = StoredPlan(view=view, expected=expected)
        return view

    def _deletion_plan(self, scope: str, target: str) -> dict[str, Any]:
        if scope == "robot":
            return self.library.remote_channel().query("delete-plan", target)
        if scope == "processed":
            return processed_plan(self.root, target, self.transfer)
        return self.transfer.deletion_plan(self.root, target, cache_only=scope == "cache")

    def _expire(self) -> None:
        now = fmt.ms_now()
        for pid in [p for p, s in self.plans.items() if s.view.expires_at + 3600_000 < now]:
            self.plans.pop(pid, None)

    def get_plan(self, plan_id: str) -> CleanupPlanView:
        stored = self.plans.get(plan_id)
        if stored is None:
            raise DataError(404, "PLAN_NOT_FOUND", "清理计划", "计划不存在或已执行", "请重新发起清理")
        return stored.view

    # -- step 3: execute -------------------------------------------------------------------

    async def execute(self, plan_id: str, ack: list[str], confirm_text: str) -> DataCommandResult:
        stored = self.plans.get(plan_id)
        if stored is None:
            raise DataError(404, "PLAN_NOT_FOUND", "清理计划", "计划不存在或已执行", "请重新发起清理")
        plan = stored.view
        if fmt.ms_now() > plan.expires_at:
            raise DataError(409, "DATA_CHANGED", "清理计划", "计划已超过有效期", "数据已变化, 请刷新列表核对后重新发起清理")
        if confirm_text != CONFIRM_TEXT:
            raise DataError(400, "CONFIRM_TEXT", "确认输入", "未输入\"删除\"", "在输入框中输入\"删除\"两字")
        missing = [r for r in plan.risks if r.requires_ack and r.code not in ack]
        if missing:
            raise DataError(400, "RISK_NOT_ACKED", "风险确认", f"还有 {len(missing)} 项风险未勾选", "逐项勾选风险确认")
        if not plan.items:
            raise DataError(409, "NOTHING_TO_DELETE", "清理计划", "没有可执行的清理项", "关闭后核对被拒原因")
        c = await self.library.collect(refresh=plan.scope == "robot")
        for item in plan.items:
            reason = self._admission(plan, item.session_id, c.facts.get(item.source_session_id or item.session_id), c.ctx)
            if reason:
                raise DataError(409, "CLEANUP_BLOCKED", item.session_id, reason, "解除占用或状态限制后重新生成清理计划")
        self.plans.pop(plan_id, None)  # one plan executes once
        job = self.jobs.create("cleanup", [i.session_id for i in plan.items], {
            "plan": plan.model_dump(), "expected": stored.expected,
        })
        return DataCommandResult(job_id=job.id, accepted=len(plan.items))

    def _admission(self, plan: CleanupPlanView, target: str, x: Facts | None, ctx: Any) -> str | None:
        if x is None:
            return "录制不存在"
        if plan.scope == "robot" and (plan.remote_root != ctx.remote_root or plan.robot_host != ctx.robot_host):
            return "板端来源配置已变化"
        return block_reason(x, plan.scope)

    # -- runner ------------------------------------------------------------------------------

    def wait_reason(self, job: Job, item: JobItem) -> str | None:
        if self.library.context(self.library.remote.last).gate:
            return "等待录制结束"
        return None

    def cancelled_state(self) -> str:
        return "cancelled"

    async def run(self, handle: ItemHandle) -> str | None:
        job, item = handle.job, handle.item
        plan = CleanupPlanView.model_validate(job.options["plan"])
        target = item.session_id
        planned = next((i for i in plan.items if i.session_id == target), None)
        expected = (job.options.get("expected") or {}).get(target)
        if planned is None or expected is None:
            raise ItemFailed("failed", "该项不在清理计划中", "重新生成计划", code="PLAN_NOT_FOUND")
        done = sum(1 for i in job.items if i.state in ("succeeded", "failed", "cancelled", "interrupted"))
        handle.update(f"清理中 {done + 1}/{len(job.items)}")
        source = planned.source_session_id or target
        c = await self.library.collect(exclude_job=job.id, refresh=plan.scope == "robot")
        x = c.facts.get(source)
        reason = self._admission(plan, target, x, c.ctx)
        if reason:
            raise ItemFailed("failed", reason, "解除占用或状态限制后重新生成清理计划", code="CLEANUP_BLOCKED")
        transfer_record = x.transfer if x else None
        try:
            await asyncio.to_thread(self._delete, plan.scope, target, expected)
        except RetryLater:
            raise
        except ValueError as exc:
            text = str(exc)
            if "changed" in text.lower():
                raise ItemFailed("failed", "计划生成后文件发生变化, 已拒绝删除该项", "数据已变化, 请刷新列表核对",
                                 code="DATA_CHANGED") from exc
            raise ItemFailed("failed", text, "刷新列表核对后重新发起清理", code="CLEANUP_FAILED") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ItemFailed("failed", _plan_error(exc), "检查连接或权限后重新发起清理", code="CLEANUP_FAILED") from exc
        records = self.library.records
        if plan.scope == "local" and transfer_record and transfer_record.get("status") == "complete":
            records.append_event(source, "transfer_completed", {
                "host": transfer_record.get("host"), "remote_root": transfer_record.get("remote_root"),
                "completed_at": transfer_record.get("completed_at"),
            })
        if plan.scope == "processed":
            records.forget_derived(target)
        records.append_event(source, "cleanup", {"scope": plan.scope, "bytes": planned.bytes, "target": target})
        if plan.scope == "robot":
            self.library.remote.invalidate()
        self.library.verifier.invalidate(source)
        return "已删除"

    def _delete(self, scope: str, target: str, expected: dict[str, Any]) -> None:
        if scope == "robot":
            self.library.remote_channel().query("delete", json.dumps(expected))
            return
        try:
            lock = self.transfer.transfer_lock(self.root)
            lock.__enter__()
        except ValueError as exc:
            raise RetryLater("等待其他回传完成 (本机录制目录被占用)") from exc
        try:
            if scope == "processed":
                current = processed_plan(self.root, target, self.transfer)
                if current != expected:
                    raise ValueError("Data changed after confirmation; refresh and select again")
                path = self.transfer.checked_path(self.root, *Path(current["entries"][0]["path"]).parts)
                shutil.rmtree(path)
            else:
                self.transfer.delete_recording(self.root, expected)
        finally:
            lock.__exit__(None, None, None)


def _plan_error(exc: BaseException) -> str:
    text = str(exc)
    if isinstance(exc, subprocess.CalledProcessError):
        return "板端操作失败 (SSH 或板端校验未通过)"
    if "not finalized" in text:
        return "录制未明确结束, 不可清理"
    if "No matching data" in text:
        return "该范围下没有可清理的数据"
    if "symlink" in text.lower():
        return "检测到符号链接, 拒绝清理"
    if "Another transfer" in text:
        return "录制目录正被其他回传占用, 请稍后再试"
    return text or exc.__class__.__name__
