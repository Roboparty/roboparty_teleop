#!/usr/bin/env bash
# Build the reviewed legacy capture_recorder INTERFACES and run localhost ROS contract.
# This schema-5 recorder is NOT the schema-6 WBC recording/replay implementation.
# No sudo, robot, device driver, system install, or edits to rp_teleop.
# Usage: bash webui/dev/capture_interface_check.sh PATH_TO_PINNED_CAPTURE_SOURCE
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
source_dir="$(realpath -e -- "${1:?provide reviewed capture source directory}")"
case "$source_dir" in "$root"/webui/runtime/capture-source.*) ;; *) printf 'Source must be an isolated runtime checkout\n' >&2; exit 2 ;; esac
expected=f528775d15a81769df45d73913fbc3d20738e029
[[ "$(git -C "$source_dir" rev-parse HEAD)" == "$expected" ]] || { printf 'Unexpected capture revision\n' >&2; exit 2; }
git -C "$source_dir" diff HEAD --exit-code -- src/capture_recorder
# rosidl CMake file(STRINGS) mishandles Chinese paths here. A private bind mount,
# unlike a symlink, keeps Python realpath in ASCII while outputs remain in runtime.
mount_dir="$(mktemp -d /tmp/rp-jazzy-capture.XXXXXXXX)"
trap 'rmdir "$mount_dir"' EXIT
unshare --user --map-root-user --mount bash --noprofile --norc -c '
set -euo pipefail
root="$1"; source_name="$2"; mount_dir="$3"
mount --bind "$root/webui/runtime" "$mount_dir"
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 bash --noprofile --norc -c '\''
set -e
source /opt/ros/jazzy/setup.bash
colcon --log-base "$1/jazzy-interfaces/log" build \
  --paths "$1/$2/src/capture_recorder" \
  --build-base "$1/jazzy-interfaces/build" --install-base "$1/jazzy-interfaces/install" \
  --event-handlers console_direct+ --cmake-clean-cache \
  --cmake-args -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3
bash "$3/webui/dev/jazzy_recording_check.sh" "$3/webui/runtime/jazzy-interfaces/install/setup.bash"
'\'' _ "$mount_dir" "$source_name" "$root"
' _ "$root" "$(basename "$source_dir")" "$mount_dir"
