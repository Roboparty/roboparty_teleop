# PICO 运行与排查

本文件集中说明 PICO 设备和身体配置；公共控制、DJ06、发布与录制见 [README](../README.md)，
进程及恢复规则见 [ARCHITECTURE.md](ARCHITECTURE.md)，PN 参数见 [PN_MIGRATION.md](PN_MIGRATION.md)。

## 环境与入口

使用项目 uv Python 3.10 环境，安装与该 ABI 匹配的 XRobot SDK。PC Service 和 PICO
连接需提前准备；SDK 安装后在本项目环境中运行，不引用其他 conda 环境。

```bash
uv sync --locked --extra gmr --extra dexpilot
uv run --locked --no-sync python -I scripts/install_xrobot.py /path/to/sdk/directory
./scripts/run_pico_controller.sh
./scripts/run_pico_skeleton.sh
```

两条启动脚本分别选择 trigger/grip 手势和骨骼手。默认端口 8082，默认 callback，
也可显式配置 polling；callback API 缺失时直接报错。默认 ros.enabled=true，
会创建目标 publisher；--publish 只用于启动时自动打开 E，--dj06 和 --recording 也需显式选择。

脚本加载 ROS Humble 并使用项目 Python 3.10。手工执行 ROS 命令前使用 ros_humble，
ROS 入口不要加 -I；普通离线测试使用 -I 避免终端 PYTHONPATH 污染。
更新代码或 YAML 后必须重启进程。不要同时启动多个 PICO session 争用 SDK。

## 参数入口

| 文件 | 内容 |
| --- | --- |
| configs/teleop/pico.yaml、pico_skeleton.yaml | 输入模式、超时、过渡、显示、输出频率 |
| configs/processors/pico.yaml | PICO 身高、最低点预处理、MJCF 与 IK JSON |
| configs/robots/rp1.yaml | 28 关节布局、站姿、双手安装 |
| configs/hands/controller.yaml | open/grasp/pinch、deadzone、scale，可按左右覆盖 |
| configs/hands/rp_hand_dexpilot.yaml | PICO 骨骼手 alpha=0.10、求解预算与硬件映射 |
| configs/controls/dj06.yaml | 各输入模式共用的实体键与滑动映射 |

身体默认超时 200 ms、手部 250 ms；过渡为身体 2000 ms、手部 300 ms。
runtime.tick_hz=50，output_lease_ms=100；worker_poll_ms=2 只用于手部空闲轮询，
身体由输入通知唤醒。ROS 与主循环共享 50 Hz 节拍，决策后立即发布；
启用 ROS 时 runtime.tick_hz 必须与 ros.rate_hz 一致。

GMR 默认 actual_human_height=1.75 m、align_pelvis_xy_yaw=true、
height_strategy=bootstrap、height_bootstrap_frames=30。实际最低点目标以
processors/pico.yaml 的 min_link_height_m 为准。修改它影响人体进入 IK 前的整体 Z，
不能等同于所有机器人关节或根高度改变相同距离。

bootstrap 对身体 worker 消费的前 30 个新有效人体帧逐次更新偏移，然后固定最后一次值，
不取平均。A/X/E 不重新估计地面，generation 变化会重建校准器。
启动或重连时若双脚离地，可能错误地把空中最低点作为新地面。
per_frame 会持续最低点贴地；none 保留来源高度。上述规则只适用于 PICO，
PN 的高度由独立标定链路决定。

## 按键排查

PICO 右 A 跟随、左 X 复原，右 B 开始机器人录制、左 Y 停止并保存。
录制操作必须先带 --recording。终端 H 可重新打印当前完整按键表。

按键优先由 SDK 独立 getter 读取，缺少某个 getter 时才从 callback 提取该键；
同一个键只有一个边沿来源。首次读取已经按下的键不触发动作，需松开再按。
控制边沿先于身体数据校验处理，异常身体帧不会吞掉同快照按键。

- control-received：边沿已入队。没有此日志时检查 SDK、初始按住和 getter 状态。
- control：主循环已处理，日志包含命令结果及每路阻断原因。
- state：通道状态变化。requires-A 表示恢复锁存尚未解除；E off 只表示外部许可关闭。

logging.control_debug=true 会增加按下/松开日志。两次读取之间完成的短按能否捕获，
仍取决于 SDK 是否保留状态；软件测试不证明物理按键已经验收。

## SDK 新鲜度限制

当前旧版 XRobot callback 是全缓存快照，共享时间戳可能被头显更新，不能用来给单手续期。
适配优先使用每侧 timestamp_ns / get_left_controller_timestamp_ns /
get_right_controller_timestamp_ns；缺失时按该侧 pose、trigger/grip、按键变化推断更新，
并显示 legacy SDK: payload evidence only。

完全静止、数值不变的手柄可能被保守判过期。保留这个分支是因为已安装 SDK 确实缺少
独立元数据，不是为已淘汰的项目接口兼容。可靠在线状态仍需 SDK 元数据或现场实验。
源时间倒退、断流恢复会增加代次；没有暴露的标定事件无法自动识别，需重启。

## ROS 验证

身体使用 /tracking/current_reference 的 Float32MultiArray，35 项为 xyz+wxyz+28 关节；
左右手使用 /dexhand_left/cmd、/dexhand_right/cmd 的六项 Int32MultiArray。
当前 QoS 为 RELIABLE，身体 KEEP_LAST(21)，双手 KEEP_LAST(1)。Viser 诊断点从不进入命令。

```bash
ros_humble
.venv/bin/python scripts/check_ros.py
```

该脚本使用 localhost、隔离 domain 和随机测试 topic。穿戴动作、设备按键以及真实机器人
接收和执行仍需独立验收。默认不带 --publish 的预览不会发送目标。
