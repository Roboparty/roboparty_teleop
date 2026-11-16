#!/usr/bin/env bash
# Build only already-downloaded/reviewed pinned sources, never install into teleop.
# Usage: bash webui/dev/sdk_build_check.sh /absolute/webui/runtime/sdk-check-... [python3.12]
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
RUN=$(realpath -e -- "${1:?Pass the reviewed source directory under webui/runtime}")
PYTHON=$(realpath -e -- "${2:-/usr/bin/python3.12}")
case "$RUN" in "$ROOT"/webui/runtime/sdk-check-*) ;; *) printf 'Refusing non-test directory\n' >&2; exit 2;; esac
cd -- "$ROOT"  # Never invoke interpreters/build tools from downloaded source cwd.
unset PYTHONPATH PYTHONHOME LD_PRELOAD LD_LIBRARY_PATH
NATIVE="$RUN/native/RoboticsService/PXREARobotSDK"
BIND="$RUN/pybind"
NATIVE_COMMIT=85bac4dbc1fd5cef42c74a160d9c30aa3491f122
BIND_COMMIT=a7ae949849ef335f0fa7bbef1e741c5b35e2124e
[[ $(git -C "$RUN/native" rev-parse HEAD) == "$NATIVE_COMMIT" ]]
[[ $(git -C "$BIND" rev-parse HEAD) == "$BIND_COMMIT" ]]
"$PYTHON" -I -c 'import sys; assert sys.version_info[:2] == (3,12), sys.version'
# Upstream native build copies this one output into its tracked SDK directory.
# All other tracked inputs must still match the pinned revision.
git -C "$RUN/native" diff HEAD --exit-code -- . ':!RoboticsService/SDK/linux/64/libPXREARobotSDK.so'
git -C "$BIND" diff HEAD --exit-code
mkdir -p "$RUN/vendor" "$RUN/build-deps" "$RUN/uv-cache"
LOG_DIR=$(mktemp -d "$RUN/logs-rerun.XXXXXXXX")
exec > >(tee "$LOG_DIR/sdk-build-check.log") 2>&1
printf 'Logs: %s\n' "$LOG_DIR"
printf 'UTC: '; date -u +%FT%TZ
printf 'Native: %s @ %s\n' "$(git -C "$RUN/native" remote get-url origin)" "$NATIVE_COMMIT"
printf 'Binding: %s @ %s\n' "$(git -C "$BIND" remote get-url origin)" "$BIND_COMMIT"
"$PYTHON" -I -c 'import sys,sysconfig; print(sys.version); print(sysconfig.get_config_var("EXT_SUFFIX"))'
cmake --version
g++ --version
# Pinned build dependency is a wheel in an independent target, not a project install.
UV_CACHE_DIR="$RUN/uv-cache" uv pip install --python "$PYTHON" --target "$RUN/build-deps" --only-binary :all: 'pybind11==3.0.1'
set -x
cmake -S "$NATIVE" -B "$RUN/native-build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$RUN/native-build" --parallel 2
# The reviewed upstream native CMake post-build copies only inside this test checkout.
mkdir -p "$BIND/include/nlohmann"
cp -- "$NATIVE/PXREARobotSDK.h" "$BIND/include/"
cp -r -- "$NATIVE/nlohmann/." "$BIND/include/nlohmann/"
cmake -S "$BIND" -B "$RUN/binding-build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DPython_EXECUTABLE="$PYTHON" -DPYBIND11_FINDPYTHON=ON \
  -Dpybind11_DIR="$RUN/build-deps/pybind11/share/cmake/pybind11" \
  -DPXREA_SDK_LIBRARY="$RUN/native-build/libPXREARobotSDK.so" \
  -DCMAKE_LIBRARY_OUTPUT_DIRECTORY="$RUN/vendor" \
  -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON '-DCMAKE_INSTALL_RPATH=$ORIGIN'
cmake --build "$RUN/binding-build" --parallel 2
cp -- "$RUN/native-build/libPXREARobotSDK.so" "$RUN/vendor/"
set +x
EXT=$("$PYTHON" -I -c 'import sysconfig; print(sysconfig.get_config_var("EXT_SUFFIX"))')
MODULE="$RUN/vendor/xrobotoolkit_sdk$EXT"
test -f "$MODULE"
sha256sum "$MODULE" "$RUN/vendor/libPXREARobotSDK.so" | tee "$LOG_DIR/binary-sha256.txt"
for library in "$MODULE" "$RUN/vendor/libPXREARobotSDK.so"; do
  readelf -d "$library"
  ldd "$library" | tee -a "$LOG_DIR/ldd.txt"
done
if grep -q 'not found' "$LOG_DIR/ldd.txt"; then exit 1; fi
# Import only in a new user/network namespace, with no init, callback, or getter calls.
# The namespace has no device-facing interfaces; no service is launched here.
HOST_NET=$(readlink /proc/self/ns/net)
unshare --user --map-root-user --net "$PYTHON" -I - "$MODULE" "$HOST_NET" <<'PY'
import importlib.util
import json
import os
import socket
from pathlib import Path
import sys
module_path = Path(sys.argv[1]).resolve()
namespace = os.readlink('/proc/self/ns/net')
assert namespace != sys.argv[2], 'Network namespace isolation failed'
# sysfs can retain the host mount's interface view; query the current netns instead.
interfaces = sorted(name for _, name in socket.if_nameindex())
assert interfaces == ['lo'], interfaces
spec = importlib.util.spec_from_file_location('xrobotoolkit_sdk', module_path)
sdk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdk)
required = ['init', 'close', 'register_frame_callback', 'clear_frame_callback',
            'is_body_data_available', 'get_body_joints_pose',
            'get_body_joints_timestamp', 'get_body_timestamp_ns']
required += ['get_' + button + '_button' for button in 'ABXY']
for side in ('left', 'right'):
    required += [f'get_{side}_{name}' for name in (
        'controller_pose', 'trigger', 'grip', 'axis_click',
        'hand_is_active', 'hand_tracking_state')]
missing = [name for name in required if not callable(getattr(sdk, name, None))]
assert not missing, missing
optional = [f'get_{side}_{kind}_timestamp_ns'
            for side in ('left', 'right') for kind in ('controller', 'hand')]
print(json.dumps({'import': 'PASS', 'module': sdk.__file__,
    'network_namespace': namespace, 'required_symbols': len(required),
    'missing_required': missing,
    'missing_optional': [name for name in optional if not hasattr(sdk, name)],
    'sdk_init_called': False, 'getters_called': False}, indent=2))
PY
printf 'SDK_BUILD_IMPORT_SYMBOLS_LINKAGE_PASS (not device/service validation)\n'
