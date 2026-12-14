"""Standby 3D preview: lifecycle, live-teleop handover, and failure reporting."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

from rp_app.config import AppConfig
from rp_app.gateway import AppRuntime
from rp_app.teleop.preview import StandbyPreviewService
from support.runtime import install

FAKE_PREVIEW_SCRIPT = (
    "import signal, sys, time\n"
    "port = sys.argv[1]\n"
    "print(f'RP1 preview: http://127.0.0.1:{port}', flush=True)\n"
    "signal.signal(signal.SIGINT, lambda *_: sys.exit(0))\n"
    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
    "while True:\n"
    "    time.sleep(0.1)\n"
)


def _assert_preview(runtime: AppRuntime, *, src: str, human: bool) -> None:
    preview = runtime.hub.snapshot().capture.preview
    assert preview.available is True
    assert preview.url == f"/preview/?src={src}"
    assert preview.human is human
    assert preview.publish_off is human  # live teleop was started with publish=False


async def test_standby_preview_service_lifecycle_and_snapshot_fallback(tmp_path: Path, runtime: AppRuntime) -> None:
    script_path = tmp_path / "fake_standby_preview.py"
    script_path.write_text(FAKE_PREVIEW_SCRIPT, encoding="utf-8")
    changes = 0

    def on_change() -> None:
        nonlocal changes
        changes += 1

    standby = StandbyPreviewService(
        runtime.config,
        on_change=on_change,
        command_factory=lambda _cfg_path, port: ([sys.executable, "-u", str(script_path), str(port)], tmp_path),
    )
    install(runtime, standby_preview=standby)

    try:
        await standby.start()
        assert standby.status == "running"
        assert standby.preview_url is not None and standby.preview_url.startswith("http://127.0.0.1:")
        assert standby.instance_id is not None
        assert changes >= 1

        # Before any input device connects, preview serves the 3D standby Viser scene without human data.
        assert runtime.active_preview_url() == standby.preview_url
        _assert_preview(runtime, src=standby.instance_id, human=False)

        # Once live teleop is running with its own Viser URL, preview switches to live teleop.
        await runtime.teleop.start(device="pico", task="pick_cup", publish=False)
        runtime.teleop.facts.preview_url = "http://127.0.0.1:18082"
        assert runtime.active_preview_url() == "http://127.0.0.1:18082"
        _assert_preview(runtime, src=runtime.teleop.run_id, human=True)

        # Stopping teleop seamlessly falls back to the standby 3D preview.
        await runtime.teleop.stop(force=True)
        assert runtime.active_preview_url() == standby.preview_url
        _assert_preview(runtime, src=standby.instance_id, human=False)
    finally:
        await standby.stop()
    assert standby.status == "stopped"
    assert standby.preview_url is None


async def test_preview_log_failure_is_reported_and_does_not_block_runtime_shutdown(mock_cfg: AppConfig) -> None:
    log_dir = mock_cfg.data_dir / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "standby_preview.log").mkdir()
    standby = StandbyPreviewService(mock_cfg)
    await standby.start()
    assert standby.status == "failed"
    assert "日志" in standby.last_error

    rt = AppRuntime(mock_cfg, fast_mock=True)
    install(rt, standby_preview=standby)
    stopped = False
    try:
        await rt.start()
        preview = rt.hub.snapshot().capture.preview
        assert preview.state == "failed"
        assert "日志" in preview.error

        async def fail_background() -> None:
            raise RuntimeError("simulated preview task failure")

        rt._standby_preview_task = asyncio.create_task(fail_background())
        await asyncio.sleep(0)
        await rt.stop()
        stopped = True
        assert rt.robot._ticker is None
    finally:
        if not stopped:
            await rt.stop()
