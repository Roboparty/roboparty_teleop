"""Record-sheet CSV export (backend/docs/data.md §7.2): UTF-8 with BOM, Part III 3.3.2 columns."""

from __future__ import annotations

import csv
import io

from . import fmt, views
from .rules import Facts, capture_outcome, qc_text
from .service import Collected

COLUMNS = (
    "批次名", "任务名", "录制编号", "穿戴者", "输入设备", "开始时间", "结束时间", "时长(s)", "录制结果", "是否已收尾",
    "缺失话题", "队列丢弃", "采集结论", "现场备注", "异常标记", "质检结论", "质检原因/时间段", "质检人", "归档状态", "留存位置", "归档人",
)


def _row(x: Facts) -> list[str]:
    s = x.session or {}
    q = x.qc_latest
    a = x.src.archive
    batch = x.batch if x.batch and not x.batch.get("imported") else None
    closed = s.get("closed_time_ns")
    dur = views.duration_s(s)
    return [
        (batch or {}).get("name") or "",
        views.task_name(x) or "",
        x.id,
        views.wearer(x) or "",
        views.device_label(x) or "",
        fmt.date_time(views.started_ms(x)),
        fmt.date_time(views.ns_to_ms(closed)) if closed else "",
        f"{dur:.1f}" if dur is not None else "",
        str(s.get("status") or ("unreadable" if x.unreadable else "")),
        ("是" if closed else "否") if s else "",
        " ".join(s.get("missing_topics") or []),
        str(s.get("queue_dropped", "")) if s else "",
        capture_outcome(x),
        (x.acc or {}).get("note") or "",
        "; ".join(f"{fmt.elapsed(float(m['elapsed_s']))} {m['tag']}" for m in (x.sheet or {}).get("marks", [])),
        qc_text(q["conclusion"]) if q else "",
        " / ".join(p for p in (" ".join(q.get("ranges") or []), q.get("reason") or "") if p) if q else "",
        (q or {}).get("operator") or "",
        "已归档" if a else "未归档",
        (a or {}).get("location") or "",
        (a or {}).get("operator") or "",
    ]


def sheet_csv(collected: Collected, ids: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for sid in ids:
        x = collected.facts.get(sid)
        if x is not None:
            writer.writerow(_row(x))
    return "﻿" + buf.getvalue()
