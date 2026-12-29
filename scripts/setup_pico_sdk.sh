#!/usr/bin/env bash
# Build the pinned x86-64 Linux client without modifying either SDK checkout.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
src=${XROBOT_SRC:-$HOME/xrobotoolkit_src_pinned_20260917}
python="$root/.venv/bin/python"
native_rev=85bac4dbc1fd5cef42c74a160d9c30aa3491f122
binding_rev=a7ae949849ef335f0fa7bbef1e741c5b35e2124e
[[ $(uname -sm) == 'Linux x86_64' && -x "$python" ]] || {
  echo 'Requires Linux x86_64 and a prepared project .venv (see README).' >&2; exit 1;
}
export PYTHONNOUSERSITE=1
unset PYTHONPATH PYTHONHOME
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native="$work/RoboticsService/PXREARobotSDK"
binding="$work/binding"
mkdir -p "$binding" "$work/RoboticsService/SDK/"{include,linux/64}
git -C "$src/XRoboToolkit-PC-Service" archive "$native_rev" -- \
  RoboticsService/{PXREARobotSDK,PXREAService/linux_x86,Redistributable/linux/grpc} | tar -x -C "$work"
git -C "$src/XRoboToolkit-PC-Service-Pybind" archive "$binding_rev" -- \
  bindings CMakeLists.txt | tar -x -C "$binding"
uv pip install --python "$python" --target "$work/build-deps" 'pybind11==3.0.1'
cmake -S "$native" -B "$work/native-build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$work/native-build" --parallel 2
mkdir -p "$binding/include" "$work/runtime"
cp -r "$native"/{PXREARobotSDK.h,nlohmann} "$binding/include/"
cp "$work/native-build/libPXREARobotSDK.so" "$work/runtime/"

# PXREADeinit joins a receiver which can itself be waiting to acquire the GIL.
"$python" - "$binding/bindings/py_bindings.cpp" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
source = path.read_text()
needle = '    PXREADeinit();'
if source.count(needle) != 1:
    raise SystemExit('Unexpected deinit implementation in the pinned binding')
path.write_text(source.replace(needle, '    py::gil_scoped_release release;\n' + needle))
PY
cmake -S "$binding" -B "$work/binding-build" -DCMAKE_BUILD_TYPE=Release \
  -DPython_EXECUTABLE="$python" -DPYBIND11_FINDPYTHON=ON \
  -Dpybind11_DIR="$work/build-deps/pybind11/share/cmake/pybind11" \
  -DPXREA_SDK_LIBRARY="$work/runtime/libPXREARobotSDK.so" \
  -DCMAKE_LIBRARY_OUTPUT_DIRECTORY="$work/runtime" \
  -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON '-DCMAKE_INSTALL_RPATH=$ORIGIN'
cmake --build "$work/binding-build" --parallel 2

# Validate the staged pair before touching the existing runtime.
"$python" -I - "$work/runtime" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from xrobotoolkit_sdk import register_frame_callback, clear_frame_callback, has_frame_callback
PY
vendor="$root/.venv/vendor/xrobot"
site=$("$python" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
mkdir -p "$vendor"
install -m 755 "$work/runtime/"*.so "$vendor/"
printf '%s\n' "$vendor" > "$site/teleop_xrobot_sdk.pth"
"$python" -I - "$vendor" <<'PY'
from pathlib import Path
import sys
import xrobotoolkit_sdk as sdk
if Path(sdk.__file__).resolve().parent != Path(sys.argv[1]).resolve():
    raise SystemExit(f'Conflicting SDK: {sdk.__file__}')
print(f'PICO SDK ready: {sdk.__file__}')
PY
