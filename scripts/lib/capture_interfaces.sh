# shellcheck shell=bash
# Shared interface loading for App, rp_teleop and unified_teleop launchers.
_capture_interfaces_available() {
  local capture_check
  capture_check="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)/check_capture_interfaces.py" || return 1
  "$1" "$capture_check"
}

_capture_setup_from_ament_prefixes() {
  local capture_prefix capture_marker capture_candidate capture_parent
  local -a capture_prefixes
  IFS=: read -r -a capture_prefixes <<< "${AMENT_PREFIX_PATH:-}"
  for capture_prefix in "${capture_prefixes[@]}"; do
    [[ -n "$capture_prefix" ]] || continue
    capture_marker="$capture_prefix/share/ament_index/resource_index/packages/capture_recorder"
    [[ -f "$capture_marker" ]] || continue
    capture_candidate="$capture_prefix"
    for _ in 1 2 3; do
      if [[ -f "$capture_candidate/setup.bash" ]]; then
        printf '%s\n' "$capture_candidate/setup.bash"
        return 0
      fi
      capture_parent="$(dirname -- "$capture_candidate")"
      [[ "$capture_parent" != "$capture_candidate" ]] || break
      capture_candidate="$capture_parent"
    done
  done
  return 1
}

load_capture_interfaces() {
  local capture_python="$1" capture_root="$2"
  local capture_setup capture_result=0 capture_nounset=false
  if [[ -n "${CAPTURE_SETUP:-}" ]]; then
    capture_setup="$CAPTURE_SETUP"
  elif [[ -f "$capture_root/install/capture_interfaces/setup.bash" ]]; then
    capture_setup="$capture_root/install/capture_interfaces/setup.bash"
  else
    capture_setup="$(_capture_setup_from_ament_prefixes || true)"
    if [[ -z "$capture_setup" ]]; then
      _capture_interfaces_available "$capture_python" >&2 || true
      printf 'No complete capture interface installation found.\nBuild with: bash "%s/scripts/build_capture_interfaces.sh"\nOr set CAPTURE_SETUP to a complete workstation setup.bash.\n' "$capture_root" >&2
      return 1
    fi
  fi
  if [[ ! -f "$capture_setup" ]]; then
    printf 'Capture interface setup not found: %s\n' "$capture_setup" >&2
    return 1
  fi
  printf 'Loading capture interfaces: %s\n' "$capture_setup" >&2
  [[ $- == *u* ]] && capture_nounset=true
  unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
  set +u
  source "$capture_setup" >&2 || capture_result=$?
  if [[ "$capture_nounset" == true ]]; then set -u; fi
  if [[ "$capture_result" != 0 ]]; then
    printf 'Failed to source capture setup: %s\n' "$capture_setup" >&2
    return "$capture_result"
  fi
  if ! _capture_interfaces_available "$capture_python" >&2; then
    printf 'Capture interfaces unavailable after loading %s.\nUse interfaces built for this workstation, ROS distribution and Python interpreter (%s).\n' "$capture_setup" "$capture_python" >&2
    return 1
  fi
  # Persist the exact verified source path so App and teleop child processes
  # load the same ROS overlay after their clean environment is created.
  export CAPTURE_SETUP="$capture_setup"
}
