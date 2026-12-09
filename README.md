# Unified Teleop

将 PICO / XRoboToolkit 的人体、手部和手柄数据接入机器人遥操作：

- **RP1 全身参考**：24 点人体跟踪 → GMR 或 SOMA/HHTools 重定向 → ROS 2 / ZeroMQ。
- **Roboparty 双臂 IK**：手柄、手部或人体腕部目标 → 已标定的机器人腰部坐标 → ROS 2 JointState。
- **采集与调试**：PICO ROS 话题、浏览器可视化、HHTools 标定用 NPZ 录制。

项目是通过 `uv` 安装的 Python 包，当前没有 ament `package.xml`，不需要 `colcon build`。ROS 2 由系统安装提供。

## 连接外部 UFO RP1 teleop

本仓库负责 `PICO → GMR → reference motion → backward encoder → ROS 2 latent z`，同时独立发布 PICO 按键。`roboparty_deploy` 负责 actor、机器人观测、复位和电机控制。无需再启动外部 `realtime_z_server.py`。

`teleop_ufo.yaml` 复用官方 GMR 的人体缩放和两阶段 IK，配置为每阶段首次求解后最多迭代 5 次、关节速度限制 3π rad/s；保留 RP1 映射和前 10 帧踝部最低高度标定（目标 4 cm）。保持 `align_pelvis_xy_yaw: false`、`height_strategy: none`，避免重复修正。映射见 [`xrobot_to_rp1_ufo.json`](assets/gmr/xrobot_to_rp1_ufo.json)，高度适配来源见 [`gmr.py`](roboparty_teleop/processors/gmr.py)。普通 GMR/SOMA 配置保留原入口。

UFO 固定使用现有原生 `callback` 输入，从 SDK 快照读取整组按键及 Body 姿态/IMU 时间，避免逐个 getter 混读不同帧；`XR_SOURCE_MODE` 不覆盖此配置。自定义 UFO YAML 也必须设置 `input.mode: callback`，需要下文安装的支持帧回调并已修复退出死锁的 SDK。

设备时间回退时先按断流处理；超过新鲜度期限后，连续两帧设备时间向前推进才建立新基准。相同缓存和正常跟踪中的乱序帧仍被丢弃，恢复参考发布仍需要释放并重新按 A。

### 模型和启动

当前配置对应 **05 resetfix / 24 DoF / 256 维 latent**，checkpoint ID：

```text
abbbc302953e5e87fe174327d110ad619b8c24f23c5bb74f6fe92600dfd6fdea
```

需要同次导出的 `backward_encoder.onnx`、同目录的 `backward_encoder.meta.json`，以及部署端匹配的 actor 和 standby latent。模型尚无本仓库提供的公开下载地址，需要从模型提供方取得；不能混用 06 QV、45989 等其他模型。加载时检查 encoder 文件 SHA256、checkpoint ID、关节顺序和参考观测合同。参考观测数学代码的来源与 CC BY-NC 4.0 许可见 [`ufo_encoder.py`](roboparty_teleop/processors/ufo_encoder.py)。

完成下文 ROS 2 / SDK 安装后，补装 encoder 依赖：

```bash
uv sync --extra gmr --extra viewer --extra ufo
```

首次安装时，将本机模型路径和实际身高保存到 `~/.config/roboparty/ufo.env`
（设置了 `XDG_CONFIG_HOME` 时使用该目录下的 `roboparty/ufo.env`）：

```bash
export RP1_HUMAN_HEIGHT=1.75
export UFO_BACKWARD_ONNX=/绝对路径/05_resetfix/exported/backward_encoder.onnx
export ROS_DOMAIN_ID=42
export UFO_PICO_SERVICE=/opt/apps/roboticsservice/runService.sh
```

非默认安装可在同一文件设置 `ROBOPARTY_TELEOP_PYTHON` 和 `ROS_SETUP`，分别指定 Python
和 ROS 环境脚本。若使用电脑上的用户级校时服务，可设置 `UFO_CLOCK_SERVICE` 为已经安装的
systemd user service 名称；启动器会启动并检查该服务。服务的安装及机器人 chrony 时间源
配置属于首次环境准备。已有系统校时服务时无需设置此项。

以后在本仓库根目录只需：

```bash
bash scripts/run_ros2.sh ufo
```

该入口自动加载本机配置，默认 domain 42、允许跨机通信；按配置启动后台校时服务，
并在 PICO 服务未运行时启动它。其他 profile 仍使用原来的无参数入口。
头显连接电脑 Wi-Fi 地址，完成全身校准后双脚踩地、直立开始发送。
预览页面仍为 `http://127.0.0.1:8080`。

电脑 Python 必须能同时导入 `rclpy`、SDK、GMR 和 ONNX Runtime，Python 主/次版本须匹配系统 ROS 2。两端设置相同的 `ROS_DOMAIN_ID`，允许 DDS 网络通信，并同步系统时间。接收端允许时间戳最多领先本机 5 ms，将这部分年龄按零计算；领先更多或年龄超过 200 ms 的消息会丢弃并提示检查对时，不刷新 watchdog。该容差不能代替系统对时。

### deploy 接口

| 话题 | 消息 | 内容 |
|---|---|---|
| `/ufo/live_z` | `std_msgs/Float32MultiArray` | `data` 恰为 256 个有限浮点数；`layout.dim` 一项，`label=ufo/<checkpoint_id>/<source_unix_ns>`，size/stride 均为 256 |
| `/ufo/pico_control` | `std_msgs/UInt64MultiArray` | `data=[source_unix_ns, button_mask]`；`layout.dim` 一项，`label=ufo/<checkpoint_id>`，size/stride 均为 2；mask 位 0–3 对应 A/B/X/Y |

两种消息的 `data_offset=0`、durability 为 volatile；z 使用 best effort、队列深度 1，按键使用 reliable、队列深度 10，配套 deploy 的按键订阅也须使用 reliable。时间戳表示电脑接收到源数据的 Unix 纳秒时刻，包含编码和传输耗时，不能在转发时改为当前时间。相同人体时间戳只编码一次；按电脑单调时钟计，超过 200 ms 没有参考帧被 encoder 接受时，下一新鲜帧重新建立差分历史，第二帧才产生 z。这同时处理暂停和快速重连后的时间戳回退，短暂乱序帧仍丢弃。按键由原生输入回调直接发布，不等待参考编码，并保留按下、释放边沿；退出时与按键发送串行化，停止通知始终是最后一条控制消息。

前端退出（Ctrl-C、SIGTERM 或 SIGHUP）或编码异常时，在按键话题发送停止通知：`data=[]`，`layout.dim` 一项，`label=ufo/<checkpoint_id>/stop`，size/stride 均为 0。退出入口先发送停止通知并关闭按键通道，再等待编码线程，编码卡住也不会推迟此通知；编码器和其余 ROS 资源仍由输出线程清理。清理期间再次收到退出信号会立即终止进程。销毁按键发布器前最多等待 200 ms 的 DDS 确认；deploy 收到后进入停止状态，重新启动需要 Y 复位。DDS 确认不代表电机已停止；断网或进程被强制杀死时通知可能无法送达，接收端仍按断流逻辑处理。

deploy 丢弃过期、重复和乱序包，由原 watchdog 处理断流并切回站姿；错误 checkpoint、损坏的消息结构、非法按键和数值故障仍会触发停止，需要重新复位。

deploy 需要现有 live-latent 订阅/观测 getter 和 PICO 状态机，再启用直接 ROS 消息的时间戳、checkpoint 校验。配套 `ufo_teleop.yaml` 选择 05 actor、05 standby，并配置：

```yaml
live_latent_topic: /ufo/live_z
live_latent_checkpoint: abbbc302953e5e87fe174327d110ad619b8c24f23c5bb74f6fe92600dfd6fdea
pico_teleop: true
window_size: 3
gamma: 0.8
```

actor 观测、关节映射、默认角、KP/KD 和 action scale 使用该模型对应的完整部署配置。z 在 deploy 端做 3 帧加权（1、0.8、0.64）并归一化到半径 16，电脑端不重复平滑。该适配目前在本地部署工作区，尚未合入上游 `roboparty_deploy`；上游原版不能只复制上述 YAML 就直接使用全部功能。

在已安装配套适配、模型和本机标定的机器人部署目录中运行：

```bash
./tools/start_robot.sh rp1_24dof ufo_teleop
```

新版配套启动器会加载机器人本机的 `~/.config/roboparty/ufo.env`，默认使用 domain 42，
并检查 chrony 已选中近期有效时间源且剩余修正量不超过 1 ms。可在该文件设置
`UFO_TIME_SERVER`，限定必须选中已配置的电脑时间源。校时失败会在启动硬件前退出；
先启动电脑端，再启动机器人端。无需每次手工执行 `export` 或 `chronyc add server`。
电脑网口应使用固定 IP，电脑 chrony 的监听地址、机器人时间源及 `UFO_TIME_SERVER` 必须对应；校时服务显示运行不代表机器人已经同步。

PICO 按键见 [按键说明](docs/pico_buttons_zh.md)：Y 缓慢复位；复位完成后 A+B 启动 policy；释放后再按 A 跟随；X 回默认站姿；B 停止。网页/终端 X 暂停参考发布，不代替机器人停止按键。

### 本地验证范围

新 GMR 路径与旧 RP1 输出完成数值对照，05 encoder 的 180 帧观测和 z 与旧实现逐值一致。按键/超时状态机和话题序列化已有自动测试；真实 ROS 跨机收发已验证 599 帧 z 和 600 帧按键，全部收到且内容一致。2026-11-17，操作者完成真人 PICO → 本前端 → 配套 deploy → RP1 的实机遥操验证，反馈跟随效果良好；尚未覆盖长时连续运行和实机故障注入测试。

```bash
uv sync --extra gmr --extra viewer --extra zmq --extra ufo --extra test
.venv/bin/python -m pytest tests/test_retargeter_config.py tests/test_ufo_encoder.py tests/test_sinks.py -q
```

全仓检查：`.venv/bin/python -m pytest -q`。

## 环境与构建：RP1 GMR + ROS 2

以下步骤适用于 x86_64 上的 **Ubuntu 22.04 + ROS 2 Humble + 系统 Python 3.10**，
以及 **Ubuntu 24.04 + ROS 2 Jazzy + 系统 Python 3.12**。
除明确写出的下载目录外，命令在**本仓库根目录、同一个 Bash 终端**中按顺序执行，
每条成功后再执行下一条；出现报错时先停下，不要继续粘贴后续步骤。行末 `\` 表示命令续行。

执行顺序：**系统准备 → 创建 `.venv` → 下载固定版本并编译 SDK → 检查 → 启动**。
已有 uv、ROS 和 PC Service 时跳过对应安装。第 2–4 步保持同一个终端；
PC Service 到第 5 步再在独立终端启动。

`uv sync` 安装本项目和 Python 依赖，不会生成 ROS 工作空间的 `install/setup.bash`。
`.venv` 在第 2 步创建，无需预先存在，也不需要 `.env` 文件。

### 1. 准备系统依赖和 PC Service

| 依赖                             | 安装位置 / 作用                              |
| -------------------------------- | -------------------------------------------- |
| uv                               | 管理本项目 `.venv` 和 Python 依赖          |
| ROS 2 Humble 或 Jazzy            | 系统安装，提供 `rclpy` 和 ROS 消息包       |
| XRoboToolkit PC Service          | 系统应用，负责连接头显、接收跟踪数据         |
| 原生 SDK `libPXREARobotSDK.so` | C++ 客户端库，供 Python 扩展连接 PC Service  |
| Python 扩展 `xrobotoolkit_sdk` | 按当前项目解释器编译，安装到项目环境        |
| PICO 头显端应用与跟踪设备        | 实时运行时需要；仅构建和导入检查时不需要连接 |

若尚未安装 uv 或 ROS，请先完成 [uv 安装](https://docs.astral.sh/uv/getting-started/installation/)
和对应的 ROS 2 Ubuntu 安装说明：[Humble](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html)、
[Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)。
配置好 ROS apt 软件源后，安装本项目使用的系统包和 SDK 编译工具：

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

Humble 对应 `3.10.x`，Jazzy 对应 `3.12.x`。

**安装 PC Service**：从 [官方 Releases](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases)
下载匹配本机 Ubuntu 版本（22.04 或 24.04）和 amd64 的 `.deb`。在下载目录中安装，下面的文件名需替换为实际文件名：

```bash
sudo apt install ./XRoboToolkit_PC_Service_版本号_ubuntu_系统版本_amd64.deb
```

已安装 PC Service 时可以跳过。服务启动命令在第 5 步执行，避免安装过程中被前台服务占住终端。
安装 `.deb` 后回到本仓库根目录，再执行第 2 步。
头显端还需安装配套 XRoboToolkit 应用，并确认设备连接和人体跟踪已启用。
完整 PC Service 通常直接安装发布包；如需修改服务源码，按
[官方构建说明](https://github.com/XR-Robotics/XRoboToolkit-PC-Service#build-process)
准备 Qt 等依赖。下面只编译客户端 SDK 和 Python 扩展，不编译整个服务程序。

**安装 PC Service 不等于安装了 Python SDK。** 系统中的原生 `.so` 不能直接作为
`xrobotoolkit_sdk` 导入；仍需完成第 3 步。

### 2. 创建项目环境并安装 Python 依赖

先进入你下载的 `roboparty_teleop` 仓库根目录（其中应有 `pyproject.toml`、`uv.lock`），
然后执行下面的命令。若终端还激活着其他 Python 环境，先退出该环境。

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1

# 首次创建；已有按此方式创建的环境时跳过这一条。
uv venv --python /usr/bin/python3 --system-site-packages .venv

# 安装本项目及锁定的测试、ZMQ、viewer、GMR 依赖。
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr
# 环境创建并安装成功后再激活。
source .venv/bin/activate
```

使用系统解释器是为了匹配 ROS 原生扩展。`--system-site-packages` 让解释器可以访问系统 Python 包，ROS 2 的路径由 `source_ros.sh` 加载。

### 3. 从源码构建并接入 XRoboToolkit SDK

**请继续使用第 2 步的同一个 Bash 终端，依次执行 3.1–3.3，中途不要切换终端。**
后续命令依赖前面定义的路径变量；新终端不会自动继承这些变量。
所有命令从本仓库根目录执行，源码使用绝对路径，无需进入 SDK 源码目录。

当前项目已按本节完成 SDK 构建（含 3.3 的退出死锁修复）时，可以跳到第 4 步。旧版扩展需补做 3.3 并重启 teleop，无需重装 PICO 服务。

下面使用已验证的两个固定 Git 提交，不跟随上游 `main`：

| 组件           | 源码仓库                                                                                             | 固定提交                                     |
| -------------- | ---------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| 原生 SDK       | [XR-Robotics/XRoboToolkit-PC-Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service)           | `85bac4dbc1fd5cef42c74a160d9c30aa3491f122` |
| Python binding | [Axellwppr/XRoboToolkit-PC-Service-Pybind](https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind) | `a7ae949849ef335f0fa7bbef1e741c5b35e2124e` |

Python binding 使用带原生回调支持和 `$ORIGIN` 动态库搜索路径的 Axellwppr 分支。
配套 PC Service 的本机已验证版本为 `1.0.0.0`，重编 SDK 无需重装已有服务。
SDK Git 提交和 PC Service 版本不由 `uv.lock` 管理；构建工具 pybind11 单独固定为 `3.0.1`。

**3.1 下载源码**

```bash
# 在仓库根目录集中定义路径，3.1–3.3 均在当前终端执行。
export TELEOP_ROOT="$PWD"
export XROBOT_SRC="$HOME/xrobotoolkit_src_pinned_20260917"
export XROBOT_NATIVE="$XROBOT_SRC/XRoboToolkit-PC-Service/RoboticsService/PXREARobotSDK"
export XROBOT_PYBIND="$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind"

mkdir -p "$XROBOT_SRC"
git clone https://github.com/XR-Robotics/XRoboToolkit-PC-Service.git \
  "$XROBOT_SRC/XRoboToolkit-PC-Service"
git clone https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind.git \
  "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind"

# 切换到固定提交，不使用默认分支的最新版本。
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service" checkout --detach \
  85bac4dbc1fd5cef42c74a160d9c30aa3491f122
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind" checkout --detach \
  a7ae949849ef335f0fa7bbef1e741c5b35e2124e

# 推荐核对实际提交：输出应分别与上表一致；不一致时先修正版本再编译。
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service" rev-parse HEAD
git -C "$XROBOT_SRC/XRoboToolkit-PC-Service-Pybind" rev-parse HEAD
```

`HEAD 目前位于 ...` / `detached HEAD` 是切换固定提交后的正常提示。
如果目录已存在，先确认其中版本，跳过对应 `git clone`，不要覆盖已有工作。

如果意外关闭或更换了终端，先回到本仓库根目录，重新执行 3.1 开头的四条 `export`
路径定义，再从中断处继续；已完成的下载和构建无需重复。第 4 步的环境加载命令也需重新执行。

**3.2 编译原生 SDK，并准备配套头文件**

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

预期出现 `[100%] Built target PXREARobotSDK`，`test -f` 成功时没有输出。

原生库和头文件来自同一份源码，Python binding 会根据这些文件编译。
上游使用仓库内预编译的 gRPC 等依赖；如果链接时缺少这些文件，需检查源码下载是否完整、
架构是否为 x86_64，不要用随意找到的另一版本 `.so` 替换。

**3.3 编译 Python 扩展到当前项目环境**

固定版本的绑定在退出时持有 Python GIL 等待接收线程，而接收线程的回调也需要 GIL。先应用下面的最小修复，再编译；重复执行不会重复修改，源码不匹配时会中止。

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
# 构建工具放在独立目录，供 CMake 使用，不改动项目锁文件。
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
# .pth 告诉当前虚拟环境去哪里查找 Python 扩展。
teleop_site_packages="$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
printf '%s\n' "$TELEOP_ROOT/.venv/vendor/xrobot" \
  > "$teleop_site_packages/teleop_xrobot_sdk.pth"
```

预期 CMake 找到当前 `.venv/bin/python` 和 pybind11 3.0.1，最后输出
`[100%] Built target xrobotoolkit_sdk`。

`$ORIGIN` 在这里必须保留为字面值（所以用了单引号），让扩展从自身所在目录加载原生库。
这一步直接构建 Python 模块，两个二进制集中放在 `.venv/vendor/xrobot/`；
无需 `sudo pip` 或把其他环境的整个 `site-packages` 加入 `PYTHONPATH`。
后续 `uv sync` 管理项目依赖，SDK 的源码构建与版本由上述步骤单独管理。

重建 `.venv` 后需要重做 SDK 接入；移动项目后建议重建环境，避免 `.pth` 和构建缓存中的旧绝对路径。

### 4. 验证环境和资源

在本仓库根目录执行。每个新终端都需要重新加载 ROS 和已经创建好的项目环境：

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
export PYTHONNOUSERSITE=1
source .venv/bin/activate
export XR_SOURCE_MODE=polling

python -m roboparty_teleop --config configs/teleop_ros2.yaml --check-sdk
```

预期 JSON 中没有 `*_error` 字段，`native_callback`、`robot_xml_exists` 和
`ik_config_exists` 均为 `true`，`xrobotoolkit_sdk` 路径位于当前项目的 `.venv/vendor/xrobot/`。

这一步仅检查配置、SDK/GMR 导入及资源路径，不连接头显，也不验证 ROS/viewer 依赖、
IK 初始化或实时跟踪。**`--check-sdk` 遇到导入错误仍可能返回退出码 0，必须查看 JSON。**
下一步的启动脚本会检查必要的 ROS/viewer 模块，并执行重定向预检查，无需在这里重复执行。

### 5. 启动与观察

在独立终端启动 PC Service（已运行时跳过，也可以使用桌面应用入口）：

```bash
/opt/apps/roboticsservice/runService.sh
```

保留服务终端，在完成第 4 步的项目终端中执行下面的启动命令。
先在 PC Service / 头显端确认连接及人体跟踪正常，并在仿真中验证标定、操作门控及机器人侧急停，再接入实机输出。

```bash
./scripts/run_ros2.sh
```

日常启动也只需在仓库根目录执行上述脚本，**无需先激活 `.venv` 或手动加载 ROS**。
脚本会自动加载已安装的 ROS 2。两版都安装时，按项目解释器版本选择 Humble 或 Jazzy，也可以用 `ROS_DISTRO` 指定。脚本默认使用项目 `.venv/bin/python` 并检查依赖与资源。默认打开 [浏览器 viewer](http://localhost:8080)，在首个有效 Body 参考产生后发布 `/tracking/current_reference`。这是 **24 自由度、31 个浮点值的全身参考**，不会初始化双臂 IK。

启动日志应出现 `loaded rp1_3_24dof: nq=31`、viser 监听 `8080` 及 SDK 的
`server connect`。这些表示模型和服务初始化成功；实时数据需要继续查看 viewer 和 ROS 话题。

在另一个终端加载 ROS 环境后查看（若自定义了 ROS domain / DDS 设置，应保持一致）：

```bash
project_root="$PWD"
source scripts/lib/source_ros.sh
ros2 topic info /tracking/current_reference --verbose
ros2 topic echo /tracking/current_reference std_msgs/msg/Float32MultiArray \
  --qos-reliability best_effort --qos-durability volatile --once
```

`echo --once` 收到消息后退出，24 DoF 消息的 `data` 应包含 31 个数值。
如果一直等待，说明尚未收到参考；检查头显 Body 跟踪、标定及输出门控。

普通 RP1 profile 中，左 **X** 暂停最终输出；释放后再按右 **A**，使用最新有效参考恢复。数据过期后也需要重新按 A；A 不会让缓存数据变新。`Ctrl-C` 退出。

## 选择运行场景

每次选择一个入口。多个入口可能争用 SDK、8080 viewer 端口、28701 ZMQ 端口或相同 ROS 话题。

| 场景                      | 入口脚本（相对仓库根目录）               | 输出 / 特点                                   |
| ------------------------- | ---------------------------------------- | --------------------------------------------- |
| RP1 24 DoF GMR + ROS 2    | `scripts/run_ros2.sh`                  | 31-D，普通 Supervisor 门控                    |
| RP1 28 DoF GMR + ROS 2    | `scripts/run_ros2_28dof.sh`            | 35-D，普通 Supervisor 门控                    |
| RP1 28 DoF SOMA + ROS 2   | `scripts/run_ros2_soma_28dof.sh`       | 35-D，需要独立 HHTools 环境                   |
| RP1 28 DoF FRAX + ROS 2   | `scripts/run_ros2_frax_28dof.sh`       | 35-D，需要独立 `.venv-frax` 环境              |
| RP1 24 DoF GMR + ZMQ      | `scripts/run_zmq.sh`                   | sim2real JSON                                 |
| UFO RP1 24 DoF + ROS 2 | `bash scripts/run_ros2.sh ufo` | 自动加载本机配置；GMR + encoder；z 与按键两个话题，actor 在 deploy |
| RP1 28 DoF GMR + ZMQ      | `scripts/run_zmq_28dof.sh`             | sim2real JSON，可选 PICO ROS 话题             |
| RP1 28 DoF GMR + 手部显示 | `scripts/run_zmq_gmr_hands.sh`         | ZMQ 全身参考和手部叠加显示；不做双臂 IK       |
| RP1 24 DoF SOMA + ZMQ     | `scripts/run_zmq_soma.sh`              | 需要独立 HHTools 环境                         |
| RP1 28 DoF SOMA + ZMQ     | `scripts/run_zmq_soma_28dof.sh`        | 需要独立 HHTools 环境                         |
| RP1 28 DoF FRAX + ZMQ     | `scripts/run_zmq_frax_28dof.sh`        | sim2real JSON，需要独立 `.venv-frax` 环境     |
| rp1_deploy_new 推理，GMR  | `scripts/rp1_deploy/run_local.sh`      | 28 DoF，50 Hz，持续站姿/实时参考混合          |
| rp1_deploy_new 推理，SOMA | `scripts/rp1_deploy/run_local_soma.sh` | 同一推理协议，后端为 HHTools                  |
| 只发布 PICO 数据          | `scripts/run_pico_topics.sh`           | `/pico/*` 与 viser；不加载 GMR 或机器人模型 |
| 回放对比 GMR / FRAX       | `scripts/replay_retarget_viewer.py`    | 浏览器播放器（默认 http://localhost:8090）    |
| 录制标定 / 动作片段       | `scripts/record_pico_npz.sh`           | 本地原始 NPZ 和 HHTools NPZ                   |

### 可选依赖

| 功能               | 项目依赖                   | 额外准备                                                                |
| ------------------ | -------------------------- | ----------------------------------------------------------------------- |
| 基础配置、数据结构 | 默认 `numpy`、`PyYAML` | 无                                                                      |
| 测试               | `--extra test`           | 默认测试不要求连接头显                                                  |
| GMR 重定向         | `--extra gmr`            | 本仓库 RP1 MJCF 与 IK JSON                                              |
| UFO latent 接口 | `--extra gmr --extra ufo` | GMR 的 RP1 参数 + 配套 backward encoder；actor 在 deploy |
| RP1 浏览器 viewer  | `--extra viewer`         | 本仓库模型资源；检查可用图形运行库                                      |
| ZeroMQ 输出        | `--extra zmq`            | 与下游约定 endpoint                                                     |
| ROS 2 / PICO 话题  | 系统 ROS 包                | `ros2` extra 是空列表，不安装 ROS                                     |
| SOMA 重定向        | 主环境保留 viewer 等依赖   | 单独的 HHTools Python 3.12 环境与 RP1 preset、SMPL 标定                 |
| FRAX 重定向        | 主环境保留 viewer 等依赖   | `scripts/setup_frax_env.sh` 创建的 `.venv-frax`（Python 3.12）          |
| 双臂 IK            | 主环境与 ROS 2             | Roboparty 外部仓库、CasADi、Pinocchio、Meshcat、Atom/RPO 资源及实测标定 |

### SOMA / HHTools

HHTools 使用独立的 Python 3.12 环境，主 ROS 环境使用对应发行版的系统 Python。先在 HHTools 仓库按其说明安装带 RP1 preset 的环境，再配置：

```bash
export HHTOOLS_PYTHON=/absolute/path/to/human-humanoid-tools/.venv/bin/python
export RP1_SOMA_CALIBRATION="$PWD/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml"

"$HHTOOLS_PYTHON" -E -c "from hhtools.robot.registry import get; get('rp1')"
./scripts/run_ros2_soma_28dof.sh
```

标定文件的 `reference` 必须为 `smpl`。录制及 Web UI 标定流程见 [PICO 片段说明](data/pico/README.md)：

```bash
./scripts/record_pico_npz.sh --name calib_stand --duration 5
```

默认先等待 5 秒摆好姿势，再录制 5 秒。输出为 `data/pico/raw/calib_stand.npz` 和 `data/pico/npz/calib_stand.npz`，后者用于 HHTools；这些录制文件不提交到 Git。

### FRAX

FRAX 后端沿用 GMR 的 IK JSON（`xrobot_to_rp1_28dof.json`），目标位姿与 GMR 逐项相同，只替换求解器：每个 tick 解一次微分 IK QP（ElastiQP），关节限位、地面和自碰撞作为约束放进 QP；跟踪丢失后的第一帧迭代到收敛。`frax.ik` 依赖 jax ≥ 0.9.1，需要 Python ≥ 3.11，所以和 HHTools 一样运行在独立解释器里：

```bash
./scripts/setup_frax_env.sh        # 创建 .venv-frax（Python 3.12 + frax[ik]）
./scripts/run_zmq_frax_28dof.sh    # 或 ./scripts/run_ros2_frax_28dof.sh
```

- 机器人模型用 `assets/robots/rp1_description/urdf/rp1.urdf`（FRAX 只读 URDF，与 28 DoF teleop MJCF 的正运动学一致）。
- 碰撞球 `assets/frax/rp1_28dof_spheres.yml` 由 MJCF 胶囊体生成；改了 MJCF 后重新运行 `.venv/bin/python scripts/generate_rp1_frax_spheres.py`。
- `floor: auto` 把第一次收敛帧里最低碰撞球的高度当作地面，之后任何碰撞球都不低于它；要求启动时站立。也可以填一个固定高度（目标坐标系，米）或 `none`。
- 求解参数（`regularization`、`iterations`、`self_collision` 等）在 YAML 的 `frax:` 下修改，未知参数会让 worker 启动失败。

用同一段录制比较 GMR 和 FRAX（跟踪误差、限位、地面、自碰撞、平滑度、耗时）：

```bash
.venv/bin/python scripts/compare_body_retargeters.py --clip data/pico/raw/walk_001.npz --config configs/teleop_zmq_28dof.yaml --config configs/teleop_zmq_frax_28dof.yaml
```

在浏览器里并排播放同一段录制的人体骨架、GMR 和 FRAX（播放 / 暂停 / 拖动帧，逐帧显示脚底相对站立地面的高度、最差朝向误差、自碰撞；脚底低于地面时脚下出现红点）：

```bash
.venv/bin/python scripts/replay_retarget_viewer.py --clip data/pico/raw/walk_001.npz --config configs/teleop_zmq_28dof.yaml --config configs/teleop_zmq_frax_28dof.yaml
```

结果缓存在 `output/retarget_replay/`（不进 Git），同一段录制第二次打开不用重新计算。

### 双臂 IK

从 [双臂配置](configs/teleop_dual_arm_ros2.yaml) 开始。`ROBOPARTY_XR_REPO` 必须指向包含 `teleop/robot_control/robot_arm_ik.py` 和所需机器人资源的外部仓库，该模块需提供 `RPOArmIK`。本项目不自动安装这一整套依赖。

明确设置 `wrist_source` 为 `controller`、`hand` 或 `body`，并替换 `robot_R_source`、`waist_offset_m` 等标定占位值。单位阵和零偏移不是有效的机器人标定。完成仿真验证后执行：

```bash
export ROBOPARTY_XR_REPO=/absolute/path/to/roboparty/xr/repository
export XR_SOURCE_MODE=polling
.venv/bin/python -m roboparty_teleop --config configs/teleop_dual_arm_ros2.yaml --run
```

需先加载 ROS 环境。该配置向 `/joint_ref_states` 发布 `sensor_msgs/msg/JointState`，初始未使能，右 A 使能、右 B 禁用；不要套用全身 profile 的按键约定。组合配置 [rp1_and_arms.example.yaml](configs/rp1_and_arms.example.yaml) 同样含占位参数，不应直接用于实机。

## ROS / ZMQ 输出与操作约定

| Profile        | 协议                                                                               | 默认行为                                                  |
| -------------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------- |
| 普通 RP1 ROS 2 | `/tracking/current_reference`，`Float32MultiArray`，BEST_EFFORT / KEEP_LAST(1) | 有有效 Body 参考后发布；过期停止输出，右 A 重新使能       |
| RP1 deploy     | 同名话题，35-D，RELIABLE / KEEP_LAST(21)，50 Hz                                    | 持续发布站姿或混合参考；开始/停止是状态过渡，不是停止话题 |
| RP1 ZMQ        | 默认 `tcp://*:28701`，`RealtimeMotionBuffer` JSON                              | 附带 FK body 参考，要求 `build_fk_reference: true`      |
| PICO 话题      | `/pico/body/poses`、左右 hand/controller 子话题，BEST_EFFORT / VOLATILE          | 按组件变化发布；不保证每个组件都有固定频率心跳            |

RP1 数组顺序为 `root xyz + quaternion wxyz + joint positions`，位置单位米，关节角单位弧度。24 DoF 共 31 值，28 DoF 共 35 值；关节顺序由对应 `configs/robots/rp1_*dof.yaml` 定义，不应按名称自行重排。

**Deploy 专用行为**：右 A、键盘 A 或 `/start_teleop` 开始向实时参考混合，左 X、键盘 X 或 `/stop_teleop` 返回站姿，默认过渡 100 帧。以下命令会改变运行状态，只在使用 deploy profile 时执行：

```bash
ros2 service call /start_teleop std_srvs/srv/Trigger '{}'
ros2 service call /stop_teleop std_srvs/srv/Trigger '{}'
```

不要同时启动 GMR 与 SOMA deploy，也不要同时运行外部 `start_rp1_motion_tracking_teleop_local.sh`。

ROS 两端需使用相同 `ROS_DOMAIN_ID`，跨机器通信需两端允许网络发现。deploy 脚本默认使用 `rmw_fastrtps_cpp`、domain 0 和仓库内 Fast DDS XML。本机调试在 Humble 上可设 `ROS_LOCALHOST_ONLY=1`，在 Jazzy 上可设 `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`。诊断终端应与启动进程使用相同的 domain 和相关中间件设置。

## 配置与资源

### YAML 配置结构与自省工具

所有随附配置文件均采用**六段式通道结构**（同时完全向后兼容旧版 `processing` / `outputs` / `safety` / `supervision` 与 `source: xrobot`）：

| 顶层字段 | 职责 |
| --- | --- |
| `input` | 输入源（`source: pico \| pnlink`，兼容旧别名 `xrobot`）、采集模式（`mode: polling \| callback`）、频率（`rate_hz`）、PN-Link 网络/回放参数（`input.pnlink`）与统一采集计划（`input.capture`） |
| `runtime` | 合并旧版 `safety` + `supervision`：监督开关（`supervision`）、发布模式（`publish_mode: fixed_rate \| event_driven`）、输出频率、超时阈值（`startup_timeout_ms` / `freshness_timeout_ms` / `delayed_after_ms` / `stale_after_ms`）、过期策略（`stale_action: stop \| hold_last`）、门控（`command_gate`）与手柄停发开关（`controller_stop`） |
| `channels` | 按物理通道组织重定向与输出路由：`body`（`gmr \| pn_mink \| frax \| soma \| none`）、`left_hand` / `right_hand`（`controller \| dexpilot \| none`）、`dual_arm`（`arm_ik \| none`）；每个通道独立声明 `execution`（`inproc \| spawn \| external_python`）、`retarget` 参数与 `output` / `outputs` |
| `visualization` | Viser / MuJoCo 实时 3D 可视化、端口、帧率与图层开关（`layers`） |
| `pico_topics` | 同进程共享 SDK 发布 `/pico/*` ROS 2 话题或独立预览工具配置 |
| `deploy` | 真机部署平滑过渡与空闲站姿状态机，支持 `idle_preset: rp1_28dof_stand \| rp1_28dof_default` 及单字段覆盖 |

最小示例（含环境变量默认值语法 `${VAR:-default}` 与紧凑采集写法）：

```yaml
input:
  source: pico                      # pico（兼容 xrobot）| pnlink
  mode: "${XR_SOURCE_MODE:-polling}"
  rate_hz: 50
  capture:                          # 支持完整布尔矩阵、紧凑列表、bool/null，或省略按通道自动推导
    body: [pose]
    controllers: [primary, secondary]

runtime:
  supervision: true
  output_rate_hz: 50
  stale_after_ms: 200
  command_gate: always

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
      qos: reliable_history_21      # 真机 deploy 强制要求

deploy:
  enabled: true
  idle_preset: rp1_28dof_stand      # 自动填充 28-DoF 默认站姿，可按需单独覆盖字段
  transition_steps: 100
```

配置查询、校验与编辑器补全：

```bash
# 查看全量字段说明（可直接加载的完整注释版参考配置）
# configs/reference.full.yaml

# CLI 按路径查询任意字段的类型、枚举值与中文说明
.venv/bin/python -m roboparty_teleop --describe
.venv/bin/python -m roboparty_teleop --describe input.capture
.venv/bin/python -m roboparty_teleop --describe channels.body
.venv/bin/python -m roboparty_teleop --describe deploy.idle_preset

# 展开环境变量与默认值，打印配置最终生效的完整 YAML
.venv/bin/python -m roboparty_teleop --show-effective --config configs/rp1_deploy/teleop_ros2_28dof.yaml
```

仓库已内置 Draft-07 JSON Schema（[`configs/schema/teleop_config.schema.json`](configs/schema/teleop_config.schema.json)，由 [`roboparty_teleop/config_schema.py`](roboparty_teleop/config_schema.py) 生成）并通过 `.vscode/settings.json` 自动绑定到 `configs/*.yaml`、`configs/rp1_deploy/*.yaml` 与 `roboparty_teleop/default.yaml`；在 VS Code 中安装 `redhat.vscode-yaml` 插件即可获得悬停中文文档、枚举补全与实时校验。

### 环境变量与资源

| 变量                                                                                       | 用途 / 默认值                                                               |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------- |
| `ROBOPARTY_TELEOP_PYTHON`                                                                  | 启动解释器，默认仓库 `.venv/bin/python`                                   |
| `XR_SOURCE_MODE`                                                                         | 默认 `polling`；原生 `callback` 要求 SDK 支持回调接口                   |
| `TELEOP_PYTHON_SITE`                                                                     | 启动时加入 `PYTHONPATH` 的 SDK 所在目录；引入整个其他环境可能造成依赖冲突 |
| `TELEOP_ASSETS`                                                                          | 启动脚本使用的资源根目录，默认仓库 `assets/`                              |
| `TELEOP_CONFIG`                                                                          | ROS 启动脚本选择的 YAML；`run_ros2.sh ufo` 固定选择 UFO 配置；相对路径从当前目录解析 |
| `ROS_SETUP` | 非默认 ROS 安装的环境脚本路径；未设置时由公共启动逻辑选择 Humble/Jazzy |
| `UFO_CLOCK_SERVICE` / `UFO_PICO_SERVICE` | UFO 入口启动的本机 systemd 用户校时服务名、PICO 服务脚本路径；可在 `ufo.env` 保存 |
| `UFO_BACKWARD_ONNX` | UFO profile 的配套 backward encoder ONNX 绝对路径，同目录必须有 `.meta.json` |
| `RP1_HUMAN_HEIGHT`                                                                       | UFO profile 的实际人体身高，单位米；在 `ufo.env` 保存，例如 `1.75` |
| `RP1_ROBOT_XML` / `RP1_GMR_IK_CONFIG` / `RP1_VISUALIZATION_CONFIG`                   | 24 DoF 模型、GMR IK 表、viewer 配置；UFO 的 IK 表直接写在所选 YAML 中 |
| `RP1_28DOF_ROBOT_XML` / `RP1_28DOF_GMR_IK_CONFIG` / `RP1_28DOF_VISUALIZATION_CONFIG` | 28 DoF 对应资源；不要与 24 DoF 混用                                         |
| `RP1_ZMQ_ENDPOINT`                                                                       | 普通 ZMQ profile 的绑定地址，默认 `tcp://*:28701`；UFO profile 使用 ROS 2 话题 |
| `HHTOOLS_PYTHON` / `RP1_SOMA_CALIBRATION`                                              | SOMA 独立解释器及标定文件                                                   |
| `FRAX_PYTHON` / `RP1_28DOF_URDF` / `RP1_28DOF_FRAX_SPHERES`                            | FRAX 独立解释器（默认 `.venv-frax/bin/python`）、URDF、碰撞球               |
| `RP1_DEPLOY_CONFIG`                                                                      | 覆盖 deploy 启动脚本的 YAML                                                 |
| `PICO_TOPICS_CONFIG`                                                                     | 覆盖 PICO-only 启动脚本的 YAML                                              |

默认 24 DoF 资源为：

```text
assets/robots/rp1_description/mjcf/robot_24dof.teleop.xml
assets/gmr/xrobot_to_rp1_24dof.json
configs/robots/rp1_24dof.yaml
```

28 DoF 使用对应的 `28dof` 文件。模型包含遥操作所需的脚趾 body、手腕命名及 FK 约定，不要直接替换成不匹配的上游 MJCF。

GMR 源码锁定在 `pyproject.toml` 中的提交 `bb1bbe40774794fceb2a7c579a3464a28e68c844`。适配器加载 `motion_retarget` / `params` 并注入本仓库 RP1 资源，避免执行会引入离线工具依赖的上游包入口。因此请用项目的 `import_gmr_solver()` 检查后端；不要替换为其他 GMR fork 或 G1 的 IK 表。

输入字段通过 `input.capture` 按 `body`、`controllers`、`hands`、`head`、`motion_trackers` 分开配置（支持完整布尔对象、字段名列表简写、`true`/`false`/`null` 开关，或在省略时按启用通道/监督/可视化自动推导）。polling 模式下禁用字段会避免调用对应 SDK getter。Body 速度/加速度默认关闭；恢复门控需要手柄按键。启用完整 PICO topic bundle 时，需要相应的 Controller pose/joy 和 Hand active/pose 字段。原生 callback 要求以下三个接口，并仍会在 C++ 侧构建完整 snapshot：

```text
register_frame_callback
clear_frame_callback
has_frame_callback
```

字段默认值、缺失状态、坐标转换和异常边界详见 [运行契约](docs/runtime_contract.md) 与 [中文架构说明](docs/architecture_zh.md)。

## 数据流与健康状态

```text
YAML 字段配置 → AcquisitionPlan → XRobot polling / callback
  → 组件变化检测 → 标准化（米、wxyz）→ 按依赖分发
  → Body 重定向（GMR / SOMA）→ 内存参考 → 独立 Supervisor
      ├─ ROS 2 / ZMQ 最终输出
      └─ deploy 站姿 / 实时参考混合 → ROS 2
  → 异步 viewer / 可选 PICO 话题
```

Body 参考的新鲜度只由 Body 更新决定，手柄或手部更新不会延长它的有效期。普通 profile 的 viewer 默认以绿色表示 LIVE（<100 ms）、黄色表示 DELAYED（100–200 ms）、红色表示 STALE/ERROR，最终输出是否允许由 Supervisor 单独标示；阈值以所用 YAML 为准。

普通 ROS 2/ZMQ profile 按左 X 暂停参考输出后，重定向和 viewer 仍可更新；UFO profile 的 PICO X 转发给外部消费端，网页/终端 X 才暂停前端参考，详见 [按键说明](docs/pico_buttons_zh.md)。单帧处理错误会报告 `worker_runtime_error` 并丢弃对应参考；初始化、编码、sink 等错误仍可能终止运行。软件门控不替代机器人侧急停。

辅助组件使用 payload 变化检测：完全静止与 SDK 缓存冻结可能无法区分。`/pico/*` 是 VOLATILE，晚加入的订阅者可能要等到组件下一次变化；Hand 明确 inactive 时发布 `active=false` 和空 pose，未知状态或 Controller 消失不伪造零姿态。下游需要按接收时间使过期状态失效。

## 模块化架构（PN-Link / RP-Hand / Execution Lanes）

`roboparty_teleop` 支持按通道独立组合输入源、重定向后端、执行通道与 ROS 2 输出：

- **PN-Link + `pn_mink`**：`input.source: pnlink` 搭配 `input.pnlink`（兼容旧版 `input.pn`）接入 100 Hz PN-Link SDK 或 JSONL 回放，`channels.body` 配置 `retargeter: pn_mink` 运行约束 QP 全身重定向（标定与配置见 `configs/teleop_ros2_pnlink_28dof.yaml`）。
- **RP-Hand 插件（`channels.left_hand` / `channels.right_hand` → `rp_hand_left` / `rp_hand_right`）**：支持三种模式——`controller`（进程内将手柄 trigger/grip 映射为 6 路 `[0, 10000]` 整数计数）、`dexpilot`（将 PICO 26 关节或 PN 20 关节转为腕部局部 6 点，经懒加载的 Pinocchio/NLopt DexPilot 求解并映射为 6 路计数；依赖可通过 `uv sync --extra dexpilot` 安装）以及 `none`（无求解器直通空操作）。配套 `ros2_dexhand` 输出以 `std_msgs/Int32MultiArray`（QoS `RELIABLE / KEEP_LAST(1) / VOLATILE`）默认发布至 `/dexhand_left/cmd` 与 `/dexhand_right/cmd`。
- **`retargeter: none` 透传模式**：全身（`channels.body`）与手部（`channels.left_hand` / `channels.right_hand`）均支持 `retargeter: none`，在不加载任何 IK/DexPilot 求解器的情况下联调采集与链路。
- **执行通道（Execution Lanes）**：各通道通过 `channels.<name>.execution` 配置 `inproc | spawn | external_python`（可写字符串简写，或映射形式同时指定 `mode` / `python` / `timeout_ms` / `startup_timeout_ms`）。`spawn` 与 `external_python` 基于零拷贝/二进制 IPC 管道运行，其中 `external_python` 自动清理 `PYTHONPATH`（隔离 ROS Humble 系统 Python 与求解器虚拟环境）。
- **事件驱动发布**：`runtime.publish_mode: event_driven`（兼容旧版 `supervision.publish_mode`）在非 deploy 模式下于每次新参考到达时立即唤醒输出线程发布，避免固定频率轮询带来的额外延迟。
- **模块化示例配置**：
  - `configs/teleop_modular_pico_body_hands.yaml`：PICO + GMR 全身 + 左右手 `controller` + `event_driven` ROS 2 全身与灵巧手输出。
  - `configs/teleop_modular_pnlink_body_hands.yaml`：PN-Link 100 Hz + `pn_mink`（`spawn`）+ 左右手 `dexpilot`（`spawn` / `external_python`）+ `event_driven` ROS 2 全身与灵巧手输出。

## 常见问题

| 现象                                               | 检查与处理                                                                                                                   |
| -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 找不到 `rclpy` 或原生扩展                        | 加载对应的 ROS 2 环境，确认 `.venv/bin/python --version` 匹配该发行版。Humble 用 3.10，Jazzy 用 3.12。   |
| 找不到 `xrobotoolkit_sdk`                        | 按第 3 步构建 SDK；检查 `.pth` 是否指向当前环境的 `.venv/vendor/xrobot`                                                  |
| SDK 导入提示 `.so` 缺失 / undefined symbol       | 对 SDK 扩展运行 `ldd`，检查 `not found`；使用同一套头文件/Pybind/原生库构建，不要混用版本                                                       |
| `undefined environment variable: XR_SOURCE_MODE` | 手动加载 YAML 前 `export XR_SOURCE_MODE=polling`，或使用会设置默认值的启动脚本                                             |
| SDK 可导入但没有 Body 数据                         | 检查 PC Service 与头显应用的连接、人体跟踪是否启用及其他 SDK 客户端是否争用；导入检查不验证这些状态                          |
| viewer 正常但无最终参考输出                        | 查看 Supervisor 是否 MANUAL_STOP/STALE；确认新 Body 数据恢复，再释放并按右 A；deploy 的站姿行为另见上文                      |
| ROS 话题存在但收不到消息                           | `ros2 topic info ... --verbose` 检查 QoS；订阅普通 profile 时使用 best_effort；核对 domain、网络发现、门控及 Body 是否更新 |
| PICO 手部话题不更新                                | 检查手部跟踪状态；持握手柄时手部可能 inactive；静止组件不会反复发心跳                                                        |
| 8080 / 28701 端口占用                      | 关闭重复入口；普通 ZMQ 修改 `RP1_ZMQ_ENDPOINT`，UFO 使用 ROS 2 话题，不占用 ZMQ 端口；viewer 端口在所选 YAML 的 `visualization.port` 中设置 |
| 无显示器时 viewer 报错                             | 先读取具体图形库异常；可在自定义 YAML 中关闭 visualization，但现有启动脚本仍检查 viewer 模块导入                             |
| GMR 下载中断 / 同步后缺少 viewer                   | 重试完整的 `uv sync --locked --extra test --extra zmq --extra viewer --extra gmr`，不要只同步单一 extra                    |
| `HHTOOLS_PYTHON is not set`                      | 指定能导入 `hhtools` 与 RP1 preset 的独立 Python 3.12 解释器，不依赖脚本中的机器特定候选目录                      |

## 更多文档

- [全量配置参考](configs/reference.full.yaml)：可直接加载的六段式完整参数参考与中文注释。
- [配置 JSON Schema](configs/schema/teleop_config.schema.json)：VS Code 补全与校验 Schema（由 `roboparty_teleop/config_schema.py` 生成）。
- [中文架构说明](docs/architecture_zh.md)：组件、配置、wire contract、监督与异常处理。
- [运行契约](docs/runtime_contract.md)：原 README 的详细数据流、输入语义、坐标及门控约定。
- [PICO 录制与 HHTools 标定](data/pico/README.md)：NPZ 格式和标定步骤。
