"""B11 test helpers: a TaskService over a temp fixture, fixture editing, and a fake bound batch."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from typing import Any

from rp_app.config import AppConfig, load_config
from rp_app.platform import MockTaskPlatform, demo_fixture
from rp_app.store.database import AppStore
from rp_app.tasks import TaskService


class Fixture:
    """Read-modify-write access to the mock platform's JSON fixture (the "platform database")."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, data: dict[str, Any]) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def task(self, task_id: str) -> dict[str, Any]:
        return next(t for t in self.read()["tasks"] if t["task_id"] == task_id)

    def edit(self, task_id: str, *, bump: bool = True, **fields: Any) -> None:
        data = self.read()
        raw = next(t for t in data["tasks"] if t["task_id"] == task_id)
        raw.update(fields)
        if bump:
            raw["revision"] = int(raw["revision"]) + 1
        self.write(data)


class Harness:
    def __init__(self, tmp: Path, *, now: Callable[[], datetime] | None = None, **cfg: Any) -> None:
        base = load_config(mock_mode=True, data_dir=tmp / "data")
        self.config: AppConfig = replace(base, station_id="station-test", **cfg)
        self.store = AppStore(tmp / "app.db")
        path = self.config.platform_fixture_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(demo_fixture(), ensure_ascii=False), encoding="utf-8")
        self.fixture = Fixture(path)
        self.platform = MockTaskPlatform(path)
        self.changes = 0
        self.service = TaskService(self.config, self.store, self.platform, on_change=self._changed, now_fn=now)

    def _changed(self) -> None:
        self.changes += 1

    def close(self) -> None:
        self.store.close()

    async def sync(self) -> None:
        await self.service.sync.run_once()

    def local_id(self, platform_task_id: str) -> str:
        row = self.store.platform_task_rows(self.service.session.account_id or "")[platform_task_id]
        return row["id"]

    def card(self, platform_task_id: str):
        lid = self.local_id(platform_task_id)
        return next(c for c in self.service.list_view().items if c.id == lid)

    def close_batch(self, platform_task_id: str, valid: int, *, batch_id: str = "b1", name: str = "20261214-上午") -> dict[str, Any]:
        """Persist a closed batch with `valid` accepted segments and enqueue its report like `wizard_close`."""
        lid = self.local_id(platform_task_id)
        row = self.store.task_progress_row(lid)
        assert row is not None
        segments = [
            {"session_id": f"{batch_id}_s{i}", "status": "accepted", "origin": "page", "completion": "成功", "duration_s": 10.0}
            for i in range(valid)
        ]
        closed = {
            "id": batch_id, "name": name, "task_id": lid, "task": row["code"], "trial": False, "device": "pnlink",
            "target": None, "wearer": "李明", "meta": {}, "state": "closed",
            "started_at": "2026-12-14T01:00:00+00:00", "ended_at": "2026-12-14T03:00:00+00:00", "segments": segments,
        }
        self.store.save_batch({**closed, "state": "open"})
        for i, seg in enumerate(segments, start=1):
            self.store.save_segment({**seg, "batch_id": batch_id, "seq": i, "trial": False, "result": "saved"})
        report = self.service.prepare_batch_report(closed)
        assert report is not None
        assert self.store.close_batch_with_report(closed, report) == "committed"
        return report
