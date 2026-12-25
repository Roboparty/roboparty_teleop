# RoboParty Teleop

[English](README.md) | **简体中文**

**RoboParty Teleop**（`roboparty_teleop`）是面向 **RP1 人形机器人**与 **RP-Hand 灵巧手**的模块化 Python 遥操作框架，统一接入 XR 头显与惯性动捕（PICO / XRoboToolkit、诺亦腾 PN-Link），支持可插拔全身/手部重定向后端、进程隔离执行通道（Execution Lanes）、实时安全监督门控、浏览器 3D 可视化、可选远端录制客户端以及 ROS 2 / ZeroMQ 传输协议。

本项目是通过 `uv` 管理的 Python 包，不包含 ament `package.xml`，**不需要 `colcon build`**；启用 ROS 2 传输时，`rclpy` 与消息包直接由系统 ROS 2 提供。

> [!WARNING]
> **真机安全免责声明**：遥操作输出将直接驱动物理人形机器人与灵巧手硬件。在连接任何真机输出之前，务必先在仿真中完整验证坐标标定、工作空间边界、操作员门控及独立的**机器人侧物理急停**。软件监督门控与暂停按键不能替代物理急停。

---

## 系统架构

```mermaid
flowchart LR
  subgraph Input["输入源"]
    PICO["PICO / XRoboToolkit\n(polling / native callback)"]
    PN["诺亦腾 PN-Link\n(100 Hz UDP SDK / JSONL 回放)"]
  end

  subgraph Core["核心管线（Option B）"]
    PLAN["AcquisitionPlan\n与坐标标准化\n(米、wxyz、右手系)"]
    DELTA["组件变化检测\n与依赖路由"]
    subgraph Lanes["模块化通道与执行通道 (inproc / spawn / external_python)"]
      BODY["channels.body\nGMR | FRAX | SOMA | PN-Mink | none"]
      HANDS["channels.left_hand / right_hand\ncontroller | dexpilot | none"]
    end
    SUP["Runtime 监督器\n(A 开始 / X 停止 / 新鲜度)\nfixed_rate | event_driven\n+ 可选 Deploy 站姿混合"]
  end

  subgraph Out["输出与旁路观测"]
    ROS["ROS 2\n/tracking/current_reference\n/tracking/sparse5_reference\n/dexhand_{left,right}/cmd\n人体位姿（可选）"]
    ZMQ["ZeroMQ\nsim2real JSON\n(tcp://*:28701)"]
    UFO["ROS 2 UFO Latent\n/ufo/live_z & /ufo/pico_control"]
    VIS["异步 Viser / MuJoCo\n3D 可视化 (:8080)"]
    PTOP["可选 /pico/*\nROS 2 原始话题"]
    REC["可选远端录制客户端\n(capture_recorder + Viser 面板)"]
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

## 能力矩阵

| 类别 | 模块 / 后端 | 开源可用性 | 说明与外部依赖 |
| --- | --- | --- | --- |
| **输入源** | `pico`（`XRoboToolkit`） | 开箱即用 | 需安装 XRoboToolkit PC Service 并按本文步骤编译固定版本 Pybind |
| | `pnlink`（`PN-Link`） | 随仓附带 SDK（Linux x86_64 / arm64） | 实时 UDP 默认加载 [`roboparty_teleop/vendor/pnlink`](roboparty_teleop/vendor/pnlink/ORIGIN.md)（受供应商条款约束），可用 `PN_RP1_SDK_DIR` 覆盖；离线 `provider: jsonl` 回放不加载 SDK |
| **全身重定向** | `gmr`（24-DoF / 28-DoF） | 开箱即用 | 锁定上游 `YanjieZe/GMR` 求解器（`uv sync --extra gmr`）+ 内置 RP1 MJCF 与 IK JSON |
| | `frax`（28-DoF 微分 QP IK） | 开箱即用 | ElastiQP 单步 QP，原生支持关节限位、地面防穿地与碰撞球自碰撞约束（`scripts/setup_frax_env.sh`） |
| | `pn_mink`（28-DoF 微分 QP IK） | 开箱即用 | 面向 PN-Link 的 Mink/DAQP 求解器（`execution: spawn`） |
| | `soma`（`HHTools`） | 可选外部环境 | 通过 `HHTOOLS_PYTHON` 在独立 Python 3.12 `human-humanoid-tools` 子进程中运行 |
| | `none` | 开箱即用 | 无求解器，只输出对齐后的人体关节（见[人体位姿输出](#人体位姿输出retargeter-none)） |
| | `skeleton`（可选） | 开箱即用 | 重定向前统一不同操作员的骨架：`uniform_scale`（统一大小）或 `standard_bones`（统一骨长），见[架构说明 6.2 节](docs/architecture_zh.md#62-骨架统一channelsbodyretargetskeleton) |
| **灵巧手重定向** | `controller`（RP-Hand） | 开箱即用 | 同进程将手柄 trigger/grip 映射为 6 路 `[0, 10000]` 整数指令 |
| | `dexpilot`（RP-Hand） | 开箱即用 | 6 点 Pinocchio/NLopt DexPilot，兼容 PICO 26 关节与 PN 20 关节（`uv sync --extra dexpilot`） |
| **输出传输** | `ros2_float_array` / `ros2_dexhand` / `ros2_human_pose` | 开箱即用 | 由系统 ROS 2 Humble（Ubuntu 22.04）或 Jazzy（Ubuntu 24.04）提供 |
| | `sim2real_zmq` / `zmq` | 开箱即用 | `uv sync --extra zmq`；兼容 `RealtimeMotionBuffer` JSON 协议 |
| | `ros2_ufo_latent` | 可选外部模型与部署端 | ONNX Backward Encoder 封装；模型权重与机器人端 actor 未随仓分发，见 [`docs/ufo_teleop.md`](docs/ufo_teleop.md) |
| **工具与运维** | Viser + MuJoCo 3D 可视化、离线对比与回放 | 开箱即用 | `uv sync --extra viewer`；`:8090` 浏览器并排对比回放 |
| | Option B YAML Schema 与 CLI 自省 | 开箱即用 | Draft-07 JSON Schema + `--describe` / `--show-effective` |
| | 远端录制控制（`recording:`） | 可选外部 ROS 2 接口包 | 独立 ROS 2 后台客户端 + Viser 状态面板，对接外部 `capture_recorder` 服务与心跳话题 |

---

## 快速开始（无需硬件）

克隆仓库后，无需连接头显、ROS 2 或机器人硬件，即可直接运行全量单元测试、查询配置 Schema，以及运行离线重定向对比与回放预览。

### 1. 安装环境

需要 Python 3.10+ 与 [`uv`](https://docs.astral.sh/uv/getting-started/installation/)：

```bash
git clone https://github.com/Roboparty/roboparty_teleop.git
cd roboparty_teleop

# 安装核心包 + 测试 + ZMQ + 可视化 + GMR 求解器
uv venv --python 3.10 .venv
uv sync --locked --extra test --extra zmq --extra viewer --extra gmr
```

> 如果你在装有 ROS 2 Humble/Jazzy 的 Ubuntu 上，并计划在同一虚拟环境中运行实时 ROS 2 节点，请按[实机与实时环境构建](#2-创建项目环境并安装-python-依赖)使用 `--python /usr/bin/python3 --system-site-packages` 创建 `.venv`。

### 2. 运行全量离线单元测试

```bash
.venv/bin/python -m pytest -q
```

> `pyproject.toml` 已通过 `addopts` 自动屏蔽系统 ROS 2 的 `launch_testing` / `launch_ros` 插件，避免 `--system-site-packages` 环境下因缺少 `lark` 等系统测试依赖导致导入失败。若宿主机存在其他系统级 ROS pytest 插件冲突，可使用 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q`。

### 3. 配置自省与校验

```bash
# 查看顶层 Option B Schema 分段说明
.venv/bin/python -m roboparty_teleop --describe

# 按路径查询任意字段的类型、枚举值与中文文档
.venv/bin/python -m roboparty_teleop --describe input.capture
.venv/bin/python -m roboparty_teleop --describe channels.body

# 展开环境变量与默认值，打印配置最终生效的完整 YAML
.venv/bin/python -m roboparty_teleop --show-effective --config configs/reference.full.yaml
```

### 4. 离线重定向对比与浏览器回放预览

准备好录制的 PICO 动作片段（`data/pico/raw/<clip>.npz`，录制格式见 [`data/pico/README.md`](data/pico/README.md)）后，可离线量化对比不同重定向后端，或在浏览器（`http://localhost:8090`）中并排回放：

```bash
# 量化对比（跟踪误差、关节限位、脚底高度、自碰撞、单帧耗时）
.venv/bin/python scripts/compare_body_retargeters.py \
  --clip data/pico/raw/walk_001.npz \
  --config configs/teleop_zmq_28dof.yaml \
  --config configs/teleop_zmq_frax_28dof.yaml

# 浏览器并排 3D 回放（播放/暂停/拖动帧；脚底低于站立地面时脚下显示红点）
.venv/bin/python scripts/replay_retarget_viewer.py \
  --clip data/pico/raw/walk_001.npz \
  --config configs/teleop_zmq_28dof.yaml \
  --config configs/teleop_zmq_frax_28dof.yaml
```

回放结果缓存在 `output/retarget_replay/`（不纳入 Git），重复打开同一片段无需重新计算。PN-Link 路径也支持在无 SDK 环境下通过 `input.pnlink.provider: jsonl` + `replay_path` 进行离线回放。

---

## 实机与实时环境构建（Ubuntu + ROS 2 + XRoboToolkit SDK）

以下步骤适用于 x86_64 上的 **Ubuntu 22.04 + ROS 2 Humble + 系统 Python 3.10**，以及 **Ubuntu 24.04 + ROS 2 Jazzy + 系统 Python 3.12**。除明确写出的目录外，请在**仓库根目录、同一个 Bash 终端**中按顺序执行（第 2–4 步共用环境变量；PC Service 到第 5 步在独立终端启动）。

### 1. 准备系统依赖和 PC Service

| 依赖 | 作用 |
| --- | --- |
| `uv` | 管理本项目 `.venv` 和锁定依赖 |
| ROS 2 Humble 或 Jazzy | 系统安装，提供 `rclpy` 和 ROS 消息包 |
| XRoboToolkit PC Service | 系统应用，连接头显并接收跟踪数据 |
| `libPXREARobotSDK.so` | C++ 客户端库，供 Python 扩展连接 PC Service |
| `xrobotoolkit_sdk` | 针对当前项目解释器编译的 Python 扩展 |

先完成 [uv 安装](https://docs.astral.sh/uv/getting-started/installation/) 和 ROS 2 apt 源配置（[Humble](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html) / [Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)），再安装系统依赖：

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

从 [官方 Releases](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases) 下载匹配系统版本（22.04 / 24.04，amd64）的 PC Service `.deb` 并安装：

```bash
sudo apt install ./XRoboToolkit_PC_Service_版本号_ubuntu_系统版本_amd64.deb
```

头显端需安装配套 XRoboToolkit 应用并启用人体跟踪。**安装 PC Service 不等于安装了 Python SDK**，仍需完成第 3 步编译 `xrobotoolkit_sdk`。

### 2. 创建项目环境并安装 Python 依赖

在仓库根目录执行（先退出其他激活的 Python/Conda 环境）：

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1

uv venv --python /usr/bin/python3 --system-site-packages .venv
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr
source .venv/bin/activate
```

使用系统解释器是为了匹配 ROS 原生扩展（Humble 为 3.10，Jazzy 为 3.12）；`--system-site-packages` 让虚拟环境访问系统 ROS 包。

### 3. 从源码构建并接入 XRoboToolkit SDK

继续在**第 2 步的同一个终端**中从仓库根目录依次执行 3.1–3.3。使用以下两个已验证的固定提交（含原生回调支持、`$ORIGIN` 动态库搜索路径与 `pybind11==3.0.1`）：

| 组件 | 源码仓库 | 固定提交 |
| --- | --- | --- |
| 原生 SDK | [XR-Robotics/XRoboToolkit-PC-Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service) | `85bac4dbc1fd5cef42c74a160d9c30aa3491f122` |
| Python binding | [Axellwppr/XRoboToolkit-PC-Service-Pybind](https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind) | `a7ae949849ef335f0fa7bbef1e741c5b35e2124e` |

**3.1 下载并切换至固定提交**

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

**3.2 编译原生 SDK 并复制头文件**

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

**3.3 修复退出 GIL 死锁并编译 Python 扩展**

固定版本的 `deinit()` 退出时持有 Python GIL 等待接收线程，而接收线程回调也需获取 GIL。先应用幂等补丁再编译至 `.venv/vendor/xrobot/`：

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

> 重建 `.venv` 后需重做 3.3；移动仓库目录后建议重建环境以更新 `.pth` 路径。

### 4. 验证环境和资源

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1
source .venv/bin/activate
export XR_SOURCE_MODE=polling

python -m roboparty_teleop --config configs/teleop_ros2.yaml --check-sdk
```

检查输出的 JSON：不应出现任何 `*_error` 字段，`native_callback`、`robot_xml_exists` 和 `ik_config_exists` 均应为 `true`，且 `xrobotoolkit_sdk` 路径位于 `.venv/vendor/xrobot/`。（注意：`--check-sdk` 遇到可选依赖导入失败时仍可能返回退出码 0，须检查 JSON 内容。）

### 5. 启动与观察

在独立终端启动 PC Service（已运行时可跳过）：

```bash
/opt/apps/roboticsservice/runService.sh
```

回到仓库根目录启动 RP1 24-DoF GMR + ROS 2 遥操作（日常启动直接运行脚本即可，无需手动激活 `.venv` 或 `source` ROS）：

```bash
./scripts/run_ros2.sh
```

打开浏览器查看 [Viser 3D 可视化](http://localhost:8080)。启动后输出默认锁定：人体跟踪正常后，按右 **A** 开始。然后在另一终端观察 ROS 2 话题：

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
ros2 topic info /tracking/current_reference --verbose
ros2 topic echo /tracking/current_reference std_msgs/msg/Float32MultiArray \
  --qos-reliability best_effort --qos-durability volatile --once
```

24-DoF 消息包含 31 个浮点数（`root xyz + quat wxyz + 24 关节`）。按左 **X** 或断流达到 200 ms 都会停止输出，松开后重新按右 **A** 恢复；`Ctrl-C` 退出。

---

## 运行场景与启动入口

每次仅启动一个入口，避免争用 SDK 连接、`8080` viewer 端口、`28701` ZMQ 端口或相同 ROS 话题。

| 场景 | 入口脚本 / 配置 | 输出与特点 |
| --- | --- | --- |
| RP1 24-DoF GMR + ROS 2 | `scripts/run_ros2.sh` | 31-D `/tracking/current_reference`（`BEST_EFFORT`），标准 Supervisor 门控 |
| RP1 28-DoF GMR + ROS 2 | `scripts/run_ros2_28dof.sh` | 35-D `/tracking/current_reference` + 可选 `/pico/*` |
| RP1 28-DoF FRAX + ROS 2 | `scripts/run_ros2_frax_28dof.sh` | 35-D QP IK（地面与自碰撞约束，`.venv-frax`） |
| RP1 28-DoF SOMA + ROS 2 | `scripts/run_ros2_soma_28dof.sh` | 35-D，独立 HHTools Python 3.12 环境 |
| RP1 28-DoF PN-Link + ROS 2 | `configs/teleop_ros2_pnlink_28dof.yaml` | 100 Hz PN-Link + `pn_mink`（`spawn`）+ 50 Hz 站姿/跟随平滑过渡（终端 **A** / **X**；**N** / **F** 采集、**C** 标定、**R** 恢复手部姿态） |
| 模块化 PICO 全身 + 灵巧手 | `configs/teleop_modular_pico_body_hands.yaml` | GMR 28-DoF + 左右手 `controller`（启动后张开，跟随中算出后立即发布）+ 50 Hz 身体站姿/跟随平滑过渡 |
| 模块化 PN-Link 全身 + 灵巧手 | `configs/teleop_modular_pnlink_body_hands.yaml` | PN-Link 100 Hz + `pn_mink`（`spawn`）+ 左右手 `dexpilot`（`spawn`，启动后张开）+ 50 Hz 身体站姿/跟随平滑过渡 |
| RP1 24/28-DoF GMR + ZMQ | `scripts/run_zmq.sh` / `scripts/run_zmq_28dof.sh` | `sim2real` `RealtimeMotionBuffer` JSON（`tcp://*:28701`） |
| RP1 28-DoF GMR + 手部叠加 | `scripts/run_zmq_gmr_hands.sh` | ZMQ 全身参考 + Viewer 手部骨架叠加 |
| RP1 28-DoF FRAX + ZMQ | `scripts/run_zmq_frax_28dof.sh` | `sim2real` JSON（`.venv-frax`） |
| RP1 24/28-DoF SOMA + ZMQ | `scripts/run_zmq_soma.sh` / `scripts/run_zmq_soma_28dof.sh` | `sim2real` JSON（HHTools） |
| 真机部署推理（GMR / SOMA） | `scripts/rp1_deploy/run_local.sh` / `run_local_soma.sh` | 35-D 50 Hz `RELIABLE KEEP_LAST(21)` 持续站姿/实时参考混合 |
| 真机部署 Sparse5 | `scripts/rp1_deploy/run_sparse5.sh` | 35-D `/tracking/current_reference` + 42-D `/tracking/sparse5_reference` |
| UFO RP1 24-DoF + ROS 2 | `bash scripts/run_ros2.sh ufo` | GMR + ONNX 隐向量编码（`/ufo/live_z` 与 `/ufo/pico_control`）；见 [`docs/ufo_teleop.md`](docs/ufo_teleop.md) |
| 仅发布 PICO 原始数据 | `scripts/run_pico_topics.sh` | `/pico/*` 与 Viser（不加载 GMR 或 MJCF） |
| 离线回放对比 | `scripts/replay_retarget_viewer.py` | 浏览器并排 3D 回放（`http://localhost:8090`） |
| 录制标定 / 动作片段 | `scripts/record_pico_npz.sh` | 生成原始 24 点 NPZ 与 HHTools NPZ（`data/pico/`） |

### 可选依赖汇总

| 功能 | `uv` Extra | 额外前提 |
| --- | --- | --- |
| 基础配置、数据结构 | 默认（`numpy`、`PyYAML`） | 无 |
| 单元测试 | `--extra test` | 全量无硬件离线运行 |
| GMR 全身重定向 | `--extra gmr` | 仓库内置 RP1 MJCF 与 IK JSON |
| RP-Hand DexPilot | `--extra dexpilot` | `pin`、`nlopt`、`scipy` |
| Viser / MuJoCo 可视化 | `--extra viewer` | OpenGL 图形库（`libgl1`、`libglfw3`） |
| ZeroMQ 输出 | `--extra zmq` | 下游约定 endpoint |
| UFO ONNX 编码器 | `--extra gmr --extra ufo` | 外部 ONNX 权重与 meta JSON（[`docs/ufo_teleop.md`](docs/ufo_teleop.md)） |
| ROS 2 / `/pico/*` 话题 | 系统 ROS 2 | `ros2` extra 为空，不通过 pip 安装 ROS |
| FRAX 后端 | `.venv-frax` | `./scripts/setup_frax_env.sh` 创建（Python 3.12 + `frax[ik]`） |
| SOMA 后端 | 独立 Python 3.12 环境 | 外部 `human-humanoid-tools`（`HHTOOLS_PYTHON`）与 SMPL 标定 |

---

## 配置结构与模块化后端

### Option B 六段式（+ 可选录制）YAML 结构

随仓全部配置采用 **Option B 通道结构**（同时向后兼容旧版 `processing` / `outputs` / `safety` / `supervision` 与 `source: xrobot`）：

| 顶层字段 | 职责 |
| --- | --- |
| `input` | 输入源（`pico` \| `pnlink`）、采集模式（`polling` \| `callback` \| `polling_callback`）、`rate_hz`、`input.pnlink` 连接/回放参数与 `input.capture` 采集矩阵 |
| `runtime` | 监督器时间阈值与发布方式：`publish_mode`（`fixed_rate` \| `event_driven`）、`output_rate_hz`、超时阈值（`startup_timeout_ms` / `freshness_timeout_ms` / `delayed_after_ms` / `stale_after_ms`）、`stale_action`、`controller_stop` |
| `channels` | 按物理通道组织重定向与输出：`body`（`gmr` \| `pn_mink` \| `frax` \| `soma` \| `none`）、`left_hand` / `right_hand`（`controller` \| `dexpilot` \| `none`）；各通道独立配置 `execution`（`inproc` \| `spawn` \| `external_python`）、`retarget` 与 `output` / `outputs` |
| `deploy` | 真机平滑过渡与空闲站姿状态机（`idle_preset: rp1_28dof_stand \| rp1_28dof_default`、`transition_steps`、`/start_teleop` 与 `/stop_teleop` Trigger 服务） |
| `visualization` | 本地 Viser / MuJoCo 实时 3D 可视化（`robot_config`、`port`、`render_hz`、`required`、`layers`） |
| `pico_topics` | 同进程共享唯一 PICO SDK 实例发布的 `/pico/*` ROS 2 话题桥接 |
| `recording`（可选） | 独立 ROS 2 后台录制客户端（`start_service`、`stop_service`、`status_topic`、`B`/`Y` 触发与 Viser 状态面板） |

最小示例：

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

全量可加载中文注释模板见 [`configs/reference.full.yaml`](configs/reference.full.yaml)。仓库内置 Draft-07 JSON Schema（[`configs/schema/teleop_config.schema.json`](configs/schema/teleop_config.schema.json)，由 [`roboparty_teleop/config_schema.py`](roboparty_teleop/config_schema.py) 生成），在 VS Code 中安装 `redhat.vscode-yaml` 插件即可获得字段补全、实时校验与中文悬停提示。

### 模块化通道、PN-Link、RP-Hand 与 Execution Lanes

- **PN-Link + `pn_mink`**：`input.source: pnlink` 搭配 `input.pnlink`（`provider: sdk` 默认懒加载随仓 SDK，可用 `PN_RP1_SDK_DIR` 覆盖；或 `provider: jsonl` 离线回放）与 `channels.body.retargeter: pn_mink`（`execution: spawn`）。示例配置中的局域网 IP（`10.42.0.101` / `10.42.0.202`）仅为占位默认值，实际使用请按本机网段修改。
- **RP-Hand（`left_hand` / `right_hand`）**：
  - `controller`：同进程将手柄 trigger/grip 映射为 6 路 `[0, 10000]` 整数计数；
  - `dexpilot`：将 PICO 26 关节或 PN 20 关节转为腕部局部 6 点，经懒加载 Pinocchio/NLopt DexPilot（支持 `configs/hands/pn_hand_dexpilot.yaml` 中的 `thumb_flexion_side_coupling`）求解并映射为 6 路计数（`uv sync --extra dexpilot`）；
  - `none`：无求解器透传占位；
  - 输出通过 `ros2_dexhand` 以 `std_msgs/Int32MultiArray`（`RELIABLE / KEEP_LAST(1) / VOLATILE`）发布至 `/dexhand_left/cmd` 与 `/dexhand_right/cmd`。
- **Execution Lanes（`inproc` / `spawn` / `external_python`）**：`spawn` 与 `external_python` 通过二进制管道（`roboparty_teleop/runtime/lanes.py`、`binary_ipc.py`）隔离求解器 GIL 与崩溃，`external_python` 会自动清理 `PYTHONPATH` 以隔离 ROS Humble 系统 Python 与高版本求解器虚拟环境。
- **事件驱动发布**：设置 `runtime.publish_mode: event_driven` 后，每解算出一帧立即发布，降低多通道延迟。`deploy.enabled: true` 时身体仍按 `output_rate_hz` 发布，只有跟随中的手部指令立即发布。
- **灵巧手启停与断流**：`deploy.enabled: true` 时，双手在启动后不按 **A** 就会张开，按 **A** 用 0.3 秒过渡到跟随，按 **X** 在 0.3 秒内张开，手中物体会掉落（`deploy.hand_stop: hold` 保持姿势，启动时也不张开）。某只手的数据无效或中断时，只停这只手并保持姿势，重新按 **A** 才恢复（`runtime.hand_stale_after_ms`：PN-Link 300 ms，PICO 1000 ms）。

### FRAX 后端

FRAX 复用 GMR 的 IK JSON（`assets/gmr/xrobot_to_rp1_28dof.json`）与相同目标位姿，仅将求解器替换为单步微分 QP（ElastiQP），将关节限位、地面高度（`floor: auto` 或固定米数）与球体自碰撞避障（`assets/frax/rp1_28dof_spheres.yml`，修改 MJCF 后可通过 `.venv/bin/python scripts/generate_rp1_frax_spheres.py` 重新生成）作为约束。由于 `frax[ik]` 依赖 Python ≥ 3.11，通过独立 `.venv-frax` 运行：

```bash
./scripts/setup_frax_env.sh
./scripts/run_zmq_frax_28dof.sh    # 或 ./scripts/run_ros2_frax_28dof.sh
```

### SOMA / HHTools 后端

在独立的 Python 3.12 环境中运行 `human-humanoid-tools`（标定 `reference: smpl`）：

```bash
export HHTOOLS_PYTHON=/absolute/path/to/human-humanoid-tools/.venv/bin/python
export RP1_SOMA_CALIBRATION="$PWD/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml"
"$HHTOOLS_PYTHON" -E -c "from hhtools.robot.registry import get; get('rp1')"
./scripts/run_ros2_soma_28dof.sh
```

使用 `./scripts/record_pico_npz.sh --name calib_stand --duration 5` 录制标定或测试片段（流程见 [`data/pico/README.md`](data/pico/README.md)）。

### 人体位姿输出（`retargeter: none`）

只发送操作员的人体关节，不计算机器人关节。最小配置：

```yaml
input: {source: pico, mode: polling}
channels:
  body:
    retargeter: none
    output: {type: ros2_human_pose, topic: /human/body_reference, qos: reliable_latest}
```

- 消息类型为 `sensor_msgs/MultiDOFJointState`：`joint_names` 加每个关节的 transform，单位为米，四元数为 xyzw，都在 `header.frame_id` 坐标系下。PICO 为 24 个关节，PN-Link 为 21 个关节，未按机器人尺寸缩放。
- 与其他输出一样，按 **A** 后才发送，且没有站姿。接收端需自行实现超时与平滑过渡；目前还没有机器人侧接收端。
- 已做重定向的 body 也可以在机器人输出之外再加一个 `ros2_human_pose` 输出，但不能与 `deploy.enabled: true` 同用。

### 可选远端录制模块（`recording:`）

开启 `recording.enabled: true` 后，系统会启动独立的后台 ROS 2 守护线程（`RecordingController`，独占 `rclpy.context.Context`，懒加载 `capture_recorder` 接口），不阻塞主控制循环：

- 右手柄 **B** 键（`right.secondary` 上升沿）：只开始录制，不影响遥操作启停；
- 左手柄 **Y** 键（`left.secondary` 上升沿，优先级高于 B）：停止并保存录制；
- 开启 `visualization.enabled: true` 时，Viser 侧边栏自动展示只读「录制 / Recording」状态面板与计时器；退出遥操作进程时不会擅自向远端发送未授权停止请求。

### UFO 隐向量遥操作接入

24-DoF UFO ONNX Backward Encoder 专项接口（`/ufo/live_z` 与 `/ufo/pico_control`，通过 `bash scripts/run_ros2.sh ufo` 启动）详见 [`docs/ufo_teleop.md`](docs/ufo_teleop.md)。

---

## 传输协议、安全门控与按键约定

所有输出的启停都由 Supervisor 决定，身体和每只手各自判断：

- 启动后默认锁定，按右 **A** 开始。只有 UFO 配置启动后不锁定。
- 锁定时，deploy 配置发布站姿并让双手张开（首次按 **A** 之前也是如此），其他配置不发送。
- 按左 **X** 全部停止。Body 数据超过 `runtime.stale_after_ms`（200 ms）未更新时只停身体；某只手断流时只停这只手（见“灵巧手启停与断流”）。之后须松开 **A** 再重新按下才能恢复，仍在跟随的部分不受影响。
- 没有新鲜数据时按 **A** 无效，也不会被记住；终端会打印原因。
- 终端 **A** / **X**、网页 Start/Stop 按钮和 deploy 服务遵循同样的规则。PN-Link 没有手柄，使用这些方式启停，且采集必须已在运行。

| Profile | 协议与 QoS | 默认行为 |
| --- | --- | --- |
| 普通 RP1 ROS 2 | `/tracking/current_reference`，`std_msgs/Float32MultiArray`，`BEST_EFFORT / KEEP_LAST(1)` | 按右 **A** 后才发布新鲜 Body 参考，按 **X** 或断流后停发；无平滑过渡 |
| RP1 Deploy 与 PN-Link | `/tracking/current_reference`（35-D）+ 可选 `/tracking/sparse5_reference`（42-D），`RELIABLE / KEEP_LAST(21)`，50 Hz | 始终发布：停止时为站姿，与实时参考之间用 100 步（2 秒）平滑过渡；支持 `/start_teleop`、`/stop_teleop` 服务 |
| RP1 ZMQ | `tcp://*:28701`（`RealtimeMotionBuffer` JSON） | 附带 MuJoCo FK 刚体位姿（需 `build_fk_reference: true`） |
| RP-Hand ROS 2 | `/dexhand_{left,right}/cmd`，`std_msgs/Int32MultiArray`，`RELIABLE / KEEP_LAST(1)` | 6 路 `[0, 10000]` 整数电机计数；启用 `deploy` 时，启动后和按 **X** 后张开；断流后停在最后姿态 |
| 人体位姿 ROS 2 | 自行配置的话题（如 `/human/body_reference`），`sensor_msgs/MultiDOFJointState`，QoS 按配置 | 按 **A** 后才发送，按 **X** 或断流后停发；没有站姿 |
| PICO 原始话题 | `/pico/body/poses`、`/pico/hand/*`、`/pico/controller/*`，`BEST_EFFORT / VOLATILE` | 按组件变化发布（不发固定周期心跳）；仅供预览与录制，不受 Supervisor 控制 |

RP1 参考顺序固定为 `root xyz (3) + quaternion wxyz (4) + 关节角 (24 或 28)`，单位分别为米和弧度，关节顺序由 `configs/robots/rp1_{24,28}dof.yaml` 定义。Body 新鲜度严格由 Body 时间戳/IMU/位姿决定，手部或手柄活跃不会延长 Body 有效期。完整手柄与键盘按键说明见 [`docs/pico_buttons_zh.md`](docs/pico_buttons_zh.md)。

---

## 环境变量与资源

| 变量 | 用途 / 默认值 |
| --- | --- |
| `ROBOPARTY_TELEOP_PYTHON` | 启动脚本使用的 Python 解释器（默认 `.venv/bin/python`） |
| `XR_SOURCE_MODE` | 默认 `polling`；`callback` 需支持原生回调的 SDK 构建 |
| `TELEOP_PYTHON_SITE` | 启动时附加到 `PYTHONPATH` 的额外 SDK 目录 |
| `TELEOP_ASSETS` | 资源根目录（默认仓库 `assets/`） |
| `TELEOP_CONFIG` | 覆盖 `scripts/run_ros2.sh` 的 YAML（`run_ros2.sh ufo` 固定使用 `configs/teleop_ufo.yaml`） |
| `ROS_SETUP` | 自定义 ROS 2 `setup.bash` 路径（未设置时自动匹配 Humble/Jazzy） |
| `RP1_ROBOT_XML` / `RP1_GMR_IK_CONFIG` / `RP1_VISUALIZATION_CONFIG` | 24-DoF MJCF、GMR IK 表与 viewer 配置 |
| `RP1_28DOF_ROBOT_XML` / `RP1_28DOF_GMR_IK_CONFIG` / `RP1_28DOF_VISUALIZATION_CONFIG` | 28-DoF MJCF、GMR IK 表与 viewer 配置 |
| `RP1_ZMQ_ENDPOINT` | ZMQ 绑定地址（默认 `tcp://*:28701`） |
| `FRAX_PYTHON` / `RP1_28DOF_URDF` / `RP1_28DOF_FRAX_SPHERES` | FRAX 解释器（`.venv-frax/bin/python`）、URDF 与碰撞球 |
| `PN_RP1_SDK_DIR` / `PN_CALIBRATION` | PN-Link SDK 目录（默认随仓 `roboparty_teleop/vendor/pnlink`）与操作员标定 JSON |
| `HHTOOLS_PYTHON` / `RP1_SOMA_CALIBRATION` | SOMA/HHTools Python 3.12 解释器与标定 YAML |
| `RP1_DEPLOY_CONFIG` / `PICO_TOPICS_CONFIG` | 覆盖 deploy 或 PICO-only 启动 YAML |

---

## 常见问题

| 现象 | 检查与处理 |
| --- | --- |
| `pytest` 报缺少 `lark` / `launch_testing` 导入失败 | `pyproject.toml` 已默认屏蔽 `launch_testing` 与 `launch_ros`；如仍有其他系统 ROS 插件冲突，使用 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q` |
| 找不到 `rclpy` 或原生扩展 | 加载对应 ROS 2 环境（`source scripts/lib/source_ros.sh`），并确认 `.venv/bin/python --version` 与发行版匹配（Humble 3.10 / Jazzy 3.12） |
| 找不到 `xrobotoolkit_sdk` 或 `.so` 缺失 | 按第 3 步构建 SDK，检查 `.pth` 指向 `.venv/vendor/xrobot` 并对扩展运行 `ldd` |
| `undefined environment variable: XR_SOURCE_MODE` | 直接调用 CLI 前导出 `XR_SOURCE_MODE=polling`，或使用 `scripts/` 下启动脚本 |
| viewer 正常但无最终参考输出 | 查看 Supervisor 是否处于 `WAIT_START` / `WAIT_REARM` / `MANUAL_STOP` / `STALE`，确认 Body 数据正常后松开并重新按右 **A**；按键被忽略时终端会打印原因 |
| ROS 话题可见但收不到消息 | 用 `ros2 topic info <topic> --verbose` 核对 QoS（`best_effort` vs `reliable`）、`ROS_DOMAIN_ID` 及 DDS 发现设置 |
| `8080` / `28701` 端口占用 | 关闭重复入口，或在 YAML 中修改 `visualization.port` / 导出 `RP1_ZMQ_ENDPOINT` |

---

## 更多文档

- [English README](README.md) — 英文版项目首页。
- [全量配置参考](configs/reference.full.yaml) — 可直接加载的 Option B 完整参数参考与中文注释。
- [配置 JSON Schema](configs/schema/teleop_config.schema.json) — VS Code 补全与校验 Schema（由 `roboparty_teleop/config_schema.py` 生成）。
- [中文架构说明](docs/architecture_zh.md) — 模块化架构、Option B 配置、通道/执行通道、监督与录制说明。
- [运行契约](docs/runtime_contract.md) — 详细数据流、输入语义、坐标安全与传输契约（英文）。
- [UFO 遥操作专项说明](docs/ufo_teleop.md) — UFO ONNX 隐向量遥操作接入与接口契约（`bash scripts/run_ros2.sh ufo`）。
- [PICO 手柄按键说明](docs/pico_buttons_zh.md) — 通用、deploy、录制与 UFO 模式下的按键映射。
- [PICO 全身遥操作现场 SOP](docs/pico_sop_zh.md) — 佩戴校准、客户端连接、启动、跟随、退出与排障。
- [PN-Link 全身遥操作现场 SOP](docs/pnlink_sop_zh.md) — 网络、穿戴标定、参考核对、跟随、断流恢复与当前限制。
- [PICO 录制与 HHTools 标定](data/pico/README.md) — NPZ 格式与标定步骤。
