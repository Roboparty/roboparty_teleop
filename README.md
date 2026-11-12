# Unified Teleop

将 PICO / XRoboToolkit 的人体、手部和手柄数据接入机器人遥操作：

- **RP1 全身参考**：24 点人体跟踪 → GMR、motion_tracking 或 SOMA/HHTools 重定向 → ROS 2 / ZeroMQ。
- **Roboparty 双臂 IK**：手柄、手部或人体腕部目标 → 已标定的机器人腰部坐标 → ROS 2 JointState。
- **采集与调试**：PICO ROS 话题、浏览器可视化、HHTools 标定用 NPZ 录制。

项目是通过 `uv` 安装的 Python 包，当前没有 ament `package.xml`，不需要 `colcon build`。ROS 2 由系统安装提供。

## 连接外部 UFO RP1 teleop

本仓库负责 `PICO → 重定向 → reference motion / 手柄按键 → ZMQ`。`teleop_ufo.yaml` 使用原 UFO RP1 的 `motion_tracking` 后端；普通 `teleop_zmq.yaml` 继续使用官方 GMR。外部 UFO 部署端负责参考观测、backward encoder 编码 `z`、policy、仿真及电机控制。

完成下文环境安装并启动 PICO 服务后，在本仓库执行：

```bash
export RP1_HUMAN_HEIGHT=1.75
TELEOP_CONFIG=configs/teleop_ufo.yaml bash scripts/run_zmq.sh
```

通过 `TELEOP_CONFIG` 选择配置，并将 `RP1_HUMAN_HEIGHT` 设为实际身高（米）。完成头显全身校准后，双脚踩地、直立开始发送，供首次高度标定使用。

后端复用已有处理器、RP1 模型和 FK，保留原方案的人体缩放、两阶段 Mink/DAQP IK（5 ms 步长、关节速度限制）及前 10 帧踝部最低高度标定（目标 4 cm）。保持 `align_pelvis_xy_yaw: false`、`height_strategy: none`，避免重复对齐。
映射见 [`xrobot_to_rp1_motion_tracking.json`](assets/gmr/xrobot_to_rp1_motion_tracking.json)，[来源与许可证](unified_teleop/processors/motion_tracking.py)；依赖复用 `--extra gmr`。

预览仍使用原有页面 `http://127.0.0.1:8080`，协议仍为 `sim2real_zmq`：

- `tcp://127.0.0.1:28701`：原有 `joint_names/joint_pos/body_names/body_pos_w/body_quat_w` 参考动作，四元数为 `wxyz`。此配置额外输出 `source_age_ms`，总年龄为 `source_age_ms + (now_ns - publish_t_ns) / 1e6`；达到 200 ms 时拒绝使用。
- `tcp://127.0.0.1:28703`：独立按键 PUB，包含 `t_ms`（发布时刻，Unix 毫秒）、`controller_age_ms`（源数据年龄）和 `controller_buttons`。四个键为 `right_key_one/right_key_two/left_key_one/left_key_two`，对应 A/B/X/Y；保留按下和释放边沿，参考动作停止时仍发送新鲜按键。

UFO 消费端使用 SUB 订阅，校验关节名并将 `wrist_roll_joint` 映射到训练侧 `wrist_joint`；从 `base_link` 提取根姿态，使用训练侧 FK/速度构造参考观测。
按键总年龄为 `controller_age_ms + (now_ms - t_ms)`。消费端也须检查按键时效、拒绝异常时间戳，并在断流后要求手动重新启动。

端口直接配置在 `configs/teleop_ufo.yaml`，不读取 `RP1_ZMQ_ENDPOINT`。更换端口时须同时修改消费端连接地址，保持 localhost 连接。不要同时启动另一个 PICO/GMR 前端争用 SDK、viewer 或端口。

PICO X 由外部消费端解释，网页/终端 X 暂停前端参考输出。断流或暂停后，需要释放并重新按 A，且存在新鲜 Body 参考，才能恢复。停止参考发布不等于电机急停，详见 [按键说明](docs/pico_buttons_zh.md)。

### 配套 UFO 消费端状态

配套 UFO 消费端目前仅在本地工作区，尚未发布。本仓库可独立预览和发布 reference；编码 z、运行 policy 需要另行取得配套消费端、模型和部署环境。

确认消费端 `scripts/realtime/realtime_z_server.py` 支持 `--roboparty-reference`，并按其说明准备模型和环境后，在 UFO 工作区的两个终端分别执行：

```bash
# UFO 工作区：终端一
bash tools/start_rp1_teleop.sh encoder_sim_reference
# UFO 工作区：终端二
bash tools/start_rp1_teleop.sh sim_reference
```

这些入口需要配套适配版本；实机初始化、按键和校准见部署端说明。

### 本地验证范围

已完成合成输入下的旧实现对照和外部 MuJoCo 联调，尚未验证真人 PICO 与实机。安装 `test`、`gmr`、`viewer`、`zmq` extras 后，运行仓库回归：

```bash
.venv/bin/python -m pytest tests/test_retargeter_config.py tests/test_sinks.py tests/test_supervisor_worker.py tests/test_visualization.py -q
```

全仓检查：`.venv/bin/python -m pytest -q`。上述命令不包含外部 UFO 仿真联调。

## 环境与构建：RP1 GMR + ROS 2

以下步骤适用于 **Ubuntu 22.04 x86_64 + ROS 2 Humble + 系统 Python 3.10**。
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
| ROS 2 Humble                     | 系统安装，提供 `rclpy` 和 ROS 消息包       |
| XRoboToolkit PC Service          | 系统应用，负责连接头显、接收跟踪数据         |
| 原生 SDK `libPXREARobotSDK.so` | C++ 客户端库，供 Python 扩展连接 PC Service  |
| Python 扩展 `xrobotoolkit_sdk` | 按 Python 3.10 编译，安装到当前项目环境      |
| PICO 头显端应用与跟踪设备        | 实时运行时需要；仅构建和导入检查时不需要连接 |

若尚未安装 uv 或 ROS，请先完成 [uv 安装](https://docs.astral.sh/uv/getting-started/installation/)
和 [ROS 2 Humble Ubuntu 安装](https://docs.ros.org/en/humble/Installation/Ubuntu-Install-Debs.html)。
配置好 ROS apt 软件源后，安装本项目使用的系统包和 SDK 编译工具：

```bash
sudo apt update
sudo apt install build-essential cmake git python3-dev python3-venv \
  libssl-dev zlib1g-dev libgl1 libglfw3 \
  ros-humble-ros-base ros-humble-rclpy ros-humble-std-msgs \
  ros-humble-sensor-msgs ros-humble-geometry-msgs ros-humble-std-srvs

uv --version
/usr/bin/python3 --version
test -f /opt/ros/humble/setup.bash
```

Python 应显示 `3.10.x`，最后一条命令成功时没有输出。

**安装 PC Service**：从 [官方 Releases](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases)
下载匹配 Ubuntu 22.04、amd64 的 `.deb`。在下载目录中安装，下面的文件名需替换为实际文件名：

```bash
sudo apt install ./XRoboToolkit_PC_Service_版本号_ubuntu_22.04_amd64.deb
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
source /opt/ros/humble/setup.bash
export PYTHONNOUSERSITE=1

# 首次创建；已有按此方式创建的环境时跳过这一条。
uv venv --python /usr/bin/python3 --system-site-packages .venv

# 安装本项目及锁定的测试、ZMQ、viewer、GMR 依赖。
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr
# 环境创建并安装成功后再激活。
source .venv/bin/activate
```

使用系统解释器是为了匹配 ROS 原生扩展；`--system-site-packages` 不能替代
`source /opt/ros/humble/setup.bash`。参见 [ROS Python 环境说明](https://docs.ros.org/en/humble/How-To-Guides/Using-Python-Packages.html)。

### 3. 从源码构建并接入 XRoboToolkit SDK

**请继续使用第 2 步的同一个 Bash 终端，依次执行 3.1–3.3，中途不要切换终端。**
后续命令依赖前面定义的路径变量；新终端不会自动继承这些变量。
所有命令从本仓库根目录执行，源码使用绝对路径，无需进入 SDK 源码目录。

当前项目已按本节完成 SDK 构建时，可以跳到第 4 步。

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

```bash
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
printf '%s\n' "$TELEOP_ROOT/.venv/vendor/xrobot" \
  > .venv/lib/python3.10/site-packages/teleop_xrobot_sdk.pth
```

预期 CMake 找到当前 `.venv/bin/python`（3.10）和 pybind11 3.0.1，最后输出
`[100%] Built target xrobotoolkit_sdk`。

`$ORIGIN` 在这里必须保留为字面值（所以用了单引号），让扩展从自身所在目录加载原生库。
这一步直接构建 Python 模块，两个二进制集中放在 `.venv/vendor/xrobot/`；
无需 `sudo pip` 或把其他环境的整个 `site-packages` 加入 `PYTHONPATH`。
后续 `uv sync` 管理项目依赖，SDK 的源码构建与版本由上述步骤单独管理。

重建 `.venv` 后需要重做 SDK 接入；移动项目后建议重建环境，避免 `.pth` 和构建缓存中的旧绝对路径。

### 4. 验证环境和资源

在本仓库根目录执行。每个新终端都需要重新加载 ROS 和已经创建好的项目环境：

```bash
source /opt/ros/humble/setup.bash
export PYTHONNOUSERSITE=1
source .venv/bin/activate
export XR_SOURCE_MODE=polling

python -m unified_teleop --config configs/teleop_ros2.yaml --check-sdk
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
脚本会自动加载 ROS 2，默认使用项目 `.venv/bin/python`，并检查依赖与资源。默认打开 [浏览器 viewer](http://localhost:8080)，在首个有效 Body 参考产生后发布 `/tracking/current_reference`。这是 **24 自由度、31 个浮点值的全身参考**，不会初始化双臂 IK。

启动日志应出现 `loaded rp1_3_24dof: nq=31`、viser 监听 `8080` 及 SDK 的
`server connect`。这些表示模型和服务初始化成功；实时数据需要继续查看 viewer 和 ROS 话题。

在另一个终端加载 ROS 环境后查看（若自定义了 ROS domain / DDS 设置，应保持一致）：

```bash
source /opt/ros/humble/setup.bash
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
| RP1 24 DoF GMR + ZMQ      | `scripts/run_zmq.sh`                   | sim2real JSON                                 |
| UFO RP1 24 DoF + ZMQ     | `TELEOP_CONFIG=configs/teleop_ufo.yaml bash scripts/run_zmq.sh` | 原 motion_tracking 重定向；reference + 独立按键，policy 在外部 |
| RP1 28 DoF GMR + ZMQ      | `scripts/run_zmq_28dof.sh`             | sim2real JSON，可选 PICO ROS 话题             |
| RP1 28 DoF GMR + 手部显示 | `scripts/run_zmq_gmr_hands.sh`         | ZMQ 全身参考和手部叠加显示；不做双臂 IK       |
| RP1 24 DoF SOMA + ZMQ     | `scripts/run_zmq_soma.sh`              | 需要独立 HHTools 环境                         |
| RP1 28 DoF SOMA + ZMQ     | `scripts/run_zmq_soma_28dof.sh`        | 需要独立 HHTools 环境                         |
| rp1_deploy_new 推理，GMR  | `scripts/rp1_deploy/run_local.sh`      | 28 DoF，50 Hz，持续站姿/实时参考混合          |
| rp1_deploy_new 推理，SOMA | `scripts/rp1_deploy/run_local_soma.sh` | 同一推理协议，后端为 HHTools                  |
| 只发布 PICO 数据          | `scripts/run_pico_topics.sh`           | `/pico/*` 与 viser；不加载 GMR 或机器人模型 |
| 录制标定 / 动作片段       | `scripts/record_pico_npz.sh`           | 本地原始 NPZ 和 HHTools NPZ                   |

### 可选依赖

| 功能               | 项目依赖                   | 额外准备                                                                |
| ------------------ | -------------------------- | ----------------------------------------------------------------------- |
| 基础配置、数据结构 | 默认 `numpy`、`PyYAML` | 无                                                                      |
| 测试               | `--extra test`           | 默认测试不要求连接头显                                                  |
| GMR 重定向         | `--extra gmr`            | 本仓库 RP1 MJCF 与 IK JSON                                              |
| UFO RP1 motion_tracking 重定向 | 复用 `--extra gmr` 的 MuJoCo/Mink/DAQP | 本仓库原 RP1 映射，不需要 UFO 模型即可预览与发布 |
| RP1 浏览器 viewer  | `--extra viewer`         | 本仓库模型资源；检查可用图形运行库                                      |
| ZeroMQ 输出        | `--extra zmq`            | 与下游约定 endpoint                                                     |
| ROS 2 / PICO 话题  | 系统 ROS 包                | `ros2` extra 是空列表，不安装 ROS                                     |
| SOMA 重定向        | 主环境保留 viewer 等依赖   | 单独的 HHTools Python 3.12 环境与 RP1 preset、SMPL 标定                 |
| 双臂 IK            | 主环境与 ROS 2             | Roboparty 外部仓库、CasADi、Pinocchio、Meshcat、Atom/RPO 资源及实测标定 |

### SOMA / HHTools

HHTools 在独立解释器中运行，不要把主 ROS 环境升级到 Python 3.12。先在 HHTools 仓库按其说明安装带 RP1 preset 的环境，再配置：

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

### 双臂 IK

从 [双臂配置](configs/teleop_dual_arm_ros2.yaml) 开始。`ROBOPARTY_XR_REPO` 必须指向包含 `teleop/robot_control/robot_arm_ik.py` 和所需机器人资源的外部仓库，该模块需提供 `RPOArmIK`。本项目不自动安装这一整套依赖。

明确设置 `wrist_source` 为 `controller`、`hand` 或 `body`，并替换 `robot_R_source`、`waist_offset_m` 等标定占位值。单位阵和零偏移不是有效的机器人标定。完成仿真验证后执行：

```bash
export ROBOPARTY_XR_REPO=/absolute/path/to/roboparty/xr/repository
export XR_SOURCE_MODE=polling
.venv/bin/python -m unified_teleop --config configs/teleop_dual_arm_ros2.yaml --run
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

ROS 两端需使用相同 `ROS_DOMAIN_ID`。本机调试可设 `ROS_LOCALHOST_ONLY=1`；跨机器通信需两端允许网络发现，并检查网卡、防火墙及 DDS 配置。deploy 脚本默认使用 `rmw_fastrtps_cpp`、domain 0、`ROS_LOCALHOST_ONLY=0` 和仓库内 Fast DDS XML。诊断终端应与启动进程使用相同的 domain 和相关中间件设置。

## 配置与资源

| 变量                                                                                       | 用途 / 默认值                                                               |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------- |
| `UNIFIED_TELEOP_PYTHON`                                                                  | 启动解释器，默认仓库 `.venv/bin/python`                                   |
| `XR_SOURCE_MODE`                                                                         | 默认 `polling`；原生 `callback` 要求 SDK 支持回调接口                   |
| `TELEOP_PYTHON_SITE`                                                                     | 启动时加入 `PYTHONPATH` 的 SDK 所在目录；引入整个其他环境可能造成依赖冲突 |
| `TELEOP_ASSETS`                                                                          | 启动脚本使用的资源根目录，默认仓库 `assets/`                              |
| `TELEOP_CONFIG`                                                                          | `scripts/run_zmq.sh` 选择的 YAML，默认 `configs/teleop_zmq.yaml`；相对路径从当前目录解析 |
| `RP1_HUMAN_HEIGHT`                                                                       | UFO profile 的实际人体身高，单位米；启动前显式设置，例如 `1.75` |
| `RP1_ROBOT_XML` / `RP1_GMR_IK_CONFIG` / `RP1_VISUALIZATION_CONFIG`                   | 24 DoF 模型、GMR IK 表、viewer 配置；UFO 的 IK 表直接写在所选 YAML 中 |
| `RP1_28DOF_ROBOT_XML` / `RP1_28DOF_GMR_IK_CONFIG` / `RP1_28DOF_VISUALIZATION_CONFIG` | 28 DoF 对应资源；不要与 24 DoF 混用                                         |
| `RP1_ZMQ_ENDPOINT`                                                                       | 普通 ZMQ profile 的绑定地址，默认 `tcp://*:28701`；UFO profile 的地址直接写在 YAML 中 |
| `HHTOOLS_PYTHON` / `RP1_SOMA_CALIBRATION`                                              | SOMA 独立解释器及标定文件                                                   |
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

输入字段按 `head`、`controllers`、`hands`、`body`、`motion_trackers` 分开配置。polling 模式下禁用字段会避免调用对应 SDK getter。Body 速度/加速度默认关闭；恢复门控需要手柄按键。启用完整 PICO topic bundle 时，需要相应的 Controller pose/joy 和 Hand active/pose 字段。原生 callback 要求以下三个接口，并仍会在 C++ 侧构建完整 snapshot：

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
  → Body 重定向（GMR / motion_tracking / SOMA）→ 内存参考 → 独立 Supervisor
      ├─ ROS 2 / ZMQ 最终输出
      └─ deploy 站姿 / 实时参考混合 → ROS 2
  → 异步 viewer / 可选 PICO 话题
```

Body 参考的新鲜度只由 Body 更新决定，手柄或手部更新不会延长它的有效期。普通 profile 的 viewer 默认以绿色表示 LIVE（<100 ms）、黄色表示 DELAYED（100–200 ms）、红色表示 STALE/ERROR，最终输出是否允许由 Supervisor 单独标示；阈值以所用 YAML 为准。

普通 ROS 2/ZMQ profile 按左 X 暂停参考输出后，重定向和 viewer 仍可更新；UFO profile 的 PICO X 转发给外部消费端，网页/终端 X 才暂停前端参考，详见 [按键说明](docs/pico_buttons_zh.md)。单帧处理错误会报告 `worker_runtime_error` 并丢弃对应参考；初始化、编码、sink 等错误仍可能终止运行。软件门控不替代机器人侧急停。

辅助组件使用 payload 变化检测：完全静止与 SDK 缓存冻结可能无法区分。`/pico/*` 是 VOLATILE，晚加入的订阅者可能要等到组件下一次变化；Hand 明确 inactive 时发布 `active=false` 和空 pose，未知状态或 Controller 消失不伪造零姿态。下游需要按接收时间使过期状态失效。

## 常见问题

| 现象                                               | 检查与处理                                                                                                                   |
| -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 找不到 `rclpy` 或原生扩展                        | 加载 `/opt/ros/humble/setup.bash`；检查 `.venv/bin/python --version` 和 `.venv/pyvenv.cfg`，确认基于系统 Python 3.10   |
| 找不到 `xrobotoolkit_sdk`                        | 按第 3 步构建 SDK；检查 `.pth` 是否指向当前环境的 `.venv/vendor/xrobot`                                                  |
| SDK 导入提示 `.so` 缺失 / undefined symbol       | 对 SDK 扩展运行 `ldd`，检查 `not found`；使用同一套头文件/Pybind/原生库构建，不要混用版本                                                       |
| `undefined environment variable: XR_SOURCE_MODE` | 手动加载 YAML 前 `export XR_SOURCE_MODE=polling`，或使用会设置默认值的启动脚本                                             |
| SDK 可导入但没有 Body 数据                         | 检查 PC Service 与头显应用的连接、人体跟踪是否启用及其他 SDK 客户端是否争用；导入检查不验证这些状态                          |
| viewer 正常但无最终参考输出                        | 查看 Supervisor 是否 MANUAL_STOP/STALE；确认新 Body 数据恢复，再释放并按右 A；deploy 的站姿行为另见上文                      |
| ROS 话题存在但收不到消息                           | `ros2 topic info ... --verbose` 检查 QoS；订阅普通 profile 时使用 best_effort；核对 domain、网络发现、门控及 Body 是否更新 |
| PICO 手部话题不更新                                | 检查手部跟踪状态；持握手柄时手部可能 inactive；静止组件不会反复发心跳                                                        |
| 8080 / 28701 / 28703 端口占用                      | 关闭重复入口；普通 ZMQ 修改 `RP1_ZMQ_ENDPOINT`，UFO 修改所选 YAML 的输出地址并同步消费端；viewer 端口在所选 YAML 的 `visualization.port` 中设置 |
| 无显示器时 viewer 报错                             | 先读取具体图形库异常；可在自定义 YAML 中关闭 visualization，但现有启动脚本仍检查 viewer 模块导入                             |
| GMR 下载中断 / 同步后缺少 viewer                   | 重试完整的 `uv sync --locked --extra test --extra zmq --extra viewer --extra gmr`，不要只同步单一 extra                    |
| `HHTOOLS_PYTHON is not set`                      | 指定能导入 `hhtools` 与 RP1 preset 的独立 Python 3.12 解释器，不依赖脚本中的机器特定候选目录                      |

## 更多文档

- [中文架构说明](docs/architecture_zh.md)：组件、配置、wire contract、监督与异常处理。
- [运行契约](docs/runtime_contract.md)：原 README 的详细数据流、输入语义、坐标及门控约定。
- [PICO 录制与 HHTools 标定](data/pico/README.md)：NPZ 格式和标定步骤。
