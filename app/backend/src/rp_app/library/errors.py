"""Data-module command errors rendered as `DataErrorDetail` bodies."""

from __future__ import annotations

from typing import Any


class DataError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        object: str,
        problem: str,
        next_step: str,
        *,
        fields: dict[str, str] | None = None,
        skipped: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(problem)
        self.status = status
        self.body: dict[str, Any] = {"code": code, "object": object, "problem": problem, "next_step": next_step}
        if fields:
            self.body["fields"] = fields
        if skipped is not None:
            self.body["skipped"] = skipped


def not_found(session_id: str) -> DataError:
    return DataError(404, "NOT_FOUND", session_id, "录制不存在", "刷新列表核对")


def invalid(object: str, fields: dict[str, str]) -> DataError:
    return DataError(400, "VALIDATION", object, "提交校验未通过", "按提示修改", fields=fields)


def write_failed(object: str, problem: str) -> DataError:
    return DataError(503, "WRITE_FAILED", object, problem, "本机数据库暂不可写, 请检查磁盘后重试")
