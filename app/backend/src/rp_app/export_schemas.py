"""Export REST OpenAPI schema and B2 WebSocket stream JSON Schema for frontend typegen."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
from typing import Any

from .config import load_config
from .contracts import StreamSchemaBundle
from .gateway.app import create_app


def export_all(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rp_app_schema_") as tmp:
        cfg = load_config(mock_mode=True, data_dir=Path(tmp))
        app = create_app(cfg)
        try:
            openapi_spec = app.openapi()
        finally:
            app.state.runtime.store.close()
    return (
        _write_json(output_dir / "openapi.json", openapi_spec),
        _write_json(output_dir / "ws-stream.schema.json", StreamSchemaBundle.model_json_schema(by_alias=True)),
    )


def _write_json(path: Path, doc: dict[str, Any]) -> Path:
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Export OpenAPI and WS JSON Schemas from rp_app")
    parser.add_argument("--out", type=Path, required=True, help="Directory to write schema files")
    args = parser.parse_args()
    openapi_path, ws_schema_path = export_all(args.out)
    print(f"Exported {openapi_path} and {ws_schema_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
