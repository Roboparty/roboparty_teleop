# RoboParty Teleop

**English** | [简体中文](README_zh.md)

**RoboParty Teleop** (`roboparty_teleop`) is a modular Python teleoperation framework for the **RP1 humanoid robot** and **RP-Hand dexterous hands**. It connects XR headsets and motion-capture systems (PICO / XRoboToolkit, Noitom PN-Link) to interchangeable whole-body and hand retargeting backends, isolated execution lanes, real-time safety supervision, 3D browser visualization, optional remote recording, and ROS 2 / ZeroMQ outputs.

This repository is a `uv`-managed Python package (no ament `package.xml` or `colcon build` required). When ROS 2 transport is enabled, `rclpy` and message packages come from the system ROS 2 installation.

> [!WARNING]
> **Hardware Safety Disclaimer**: Teleoperation streams directly command physical humanoid robots and dexterous hands. Before connecting any output to physical hardware, always validate coordinate calibration, workspace limits, operator enable/stop gates, and an independent **hardware emergency stop** in simulation. Software supervision and stop gates never replace a physical E-stop.

---

## Architecture Overview

```mermaid
flowchart LR
  subgraph Input["Input Sources"]
    PICO["PICO / XRoboToolkit\n(polling / native callback)"]
    PN["Noitom PN-Link\n(100 Hz UDP SDK / JSONL replay)"]
  end

  subgraph Core["Core Pipeline (Option B)"]
    PLAN["AcquisitionPlan\n& Normalizer\n(meters, wxyz, right-handed)"]
    DELTA["Component Delta\n& Dependency Router"]
    subgraph Lanes["Modular Channels & Execution Lanes (inproc / spawn / external_python)"]
      BODY["channels.body\nGMR | FRAX | SOMA | PN-Mink | none"]
      HANDS["channels.left_hand / right_hand\ncontroller | dexpilot | none"]
    end
    SUP["Runtime Supervisor\n(A start / X stop / freshness)\nfixed_rate | event_driven\n+ optional Deploy Blend"]
  end

  subgraph Out["Outputs & Observers"]
    ROS["ROS 2\n/tracking/current_reference\n/tracking/sparse5_reference\n/dexhand_{left,right}/cmd\nhuman pose (optional)"]
    ZMQ["ZeroMQ\nsim2real JSON\n(tcp://*:28701)"]
    UFO["ROS 2 UFO Latent\n/ufo/live_z & /ufo/pico_control"]
    VIS["Async Viser / MuJoCo\n3D Viewer (:8080)"]
    PTOP["Optional /pico/*\nROS 2 Topics"]
    REC["Optional Remote Recording\n(capture_recorder client + panel)"]
  end

  PICO --> PLAN
  PN --> PLAN
  PLAN --> DELTA
  DELTA --> BODY
  DELTA --> HANDS
  DELTA -.-> PTOP
  DELTA -.-> REC
  BODY --> SUP
  BODY -.-> VIS
  HANDS --> SUP
  SUP --> ROS
  SUP --> ZMQ
  SUP --> UFO
  SUP -.-> VIS
```

---

## Capability Matrix

| Category | Module / Backend | Status | Notes & External Requirements |
| --- | --- | --- | --- |
| **Input Sources** | `pico` (`XRoboToolkit`) | Open-source ready | Requires XRoboToolkit PC Service + pinned Pybind build (see [Live Setup](#live-setup-ubuntu--ros-2--xrobotoolkit-sdk)) |
| | `pnlink` (`PN-Link`) | Bundled SDK (Linux x86_64 / arm64) | Live UDP loads [`roboparty_teleop/vendor/pnlink`](roboparty_teleop/vendor/pnlink/ORIGIN.md) by default (vendor terms apply); override with `PN_RP1_SDK_DIR`. Offline `provider: jsonl` replay never loads the SDK |
| **Whole-Body Retargeting** | `gmr` (24-DoF & 28-DoF) | Open-source ready | Uses pinned `YanjieZe/GMR` solver (`uv sync --extra gmr`) + bundled RP1 MJCF & IK JSON |
| | `frax` (28-DoF QP IK) | Open-source ready | Single-step ElastiQP with joint-limit, floor & self-collision constraints (`scripts/setup_frax_env.sh`, Python ≥ 3.11) |
| | `pn_mink` (28-DoF QP IK) | Open-source ready | Differential Mink/DAQP IK for PN-Link (`execution: spawn`) |
| | `soma` (`HHTools`) | Optional external env | Runs in an isolated Python 3.12 `human-humanoid-tools` env via `HHTOOLS_PYTHON` |
| | `none` | Open-source ready | No solver; outputs only the aligned human joints (see [Human Pose Output](#human-pose-output-retargeter-none)) |
| | `skeleton` (optional) | Open-source ready | Brings operators of different size to one skeleton before retargeting: `uniform_scale` (one factor) or `standard_bones` (template bone lengths); see [architecture section 6.2](docs/architecture_zh.md#62-骨架统一channelsbodyretargetskeleton) |
| **Dexterous Hands** | `controller` (RP-Hand) | Open-source ready | Maps controller trigger/grip to 6 integer motor counts `[0, 10000]` in-process |
| | `dexpilot` (RP-Hand) | Open-source ready | 6-point Pinocchio/NLopt DexPilot for PICO 26-joint or PN 20-joint hands (`uv sync --extra dexpilot`) |
| **Outputs** | `ros2_float_array` / `ros2_dexhand` / `ros2_human_pose` | Open-source ready | System ROS 2 Humble (Ubuntu 22.04) or Jazzy (Ubuntu 24.04) |
| | `sim2real_zmq` / `zmq` | Open-source ready | `uv sync --extra zmq`; `RealtimeMotionBuffer` JSON protocol |
| | `ros2_ufo_latent` | Optional external weights | ONNX backward encoder client; weights & robot-side actor are not bundled (see [`docs/ufo_teleop.md`](docs/ufo_teleop.md)) |
| **Tooling & Ops** | Viser + MuJoCo 3D viewer, offline replay/comparison | Open-source ready | `uv sync --extra viewer`; side-by-side clip comparison at `:8090` |
| | Option B YAML Schema & CLI introspection | Open-source ready | Draft-07 JSON Schema + `--describe` / `--show-effective` |
| | Remote recording (`recording:`) | Optional external ROS 2 pkg | Dedicated ROS 2 client + Viser panel targeting external `capture_recorder` service/status interfaces |

---

## Quickstart (No Hardware Required)

You can verify the codebase, run all unit tests, inspect the full configuration schema, and run offline retargeting comparisons without any headset, ROS 2 runtime, or robot hardware.

### 1. Install Dependencies

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/Roboparty/roboparty_teleop.git
cd roboparty_teleop

# Core + tests + ZMQ + viewer + GMR solver
uv venv --python 3.10 .venv
uv sync --locked --extra test --extra zmq --extra viewer --extra gmr
```

> If you are on Ubuntu with ROS 2 Humble/Jazzy and also plan to run live ROS 2 nodes in the same venv, create the environment with `--python /usr/bin/python3 --system-site-packages` as shown in [Live Setup](#2-create-the-project-environment-and-install-python-dependencies).

### 2. Run the Offline Test Suite

```bash
.venv/bin/python -m pytest -q
```

> `pyproject.toml` automatically disables conflicting system ROS 2 pytest plugins (`-p no:launch_testing -p no:launch_ros`) so `pytest` works cleanly inside `--system-site-packages` environments. If another system ROS plugin still interferes on your machine, prefix with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

### 3. Inspect Configuration Schema & Effective YAML

```bash
# List top-level Option B schema sections
.venv/bin/python -m roboparty_teleop --describe

# Inspect any specific path (type, enum values, docs)
.venv/bin/python -m roboparty_teleop --describe input.capture
.venv/bin/python -m roboparty_teleop --describe channels.body

# Resolve environment variables and defaults into the full effective YAML
.venv/bin/python -m roboparty_teleop --show-effective --config configs/reference.full.yaml
```

### 4. Offline Retargeting Evaluation & Browser Replay

If you have a recorded PICO clip (`data/pico/raw/<clip>.npz`, see [`data/pico/README.md`](data/pico/README.md)), you can benchmark retargeters offline or inspect them side by side in the browser (`http://localhost:8090`):

```bash
# Quantitative comparison (tracking error, joint limits, sole height, self-collision, timing)
.venv/bin/python scripts/compare_body_retargeters.py \
  --clip data/pico/raw/walk_001.npz \
  --config configs/teleop_zmq_28dof.yaml \
  --config configs/teleop_zmq_frax_28dof.yaml

# Interactive 3D side-by-side browser replay (play/pause/scrub, red dot when sole drops below floor)
.venv/bin/python scripts/replay_retarget_viewer.py \
  --clip data/pico/raw/walk_001.npz \
  --config configs/teleop_zmq_28dof.yaml \
  --config configs/teleop_zmq_frax_28dof.yaml
```

Replay computations are cached under `output/retarget_replay/` (gitignored), so reopening the same clip starts immediately. PN-Link users can also replay recorded JSONL streams offline by setting `input.pnlink.provider: jsonl` and `input.pnlink.replay_path`.

---

## Live Setup: Ubuntu + ROS 2 + XRoboToolkit SDK

The steps below are verified on x86_64 **Ubuntu 22.04 + ROS 2 Humble (system Python 3.10)** and **Ubuntu 24.04 + ROS 2 Jazzy (system Python 3.12)**. Unless stated otherwise, run commands sequentially from the repository root in the **same Bash terminal** (steps 2–4 share exported path variables; start PC Service in a separate terminal in step 5).

### 1. System Dependencies and XRoboToolkit PC Service

| Component | Role |
| --- | --- |
| `uv` | Manages `.venv` and locked Python dependencies |
| ROS 2 Humble or Jazzy | System installation providing `rclpy` and ROS message packages |
| XRoboToolkit PC Service | System app connecting to the PICO headset and streaming tracking data |
| `libPXREARobotSDK.so` | Native C++ client library connecting to PC Service |
| `xrobotoolkit_sdk` | Python extension compiled against this repo's Python interpreter |

Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) and configure the ROS 2 apt repository ([Humble](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html) / [Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)), then install the required system packages:

```bash
. /etc/os-release
case "$VERSION_CODENAME" in
  jammy) export ROS_DISTRO=humble ;;
  noble) export ROS_DISTRO=jazzy ;;
esac
sudo apt update
sudo apt install build-essential cmake git python3-dev python3-venv \
  libssl-dev zlib1g-dev libgl1 libglfw3 \
  "ros-${ROS_DISTRO}-ros-base" "ros-${ROS_DISTRO}-rclpy" "ros-${ROS_DISTRO}-std-msgs" \
  "ros-${ROS_DISTRO}-sensor-msgs" "ros-${ROS_DISTRO}-geometry-msgs" "ros-${ROS_DISTRO}-std-srvs"

uv --version
/usr/bin/python3 --version
test -f "/opt/ros/${ROS_DISTRO}/setup.bash"
```

Install **XRoboToolkit PC Service** from the [official releases](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases) matching your Ubuntu release (22.04 / 24.04, amd64):

```bash
sudo apt install ./XRoboToolkit_PC_Service_<version>_ubuntu_<release>_amd64.deb
```

Also install the companion XRoboToolkit app on your PICO headset and enable body tracking. Note that installing the PC Service `.deb` does **not** install the Python extension `xrobotoolkit_sdk` — step 3 builds it for `.venv`.

### 2. Create the Project Environment and Install Python Dependencies

From the repository root (with any other virtualenv/conda deactivated):

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1

uv venv --python /usr/bin/python3 --system-site-packages .venv
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr
source .venv/bin/activate
```

Using `/usr/bin/python3` matches the system ROS 2 native extensions (3.10 on Humble, 3.12 on Jazzy), and `--system-site-packages` exposes system ROS packages loaded via `source_ros.sh`.

### 3. Build and Attach the XRoboToolkit SDK

Keep using the **same terminal** from step 2 and run 3.1–3.3 from the repository root. The build pins two verified commits (using the Axellwppr Pybind fork with native frame callback support and `$ORIGIN` RPATH, plus `pybind11==3.0.1`):

| Component | Upstream Repository | Pinned Commit |
| --- | --- | --- |
| Native SDK | [XR-Robotics/XRoboToolkit-PC-Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service) | `85bac4dbc1fd5cef42c74a160d9c30aa3491f122` |
| Python binding | [Axellwppr/XRoboToolkit-PC-Service-Pybind](https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind) | `a7ae949849ef335f0fa7bbef1e741c5b35e2124e` |

**3.1 Clone and check out pinned revisions**

```bash
export TELEOP_ROOT="$PWD"
export XROBOT_SRC="$HOME/xrobotoolkit_src_pinned_20260917"
export XROBOT_NATIVE="$XROBOT_SRC/XRoboToolkit-PC-Service/RoboticsService/PXREARobotSDK"
export XROBOT_PYBIND="$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind"

mkdir -p "$XROBOT_SRC"
git clone https://github.com/XR-Robotics/XRoboToolkit-PC-Service.git \
  "$XROBOT_SRC/XRoboToolkit-PC-Service"
git clone https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind.git \
  "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind"

git -C "$XROBOT_SRC/XRoboToolkit-PC-Service" checkout --detach \
  85bac4dbc1fd5cef42c74a160d9c30aa3491f122
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind" checkout --detach \
  a7ae949849ef335f0fa7bbef1e741c5b35e2124e

git -C "$XROBOT_SRC/XRoboToolkit-PC-Service" rev-parse HEAD
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind" rev-parse HEAD
```

**3.2 Build the native SDK and stage headers**

```bash
cmake -S "$XROBOT_NATIVE" -B "$XROBOT_NATIVE/build-teleop" \
  -DCMAKE_BUILD_TYPE=Release
cmake --build "$XROBOT_NATIVE/build-teleop" --parallel 2

test -f "$XROBOT_NATIVE/build-teleop/libPXREARobotSDK.so"
mkdir -p "$XROBOT_PYBIND/lib" "$XROBOT_PYBIND/include/nlohmann"
cp "$XROBOT_NATIVE/build-teleop/libPXREARobotSDK.so" "$XROBOT_PYBIND/lib/"
cp "$XROBOT_NATIVE/PXREARobotSDK.h" "$XROBOT_PYBIND/include/"
cp -r "$XROBOT_NATIVE/nlohmann/." "$XROBOT_PYBIND/include/nlohmann/"
```

**3.3 Apply the shutdown GIL deadlock fix and build the Python extension**

The pinned Pybind `deinit()` holds the Python GIL while joining the SDK receiver thread, which may itself wait for the GIL in `notifyFrameCallback`. Apply the idempotent patch below before compiling into `.venv/vendor/xrobot/`:

```bash
"$TELEOP_ROOT/.venv/bin/python" - <<'PY'
import os
from pathlib import Path

path = Path(os.environ["XROBOT_PYBIND"]) / "bindings/py_bindings.cpp"
original = """void deinit() {
    py::gil_scoped_acquire gil;
    {
        std::lock_guard<std::mutex> lock(callbackMutex);
        FrameCallback = py::function();
    }
    PXREADeinit();
}"""
fixed = original.replace("    PXREADeinit();",
    "    // The SDK joins its receiver, which may be waiting for the GIL in notifyFrameCallback.\n"
    "    py::gil_scoped_release release;\n    PXREADeinit();")
source = path.read_text()
if source.count(original) == 1:
    path.write_text(source.replace(original, fixed))
elif source.count(fixed) != 1:
    raise SystemExit("Unexpected SDK deinit implementation; check the pinned binding revision")
PY

mkdir -p "$TELEOP_ROOT/.venv/vendor/xrobot"
uv pip install --python "$TELEOP_ROOT/.venv/bin/python" \
  --target "$TELEOP_ROOT/.venv/sdk-build-deps" 'pybind11==3.0.1'

cmake -S "$XROBOT_PYBIND" -B "$TELEOP_ROOT/.venv/sdk-build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DPython_EXECUTABLE="$TELEOP_ROOT/.venv/bin/python" \
  -DPYBIND11_FINDPYTHON=ON \
  -Dpybind11_DIR="$TELEOP_ROOT/.venv/sdk-build-deps/pybind11/share/cmake/pybind11" \
  -DPXREA_SDK_LIBRARY="$XROBOT_NATIVE/build-teleop/libPXREARobotSDK.so" \
  -DCMAKE_LIBRARY_OUTPUT_DIRECTORY="$TELEOP_ROOT/.venv/vendor/xrobot" \
  -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
  '-DCMAKE_INSTALL_RPATH=$ORIGIN'
cmake --build "$TELEOP_ROOT/.venv/sdk-build" --parallel 2

cp "$XROBOT_NATIVE/build-teleop/libPXREARobotSDK.so" \
  "$TELEOP_ROOT/.venv/vendor/xrobot/"

cd "$TELEOP_ROOT"
teleop_site_packages="$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
printf '%s\n' "$TELEOP_ROOT/.venv/vendor/xrobot" \
  > "$teleop_site_packages/teleop_xrobot_sdk.pth"
```

> Rebuilding `.venv` requires repeating step 3.3; moving the repository directory requires regenerating `.pth`.

### 4. Verify Environment and Assets

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1
source .venv/bin/activate
export XR_SOURCE_MODE=polling

python -m roboparty_teleop --config configs/teleop_ros2.yaml --check-sdk
```

Verify that the JSON output contains **no** `*_error` keys, that `native_callback`, `robot_xml_exists`, and `ik_config_exists` are all `true`, and that `xrobotoolkit_sdk` resolves under `.venv/vendor/xrobot/`. (Note: `--check-sdk` may still exit 0 when an optional import fails — always inspect the JSON output.)

### 5. Launch and Observe

In a separate terminal, start XRoboToolkit PC Service (if not already running):

```bash
/opt/apps/roboticsservice/runService.sh
```

Back in the repository root, launch RP1 24-DoF GMR + ROS 2 teleoperation (the wrapper script automatically sources ROS 2 and selects `.venv/bin/python`):

```bash
./scripts/run_ros2.sh
```

Open the live 3D browser viewer at `http://localhost:8080`. Output starts locked: once body tracking is live, press right **A** to start it. In another terminal, inspect the published ROS 2 topic:

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
ros2 topic info /tracking/current_reference --verbose
ros2 topic echo /tracking/current_reference std_msgs/msg/Float32MultiArray \
  --qos-reliability best_effort --qos-durability volatile --once
```

A 24-DoF frame publishes 31 floats (`root xyz + quat wxyz + 24 joints`). Left **X** stops output, and so does a data gap of 200 ms. Release and press right **A** to resume. Press `Ctrl-C` to exit.

---

## Launch Profiles & Scenarios

Run one profile at a time to avoid contention over the SDK connection, viewer port (`8080`), ZMQ port (`28701`), or ROS 2 topics.

| Scenario | Entrypoint / Config | Output & Highlights |
| --- | --- | --- |
| RP1 24-DoF GMR + ROS 2 | `scripts/run_ros2.sh` | 31-D `/tracking/current_reference` (`BEST_EFFORT`), standard Supervisor gate |
| RP1 28-DoF GMR + ROS 2 | `scripts/run_ros2_28dof.sh` | 35-D `/tracking/current_reference` + optional `/pico/*` |
| RP1 28-DoF FRAX + ROS 2 | `scripts/run_ros2_frax_28dof.sh` | 35-D QP IK with floor & self-collision constraints (`.venv-frax`) |
| RP1 28-DoF SOMA + ROS 2 | `scripts/run_ros2_soma_28dof.sh` | 35-D via isolated HHTools Python 3.12 env |
| RP1 28-DoF PN-Link + ROS 2 | `configs/teleop_ros2_pnlink_28dof.yaml` | 100 Hz PN-Link + `pn_mink` (`spawn`) + 50 Hz stand/follow blend (terminal **A** / **X**; capture **N** / **F**, calibrate **C**, hand reset **R**) |
| Modular PICO Body + RP-Hand | `configs/teleop_modular_pico_body_hands.yaml` | GMR 28-DoF + left/right `controller` hands (open at startup, sent as soon as computed while following) + 50 Hz body stand/follow blend |
| Modular PN-Link Body + RP-Hand | `configs/teleop_modular_pnlink_body_hands.yaml` | PN-Link 100 Hz + `pn_mink` (`spawn`) + left/right `dexpilot` (`spawn`, open at startup) + 50 Hz body stand/follow blend |
| RP1 24/28-DoF GMR + ZMQ | `scripts/run_zmq.sh` / `scripts/run_zmq_28dof.sh` | `sim2real` `RealtimeMotionBuffer` JSON (`tcp://*:28701`) |
| RP1 28-DoF GMR + Hands Overlay | `scripts/run_zmq_gmr_hands.sh` | ZMQ whole-body reference + PICO hand overlay in viewer |
| RP1 28-DoF FRAX + ZMQ | `scripts/run_zmq_frax_28dof.sh` | `sim2real` JSON via `.venv-frax` |
| RP1 24/28-DoF SOMA + ZMQ | `scripts/run_zmq_soma.sh` / `scripts/run_zmq_soma_28dof.sh` | `sim2real` JSON via HHTools |
| Deploy Inference (GMR / SOMA) | `scripts/rp1_deploy/run_local.sh` / `run_local_soma.sh` | 35-D 50 Hz `RELIABLE KEEP_LAST(21)` continuous idle/live blend |
| Deploy Sparse5 | `scripts/rp1_deploy/run_sparse5.sh` | 35-D `/tracking/current_reference` + 42-D `/tracking/sparse5_reference` |
| UFO RP1 24-DoF + ROS 2 | `bash scripts/run_ros2.sh ufo` | GMR + ONNX latent encoder (`/ufo/live_z` & `/ufo/pico_control`); see [`docs/ufo_teleop.md`](docs/ufo_teleop.md) |
| PICO Raw Topics Only | `scripts/run_pico_topics.sh` | `/pico/*` + Viser viewer (no GMR or MJCF loaded) |
| Offline Replay Viewer | `scripts/replay_retarget_viewer.py` | Side-by-side 3D browser playback (`http://localhost:8090`) |
| Record PICO NPZ Clips | `scripts/record_pico_npz.sh` | Saves raw 24-point NPZ + HHTools NPZ under `data/pico/` |

### Optional Dependency Extras

| Feature | `uv` Extra | Additional Prerequisites |
| --- | --- | --- |
| Core config & contracts | *(default: `numpy`, `PyYAML`)* | None |
| Unit tests | `--extra test` | Runs fully offline |
| GMR whole-body solver | `--extra gmr` | Bundled RP1 MJCF & IK JSON |
| RP-Hand DexPilot solver | `--extra dexpilot` | `pin`, `nlopt`, `scipy` |
| Viser / MuJoCo 3D viewer | `--extra viewer` | OpenGL runtime (`libgl1`, `libglfw3`) |
| ZeroMQ output | `--extra zmq` | Downstream subscriber endpoint |
| UFO ONNX encoder | `--extra gmr --extra ufo` | External ONNX weights & meta JSON ([`docs/ufo_teleop.md`](docs/ufo_teleop.md)) |
| ROS 2 / `/pico/*` topics | *(system ROS 2)* | `ros2` extra is intentionally empty; use system ROS 2 |
| FRAX backend | `.venv-frax` | Created via `./scripts/setup_frax_env.sh` (Python 3.12 + `frax[ik]`) |
| SOMA backend | Isolated Python 3.12 env | External `human-humanoid-tools` (`HHTOOLS_PYTHON`) + SMPL calibration |

---

## Configuration Schema & Modular Backends

### Option B YAML Structure

All shipped configs use the canonical **6+1 section Option B schema** (while remaining backward-compatible with legacy `processing` / `outputs` / `safety` / `supervision` and `source: xrobot`):

| Top-Level Section | Responsibility |
| --- | --- |
| `input` | Input source (`pico` \| `pnlink`), capture mode (`polling` \| `callback` \| `polling_callback`), `rate_hz`, `input.pnlink` connection/replay settings, and `input.capture` field matrix |
| `runtime` | Supervisor timing & publishing: `publish_mode` (`fixed_rate` \| `event_driven`), `output_rate_hz`, timeouts (`startup_timeout_ms`, `freshness_timeout_ms`, `delayed_after_ms`, `stale_after_ms`), `stale_action`, `controller_stop` |
| `channels` | Per-channel retargeting & routing: `body` (`gmr` \| `pn_mink` \| `frax` \| `soma` \| `none`), `left_hand` / `right_hand` (`controller` \| `dexpilot` \| `none`); each declares `execution` (`inproc` \| `spawn` \| `external_python`), `retarget`, and `output` / `outputs` |
| `deploy` | Smooth idle-stand / live-reference blending state machine (`idle_preset: rp1_28dof_stand \| rp1_28dof_default`, `transition_steps`, `/start_teleop` & `/stop_teleop` Trigger services) |
| `visualization` | Local Viser / MuJoCo 3D viewer (`robot_config`, `port`, `render_hz`, `required`, `layers`) |
| `pico_topics` | In-process `/pico/*` ROS 2 topic bridge sharing the single PICO SDK session |
| `recording` *(optional)* | Dedicated ROS 2 remote recording client (`start_service`, `stop_service`, `status_topic`, `B`/`Y` rising-edge triggers, Viser status panel) |

Minimal Option B example:

```yaml
input:
  source: pico
  mode: "${XR_SOURCE_MODE:-polling}"
  rate_hz: 50
  capture:
    body: [pose]
    controllers: [primary, secondary]

runtime:
  output_rate_hz: 50
  stale_after_ms: 200

channels:
  body:
    retargeter: gmr
    robot: rp1_3_28dof
    execution: inproc
    retarget:
      joint_count: 28
      actual_human_height: 1.75
      robot_xml: "${RP1_28DOF_ROBOT_XML}"
      ik_config: "${RP1_28DOF_GMR_IK_CONFIG}"
    output:
      type: ros2_float_array
      topic: /tracking/current_reference
      qos: reliable_history_21

deploy:
  enabled: true
  idle_preset: rp1_28dof_stand
  transition_steps: 100
```

A complete, loadable, annotated reference template lives at [`configs/reference.full.yaml`](configs/reference.full.yaml). Draft-07 JSON Schema ([`configs/schema/teleop_config.schema.json`](configs/schema/teleop_config.schema.json), generated by [`roboparty_teleop/config_schema.py`](roboparty_teleop/config_schema.py)) is wired in `.vscode/settings.json` for autocompletion, validation, and hover docs with the `redhat.vscode-yaml` extension.

### Modular Channels, PN-Link, RP-Hand & Execution Lanes

- **PN-Link + `pn_mink`**: Set `input.source: pnlink` with `input.pnlink` (`provider: sdk` lazily loading the bundled SDK, or the directory in `PN_RP1_SDK_DIR`; or `provider: jsonl` for offline replay) and `channels.body.retargeter: pn_mink` (`execution: spawn`). Note that LAN IPs (`10.42.0.101` / `10.42.0.202`) in example configs are placeholder defaults — set them to your network.
- **RP-Hand (`left_hand` / `right_hand`)**:
  - `controller`: maps trigger/grip in-process to 6 integer motor counts `[0, 10000]`.
  - `dexpilot`: converts PICO 26-joint or PN 20-joint hands to 6 wrist-local points, solves via lazy-loaded Pinocchio/NLopt DexPilot (supporting `thumb_flexion_side_coupling` in `configs/hands/pn_hand_dexpilot.yaml`), and maps to 6 counts (`uv sync --extra dexpilot`).
  - `none`: zero-solver passthrough.
  - Publishes `std_msgs/Int32MultiArray` via `ros2_dexhand` (default `/dexhand_left/cmd`, `/dexhand_right/cmd`, QoS `RELIABLE / KEEP_LAST(1) / VOLATILE`).
- **Execution Lanes (`inproc` / `spawn` / `external_python`)**: `spawn` and `external_python` run workers over a binary IPC pipe (`roboparty_teleop/runtime/lanes.py`, `binary_ipc.py`), isolating solver GIL/crashes and clearing `PYTHONPATH` for `external_python` to avoid ROS Humble vs. Python 3.12 conflicts.
- **Event-Driven Publishing**: `runtime.publish_mode: event_driven` sends each solved frame immediately to minimize multi-channel latency. With `deploy.enabled: true`, the body still publishes at `output_rate_hz`; only the commands of following hands are sent immediately.
- **Hand Start, Stop, and Loss**: with `deploy.enabled: true` the hands open at startup without **A**, blend to following in 0.3 s, and open within 0.3 s after **X**, so a held object falls (`deploy.hand_stop: hold` keeps the grip and also skips the opening at startup). A hand with bad or missing data stops alone and keeps its pose until **A** (`runtime.hand_stale_after_ms`: 300 ms for PN-Link, 1000 ms for PICO).

### FRAX Backend

FRAX reuses the exact GMR IK JSON (`assets/gmr/xrobot_to_rp1_28dof.json`) and targets, replacing only the solver with a single-step differential QP (ElastiQP) enforcing joint limits, floor height (`floor: auto` or fixed meters), and sphere self-collision avoidance (`assets/frax/rp1_28dof_spheres.yml`, regenerated via `.venv/bin/python scripts/generate_rp1_frax_spheres.py` after MJCF edits). Because `frax[ik]` requires Python ≥ 3.11, it runs in an isolated `.venv-frax`:

```bash
./scripts/setup_frax_env.sh
./scripts/run_zmq_frax_28dof.sh    # or ./scripts/run_ros2_frax_28dof.sh
```

### SOMA / HHTools Backend

Runs `human-humanoid-tools` (`hhtools`) in a separate Python 3.12 environment (`reference: smpl`):

```bash
export HHTOOLS_PYTHON=/absolute/path/to/human-humanoid-tools/.venv/bin/python
export RP1_SOMA_CALIBRATION="$PWD/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml"
"$HHTOOLS_PYTHON" -E -c "from hhtools.robot.registry import get; get('rp1')"
./scripts/run_ros2_soma_28dof.sh
```

Record calibration or motion clips with `./scripts/record_pico_npz.sh --name calib_stand --duration 5` (see [`data/pico/README.md`](data/pico/README.md)).

### Human Pose Output (`retargeter: none`)

Use this to send the operator's joints without computing any robot joints. Minimal config:

```yaml
input: {source: pico, mode: polling}
channels:
  body:
    retargeter: none
    output: {type: ros2_human_pose, topic: /human/body_reference, qos: reliable_latest}
```

- The message is `sensor_msgs/MultiDOFJointState`: `joint_names` plus one transform per joint, in meters and xyzw quaternions, all in `header.frame_id`. It carries 24 PICO joints or 21 PN-Link joints, not scaled to the robot.
- It waits for **A** like every other output and has no stand pose. The receiver needs its own timeout and blending; no robot-side receiver is included yet.
- A retargeted body can add a `ros2_human_pose` output next to its robot output, but not with `deploy.enabled: true`.

### Optional Remote Recording (`recording:`)

Setting `recording.enabled: true` spawns a dedicated background ROS 2 daemon thread (`RecordingController`) on its own `rclpy.context.Context` with lazy `capture_recorder` imports so recording never blocks the control loop. On PICO sources:

- Right **B** (`right.secondary`, rising edge): starts recording only; it does not affect teleop start/stop.
- Left **Y** (`left.secondary`, rising edge, takes precedence over B): stops and saves recording.
- When `visualization.enabled: true`, Viser automatically displays a read-only **Recording** status panel and elapsed timer. Exiting teleop never sends an unsolicited stop request.

### UFO Latent-Space Teleop

For the specialized 24-DoF UFO ONNX backward encoder interface (`/ufo/live_z` + `/ufo/pico_control`, launched via `bash scripts/run_ros2.sh ufo`), see [`docs/ufo_teleop.md`](docs/ufo_teleop.md).

---

## Transport Contracts & Safety Gating

The Supervisor starts and stops every output. The body and each hand are judged separately:

- Output starts locked, and right **A** starts it. Only the UFO profile starts unlocked.
- While locked, deploy profiles publish the stand pose and open the hands, even before the first **A**; other profiles send nothing.
- Left **X** stops everything. Body data older than `runtime.stale_after_ms` (200 ms) stops only the body, and a lost hand stops only that hand (see Hand Start, Stop, and Loss). Release **A** and press it again to resume; channels that still follow are not disturbed.
- **A** pressed without fresh data is ignored, not remembered. The terminal prints the reason.
- Terminal **A** / **X**, the web Start/Stop buttons, and the deploy services follow the same rules. PN-Link has no controllers, so use these; its capture must be running.

| Profile | Protocol & QoS | Default Behavior |
| --- | --- | --- |
| Generic RP1 ROS 2 | `/tracking/current_reference`, `std_msgs/Float32MultiArray`, `BEST_EFFORT / KEEP_LAST(1)` | Sends nothing until right **A**, then publishes fresh body references until **X** or data loss; no blending |
| RP1 Deploy and PN-Link | `/tracking/current_reference` (35-D) + optional `/tracking/sparse5_reference` (42-D), `RELIABLE / KEEP_LAST(21)`, 50 Hz | Always publishes: stand pose while stopped, with a 100-step (2 s) blend to and from the live reference; `/start_teleop` & `/stop_teleop` Trigger services |
| RP1 ZMQ | `tcp://*:28701` (`RealtimeMotionBuffer` JSON) | Includes MuJoCo FK body poses (`build_fk_reference: true`) |
| RP-Hand ROS 2 | `/dexhand_{left,right}/cmd`, `std_msgs/Int32MultiArray`, `RELIABLE / KEEP_LAST(1)` | 6 integer motor counts in `[0, 10000]`; open pose at startup and after **X** with `deploy`; last posture after data loss |
| Human Pose ROS 2 | Configured topic, e.g. `/human/body_reference`, `sensor_msgs/MultiDOFJointState`, configured QoS | Sends nothing until **A**; stops on **X** or data loss; no stand pose |
| PICO Raw Topics | `/pico/body/poses`, `/pico/hand/*`, `/pico/controller/*`, `BEST_EFFORT / VOLATILE` | Emits on component delta (no fixed-rate heartbeat); preview/recording only, not gated by the Supervisor |

RP1 reference layout is `root xyz (3) + quaternion wxyz (4) + joint positions (24 or 28)` in meters and radians, following the canonical joint order in `configs/robots/rp1_{24,28}dof.yaml`. Body freshness is tracked strictly from Body timestamps/IMU/poses; active hand or controller updates never keep a stale Body stream alive. Full controller/keyboard button mappings are documented in [`docs/pico_buttons_zh.md`](docs/pico_buttons_zh.md).

---

## Environment Variables & Assets

| Variable | Purpose / Default |
| --- | --- |
| `ROBOPARTY_TELEOP_PYTHON` | Python interpreter used by launch scripts (default `.venv/bin/python`) |
| `XR_SOURCE_MODE` | `polling` (default) or `callback` (requires callback-enabled SDK) |
| `TELEOP_PYTHON_SITE` | Optional extra directory appended to `PYTHONPATH` for SDK lookup |
| `TELEOP_ASSETS` | Asset root directory (default `<repo>/assets`) |
| `TELEOP_CONFIG` | Overrides YAML for `scripts/run_ros2.sh` (`run_ros2.sh ufo` always uses `configs/teleop_ufo.yaml`) |
| `ROS_SETUP` | Custom ROS 2 `setup.bash` path (auto-detects Humble/Jazzy when unset) |
| `RP1_ROBOT_XML` / `RP1_GMR_IK_CONFIG` / `RP1_VISUALIZATION_CONFIG` | 24-DoF MJCF, GMR IK JSON, viewer config |
| `RP1_28DOF_ROBOT_XML` / `RP1_28DOF_GMR_IK_CONFIG` / `RP1_28DOF_VISUALIZATION_CONFIG` | 28-DoF MJCF, GMR IK JSON, viewer config |
| `RP1_ZMQ_ENDPOINT` | ZMQ bind address (default `tcp://*:28701`) |
| `FRAX_PYTHON` / `RP1_28DOF_URDF` / `RP1_28DOF_FRAX_SPHERES` | FRAX interpreter (`.venv-frax/bin/python`), URDF, collision spheres |
| `PN_RP1_SDK_DIR` / `PN_CALIBRATION` | PN-Link SDK directory (default: bundled `roboparty_teleop/vendor/pnlink`) and operator skeleton calibration JSON |
| `HHTOOLS_PYTHON` / `RP1_SOMA_CALIBRATION` | Isolated SOMA/HHTools Python 3.12 interpreter and calibration YAML |
| `RP1_DEPLOY_CONFIG` / `PICO_TOPICS_CONFIG` | Overrides deploy or PICO-only launch YAMLs |

---

## Troubleshooting

| Symptom | Diagnosis & Fix |
| --- | --- |
| `pytest` fails importing `lark` / `launch_testing` | `pyproject.toml` already disables `launch_testing` & `launch_ros`; if another system ROS pytest plugin conflicts, run `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q` |
| Cannot import `rclpy` or C extensions | Source ROS 2 (`source scripts/lib/source_ros.sh`) and confirm `.venv/bin/python --version` matches your ROS distro (3.10 for Humble, 3.12 for Jazzy) |
| Cannot import `xrobotoolkit_sdk` or `.so` missing | Complete step 3; verify `.pth` points to `.venv/vendor/xrobot` and run `ldd` on the extension |
| `undefined environment variable: XR_SOURCE_MODE` | Export `XR_SOURCE_MODE=polling` before direct CLI runs, or use a wrapper script under `scripts/` |
| Viewer works but no ROS 2 / ZMQ output | Check Supervisor state (`WAIT_START` / `WAIT_REARM` / `MANUAL_STOP` / `STALE`), verify fresh Body frames, then release and press right **A**; the terminal prints why a press was ignored |
| ROS 2 topic visible but no messages arrive | Run `ros2 topic info <topic> --verbose` to check QoS (`best_effort` vs `reliable`), `ROS_DOMAIN_ID`, and DDS discovery settings |
| Port `8080` or `28701` already in use | Stop duplicate instances or override `visualization.port` / `RP1_ZMQ_ENDPOINT` |

---

## Documentation Index

- [简体中文 README](README_zh.md) — Complete Chinese guide.
- [Full Configuration Reference](configs/reference.full.yaml) — Loadable Option B reference with detailed annotations.
- [Configuration JSON Schema](configs/schema/teleop_config.schema.json) — Draft-07 schema for VS Code completion & validation.
- [Architecture Guide (Chinese)](docs/architecture_zh.md) — Modular architecture, Option B schema, channels, execution lanes, supervision, and recording.
- [Runtime & Wire Contracts](docs/runtime_contract.md) — Detailed pipeline semantics, coordinate safety, input delta rules, and transport contracts.
- [UFO Teleop Guide](docs/ufo_teleop.md) — Specialized ONNX latent-space teleop interface (`bash scripts/run_ros2.sh ufo`).
- [PICO Button Reference](docs/pico_buttons_zh.md) — Controller and keyboard mappings across generic, deploy, recording, and UFO profiles.
- [PICO Field SOP (Chinese)](docs/pico_sop_zh.md) — Wearing, calibration, client setup, launch, following, shutdown, and troubleshooting.
- [PN-Link Field SOP (Chinese)](docs/pnlink_sop_zh.md) — Network, suit calibration, reference checks, following, recovery after data loss, and current limitations.
- [PICO Clip Recording & Calibration](data/pico/README.md) — NPZ format and HHTools calibration workflow.
