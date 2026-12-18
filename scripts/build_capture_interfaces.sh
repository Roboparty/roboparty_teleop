#!/usr/bin/env bash
# Build only recorder message/service types. Never starts robot or ROS nodes.
set -euo pipefail
repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
build_base="$repository_root/build/capture_interfaces"
install_base="$repository_root/install/capture_interfaces"
ros_setup=/opt/ros/humble/setup.bash
capture_python=/usr/bin/python3
jobs=2
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h)
      printf 'Usage: %s [--build-base DIR] [--install-base DIR] [--jobs N]\n' "$0"
      exit 0 ;;
    --build-base|--install-base|--jobs)
      [[ $# -ge 2 && -n "$2" ]] || { printf 'Missing value for %s\n' "$1" >&2; exit 2; }
      case "$1" in
        --build-base) build_base="$2" ;;
        --install-base) install_base="$2" ;;
        --jobs) jobs="$2" ;;
      esac
      shift 2 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done
[[ "$jobs" =~ ^[1-9][0-9]*$ ]] || { printf 'Jobs must be a positive integer.\n' >&2; exit 2; }
[[ -f "$ros_setup" ]] || { printf 'ROS setup not found: %s\n' "$ros_setup" >&2; exit 1; }
[[ -x "$capture_python" ]] || { printf 'Python executable not found: %s\n' "$capture_python" >&2; exit 1; }
python_version="$("$capture_python" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
[[ "$python_version" == 3.10 ]] || {
  printf 'Capture interfaces require the repository ROS Python 3.10 environment, got Python %s at %s.\n' "$python_version" "$capture_python" >&2
  exit 1
}
command -v cmake >/dev/null || { printf 'CMake is required. Install cmake and build-essential.\n' >&2; exit 1; }
# CMake and the installed setup need stable absolute paths.
ros_setup="$(realpath -- "$ros_setup")"
capture_python="$(realpath -- "$capture_python")"
build_base="$(realpath -m -- "$build_base")"
install_base="$(realpath -m -- "$install_base")"
(
  # Avoid configuring against an inherited capture overlay or a Python virtualenv.
  unset AMENT_PREFIX_PATH AMENT_CURRENT_PREFIX COLCON_PREFIX_PATH COLCON_CURRENT_PREFIX
  unset CMAKE_PREFIX_PATH PYTHONPATH PYTHONHOME VIRTUAL_ENV CONDA_PREFIX LD_LIBRARY_PATH
  export PYTHONNOUSERSITE=1
  set +u
  source "$ros_setup"
  set -u
  "$capture_python" -c 'import ament_package, em, lark, rclpy' || {
    printf 'Missing ROS build Python dependencies. Use the Python interpreter matching the ROS underlay.\n' >&2
    exit 1
  }
  cmake -S "$repository_root/interfaces/capture_recorder" -B "$build_base" \
    -DCMAKE_INSTALL_PREFIX="$install_base" -DCAPTURE_ROS_SETUP="$ros_setup" \
    -DPython3_EXECUTABLE="$capture_python" -DPYTHON_EXECUTABLE="$capture_python" -DBUILD_TESTING=OFF
  cmake --build "$build_base" --parallel "$jobs"
  cmake --install "$build_base"
  source "$install_base/setup.bash"
  "$capture_python" "$repository_root/scripts/check_capture_interfaces.py"
)
printf '\nCapture interface setup installed at %s/setup.bash\n' "$install_base"
printf 'The default repository install is discovered automatically. For a custom install, set CAPTURE_SETUP to this setup.bash.\n'
