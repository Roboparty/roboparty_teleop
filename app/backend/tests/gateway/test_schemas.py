"""OpenAPI and WebSocket schema export (06-engineering.md §6.2-6.3)."""

from __future__ import annotations

from pathlib import Path

from rp_app.export_schemas import export_all


def test_schema_export_writes_openapi_and_stream_schema(tmp_path: Path) -> None:
    openapi_path, ws_path = export_all(tmp_path / "schemas")
    assert openapi_path.is_file() and ws_path.is_file()
    assert "StreamSnapshotMessage" in ws_path.read_text(encoding="utf-8")
