"""HTTP command client for driving the gateway the way the web frontend does."""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import TYPE_CHECKING, Any
import uuid

from fastapi.testclient import TestClient
import httpx

if TYPE_CHECKING:
    from rp_app.gateway import AppRuntime


class Api:
    """Thin wrapper over ``TestClient`` speaking the ``/api/v1`` command protocol as one operator."""

    def __init__(self, client: TestClient, client_id: str = "cli-a") -> None:
        self.client = client
        self.client_id = client_id

    @property
    def runtime(self) -> AppRuntime:
        """The ``AppRuntime`` behind the app under test."""
        return self.client.app.state.runtime

    def headers(self, client_id: str | None = None) -> dict[str, str]:
        return {"X-RP-Client-Id": client_id or self.client_id}

    def claim(self, client_id: str | None = None) -> httpx.Response:
        return self.client.post("/api/v1/operator/claim", headers=self.headers(client_id))

    def post(
        self,
        cmd: str,
        args: dict[str, Any] | None = None,
        *,
        confirm_token: str | None = None,
        command_id: str | None = None,
        client_id: str | None = None,
    ) -> httpx.Response:
        body: dict[str, Any] = {"command_id": command_id or uuid.uuid4().hex, "args": args or {}}
        if confirm_token:
            body["confirm_token"] = confirm_token
        return self.client.post(f"/api/v1/commands/{cmd}", json=body, headers=self.headers(client_id))

    def ok(self, cmd: str, args: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        """Run a command that must succeed and return its receipt."""
        res = self.post(cmd, args, **kwargs)
        assert res.status_code == 200, res.text
        return res.json()

    def rejected(self, cmd: str, args: dict[str, Any] | None = None, *, status: int = 409, **kwargs: Any) -> dict[str, Any]:
        """Run a command that must be refused with ``status`` and return the error body."""
        res = self.post(cmd, args, **kwargs)
        assert res.status_code == status, res.text
        return res.json()

    def confirm_prompt(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Request a guarded command and return the 409 confirmation prompt."""
        payload = self.rejected(cmd, args)
        assert payload["code"] == "confirm_required", payload
        return payload["confirm"]

    def confirm(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Request, confirm, and run a guarded command; return its receipt."""
        token = self.confirm_prompt(cmd, args)["token"]
        return self.ok(cmd, args, confirm_token=token)

    def task_id(self, code: str) -> str:
        """Local id of the task with recording code ``code`` as listed on the task page."""
        items = self.client.get("/api/v1/tasks/mine", headers=self.headers()).json()["items"]
        return next(item["id"] for item in items if item["code"] == code)

    def state(self) -> dict[str, Any]:
        return self.client.get("/api/v1/state").json()

    def capture(self) -> dict[str, Any]:
        return self.state()["capture"]

    def check(self, check_id: str) -> dict[str, Any]:
        return next(item for item in self.capture()["checks"] if item["id"] == check_id)

    def wait(self, predicate: Callable[[dict[str, Any]], object], *, timeout_s: float = 3.0) -> dict[str, Any]:
        """Poll the capture snapshot until ``predicate(capture)`` holds; return that snapshot."""
        deadline = time.monotonic() + timeout_s
        capture: dict[str, Any] = {}
        while time.monotonic() < deadline:
            capture = self.capture()
            if predicate(capture):
                return capture
            time.sleep(0.02)
        raise AssertionError(f"Condition not met within {timeout_s}s. Last capture mode={capture.get('mode')}")
