"""Operator lease, idempotent command receipts, local-only guard, and access error shape."""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from rp_app.config import AppConfig
from rp_app.gateway import create_app
from support.api import Api

LAN_PEER = ("192.168.1.20", 50000)


def test_operator_lease_and_command_idempotency(api: Api) -> None:
    # Non-operator receives 403 NOT_OPERATOR.
    blocked = api.rejected("batch_rename", {"name": "hijack"}, status=403, client_id="cli-b")
    assert blocked["code"] == "NOT_OPERATOR"

    # Idempotent replay returns the exact same receipt without double execution.
    first = api.ok("batch_rename", {"name": "20261208-专场"}, command_id="idem-rename-1")
    replay = api.ok("batch_rename", {"name": "20261208-另一名"}, command_id="idem-rename-1")
    assert first["rev"] == replay["rev"]
    assert api.capture()["batch"]["name"] == "20261208-专场"

    # Takeover by cli-b succeeds.
    assert api.claim("cli-b").status_code == 200
    api.ok("batch_rename", {"name": "20261208-接管"}, client_id="cli-b")


def test_local_only_guard_covers_http_and_every_websocket(mock_cfg: AppConfig) -> None:
    with TestClient(create_app(mock_cfg, fast_mock=True), client=LAN_PEER) as lan_client:
        assert lan_client.get("/api/v1/health").status_code == 403
        for path in ("/api/v1/stream", "/preview/websocket"):
            with pytest.raises(WebSocketDisconnect) as exc:
                with lan_client.websocket_connect(path):
                    pass
            assert exc.value.code == 1008

    lan_cfg = replace(mock_cfg, allow_lan=True)
    with TestClient(create_app(lan_cfg, fast_mock=True), client=LAN_PEER) as lan_client:
        assert lan_client.get("/api/v1/health").status_code == 200


def test_access_errors_share_flat_error_detail_shape(client: TestClient) -> None:
    api = Api(client)
    missing = client.post("/api/v1/operator/claim")
    assert missing.status_code == 400
    assert missing.json()["code"] == "MISSING_CLIENT_ID"

    assert api.claim().status_code == 200
    blocked = client.post("/api/v1/tasks", json={"id": "t-x", "name": "x", "target": 1}, headers=api.headers("cli-b"))
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "NOT_OPERATOR"
