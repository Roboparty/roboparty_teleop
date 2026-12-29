# PN-Link 全身遥操作现场 SOP

操作顺序：**接电、接网线并检查网络 → 穿戴动捕 → 启动电脑端，自动开始采集 → 按 C 标定 → 核对参考 → 机器人使能、复位 → 开始推理，机器人保持站姿 → 穿戴者摆好站姿 → 按 A 跟随 → 按 X 回站姿 → 停止推理并失能 → 退出电脑端**。

本文对应本仓库的 [teleop_ros2_pnlink_28dof.yaml](../configs/teleop_ros2_pnlink_28dof.yaml) 与机器人端 `rp1_deploy_new`。PN-Link SDK 已随仓库附带，不需要另外安装，来源和许可说明见 [ORIGIN.md](../roboparty_teleop/vendor/pnlink/ORIGIN.md)。

## 0. 使用前必读

PN-Link 流程与 [PICO 流程](pico_sop_zh.md)有以下重要差异：

| 项目 | PN-Link 的行为 |
| --- | --- |
| 启动后 | 电脑端立即以 50 Hz 持续发布默认站姿，**按 A 之前不会跟随** |
| 键盘 A | 从当前参考用约 2 秒平滑过渡到穿戴者姿势，然后跟随 |
| 键盘 X | 从当前参考用约 2 秒平滑过渡回默认站姿，并**继续发布站姿** |
| 动捕断流 | 超过 200 ms 后同样平滑退回站姿，数据恢复后需要重新按 A |
| 按键来源 | 没有手柄，只能用启动程序的终端按 A / X，或调用 `/start_teleop`、`/stop_teleop` 服务 |
| 采集与标定 | 启动后自动开始采集；终端按 N 开始、F 停止、C 标定、R 恢复手部姿态 |
| 3D 预览 | 不可用。打开预览会报错或退出，保持 `visualization.enabled: false` |

> 本流程的软件行为已通过自动测试和合成数据回放确认，**尚未使用真实 PN-Link 设备和机器人验证**。首次实机测试必须使用吊架，由安全员守在急停旁，从小幅上肢动作开始。软件停止不能代替物理急停。

## 1. 接线并检查网络

1. 将 PN-Link 主节点接到充电宝，确认已供电。
2. 用网线连接主节点与电脑。
3. 核对地址，默认配置如下：

| 项目 | 默认值 | 配置字段 |
| --- | --- | --- |
| 电脑接收地址 | `10.42.0.101:8002` | `input.pnlink.local_ip`、`local_port` |
| PN-Link 主节点 | `10.42.0.202:8080` | `input.pnlink.server_ip`、`server_port` |

查看电脑的网卡地址：

```bash
ip -br -4 address
```

连接 PN-Link 的有线网卡必须拥有 `10.42.0.101`。没有时，在系统网络设置中将该网卡的 IPv4 设为手动，地址 `10.42.0.101`，掩码 `255.255.255.0`。也可以临时添加，重启后失效：

```bash
sudo ip addr add 10.42.0.101/24 dev <网卡名>
```

然后检查连通：

```bash
ping -c 4 10.42.0.202
```

也可以用浏览器打开 [http://10.42.0.202/](http://10.42.0.202/)，确认配置页面能够显示。**网络连通后再开始穿戴。**

现场网段不同时，复制一份配置再修改，不要直接改动默认文件：

```bash
cp configs/teleop_ros2_pnlink_28dof.yaml configs/teleop_pnlink_site.yaml
```

## 2. 穿戴动捕

先取下手表、手镯等硬质饰物，辨认各装置的左右标识，再按以下顺序穿戴：

1. **上衣**：整理肩部和背部，固定主节点，理顺线缆。
2. **腰部**：收紧腰带，接好上下半身的连接线。
3. **左右手臂**：固定上臂和前臂绑带，抬臂时不滑动。
4. **左右大腿**：检查左右位置和传感器朝向。
5. **左右小腿**：固定绑带，线缆不缠绕、不牵拉。
6. **左右脚**：踩地和抬脚时不松动。
7. **头戴**：核对朝向并调整松紧，转头时不晃动。
8. **手套**：接到对应袖口并锁紧，整理手指和腕带。只使用全身配置时，手套数据不会用于控制。

穿好后轻抬双臂、屈伸双腿，检查绑带和接头，并确认**每个传感器的指示灯都亮**。不亮时先检查该处及相连线缆的接头。

## 3. 启动采集并标定

采集和标定都在本程序的终端完成，不需要外部工具。**此时机器人不要开始推理。** 先退出其他占用 UDP 端口 `8002` 的 PN-Link 程序，再按第 4 节的命令加载环境并启动电脑端，程序会自动开始采集。

| 按键 | 作用 |
| --- | --- |
| N | 开始或恢复采集，启动时已自动执行一次 |
| F | 停止采集，之后只有按 N 才会恢复 |
| C | 标定：先回站姿，再倒计时 10 秒，然后开始标定 |
| R | 恢复手部初始姿态 |

F、C、R 被接受后，机器人参考都会先回到站姿，完成后需要重新按 **A** 才会跟随。

标定步骤：

1. 等终端显示 `capture started`，或已经收到动捕数据。
2. 按 **C**。参考用约 2 秒回到站姿，随后终端显示 `calibration starts in 10s` 并倒计时，穿戴者利用这段时间站到位。
3. 倒计时结束后，按终端提示的动作名称和进度依次完成动作。
4. 显示 `calibration complete` 表示标定成功。显示 `failed` 时，按提示调整后重新按 **C**。

标定期间按 **A** 会被忽略，标定结束后也不会自动跟随。命令连续 120 秒没有收到设备回复时，程序会放弃该命令并继续发送站姿，可以重新按键。

自动采集和倒计时时长由配置中的 `input.pnlink.auto_start_capture`、`input.pnlink.calibration_delay_s` 设置。

标定动作的要点如下，动作组合和顺序以终端提示为准：

| 动作 | 要点 |
| --- | --- |
| V-Pose | 双手在身前并拢，四指伸直并与地面平行，拇指与四指约呈 45° |
| B-Pose | 保持双手并拢，向上抬起到图示位置 |
| T-Pose | 双臂向两侧水平展开，掌心向下 |
| A-Pose | 双臂自然下垂，双脚平行、与肩同宽，脚尖朝前 |
| P-Pose | 双手做 OK 手势，拇指和食指轻触，不要用力挤压 |
| F-Pose | 向前走 2 至 3 步，转身回到起点，以 A-Pose 站稳 |

终端提示 VB Pose 时，准备和倒计时阶段保持 V-Pose，**采集开始后**再缓慢、连续地过渡到 B-Pose。

| V-Pose | B-Pose |
| --- | --- |
| ![V-Pose](assets/pnlink_sop/v_pose.webp) | ![B-Pose](assets/pnlink_sop/b_pose.webp) |

| T-Pose | A-Pose |
| --- | --- |
| ![T-Pose](assets/pnlink_sop/t_pose.webp) | ![A-Pose](assets/pnlink_sop/a_pose.webp) |

传感器移位或重新穿戴后，需要重新标定。

**设备标定与 `PN_CALIBRATION` 不是一回事。** `PN_CALIBRATION` 指向人体骨骼到 RP1 的映射文件，默认使用 `assets/pn/pn_axis_to_rp1_28dof_current.json`。有穿戴者专用的映射文件时，在启动前设置：

```bash
export PN_CALIBRATION=/path/to/calibration.json
```

## 4. 启动电脑端并核对参考

**此时机器人不要开始推理。** 本流程没有 3D 预览，需要先核对话题数据。

在仓库根目录打开 Bash 终端，加载环境：

```bash
project_root="$PWD"; source scripts/lib/source_ros.sh; export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
```

穿戴者自然站立，然后启动（第 3 节已经启动时不要重复启动）。使用现场配置时替换文件名：

```bash
.venv/bin/python -m roboparty_teleop --config configs/teleop_ros2_pnlink_28dof.yaml --run
```

程序启动后立即向 `/tracking/current_reference` 持续发布默认站姿，格式为 35 维参考：3 个位置、4 个四元数（wxyz）、28 个关节角。

在另一个终端用同样的方式加载环境，检查发布者，应当只有一个：

```bash
ros2 topic info /tracking/current_reference --verbose
```

检查频率，应当稳定在约 50 Hz：

```bash
ros2 topic hz /tracking/current_reference
```

先读取一帧站姿，第 3 个数应为 `0.78`：

```bash
ros2 topic echo --once /tracking/current_reference
```

穿戴者保持站立，将焦点切回启动程序的终端，按 **A**，等待约 2 秒过渡完成，再读取一帧并逐项确认：

1. 第 3 个数（根部高度）接近机器人的站立高度，约 `0.78`。
2. 自然站立时，关节角没有异常的大数值。
3. 穿戴者缓慢抬臂、屈膝时，再次读取的数值随之变化；恢复站立后，数值也基本恢复。

数值跳变、高度明显不对或站立时关节角异常，都不要继续，先检查穿戴和标定。

**核对完成后按 X，等待约 2 秒，确认参考回到站姿后再启动机器人端。**

## 5. 启动机器人端并开始跟随

通过 SSH 登录机器人，按实际部署替换用户名、地址和目录：

```bash
ssh <用户名>@<机器人IP>
```

```bash
cd ~/rp1_deploy_new && export ROS_DOMAIN_ID=0 && ./tools/start_rp1_motion_tracking_teleop.sh
```

用 `screen -r inference_session` 查看日志，按 Ctrl+A 再按 D 返回。随后安全员使用**机器人手柄**操作：

1. 确认机器人已吊挂或支撑，急停可用。
2. 按 **X** 使能电机。
3. 按 **A** 复位关节，等待动作完成。
4. 确认电脑端已按 **X** 回到站姿，安全员按 **B** 开始推理。机器人应保持默认站姿，此时不跟随穿戴者。
5. **穿戴者摆出与机器人默认站姿一致的姿势，面向约定方向，保持静止并口头确认。**
6. 在电脑终端按 **A**。约 2 秒过渡期间穿戴者保持静止，机器人稳定后，先小幅活动上肢，再逐步增加动作。

X 和 B 都是切换键，不要连按。推理过程中按 X 或 A 也会暂停推理。

开始推理前，电脑端必须处于站姿。如果此前按过 A 而没有按 X，机器人一开始推理就会跟随穿戴者。

## 6. 停止、断流与重新开始

| 情况 | 结果 |
| --- | --- |
| 电脑终端按 X | 立即开始用约 2 秒平滑回到默认站姿，之后持续发布站姿 |
| 过渡途中改按 X 或 A | 从当前中间姿态开始约 2 秒的反向过渡，目标位置不会跳变 |
| 动捕数据中断超过 200 ms | 电脑端用约 2 秒平滑退回站姿，之后**不会自动恢复跟随** |
| 电脑端程序退出或网络中断 | 参考停止；机器人约 1 秒后自行过渡到默认站姿 |
| 机器人手柄按 B | 暂停推理，电机仍处于使能状态 |
| 发生危险 | 立即使用物理急停 |

按 X 前，先将焦点切回启动程序的终端。断流时终端会打印 `Input stale; waiting for new data`，数据恢复后提示 `data is back, press A to resume`。

按 X 或断流后，按以下步骤恢复跟随：

1. **等待机器人完全回到默认站姿。** 过渡途中按 A 也不会跳变，但会立即转向穿戴者当前的姿势，仍建议等待站稳。
2. 断流时先排查原因，检查供电、网线和传感器指示灯。
3. 穿戴者摆出与机器人默认站姿一致的姿势，保持静止并口头确认。
4. 将焦点切回启动程序的终端，按一次 **A**。过渡期间保持静止，机器人稳定后再逐步增加动作。
5. 机器人没有恢复跟随时，先看终端的 `A ignored` 提示，再检查终端焦点和动捕设备状态，不要连续按 A。站姿期间话题频率也约为 50 Hz，**不能用频率判断动捕数据是否正常**。

**断流期间按 A 会被忽略，请求不会保留。** 终端显示 `A ignored` 和原因，数据恢复后需要重新按 A。启动后尚未收到数据、按 F 停止采集后，以及 F、C、R 执行期间，按 A 同样会被忽略。

以下情况需要重启电脑端程序：更换 `PN_CALIBRATION` 映射文件、修改配置，或按上述步骤仍无法恢复。重新标定不需要重启，但要先由安全员暂停推理，再按 **C**，并重新核对参考。重启前，安全员先按机器人手柄 **B** 暂停推理。重启后电脑端从站姿开始，不会自动跟随，从第 4 节开始，核对参考后再继续第 5 节第 4 步。

## 7. 可选：手套控制灵巧手

身体加双手使用 [teleop_modular_pnlink_body_hands.yaml](../configs/teleop_modular_pnlink_body_hands.yaml)。首次使用前安装 DexPilot 依赖，保留原有的可选依赖：

```bash
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr --extra dexpilot
```

确认依赖可以导入：

```bash
.venv/bin/python -c "import pinocchio, nlopt; print('ok')"
```

如果电脑安装了 ROS 版 Pinocchio，已加载 ROS 2 的终端会先找到它。它与当前 NumPy 不兼容，上面的命令会报 `_ARRAY_API not found`。请在没有加载 ROS 2 的新终端中检查。程序启动手部求解进程时会自动去掉 ROS 路径，因此实际运行时可以照常加载 ROS 2。新终端中仍然报错时，**修复前不能使用手套配置**。

终端还需要加载提供灵巧手消息的 ROS 2 工作空间，然后启动：

```bash
.venv/bin/python -m roboparty_teleop --config configs/teleop_modular_pnlink_body_hands.yaml --run
```

第 0 节列出的行为同样适用于身体。双手的行为如下：

- **程序启动后双手就会张开，不需要按 A。** 启动前确认手中没有物体，手指附近没有人。
- 按 A 后，双手用 0.3 秒过渡到当前手势，不等待身体的 2 秒过渡。
- **按 X 后双手在 0.3 秒内张开，手中的物体会掉落。** 按 F、C、R 也会先停止跟随，因此双手同样张开。需要停止后继续握住时，在配置中设置 `deploy.hand_stop: hold`。此时启动后双手也不会自动张开。
- 某只手套的数据无效，或 300 ms 没有更新时，只有这只手停止并保持当前姿势，身体和另一只手继续跟随。终端显示 `press A to resume` 后重新按 A，只恢复停下的手；按 X 则张开双手。
- 只有身体数据中断时，身体回到站姿，双手仍继续跟随。

双手目标默认发布到 `/dexhand_left/cmd` 和 `/dexhand_right/cmd`，而 `rp1_deploy_new` 的 `start_hand.sh` 订阅 `/hand_<CAN口>/cmd`。两者不一致时，在复制出的配置中修改 `channels.left_hand.output.topic` 和 `channels.right_hand.output.topic`，例如 `/hand_can0/cmd` 和 `/hand_can3/cmd`。左右手对应的 CAN 口以机器人实际接线为准。

## 8. 正常退出

1. 穿戴者回到自然站姿并保持静止。
2. 在电脑终端按 **X**，等待机器人回到默认站姿。
3. 安全员支撑好机器人，按机器人手柄 **B** 暂停推理，确认日志显示 `Inference paused`。
4. 按机器人手柄 **X** 失能电机。
5. 在电脑终端按 Ctrl+C，再关闭动捕设备并脱下装备。

## 9. 常见问题

| 现象 | 处理 |
| --- | --- |
| `this PC does not own 10.42.0.101` | 有线网卡没有该地址，按第 1 节设置，或在现场配置中修改 `local_ip` |
| `the UDP port is already in use` | 退出占用 8002 端口的外部工具或重复启动的程序 |
| `press N and wait for capture before C or R` | 采集还没有开始，按 N，等待 `capture started` 后再按 C 或 R |
| `command N failed` 或 `got no reply` | 检查主节点供电、网线和两端地址，然后重新按 N |
| `XR source did not produce its first frame before timeout` | 60 秒内没有身体数据。检查终端是否显示 `capture started`，以及设备供电、两端的地址和端口 |
| 能 ping 通，但没有动捕数据 | ping 只说明网络连通，检查主节点的工作模式、目标地址和采集状态 |
| 按 A 后一直保持站姿，不跟随 | 看终端的 `A ignored` 提示，确认终端有焦点、采集正在运行、动捕数据已恢复，再按一次 A；仍不跟随时按第 6 节重启 |
| `visualization capture requires backend.scaled_human_poses` | PN-Link 不支持预览，将 `visualization.enabled` 改回 `false` |
| 电脑端有数据，机器人不动 | 检查电机使能、推理状态、两端的 `ROS_DOMAIN_ID` 和机器人网络 |
| 肢体扭曲或上下漂移 | 停止跟随，检查传感器指示灯、接头和绑带，再按 C 重新标定 |
| 按 Ctrl+C 退出时出现 `publisher's context is invalid` | 发布过程中直接退出可能触发，确认程序已经结束即可；运行期间出现则需要排查 |
| `--check-sdk` 报告 XRoboToolkit 错误 | 该选项只检查 PICO 的 SDK，与 PN-Link 无关 |

当前不要将 PN-Link 配置用于 `rp1_deploy_wbc` 的 teleop 模式：该模式要求启动时收到静止的站姿参考，PN-Link 配置现在会在启动时发布站姿，但两者的配合**尚未验证**。
