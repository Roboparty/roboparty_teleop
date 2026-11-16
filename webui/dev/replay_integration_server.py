"""Loopback-only WebUI fixture with real replay workers and disposable MCAP.

Run using preview_start with webui Python; MCAP generation uses .venv-replay.
Teleop/devices remain mock. Only local data operations are allowed by this fixture.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

WEBUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEBUI))
from rp_webui import modes
from rp_webui.app import create_app
from rp_webui.data import DataService
import uvicorn

PORT = 18093


def main():
    with tempfile.TemporaryDirectory(prefix="rp-webui-replay-") as temporary:
        base = Path(temporary)
        root = base / "recordings"
        # Existing test generator produces real schema-v6 MCAP, not fake interfaces.
        code = '''
import hashlib, importlib.util, json, pathlib, sys
teleop, root = map(pathlib.Path, sys.argv[1:])
spec = importlib.util.spec_from_file_location("sample", teleop / "tests/test_replay.py")
sample = importlib.util.module_from_spec(spec); spec.loader.exec_module(sample)
from rp_teleop.recording.replay import build_replay
for name in ("valid_cache", "stale_cache", "incompatible_sdk"):
    session, _ = sample.make_session(root / "generator" / name)
    dest = root / "raw" / name; dest.parent.mkdir(parents=True, exist_ok=True); session.rename(dest)
    output = root / "replay" / name
    rrd, report = build_replay(dest, output)
    if name == "stale_cache":
        report["signature"]["cache_version"] -= 1
    if name == "incompatible_sdk":
        content = bytearray(rrd.read_bytes()); content[4:8] = bytes((0,1,0,0)); rrd.write_bytes(content)
        report.update(rrd_bytes=len(content), rrd_sha256=hashlib.sha256(content).hexdigest())
    (output / "report.json").write_text(json.dumps(report))
'''
        subprocess.run([str(modes.TELEOP_DIR / ".venv-replay/bin/python"), "-I", "-c", code,
                        str(modes.TELEOP_DIR), str(root)], check=True, timeout=60)
        modes.RUNTIME_DIR = base / "runtime"
        modes.LOG_DIR = WEBUI / "logs/replay-browser"
        app = create_app(port=PORT, mock=True)
        hub = app.app.state.hub
        hub.data = DataService(hub.jobs, hub.emit, mock=False)
        original = hub.data._request
        def request(path, payload):
            if payload.get("location") == "robot":
                raise ValueError("测试服务仅允许本地样例，不连接 SSH")
            original(path, {**payload, "local_root": str(root)})
        hub.data._request = request
        state = WEBUI / "runtime/replay-integration.json"
        state.write_text(json.dumps({"base": str(base), "port": PORT}))
        try:
            uvicorn.run(app, host="127.0.0.1", port=PORT)
        finally:
            state.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
