"""Fixture-backed mock task platform (tasks.md §3.4).

The fixture (`{account, tasks[], reports{}}`) plays the role of the platform database. It is
re-read on every call so it can be edited by hand on site; writes go through a temp file and an
atomic replace under a process-wide lock. A task with `"assigned": false` is a withdrawn
assignment whose reconciliation record is kept so pending reports can still be confirmed.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any

from .base import PlatformProtocolError, PlatformRejected, PlatformUnavailable
from .dto import AssignmentPage, PlatformAccount, PlatformTask, ReportAck, TaskCheckpoint

DEFAULT_ACCOUNT = {"account_id": "op_zhangxiao", "display_name": "张晓", "role": "operator"}

_FILE_LOCKS: dict[str, threading.Lock] = {}
_FILE_LOCKS_GUARD = threading.Lock()


def _file_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _FILE_LOCKS_GUARD:
        return _FILE_LOCKS.setdefault(key, threading.Lock())


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


def demo_fixture(today: date | None = None) -> dict[str, Any]:
    """Built-in demo data matching the frontend prototype (8 tasks, dates relative to today)."""
    d0 = today or datetime.now().astimezone().date()
    now = datetime.now().astimezone()

    def day(offset: int) -> str:
        return (d0 + timedelta(days=offset)).isoformat()

    def at(days_ago: int, hour: int, minute: int = 0) -> str:
        base = datetime.combine(d0 - timedelta(days=days_ago), datetime.min.time()).astimezone()
        return _iso(base.replace(hour=hour, minute=minute))

    def task(**fields: Any) -> dict[str, Any]:
        base = {
            "revision": 1,
            "status": "active",
            "priority": "normal",
            "due_date": None,
            "requirements": {},
            "instruction": "",
            "references": [],
            "note": "",
            "assigned_by": "王组长",
            "completed_at": None,
            "updated_at": _iso(now),
            "assigned": True,
        }
        return {**base, **fields}

    return {
        "account": dict(DEFAULT_ACCOUNT),
        "tasks": [
            task(
                task_id="t_pick_cup", code="pick_cup", title="抓取水杯放入托盘", target=60, platform_done=24,
                priority="high", due_date=day(6), assigned_at=at(6, 10, 12),
                requirements={"device": "pnlink", "hands": "right", "max_sec": 60, "scene": "桌面 · 白色托盘 · 3 种水杯"},
                instruction=(
                    "1. 站在桌前标记点, 右手自然下垂.\n2. 右手抓取桌面上的水杯 (杯口朝上), 抬起约 10 cm.\n"
                    "3. 平稳移动到托盘上方, 放下后松手.\n4. 右手收回到身体右侧, 保持 2 秒后停止录制.\n\n"
                    "每段只抓一个水杯, 水杯位置每段随机变化. 碰倒水杯请标记 \"手滑\" 并记为失败."
                ),
                references=[
                    {"kind": "video", "name": "示范视频: 标准动作", "url": "https://tasks.example.com/ref/pick_cup.mp4"},
                    {"kind": "image", "name": "水杯摆放位置示意", "url": "https://tasks.example.com/ref/pick_cup.png"},
                ],
                note="本周优先完成, 周五前至少 40 段.",
            ),
            task(
                task_id="t_fold_towel", code="fold_towel", title="折叠毛巾", target=40, platform_done=15,
                due_date=day(1), assigned_at=at(8, 9),
                requirements={"device": None, "hands": "both", "max_sec": 90, "scene": "桌面 · 方形毛巾"},
                instruction="1. 双手拿起毛巾两角.\n2. 对折两次, 边角对齐.\n3. 放回桌面中央, 双手离开毛巾后停止录制.",
                references=[{"kind": "video", "name": "示范视频: 对折两次", "url": "https://tasks.example.com/ref/fold_towel.mp4"}],
            ),
            task(
                task_id="t_pour_water", code="pour_water", title="倒水入杯", target=30, platform_done=3,
                due_date=day(-2), assigned_at=at(13, 14, 30), assigned_by="赵工",
                requirements={"device": "pico", "hands": "both", "max_sec": 45, "scene": "桌面 · 水壶与玻璃杯"},
                instruction="左手扶杯, 右手提壶倒水至半杯, 放回水壶.",
                note="需要使用 PICO 头显采集手部细节.",
            ),
            task(
                task_id="t_open_drawer", code="open_drawer", title="拉开抽屉取物", target=50, platform_done=0,
                priority="low", assigned_at=at(4, 16), assigned_by="赵工",
                requirements={"device": "pnlink", "hands": "left", "max_sec": None, "scene": "矮柜 · 第二层抽屉"},
                instruction="左手拉开抽屉, 取出其中的方块, 放到柜面上, 再推回抽屉.",
            ),
            task(
                task_id="t_wipe_table", code="wipe_table", title="擦桌面", target=20, platform_done=8,
                status="paused", due_date=day(16), assigned_at=at(11, 11),
                requirements={"device": None, "hands": "right", "max_sec": 60, "scene": "桌面 · 抹布"},
                instruction="右手持抹布, 从左到右擦拭桌面一遍.",
                note="等待新抹布到货, 暂停采集.",
            ),
            task(
                task_id="t_stack_blocks", code="stack_blocks", title="堆叠积木", target=30, platform_done=30,
                status="completed", due_date=day(-4), assigned_at=at(16, 9, 30), completed_at=at(5, 17, 40),
                requirements={"device": "pnlink", "hands": "both", "max_sec": 60, "scene": "桌面 · 4 块积木"},
                instruction="把 4 块积木按大小从下到上叠成一摞.",
            ),
            task(
                task_id="t_hand_over", code="hand_over", title="递交物品给人", target=40, platform_done=5,
                status="cancelled", due_date=day(4), assigned_at=at(12, 10), assigned_by="赵工",
                requirements={"device": "pnlink", "hands": "right", "max_sec": 60, "scene": "站立 · 对面有人"},
                instruction="右手拿起物品, 递给对面的人.",
                note="安全评审未通过, 任务取消.",
            ),
            task(
                task_id="t_press_button", code="press_button", title="按下按钮", target=25, platform_done=5,
                priority="high", due_date=day(10), assigned_at=at(3, 15),
                requirements={"device": "pnlink", "hands": "right", "max_sec": 30, "scene": "墙面 · 红色按钮"},
                instruction="右手食指按下墙上的按钮并保持 1 秒.",
                references=[{"kind": "doc", "name": "按钮位置与高度说明", "url": "https://tasks.example.com/ref/press_button.pdf"}],
            ),
        ],
        "reports": {},
    }


class MockTaskPlatform:
    """`TaskPlatform` backed by a local JSON fixture; always answers with full lists."""

    kind = "mock"

    def __init__(
        self,
        fixture_path: Path,
        *,
        offline: bool = False,
        account_id: str = "",
        account_name: str = "",
    ) -> None:
        self.fixture_path = Path(fixture_path)
        self.offline = offline
        self._account_id = account_id
        self._account_name = account_name
        self._lock = _file_lock(self.fixture_path)

    # -- fixture IO ---------------------------------------------------------------

    def _initial_fixture(self) -> dict[str, Any]:
        return demo_fixture()

    def ensure_fixture(self) -> None:
        """Write initial data when absent. Never overwrite an existing (possibly broken) file."""
        with self._lock:
            if not self.fixture_path.exists():
                self._write(self._initial_fixture())

    def _read(self) -> dict[str, Any]:
        if not self.fixture_path.exists():
            data = self._initial_fixture()
            self._write(data)
            return data
        try:
            data = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PlatformProtocolError(f"模拟平台夹具 {self.fixture_path} 无法解析: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
            raise PlatformProtocolError(f"模拟平台夹具 {self.fixture_path} 缺少 tasks 列表")
        data.setdefault("reports", {})
        if not isinstance(data["reports"], dict):
            raise PlatformProtocolError(f"模拟平台夹具 {self.fixture_path} 的 reports 不是对象")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.fixture_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fixture_path.with_name(f".{self.fixture_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.fixture_path)

    def _check_online(self) -> None:
        if self.offline:
            raise PlatformUnavailable("任务平台无法连接 (模拟离线)")

    @staticmethod
    def _tasks_by_id(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for raw in data["tasks"]:
            if not isinstance(raw, dict) or not isinstance(raw.get("task_id"), str):
                raise PlatformProtocolError("模拟平台夹具中存在缺少 task_id 的任务")
            out[raw["task_id"]] = raw
        return out

    @staticmethod
    def _checkpoint(data: dict[str, Any], raw: dict[str, Any], requested: list[str]) -> TaskCheckpoint:
        reports = data["reports"]
        task = PlatformTask.from_dict({k: v for k, v in raw.items() if k != "assigned"})
        accepted = [rid for rid in requested if reports.get(rid, {}).get("task_id") == task.task_id]
        return TaskCheckpoint(task=task, checked_report_ids=tuple(requested), accepted_report_ids=tuple(accepted))

    # -- TaskPlatform -------------------------------------------------------------

    async def get_me(self) -> PlatformAccount:
        return await asyncio.to_thread(self._get_me)

    def _get_me(self) -> PlatformAccount:
        self._check_online()
        with self._lock:
            data = self._read()
        account = PlatformAccount.from_dict(data.get("account") or DEFAULT_ACCOUNT)
        if self._account_id or self._account_name:
            account = PlatformAccount(
                account_id=self._account_id or account.account_id,
                display_name=self._account_name or self._account_id or account.display_name,
                role=account.role,
            )
        return account

    async def list_assignments(self, cursor: str | None, pending_reports: dict[str, list[str]]) -> AssignmentPage:
        return await asyncio.to_thread(self._list_assignments, pending_reports)

    def _list_assignments(self, pending_reports: dict[str, list[str]]) -> AssignmentPage:
        self._check_online()
        with self._lock:
            data = self._read()
        by_id = self._tasks_by_id(data)
        items: list[TaskCheckpoint] = []
        removed: list[str] = []
        for task_id, raw in by_id.items():
            if raw.get("assigned", True):
                items.append(self._checkpoint(data, raw, list(pending_reports.get(task_id, []))))
            else:
                removed.append(task_id)
        listed = {cp.task.task_id for cp in items}
        checks = [
            self._checkpoint(data, by_id[task_id], list(ids))
            for task_id, ids in pending_reports.items()
            if task_id not in listed and task_id in by_id
        ]
        return AssignmentPage(
            items=tuple(items),
            removed=tuple(removed),
            cursor=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            full=True,
            report_checks=tuple(checks),
        )

    async def report_batch(self, report: dict[str, Any], report_ids: list[str]) -> ReportAck:
        return await asyncio.to_thread(self._report_batch, report, list(report_ids))

    def _report_batch(self, report: dict[str, Any], report_ids: list[str]) -> ReportAck:
        self._check_online()
        report_id = str(report.get("report_id") or "")
        task_id = str(report.get("task_id") or "")
        if not report_id or not task_id:
            raise PlatformProtocolError("上报缺少 report_id 或 task_id")
        if report_id not in report_ids:
            report_ids = [report_id, *report_ids]
        with self._lock:
            data = self._read()
            by_id = self._tasks_by_id(data)
            existing = data["reports"].get(report_id)
            if existing is not None:
                if existing.get("payload") != report:
                    raise PlatformProtocolError(f"同一上报 {report_id} 携带了不同内容")
                raw = by_id.get(existing.get("task_id", ""))
                if raw is None:
                    raise PlatformProtocolError(f"上报 {report_id} 对应的任务已不存在")
                return ReportAck(report_id=report_id, checkpoint=self._checkpoint(data, raw, report_ids))
            raw = by_id.get(task_id)
            if raw is None:
                raise PlatformRejected("TASK_NOT_FOUND", "任务平台找不到该任务.")
            if raw.get("status") == "cancelled":
                raise PlatformRejected("TASK_CANCELLED", "任务平台拒收: 任务已取消.")
            if report.get("code") != raw.get("code"):
                raise PlatformRejected("CODE_MISMATCH", "任务平台拒收: 该批次的录制代号与任务不一致.")
            valid = report.get("valid_count")
            if isinstance(valid, bool) or not isinstance(valid, int) or valid < 0:
                raise PlatformProtocolError("上报的有效段数不合法")
            raw["platform_done"] = int(raw.get("platform_done", 0)) + valid
            raw["revision"] = int(raw.get("revision", 0)) + 1
            raw["updated_at"] = _iso(datetime.now())
            data["reports"][report_id] = {"task_id": task_id, "payload": report}
            self._write(data)
            return ReportAck(report_id=report_id, checkpoint=self._checkpoint(data, raw, report_ids))

    # -- fixture editing (POST /api/v1/tasks in mock mode) ---------------------------

    def upsert_fixture_task(self, task_id: str, code: str, target: int, platform_done: int = 0) -> None:
        with self._lock:
            data = self._read()
            by_id = self._tasks_by_id(data)
            raw = by_id.get(task_id)
            now = _iso(datetime.now())
            if raw is None:
                data["tasks"].append({
                    "task_id": task_id, "revision": 1, "code": code, "title": code, "status": "active",
                    "target": int(target), "platform_done": int(platform_done), "priority": "normal",
                    "due_date": None, "requirements": {}, "instruction": "", "references": [], "note": "",
                    "assigned_by": "本机", "assigned_at": now, "completed_at": None, "updated_at": now,
                    "assigned": True,
                })
            else:
                raw.update(code=code, target=int(target), assigned=True, updated_at=now)
                raw["revision"] = int(raw.get("revision", 0)) + 1
            self._write(data)
