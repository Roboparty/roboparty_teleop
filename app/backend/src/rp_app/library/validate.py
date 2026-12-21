"""Shared submission rules (same as the prototype's validate.js), enforced server-side."""

from __future__ import annotations

import math
import re
from typing import Any

OUTCOMES = ("成功", "失败", "中断")
L1_NOT_PASSED = "L1 完整性检查未全部通过 (含回放报告), 不能选择合格"
_RANGE = re.compile(r"^\d{1,2}:\d{2}(\.\d)?\s*-\s*\d{1,2}:\d{2}(\.\d)?$")


def parse_ranges(text: str | None) -> list[str]:
    return [r.strip() for r in re.split(r"[,，;；、\n]+", str(text or "")) if r.strip()]


def _blank(v: Any) -> bool:
    return not str(v or "").strip()


def validate_qc(
    warnings_unacked: int, conclusion: str | None, reason: str, ranges: str, operator: str, *, l1_passed: bool,
) -> dict[str, str]:
    err: dict[str, str] = {}
    if conclusion not in ("passed", "conditional", "rejected"):
        err["conclusion"] = "请选择质检结论"
    if conclusion == "passed" and warnings_unacked:
        err["conclusion"] = "存在未逐条确认\"已确认无影响\"的告警, 不能选择合格"
    if conclusion == "passed" and not l1_passed:
        err["conclusion"] = L1_NOT_PASSED
    if conclusion in ("conditional", "rejected") and _blank(reason):
        err["reason"] = "选择不合格时必须填写原因" if conclusion == "rejected" else "选择有条件可用时必须填写原因"
    if conclusion == "conditional":
        parsed = parse_ranges(ranges)
        if not parsed:
            err["ranges"] = "选择有条件可用时必须填写问题时间段, 如 00:12-00:18"
        elif any(not _RANGE.match(r) for r in parsed):
            err["ranges"] = "时间段格式为 mm:ss-mm:ss, 多段用逗号分隔"
    if _blank(operator):
        err["operator"] = "请填写质检人"
    return err


def validate_archive(confirmed: bool, operator: str) -> dict[str, str]:
    err: dict[str, str] = {}
    if not confirmed:
        err["confirmed"] = "请先勾选确认已留存到团队存储"
    if _blank(operator):
        err["operator"] = "请填写归档人"
    return err


def validate_sheet(outcome: str, wearer: str) -> dict[str, str]:
    err: dict[str, str] = {}
    if outcome not in OUTCOMES:
        err["outcome"] = "请选择采集结论"
    if _blank(wearer):
        err["wearer"] = "请填写穿戴者"
    return err


def validate_smooth(sigma: Any, gap: Any) -> dict[str, str]:
    err: dict[str, str] = {}

    def positive(v: Any) -> bool:
        try:
            if isinstance(v, bool):
                return False
            value = float(v)
            seconds = value / 1000.0
            return math.isfinite(value) and value > 0 and math.isfinite(seconds) and seconds > 0
        except (TypeError, ValueError, OverflowError):
            return False

    if not positive(sigma):
        err["sigma"] = "请输入可表示的有限正数, 如 60"
    if not positive(gap):
        err["gap"] = "请输入可表示的有限正数, 如 100"
    return err
