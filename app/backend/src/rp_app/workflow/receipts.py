"""B6 command outcome classification: maps handler results onto receipt status and error detail."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from ..contracts import ErrorDetail

ReceiptStatus = Literal["confirmed", "failed", "unknown"]
CommandOutcome = tuple[ReceiptStatus, ErrorDetail | None]
OutcomeClassifier = Callable[[dict[str, Any]], CommandOutcome]

_CONFIRMED: CommandOutcome = ("confirmed", None)


def _wrap_up(data: dict[str, Any]) -> CommandOutcome:
    problems = [
        f"{label}失败: {data[field]}"
        for field, label in (("stop_error", "停止并保存"), ("restore_error", "复原"))
        if data.get(field)
    ]
    if not problems:
        return _CONFIRMED
    return "failed", ErrorDetail(
        code="WRAP_UP_FAILED",
        object="一键收尾",
        problem="；".join(problems),
        next_step="请核对板端录制和遥操状态, 再单独处理失败的步骤.",
    )


def _board_services(object_label: str) -> OutcomeClassifier:
    def classify(data: dict[str, Any]) -> CommandOutcome:
        result = data.get("status")
        if result == "unknown":
            return "unknown", ErrorDetail(
                code="BOARD_SERVICES_UNKNOWN",
                object=object_label,
                problem=data["message"],
                next_step="请先点击重新检查, 再决定后续操作.",
            )
        if result == "failed":
            return "failed", ErrorDetail(
                code="BOARD_SERVICES_FAILED", object=object_label, problem=data["message"], next_step="",
            )
        return _CONFIRMED

    return classify


def _pico_service_start(data: dict[str, Any]) -> CommandOutcome:
    if data.get("status") != "failed":
        return _CONFIRMED
    if data.get("teleop_retried"):
        return "failed", ErrorDetail(
            code="TELEOP_START_FAILED",
            object="PICO 遥操",
            problem=data["message"],
            next_step="请检查遥操进程日志后重新选择 PICO.",
        )
    return "failed", ErrorDetail(
        code="PICO_SERVICE_NOT_INSTALLED" if data.get("state") == "not_installed" else "PICO_SERVICE_FAILED",
        object="PICO PC Service",
        problem=data["message"],
        next_step="请按 README 安装或检查 XRoboToolkit PC Service 后重试.",
    )


# Commands whose handler may complete without raising yet still report a partial or uncertain result.
_CLASSIFIERS: dict[str, OutcomeClassifier] = {
    "wrap_up": _wrap_up,
    "board_services_start": _board_services("启动板端服务"),
    "board_services_stop": _board_services("停止板端服务"),
    "pico_service_start": _pico_service_start,
}


def classify_outcome(command: str, data: dict[str, Any]) -> CommandOutcome:
    """Return the receipt status and optional error for a command that completed without raising."""
    classifier = _CLASSIFIERS.get(command)
    return classifier(data) if classifier is not None else _CONFIRMED
