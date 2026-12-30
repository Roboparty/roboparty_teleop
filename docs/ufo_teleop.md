# UFO RP1 遥操作专项接入说明

> **可选外部集成提示**：本文档描述的是面向 UFO 隐向量控制策略的可选集成接口。
> 本仓库仅提供前端采集、GMR 重定向、ONNX Backward Encoder 推理封装与 ROS 2 话题发布；
> 对应的 ONNX 编码器权重（`backward_encoder.onnx` + `backward_encoder.meta.json`）以及机器人端匹配的 actor / standby 部署代码与权重**未随本仓库公开分发**，需要从对应模型/策略提供方获取。
>
> 此外，[`roboparty_teleop/processors/ufo_encoder.py`](../roboparty_teleop/processors/ufo_encoder.py) 中的参考观测数学代码改编自 `Roboparty/UFO`（`deploy` 分支），采用 **CC BY-NC 4.0（非商业用途）** 许可，请在合规范围内使用。

---

## 1. 数据流与架构职责

UFO 路径中，本仓库负责：

```text
PICO (native callback) -> GMR (RP1 24-DoF) -> MuJoCo FK 参考 -> ONNX Backward Encoder -> ROS 2 /ufo/live_z
                                                                                     +-> ROS 2 /ufo/pico_control
```

- **本仓库前端**：完成人体位姿采集、GMR 全身重定向、27-body FK 参考构建、256 维隐向量 `z` 实时编码，并独立发布 PICO 按键话题；无需再启动外部 `realtime_z_server.py`。
- **机器人部署端**：负责订阅 `/ufo/live_z` 与 `/ufo/pico_control`、运行 actor 推理、机器人状态观测、PD 复位与电机控制。

### 重定向与输入约定

配置文件为 [`configs/teleop_ufo.yaml`](../configs/teleop_ufo.yaml)（Option B 六段式结构）：

- **GMR 参数**：复用官方 GMR 的人体缩放和两阶段 IK，配置每阶段首次求解后 `max_iter: 5`、`velocity_limit: 9.42477796076938`（`3π rad/s`）；保留 RP1 映射（[`assets/gmr/xrobot_to_rp1_ufo.json`](../assets/gmr/xrobot_to_rp1_ufo.json)）与前 10 帧脚部最低高度标定（`robot_height_target: 0.04`、`robot_height_bootstrap_frames: 10`）。必须保持 `align_pelvis_xy_yaw: false` 与 `height_strategy: none`，避免与共享对齐器重复修正（实现细节见 [`roboparty_teleop/processors/gmr.py`](../roboparty_teleop/processors/gmr.py)）。
- **强制原生 `callback` 输入**：`input.mode: callback` 固定从 SDK 快照原子读取整组按键与 Body 位姿/IMU 时间戳，避免 polling 逐个 getter 混读不同帧；`XR_SOURCE_MODE` 不会覆盖该配置。自定义 UFO YAML 也必须显式设置 `input.mode: callback`，并配合已修复退出 GIL 死锁的 Axellwppr Pybind SDK 构建（构建步骤见 [中文 README](../README_zh.md#3-从源码构建并接入-xrobotoolkit-sdk) / [English README](../README.md#3-build-and-attach-the-xrobotoolkit-sdk)）。
- **外部按键接管**：配置设置 `runtime.controller_stop: false`，将 PICO 手柄按键交由机器人部署端处理；网页与终端的 `X` / `A` 仍可控制本仓库的参考流发布与恢复。
- **启停规则**：唯一输出为 `ros2_ufo_latent` 时，参考流启动即发布，无需先按 `A`。参考数据中断达到 `runtime.stale_after_ms`（200 ms）或人工暂停后停止发布，数据恢复后须重新按 `A`；没有新鲜数据时按 `A` 会被忽略；手柄 `B` 按住期间，手柄 `A` 也不会恢复发布。按键转发不受影响。
- **设备时间回退保护**：设备时间戳回退时先按断流处理；超过新鲜度阈值后，需连续两帧设备时间向前推进才重新建立基准。重复缓存帧和正常跟踪中的乱序帧会被丢弃；恢复参考发布仍需释放并重新按 `A`。

---

## 2. 模型校验、环境配置与启动

### 2.1 模型产物与完整性校验

UFO 编码器加载时需要同一次导出的两份文件位于同一目录：

- `backward_encoder.onnx`
- `backward_encoder.meta.json`

以及机器人部署端严格匹配的 actor 与 standby latent。加载阶段会自动校验：

1. ONNX 文件 SHA-256；
2. `checkpoint_id`（`configs/teleop_ufo.yaml` 默认配置对应 24-DoF / 256 维 latent 契约示例 ID `abbbc302953e5e87fe174327d110ad619b8c24f23c5bb74f6fe92600dfd6fdea`，切换模型时须与 `.meta.json` 及部署端同步更新，禁止混用不同导出批次的权重）；
3. 关节名称顺序与参考观测维度契约。

### 2.2 安装依赖与本机配置

完成基础 ROS 2 与 XRoboToolkit SDK 安装后，补装 ONNX Runtime 依赖：

```bash
uv sync --locked --extra gmr --extra viewer --extra ufo
```

将本机模型路径、操作员身高与服务入口写入 `~/.config/roboparty/ufo.env`（若设置了 `XDG_CONFIG_HOME`，则为 `$XDG_CONFIG_HOME/roboparty/ufo.env`）：

```bash
export RP1_HUMAN_HEIGHT=1.75
export UFO_BACKWARD_ONNX=/absolute/path/to/backward_encoder.onnx
export ROS_DOMAIN_ID=42
export UFO_PICO_SERVICE=/opt/apps/roboticsservice/runService.sh
```

可选本机环境变量：

- `ROBOPARTY_TELEOP_PYTHON` / `ROS_SETUP`：非默认路径时分别指定解释器与 ROS 2 `setup.bash`。
- `UFO_CLOCK_SERVICE`：若电脑端配置了用户级校时 systemd service，填写服务名后启动脚本会自动拉起并检查状态；已有系统级时间同步服务时可留空。

### 2.3 启动前端

在仓库根目录执行：

```bash
./scripts/rp1_deploy/ufo.sh --check   # 只做启动前检查，不发布
./scripts/rp1_deploy/ufo.sh
```

脚本会自动加载 `ufo.env`，固定使用 `configs/teleop_ufo.yaml`，设置默认 `ROS_DOMAIN_ID=42` 与 `ROS_LOCALHOST_ONLY=0`（允许跨机 DDS 通信），检查 `RP1_HUMAN_HEIGHT`、`UFO_BACKWARD_ONNX` 与 `onnxruntime`，按需拉起校时服务与 PICO PC Service，并在 `http://127.0.0.1:8080` 提供 Viser 预览。头显连接电脑后完成全身校准，双脚踩地直立即可开始发送。旧命令 `bash scripts/run_ros2.sh ufo` 仍可使用，会直接转到该脚本。

> **跨机时间同步要求**：运行环境的 Python 主/次版本须与系统 ROS 2 一致，且能同时导入 `rclpy`、`xrobotoolkit_sdk`、GMR 与 `onnxruntime`。操作端与机器人端必须使用相同 `ROS_DOMAIN_ID`、允许跨机 DDS 通信并同步系统时钟。接收端允许时间戳最多领先本机 5 ms（按 0 延迟计）；领先超过 5 ms 或帧龄超过 200 ms 的消息会被丢弃且不刷新 watchdog。

---

## 3. ROS 2 接口契约

| 话题 | 消息类型 | QoS | 载荷格式 |
| --- | --- | --- | --- |
| `/ufo/live_z` | `std_msgs/Float32MultiArray` | `BEST_EFFORT` / `KEEP_LAST(1)` / `VOLATILE` | `data` 恰为 256 个有限浮点数；`data_offset=0`；`layout.dim` 单项：`label=ufo/<checkpoint_id>/<source_unix_ns>`，`size=256`，`stride=256` |
| `/ufo/pico_control` | `std_msgs/UInt64MultiArray` | `RELIABLE` / `KEEP_LAST(10)` / `VOLATILE` | `data=[source_unix_ns, button_mask]`；`data_offset=0`；`layout.dim` 单项：`label=ufo/<checkpoint_id>`，`size=2`，`stride=2`；`button_mask` 位 0–3 依次对应 `A/B/X/Y` |

### 时效、差分与退出停止语义

- **时间戳定义**：`source_unix_ns` 为前端收到源数据时的 Unix 纳秒时间（含编码与传输耗时），转发端不得改写为当前时刻。
- **差分历史与重置**：相同人体时间戳只编码一次；按本机单调时钟计，超过 200 ms 无参考帧被 encoder 接受时，下一帧新鲜数据会重建差分历史，第二帧起重新产出 `z`。
- **独立按键通道**：按键消息由原生回调直接发布，不等待参考编码线程，保留按下与释放边沿。
- **显式退出停止通知**：前端收到 `Ctrl-C` / `SIGTERM` / `SIGHUP` 或发生编码异常时，先与按键发送串行化并发布停止通知：`data=[]`，`layout.dim` 单项 `label=ufo/<checkpoint_id>/stop`（`size=0, stride=0`），随后关闭按键通道再等待编码线程退出，销毁发布器前最多等待 200 ms 的 DDS 确认。再次收到退出信号会立即中止进程。
- **故障边界**：DDS 确认不代表电机已停止；断网或进程被 `SIGKILL` 强杀时，机器人端仍依赖 watchdog 超时切回站姿。错误 checkpoint、损坏载荷、非法按键或数值异常均会触发停止状态，需要重新按 `Y` 复位。

---

## 4. 机器人部署端对接参数参考

机器人端需使用支持直接 ROS 2 live-latent 订阅、时间戳/checkpoint 校验及 PICO 状态机的配套部署配置（例如 `ufo_teleop.yaml`）：

```yaml
live_latent_topic: /ufo/live_z
live_latent_checkpoint: abbbc302953e5e87fe174327d110ad619b8c24f23c5bb74f6fe92600dfd6fdea
pico_teleop: true
window_size: 3
gamma: 0.8
```

- 部署端对收到的 `z` 执行 3 帧指数加权（权重 `1`、`0.8`、`0.64`）并归一化至半径 `16`，前端不重复平滑。
- 在配置好匹配权重与标定的部署目录中，先启动电脑前端，再启动机器人端（示例命令 `./tools/start_robot.sh rp1_24dof ufo_teleop`），并确保 chrony 剩余时钟偏差满足部署端校验要求（如 ≤ 1 ms）。
- 完整 PICO 按键说明（`Y` 复位、`A+B` 启动 policy、`A` 跟随、`X` 回站姿、`B` 停止）见 [PICO 手柄按键说明](pico_buttons_zh.md)。

---

## 5. 无硬件单元测试

```bash
uv sync --locked --extra gmr --extra viewer --extra zmq --extra ufo --extra test
.venv/bin/python -m pytest tests/test_retargeter_config.py tests/test_ufo_encoder.py tests/test_sinks.py -q
```

全仓测试直接运行 `.venv/bin/python -m pytest -q`（`pyproject.toml` 已屏蔽 ROS 2 系统插件 `launch_testing` / `launch_ros` 的自动加载冲突）。
