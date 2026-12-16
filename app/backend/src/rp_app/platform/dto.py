"""Upstream account & task platform data objects (backend/docs/tasks.md §3.2).

These are the adapter boundary: B11 never sees HTTP, tokens or fixture files, only these objects.
Parsing is strict; anything that does not match the contract raises `PlatformProtocolError`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from .base import PlatformProtocolError

CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TASK_STATUSES = ("active", "paused", "completed", "cancelled")
PRIORITIES = ("high", "normal", "low")
DEVICES = ("pnlink", "pico")
HANDS = ("left", "right", "both")
REFERENCE_KINDS = ("video", "image", "doc", "link")


@dataclass(frozen=True)
class PlatformAccount:
    account_id: str
    display_name: str
    role: str = "operator"

    @classmethod
    def from_dict(cls, raw: Any) -> PlatformAccount:
        if not isinstance(raw, dict):
            raise PlatformProtocolError("账号信息格式无效")
        account_id = _req_str(raw, "account_id")
        return cls(
            account_id=account_id,
            display_name=str(raw.get("display_name") or account_id),
            role=str(raw.get("role") or "operator"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"account_id": self.account_id, "display_name": self.display_name, "role": self.role}


@dataclass(frozen=True)
class PlatformTask:
    task_id: str
    revision: int
    code: str
    title: str
    status: str
    target: int
    platform_done: int
    priority: str = "normal"
    due_date: str | None = None
    requirements: dict[str, Any] = field(default_factory=dict)
    instruction: str = ""
    references: list[dict[str, str]] = field(default_factory=list)
    note: str = ""
    assigned_by: str | None = None
    assigned_at: str | None = None
    completed_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_dict(cls, raw: Any) -> PlatformTask:
        if not isinstance(raw, dict):
            raise PlatformProtocolError("任务格式无效")
        task_id = _req_str(raw, "task_id")
        code = _req_str(raw, "code")
        if not CODE_RE.match(code):
            raise PlatformProtocolError(f"任务 {task_id} 的录制代号 {code!r} 不合法")
        status = str(raw.get("status") or "active")
        if status not in TASK_STATUSES:
            raise PlatformProtocolError(f"任务 {task_id} 的状态 {status!r} 不合法")
        priority = str(raw.get("priority") or "normal")
        if priority not in PRIORITIES:
            raise PlatformProtocolError(f"任务 {task_id} 的优先级 {priority!r} 不合法")
        target = _req_int(raw, "target", task_id)
        if target < 1:
            raise PlatformProtocolError(f"任务 {task_id} 的目标段数需不小于 1")
        done = _req_int(raw, "platform_done", task_id, default=0)
        if done < 0:
            raise PlatformProtocolError(f"任务 {task_id} 的已结算段数不能为负")
        revision = _req_int(raw, "revision", task_id)
        due = raw.get("due_date")
        if due is not None and (not isinstance(due, str) or not DATE_RE.match(due)):
            raise PlatformProtocolError(f"任务 {task_id} 的截止日期 {due!r} 不合法")
        return cls(
            task_id=task_id,
            revision=revision,
            code=code,
            title=str(raw.get("title") or code),
            status=status,
            target=target,
            platform_done=done,
            priority=priority,
            due_date=due or None,
            requirements=_requirements(raw.get("requirements"), task_id),
            instruction=str(raw.get("instruction") or ""),
            references=_references(raw.get("references"), task_id),
            note=str(raw.get("note") or ""),
            assigned_by=_opt_str(raw.get("assigned_by")),
            assigned_at=_opt_str(raw.get("assigned_at")),
            completed_at=_opt_str(raw.get("completed_at")),
            updated_at=_opt_str(raw.get("updated_at")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "revision": self.revision,
            "code": self.code,
            "title": self.title,
            "status": self.status,
            "target": self.target,
            "platform_done": self.platform_done,
            "priority": self.priority,
            "due_date": self.due_date,
            "requirements": dict(self.requirements),
            "instruction": self.instruction,
            "references": [dict(r) for r in self.references],
            "note": self.note,
            "assigned_by": self.assigned_by,
            "assigned_at": self.assigned_at,
            "completed_at": self.completed_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class TaskCheckpoint:
    """Task definition, cumulative count and report confirmations read in one platform snapshot."""

    task: PlatformTask
    checked_report_ids: tuple[str, ...] = ()
    accepted_report_ids: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> TaskCheckpoint:
        if not isinstance(raw, dict):
            raise PlatformProtocolError("任务 checkpoint 格式无效")
        task = PlatformTask.from_dict(raw.get("task"))
        checked = _str_list(raw.get("checked_report_ids", []), "checked_report_ids")
        accepted = _str_list(raw.get("accepted_report_ids", []), "accepted_report_ids")
        return cls(task=task, checked_report_ids=tuple(checked), accepted_report_ids=tuple(accepted))


@dataclass(frozen=True)
class AssignmentPage:
    items: tuple[TaskCheckpoint, ...]
    removed: tuple[str, ...] = ()
    cursor: str = ""
    full: bool = True
    report_checks: tuple[TaskCheckpoint, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> AssignmentPage:
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
            raise PlatformProtocolError("任务列表响应格式无效")
        return cls(
            items=tuple(TaskCheckpoint.from_dict(i) for i in raw["items"]),
            removed=tuple(_str_list(raw.get("removed", []), "removed")),
            cursor=str(raw.get("cursor") or ""),
            full=bool(raw.get("full", True)),
            report_checks=tuple(TaskCheckpoint.from_dict(i) for i in raw.get("report_checks", []) or []),
        )


@dataclass(frozen=True)
class ReportAck:
    report_id: str
    checkpoint: TaskCheckpoint


# -- parsing helpers ------------------------------------------------------------


def _req_str(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PlatformProtocolError(f"缺少字段 {key}")
    return value.strip()


def _opt_str(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _req_int(raw: dict[str, Any], key: str, task_id: str, *, default: int | None = None) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise PlatformProtocolError(f"任务 {task_id} 的字段 {key} 需为整数")
    return value


def _str_list(value: Any, key: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise PlatformProtocolError(f"字段 {key} 需为字符串列表")
    return list(value)


def _requirements(value: Any, task_id: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PlatformProtocolError(f"任务 {task_id} 的要求格式无效")
    device = value.get("device")
    hands = value.get("hands")
    max_sec = value.get("max_sec")
    if device is not None and device not in DEVICES:
        raise PlatformProtocolError(f"任务 {task_id} 的输入设备 {device!r} 不合法")
    if hands is not None and hands not in HANDS:
        raise PlatformProtocolError(f"任务 {task_id} 的操作手 {hands!r} 不合法")
    if max_sec is not None and (isinstance(max_sec, bool) or not isinstance(max_sec, int) or max_sec <= 0):
        raise PlatformProtocolError(f"任务 {task_id} 的单段上限需为正整数")
    scene = value.get("scene")
    return {
        "device": device,
        "hands": hands,
        "max_sec": max_sec,
        "scene": str(scene) if scene else None,
    }


def _references(value: Any, task_id: str) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlatformProtocolError(f"任务 {task_id} 的参考资料格式无效")
    out: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            raise PlatformProtocolError(f"任务 {task_id} 的参考资料缺少链接")
        kind = str(item.get("kind") or "link")
        out.append({
            "kind": kind if kind in REFERENCE_KINDS else "link",
            "name": str(item.get("name") or item["url"]),
            "url": item["url"],
        })
    return out
