#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
# Keep caller-relative session paths; isolate offline tools from ROS and device SDKs.
exec env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  PYTHONNOUSERSITE=1 UV_PROJECT_ENVIRONMENT="$PROJECT_DIR/.venv-replay" \
  uv run --project "$PROJECT_DIR" --python 3.10 --locked --no-default-groups --extra replay \
  python -I -m rp_teleop.recording.replay "$@"
