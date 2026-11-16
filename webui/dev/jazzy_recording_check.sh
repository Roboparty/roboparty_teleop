#!/usr/bin/env bash
# Localhost-only check of real ROS transport with the existing in-process test service.
# Usage: bash webui/dev/jazzy_recording_check.sh [JAZZY_INTERFACE_SETUP.bash]
# Build capture_recorder separately into webui/runtime before passing its setup.
set -euo pipefail

# Do not inherit DDS peers, old ROS overlays, virtualenvs, or pytest plugins.
if [[ "${1:-}" != "--clean-environment" ]]; then
  exec env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 \
    bash --noprofile --norc "$0" --clean-environment "$@"
fi
shift
if (( $# > 1 )); then
  printf 'Usage: bash %s [JAZZY_INTERFACE_SETUP.bash]\n' "$0" >&2
  exit 2
fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
setup="${1:-}"
if [[ -n "$setup" ]]; then
  setup="$(realpath -e -- "$setup")"
  case "$setup" in
    "$root"/webui/runtime/*/setup.bash) ;;
    *) printf 'Refusing setup outside isolated webui/runtime install: %s\n' "$setup" >&2; exit 2 ;;
  esac
fi
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=166
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_STATIC_PEERS=''
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export RP_TELEOP_TEST_ROS=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
mkdir -p "$root/webui/runtime"
run_dir="$(mktemp -d "$root/webui/runtime/jazzy-recording-check.XXXXXXXX")"
export ROS_LOG_DIR="$run_dir/ros-log"
exec > >(tee "$run_dir/check.log") 2>&1
printf 'Artifacts: %s\nUTC: %s\nInterface setup: %s\n' "$run_dir" "$(date -u +%FT%TZ)" "${setup:-none}"
set +u
source /opt/ros/jazzy/setup.bash
if [[ -n "$setup" ]]; then
  source "$setup"
fi
set -u
if [[ "${ROS_DISTRO:-}" != jazzy ]]; then
  printf 'Refusing non-Jazzy ROS_DISTRO=%s\n' "${ROS_DISTRO:-unset}" >&2
  exit 2
fi
printf 'ROS_DISTRO=%s ROS_DOMAIN_ID=%s ROS_LOCALHOST_ONLY=%s ROS_AUTOMATIC_DISCOVERY_RANGE=%s RMW_IMPLEMENTATION=%s\n' \
  "$ROS_DISTRO" "$ROS_DOMAIN_ID" "$ROS_LOCALHOST_ONLY" "$ROS_AUTOMATIC_DISCOVERY_RANGE" "$RMW_IMPLEMENTATION"
cd "$root/rp_teleop"
.venv/bin/python - <<'PY'
import importlib.util
import sys
print('Python:', sys.version)
for name in ('rclpy', 'capture_recorder'):
    spec = importlib.util.find_spec(name)
    print(f'{name}: {spec.origin if spec else "NOT INSTALLED"}')
PY
# No -I: the Jazzy/colcon PYTHONPATH is required. Suppress all writes to rp_teleop.
# The selected test starts its own local service, never LiveRuntime.start().
set +e
.venv/bin/python -m pytest -p no:cacheprovider \
  --basetemp "$run_dir/pytest-temp" --junitxml "$run_dir/junit.xml" \
  -vv -s tests/test_recording_ros.py
result=$?
set -e
printf 'pytest exit code: %s\nArtifacts: %s\n' "$result" "$run_dir"
exit "$result"
