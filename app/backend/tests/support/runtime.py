"""Runtime wiring helpers: swap adapters consistently and read snapshot views."""

from __future__ import annotations

from typing import Any

from rp_app.gateway import AppRuntime


def install(runtime: AppRuntime, **adapters: Any) -> None:
    """Replace adapters on both the runtime and its workflow engine (they must never diverge)."""
    for name, adapter in adapters.items():
        if not hasattr(runtime.workflow, name):
            raise AttributeError(f"workflow engine has no adapter {name!r}")
        setattr(runtime, name, adapter)
        setattr(runtime.workflow, name, adapter)


def check(capture: Any, check_id: str) -> Any:
    """Find one readiness checklist item in a capture snapshot model."""
    return next(item for item in capture.checks if item.id == check_id)


def log_texts(runtime: AppRuntime) -> list[str]:
    return [entry.text for entry in runtime.hub.snapshot().capture.log]


def task_id(runtime: AppRuntime, code: str) -> str:
    """Local id of the mirrored task with recording code ``code`` (platform tasks get UUID ids)."""
    return next(card.id for card in runtime.tasks.list_view().items if card.code == code)
