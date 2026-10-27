#!/usr/bin/env bash
# Source from launchers; all Python dependencies still come from the project uv environment.
rp_source_ros() {
  local rp_project="$1" rp_capture_setup="${CAPTURE_SETUP:-}" rp_result=0
  set +u
  if [[ -f /opt/ros/humble/setup.bash ]]; then
    source /opt/ros/humble/setup.bash || rp_result=$?
  fi
  set -u
  [[ "$rp_result" == 0 ]] || return "$rp_result"
  if [[ -z "$rp_capture_setup" && -f "$rp_project/../../roboparty_capture/install/teleop_interfaces/setup.bash" ]]; then
    rp_capture_setup="$rp_project/../../roboparty_capture/install/teleop_interfaces/setup.bash"
  fi
  if [[ -n "$rp_capture_setup" ]]; then
    if [[ ! -f "$rp_capture_setup" ]]; then
      printf '[recording] CAPTURE_SETUP not found: %s\n' "$rp_capture_setup" >&2
      return 1
    fi
    unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
    set +u
    source "$rp_capture_setup" || rp_result=$?
    set -u
    [[ "$rp_result" == 0 ]] || return "$rp_result"
  fi
  export PYTHONNOUSERSITE=1
}
