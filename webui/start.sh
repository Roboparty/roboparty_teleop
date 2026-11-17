#!/usr/bin/env bash
# 启动网页控制台。在采集电脑上运行一次，之后用浏览器操作：http://127.0.0.1:8090
#   ./start.sh            正常使用
#   ./start.sh --mock     模拟模式：不连接设备和机器人，用于熟悉界面
set -euo pipefail

WEBUI_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# ROS settings from the SOP; values already exported in this terminal take precedence.
# FASTRTPS_DEFAULT_PROFILES_FILE is deliberately not defaulted: the console generates a
# copy under webui/runtime from the checked robot route. Export it only to force a file.
export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"

cd -- "$WEBUI_DIR"
exec uv run --project "$WEBUI_DIR" --locked --no-dev python -m rp_webui "$@"
