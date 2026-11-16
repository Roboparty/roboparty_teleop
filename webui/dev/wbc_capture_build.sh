#!/usr/bin/env bash
# Build an already reviewed local WBC capture snapshot; no system installation.
# Arguments: source directory, unpacked JSON dependency prefix (both in runtime).
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source_dir="$(realpath -e -- "${1:?source directory}")"
json_prefix="$(realpath -e -- "${2:?JSON dependency prefix}")"
for path in "$source_dir" "$json_prefix"; do
  case "$path" in "$root"/webui/runtime/*) ;; *) printf 'Inputs must be under runtime\n' >&2; exit 2;; esac
done
cd "$root"
# Compare the complete package with the pinned, already available local git tree.
revision=758060a28850d8a358b5542e0c9e0420fb8d3cbf
reference="$(mktemp -d "$root/webui/runtime/wbc-reference.XXXXXXXX")"
mount_dir="$(mktemp -d /tmp/rp-wbc-build.XXXXXXXX)"
trap 'rmdir "$mount_dir"' EXIT
git -C "$root/../rp1_deploy_wbc" archive "$revision" src/capture_recorder | tar -x -C "$reference"
diff -qr "$reference/src/capture_recorder" "$source_dir/src/capture_recorder"
# Keep reference evidence rather than deleting any source directories.
run="$(mktemp -d "$root/webui/runtime/wbc-build.XXXXXXXX")"
printf 'Build artifacts: %s\n' "$run"
unshare --user --map-root-user --mount bash --noprofile --norc -c '
set -euo pipefail
root="$1"; source_dir="$2"; json_prefix="$3"; run="$4"; alias="$5"
mount --bind "$root/webui/runtime" "$alias"
relative_source="${source_dir#"$root/webui/runtime/"}"
relative_run="${run#"$root/webui/runtime/"}"
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 bash --noprofile --norc -c '\''
set -eo pipefail
source /opt/ros/jazzy/setup.bash
export CMAKE_PREFIX_PATH="$3:${CMAKE_PREFIX_PATH:-}"
export CMAKE_BUILD_PARALLEL_LEVEL=2
colcon --log-base "$2/log" build --paths "$1/src/capture_recorder" \
  --build-base "$2/build" --install-base "$2/install" --executor sequential \
  --event-handlers console_direct+ --cmake-args -DCMAKE_BUILD_TYPE=Release \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3 \
  "-DEGO_SDK_ROOT=$4/sdk/2.9.0/x86_64"
'\'' _ "$alias/$relative_source" "$alias/$relative_run" "$json_prefix" "$source_dir"
' _ "$root" "$source_dir" "$json_prefix" "$run" "$mount_dir" 2>&1 | tee "$run/build.log"
printf 'WBC_CAPTURE_BUILD_PASS: %s/install/setup.bash\n' "$run"
