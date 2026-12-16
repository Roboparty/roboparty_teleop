"""OpenAPI and WebSocket schema export (06-engineering.md §6.2-6.3)."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import TypeAdapter

from rp_app.contracts import CaptureDeltaMessage, OperatorDeltaMessage, StreamMessage
from rp_app.export_schemas import export_all
from rp_app.gateway import AppRuntime
from support.runtime import authorize


def test_schema_export_writes_openapi_and_stream_schema(tmp_path: Path) -> None:
    openapi_path, ws_path = export_all(tmp_path / "schemas")
    assert openapi_path.is_file() and ws_path.is_file()
    definitions = json.loads(ws_path.read_text(encoding="utf-8"))["$defs"]
    for model, message_type in (
        ("StreamSnapshotMessage", "snapshot"),
        ("CaptureDeltaMessage", "delta"),
        ("OperatorDeltaMessage", "delta"),
        ("StreamEventMessage", "event"),
    ):
        envelope = definitions[model]
        assert "type" in envelope["required"], model
        assert envelope["properties"]["type"]["const"] == message_type, model

    for model, topic, view in (
        ("CaptureDeltaMessage", "capture", "CaptureStateView"),
        ("OperatorDeltaMessage", "operator", "OperatorView"),
    ):
        delta = definitions[model]
        assert {"topic", "data"}.issubset(delta["required"]), model
        assert delta["properties"]["topic"]["const"] == topic, model
        assert delta["properties"]["data"]["$ref"] == f"#/$defs/{view}", model


async def test_state_deltas_carry_the_view_model_of_their_topic(runtime: AppRuntime) -> None:
    await authorize(runtime, "schema-client")
    queue, _ = runtime.hub.subscribe("schema-client")
    while not queue.empty():
        queue.get_nowait()

    runtime.hub.publish_state_change("capture")
    runtime.hub.publish_state_change("operator")

    adapter = TypeAdapter(StreamMessage)
    capture, operator = (adapter.validate_python(queue.get_nowait()) for _ in range(2))
    assert isinstance(capture, CaptureDeltaMessage)
    assert isinstance(operator, OperatorDeltaMessage)
    assert operator.data.holder_id == "schema-client"
    assert operator.data.holder_account == "admin"
