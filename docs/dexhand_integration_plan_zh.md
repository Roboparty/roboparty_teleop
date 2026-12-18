# 全身、DexHand 与 capture 集成

## 入口与配置

```bash
# 默认：原 GMR 全身配置 + 双手 controller + capture 客户端
./scripts/rp1_deploy/run_local_full.sh

./scripts/rp1_deploy/run_local_full.sh --hand-mode skeleton
./scripts/rp1_deploy/run_local_full.sh --no-hands
./scripts/rp1_deploy/run_local_full.sh --no-capture
./scripts/rp1_deploy/run_local_full.sh --no-hands --no-capture

# 查看配置，不启动任何节点
./scripts/rp1_deploy/run_local_full.sh --dry-run

```

总配置是 `configs/rp1_deploy/local_full.yaml`：

```yaml
body_config: teleop_ros2_28dof_recording.yaml
hands:
  enabled: true
  mode: controller
  config: ../../dexhand/configs/teleop.yaml
capture:
  enabled: true
  setup: null
```

配置内路径相对于该文件；CLI 覆盖参数优先。`--config` 指定总配置，
`--body-config` 指定身体配置，`--hand-config` 指定手部配置。
也可使用 `RP1_DEPLOY_CONFIG` 覆盖身体配置。输入模式是 `controller` 或 `skeleton`。

SOMA 示例：

```bash
HHTOOLS_PYTHON=/absolute/path/to/human-humanoid-tools/.venv/bin/python \
  ./scripts/rp1_deploy/run_local_full.sh \
  --body-config configs/rp1_deploy/teleop_ros2_soma_28dof.yaml
```

脚本会尝试发现同级 `human-humanoid-tools/.venv/bin/python`，也可显式覆盖。
SOMA 标定默认使用本仓库 `configs/soma/rp1_28dof_retarget_calibration_smpl.yaml`，
可通过 `RP1_SOMA_CALIBRATION` 覆盖。

capture 与原 `run_local_recording.sh` 一致，是 B/Y 录制客户端及现有状态显示，
不负责启动远端 recorder。右 B 开始录制，左 Y 停止保存；关闭时不加载或检查 capture 接口。

启用 capture 时，统一入口和 `run_local_recording.sh` 使用仓库共享加载器：
优先采用 `CAPTURE_SETUP`，然后检查本仓库 `install/capture_interfaces/setup.bash`，
最后查找当前 ROS 环境中的完整 `capture_recorder` 安装。加载后会检查三种消息、
两种服务及 ROS 类型支持。首次使用时，按[本机录制接口安装说明](../app/docs/06-engineering.md#本机录制接口安装)
在采集电脑构建。接口缺失或与本机 ROS / Python / 架构不兼容时停止启动，并打印诊断。

可显式指定安装位置，优先级是 CLI > 环境变量 > YAML > 自动查找：

```bash
./scripts/rp1_deploy/run_local_full.sh --capture-setup /absolute/path/to/setup.bash
CAPTURE_SETUP=/absolute/path/to/setup.bash ./scripts/rp1_deploy/run_local_recording.sh
```

也可以在总配置中设置 `capture.setup`，相对路径以该 YAML 为基准；`null` 表示自动查找。
`capture.setup: null` 表示按上述规则自动发现。这只加载工作站接口，不启动 recorder 或硬件驱动；远端录制服务仍需单独启动。

入口用临时 YAML 覆盖功能开关，然后调用原身体启动脚本，不修改原身体配置文件。
禁用手部仅停止启动手部进程，保留身体配置原有的 PICO 采集/显示/录制设置。

## 模块与数据流

`dexhand/` 是根目录独立 Python 包，完整包含手部 retarget 算法和资源。
它不导入 `unified_teleop`，也不依赖原 `roboparty_dexhand_teleop` 仓库目录。
左右手使用本仓库 `.venv` Python 3.10，各运行一个进程。

```text
唯一 SDK 采集线程
  ├─ 原 latest-frame buffer → 身体 pipeline → SOMA/GMR → Supervisor → 身体命令
  └─ 独立 latest-frame buffer → 发布线程 → /pico/*
                                            ├─ dexhand 左手进程 → 左手命令
                                            └─ dexhand 右手进程 → 右手命令
```

`unified_teleop` 只新增通用的 `pico_topics.independent` 发布选项及采集接线，
不包含手部映射逻辑。旧配置默认关闭该选项，保持原行为。
统一入口启用手部时自动打开它，将整组 `/pico/*` 移至独立发布线程，避免重复发布。
身体 retarget、SOMA IPC、Supervisor 和身体命令格式不变。

采集回调只交换最新帧引用，ROS 发布与求解都在锁外执行；慢消费者覆盖中间帧，
不会让发送队列堵住采集。发布线程使用独立的规范化器与组件变化检测器。
设备全局时间戳推进不会把冻结的手部/控制器缓存重新标为新输入。
身体同步等待求解时，发布线程仍可处理新帧。

这是发布调度与 retarget 进程隔离，不保证整个采集进程崩溃、长时间独占 GIL 或
CPU 耗尽时双方仍正常。共享上游故障会导致两边失去输入。

## 生命周期

整套入口直接启动身体与左右手进程，不额外执行一轮 preflight 或提前初始化手部求解器。
身体脚本原有的环境检查保留；capture 环境按配置自动加载，手部求解器在所属进程中初始化一次。
单只手进程退出会报告错误，身体与另一只手继续运行，不自动重启。
身体进程退出时回收手部进程，Ctrl+C 回收整套进程组。

沿用原来的控制语义：身体服务只控制身体；手部有有效输入就可以输出。
未新增整机统一启停门控。手部输入超时后停止发布，实际电机动作由板端决定。
不要同时运行多个向同一手部命令话题发布的入口。

手部独立运行、依赖、模式切换和消息约定见 [`dexhand/README.md`](../dexhand/README.md)。
