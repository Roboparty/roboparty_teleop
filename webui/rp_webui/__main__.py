"""Start the console: python -m rp_webui [--port 8090] [--mock] [--no-browser]."""

import argparse
import os
import threading
import webbrowser

import uvicorn

from .app import create_app
from . import modes


def main():
    parser = argparse.ArgumentParser(description="RP1 遥操网页控制台")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--mock", action="store_true",
                        help="使用模拟遥操、设备与录制数据（不连接设备和机器人，不操作真实录制）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()
    mock = args.mock
    if os.name != "posix" and not mock:
        print("遥操程序只能在 Ubuntu 上运行；当前系统自动使用模拟模式。", flush=True)
        mock = True
    url = f"http://127.0.0.1:{args.port}"
    print("=" * 60, flush=True)
    print(f"  RP1 遥操控制台{'（模拟模式）' if mock else ''}", flush=True)
    print(f"  浏览器打开：{url}", flush=True)
    print(f"  遥操项目：{modes.TELEOP_DIR}", flush=True)
    print("  关闭控制台：在本窗口按 Ctrl+C（会先结束正在运行的遥操）", flush=True)
    print("=" * 60, flush=True)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    # Loopback only: the plan allows no access from other computers.
    uvicorn.run(create_app(port=args.port, mock=mock), host="127.0.0.1", port=args.port,
                log_level="warning", timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
