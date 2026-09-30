#!/usr/bin/env bash
# Project-managed Python 3.12 environment for offline conversion.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
case "${1:-}" in
  sync|run) command_name="$1"; shift ;;
  *) echo "Usage: $0 sync | $0 run <command> [args...]" >&2; exit 2 ;;
esac
cd "$project_root"
# Ignore a previously activated teleop environment and ROS Python 3.10 paths.
exec env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  UV_PROJECT_ENVIRONMENT="$project_root/.venv-lerobot" \
  uv "$command_name" --project "$project_root" --python 3.12 \
    --locked --group dataset --extra test "$@"
