# DexHand

独立的 RP_Hand 遥操作包，包含 DexPilot 核心、坐标转换、控制器映射、ROS bridge、
左右手 URDF、配置与测试。运行时不依赖 `unified_teleop` 或原手部仓库。
使用本仓库根目录 `.venv` 的 Python 3.10。

## 环境

ROS 2 Humble 的 `rclpy`、`geometry_msgs`、`sensor_msgs`、`std_msgs` 由系统提供。
Python 依赖通过根目录 `dexhand` extra 和 `uv.lock` 管理：

```bash
# 保留现有全身、可视化和测试依赖，一起同步到 .venv。
uv sync --python /usr/bin/python3 --extra dexhand --extra gmr --extra viewer --extra zmq --extra test
source /opt/ros/humble/setup.bash
```

求解环境固定 NumPy 1.26.4、Pinocchio (`pin`) 2.7.0、NLopt 2.7.1。
当前手部入口要求 Python 3.10；数据集转换继续使用自己的 Python 3.12 环境。
已有环境直接使用下方启动入口，手部求解器在各自进程内初始化一次。

## 单独运行

从仓库根目录执行，确保另一个采集进程已经发布 `/pico/*`：

```bash
# 左右手各一个进程；默认 controller
./scripts/run_ros2_dexhand.sh

# 骨骼模式
./scripts/run_ros2_dexhand.sh --mode skeleton

# 只启动左手，调节控制器映射幅度
./scripts/run_ros2_dexhand.sh --side left --mode controller --grasp-scale 0.2

# 直接使用 Python 入口
.venv/bin/python -m dexhand --side right --mode controller
```

`--side` 支持 `left`、`right`、`both`，默认 `both`。
`--config` 指定 ROS 参数 YAML，默认 `dexhand/configs/teleop.yaml`。
未传 `--mode`、`--grasp-scale` 时使用 YAML；传入时覆盖 YAML。
资源默认从包内 `assets/` 查找；自定义 `asset_root` 相对于配置文件解析。

运行时切换两只手：

```bash
ros2 topic pub --once /teleop/hand_mode std_msgs/msg/String '{data: skeleton}'
ros2 topic pub --once /teleop/hand_mode std_msgs/msg/String '{data: controller}'
```

## 消息与行为

另开终端查看全身参考值和左右手命令，不发送控制指令：

```bash
./scripts/watch_all.sh
```

显示六轴编码值、接收 Hz、距上次消息的时间和累计消息数。`WAITING` 表示尚未收到，
`STALE` 表示超过 1 秒没有更新；这是命令值，不是硬件反馈。
自定义话题用 `--left-topic` / `--right-topic`，显示频率用 `--rate`。
该终端的 `ROS_DOMAIN_ID` 应与遥操作进程一致，Ctrl+C 退出显示。

`watch_all.sh` 负责加载 ROS 环境并调用 `scripts/watch_topics.py` 执行订阅和显示。
全身订阅 `/tracking/current_reference`（可用 `--body-topic` 修改），
按根位置（米）、根姿态（wxyz）、左右腿、腰和左右臂（弧度）显示全身目标值，
支持 24/28 自由度，并显示全身话题的 Hz、更新时间和消息数。没有消息的话题显示
`WAITING`，不影响其余话题刷新；这些均为命令或参考值，不是实际关节反馈。

| 方向 | 话题 | 内容 |
| --- | --- | --- |
| 输入 | `/pico/controller/<side>/joy` | Joy：axes[0] trigger，axes[1] grip |
| 输入 | `/pico/hand/<side>/poses` | PoseArray：canonical 26 点，米，xyzw |
| 输入 | `/pico/hand/<side>/active` | Bool：追踪是否有效 |
| 输入 | `/teleop/hand_mode` | String：controller / skeleton |
| 输出 | `/dexhand_<side>/cmd` | Int32MultiArray：6 个 0–10000 编码值 |

输入坐标系为 `xrobot_right_handed`。输出顺序是
`finger11, finger12, finger21, finger31, finger41, finger51`。
输入 QoS 为 best-effort、depth 1；命令输出为 reliable、depth 1。

默认 50 Hz 发布、250 ms 输入超时、300 ms 模式切换插值。
没有所选模式的有效输入时停止发布，不自动回退到另一模式。
骨骼求解耗时计入输入超时，过期求解结果不作为新目标发布。

控制器默认预设第一轴保持 8000；`grasp_scale` 缩放控制器预设间的行程，
不意味着所有轴的编码值都同比缩小，也不影响骨骼模式。
停发命令不等于硬件停止或松手，板端驱动负责实际超时动作。
身体 `/start_teleop`、`/stop_teleop` 不控制手部启停。

## 来源

许可证、迁移版本和资源来源见 `LICENSE`、`third_party/ORIGIN.md`、
`third_party/README.md`。完整系统启动见
[`../docs/dexhand_integration_plan_zh.md`](../docs/dexhand_integration_plan_zh.md)。
