"""Persistent local administrator experience using the normal task/report protocol.

The hardware mode is independent. Only a manual sync creates the single two-segment task.
No recording files, acceptance records or quality results are fabricated here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .mock import MockTaskPlatform, _iso

LOCAL_ADMIN_TASK_ID = "local_admin_experience"


class LocalAdminTaskPlatform(MockTaskPlatform):
    """Local task ledger sharing the fixture adapter's atomic writes and report deduplication."""

    kind = "local"

    def _initial_fixture(self) -> dict[str, Any]:
        return {
            "account": {"account_id": "admin", "display_name": "本地管理员", "role": "admin"},
            "tasks": [],
            "reports": {},
        }

    def ensure_demo_task(self) -> None:
        """Create once under the file lock. Repeated syncs and restarts preserve all progress."""
        with self._lock:
            data = self._read()
            if any(t["task_id"] == LOCAL_ADMIN_TASK_ID for t in data["tasks"]):
                return
            now = _iso(datetime.now())
            data["tasks"] = [{
                "task_id": LOCAL_ADMIN_TASK_ID,
                "revision": 1,
                "code": "admin_experience",
                "title": "本地全流程体验任务",
                "status": "active",
                "target": 2,
                "platform_done": 0,
                "priority": "normal",
                "due_date": None,
                "requirements": {},
                "instruction": (
                    "完成 2 段有效数据采集，每段执行现场允许的安全动作。"
                    "按正常流程完成段验收、批次收尾、回传、质检和归档。"
                ),
                "references": [],
                "note": "admin 本地体验任务，进度保存在本机。同步不会重置或新增任务。",
                "assigned_by": "本地管理员",
                "assigned_at": now,
                "completed_at": None,
                "updated_at": now,
                "assigned": True,
            }]
            self._write(data)
