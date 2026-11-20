"""Run the real web app on an isolated loopback port and drive its mock UI.

Run from webui: python dev/browser_smoke.py
No device/network management commands are executed. Screenshots go to logs/.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

WEBUI = Path(__file__).resolve().parents[1]


def main():
    from playwright.sync_api import sync_playwright, expect

    with tempfile.TemporaryDirectory(prefix="rp-webui-browser-") as temporary:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        env = dict(os.environ, RP_MOCK_FAST="1", PYTHONUNBUFFERED="1")
        # Runtime files and server logs stay inside this smoke run's private directory.
        code = (
            "import pathlib,uvicorn; from rp_webui import modes; "
            f"modes.RUNTIME_DIR=pathlib.Path({temporary!r})/'runtime'; "
            f"modes.LOG_DIR=pathlib.Path({temporary!r})/'logs'; "
            "from rp_webui.app import create_app; "
            f"uvicorn.run(create_app(port={port},mock=True),host='127.0.0.1',port={port},log_level='warning')"
        )
        log = Path(temporary) / "server.log"
        with log.open("w", encoding="utf-8") as output:
            server = subprocess.Popen([sys.executable, "-u", "-c", code], cwd=WEBUI, env=env,
                                      stdout=output, stderr=subprocess.STDOUT)
            try:
                url = f"http://127.0.0.1:{port}"
                for _ in range(150):
                    if server.poll() is not None:
                        raise RuntimeError(log.read_text(encoding="utf-8"))
                    try:
                        with urlopen(url, timeout=.2):
                            break
                    except OSError:
                        time.sleep(.1)
                else:
                    raise RuntimeError("mock server startup timeout")
                with sync_playwright() as p:
                    # Reuse installed Edge on Windows; Linux uses Playwright Chromium.
                    browser = p.chromium.launch(headless=True, **({"channel": "msedge"} if os.name == "nt" else {}))
                    page = browser.new_page(viewport={"width": 1360, "height": 1000})
                    errors = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    page.goto(url)
                    expect(page.locator("#startBtn")).to_be_enabled()
                    page.locator("#navDevices").click()
                    page.locator("#deviceCheck").click()
                    expect(page.locator("#deviceResults")).to_contain_text("检查通过")
                    page.locator("#robotStart").click()
                    page.locator("#modalOk").click()
                    expect(page.locator("#managementLatest")).to_contain_text("模拟启动")
                    page.locator("#robotStop").click()
                    page.locator("#modalOk").click()
                    expect(page.locator("#deviceResults")).to_contain_text("capture")
                    screenshot = WEBUI / "logs" / "devices-smoke.png"
                    screenshot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(screenshot), full_page=True)
                    page.locator("#navData").click()
                    page.locator("#dataRefresh").click()
                    expect(page.locator("#dataList")).to_contain_text("20260101_120000_demo")
                    page.locator('[data-operation="download"]').first.click()
                    expect(page.locator("#managementLatest")).to_contain_text("下载录制 · 完成")
                    page.locator("#dataLocal").click()
                    expect(page.locator('[data-operation="replay"]')).to_be_enabled()
                    page.locator('[data-operation="replay"]').click()
                    expect(page.locator("#replayOpen")).to_be_visible(timeout=15000)
                    viewer = browser.new_page()
                    viewer.goto(page.locator("#replayOpen").get_attribute("href"))
                    expect(viewer.locator("body")).not_to_be_empty()
                    viewer.close()
                    page.locator("#replayStop").click()
                    expect(page.locator("#replayOpen")).to_be_hidden()
                    page.screenshot(path=str(WEBUI / "logs" / "data-smoke.png"), full_page=True)
                    page.locator('[data-operation="delete"]').click()
                    expect(page.locator("#modal")).to_be_visible()
                    page.locator("#modalCancel").click()
                    expect(page.locator('[data-operation="delete"]')).to_be_visible()
                    page.locator('[data-operation="delete"]').click()
                    expect(page.locator("#modal")).to_be_visible()
                    page.locator("#modalOk").click()
                    expect(page.locator("#managementLatest")).to_contain_text("删除录制 · 完成")
                    expect(page.locator('[data-operation="delete"]')).to_have_count(0)
                    page.locator("#dataRemote").click()
                    page.locator("#dataRefresh").click()
                    expect(page.locator("#dataList")).to_contain_text("20260101_120000_demo")
                    observer = browser.new_page()
                    observer.goto(url)
                    expect(observer.locator("#viewerBanner")).to_be_visible()
                    observer.locator("#navData").click()
                    expect(observer.locator("#dataRefresh")).to_be_disabled()
                    observer.close()
                    page.reload()
                    expect(page.locator("#startBtn")).to_be_enabled(timeout=10000)
                    page.locator("#navSetup").click()
                    page.locator("#startBtn").click()
                    expect(page.locator("#runView")).to_be_visible()
                    expect(page.locator("#btnCalibrate")).to_be_enabled(timeout=15000)
                    page.locator("#btnCalibrate").click()
                    expect(page.locator("#calibBox")).to_contain_text("标定成功", timeout=30000)
                    page.locator("#stopBtn").click()
                    page.locator("#modalOk").click()
                    expect(page.locator("#setupView")).to_be_visible(timeout=15000)
                    assert not errors, errors
                    browser.close()
                    print(json.dumps({"result": "passed", "page_errors": errors,
                                      "screenshots": [str(screenshot), str(WEBUI / 'logs/data-smoke.png')]}, ensure_ascii=False))
            finally:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                else:
                    server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    main()
