# PN-Link 全身遥操作现场 SOP

操作顺序：**接电、接网线并检查网络 → 穿戴动捕 → 用外部工具启动采集并标定 → 启动电脑端并核对参考 → 机器人使能、复位 → 穿戴者摆好站姿 → 开始推理并跟随 → 停止推理并失能 → 退出电脑端**。

本文对应本仓库的 [teleop_ros2_pnlink_28dof.yaml](../configs/teleop_ros2_pnlink_28dof.yaml) 与机器人端 `rp1_deploy_new`。PN-Link SDK 已随仓库附带，不需要另外安装，来源和许可说明见 [ORIGIN.md](../roboparty_teleop/vendor/pnlink/ORIGIN.md)。

## 0. 使用前必读

PN-Link 流程与 [PICO 流程](pico_sop_zh.md)有以下重要差异：

| 项目 | PN-Link 的行为 |
| --- | --- |
| 开始跟随 | **收到有效数据后立即发布人体姿态，不需要按 A**，也没有站姿等待 |
| 首次接入 | **没有过渡**。机器人开始推理后，目标直接变为穿戴者当时的姿势 |
| 键盘 X | 只停止发布，不发送站姿。机器人约 1 秒收不到数据后，自行回到默认站姿 |
| 键盘 A | 按 X 或断流后，数据正常时按 A 恢复发布。**电脑端恢复时没有过渡** |
| 采集与标定 | 本程序没有启动采集或标定的按键，需要用外部工具完成 |
| 3D 预览 | 不可用。打开预览会报错或退出，保持 `visualization.enabled: false` |

> 本流程的软件行为已通过代码检查和合成数据回放确认，**尚未使用真实 PN-Link 设备和机器人验证**。首次实机测试必须使用吊架，由安全员守在急停旁，从小幅上肢动作开始。软件停止不能代替物理急停。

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

**本程序不能启动采集，也不能发起标定**，终端只响应 A 和 X。这一步需要用 PN-Link 厂家工具，或其他能够发送采集和标定命令的程序完成。

1. 用外部工具连接 PN-Link，启动动捕采集。
2. 发起标定，按工具提示的顺序完成动作。
3. 标定成功后，在工具中检查站姿、双脚朝向、抬臂和手指动作是否与真人一致。
4. **完全退出外部工具**，释放本机 UDP 端口 `8002`。

外部工具退出后，设备是否继续发送数据并保留标定结果，取决于设备和工具，需要现场确认。如果第 4 节一直收不到首帧，优先检查这一项。

标定动作的要点如下，动作组合和顺序以工具提示为准：

| 动作 | 要点 |
| --- | --- |
| V-Pose | 双手在身前并拢，四指伸直并与地面平行，拇指与四指约呈 45° |
| B-Pose | 保持双手并拢，向上抬起到图示位置 |
| T-Pose | 双臂向两侧水平展开，掌心向下 |
| A-Pose | 双臂自然下垂，双脚平行、与肩同宽，脚尖朝前 |
| P-Pose | 双手做 OK 手势，拇指和食指轻触，不要用力挤压 |
| F-Pose | 向前走 2 至 3 步，转身回到起点，以 A-Pose 站稳 |

工具提示 VB Pose 时，准备和倒计时阶段保持 V-Pose，**采集开始后**再缓慢、连续地过渡到 B-Pose。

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

穿戴者自然站立，然后启动。使用现场配置时替换文件名：

```bash
.venv/bin/python -m roboparty_teleop --config configs/teleop_ros2_pnlink_28dof.yaml --run
```

收到有效数据后，程序立即向 `/tracking/current_reference` 发布 35 维参考：3 个位置、4 个四元数（wxyz）、28 个关节角。

在另一个终端用同样的方式加载环境，检查发布者，应当只有一个：

```bash
ros2 topic info /tracking/current_reference --verbose
```

检查频率，应当稳定。发布频率跟随动捕数据，标称约 100 Hz：

```bash
ros2 topic hz /tracking/current_reference
```

穿戴者保持站立，读取一帧：

```bash
ros2 topic echo --once /tracking/current_reference
```

逐项确认：

1. 第 3 个数（根部高度）接近机器人的站立高度，约 `0.78`。
2. 自然站立时，关节角没有异常的大数值。
3. 穿戴者缓慢抬臂、屈膝时，再次读取的数值随之变化；恢复站立后，数值也基本恢复。

数值跳变、高度明显不对或站立时关节角异常，都不要继续，先检查穿戴和标定。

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
4. **穿戴者摆出与机器人默认站姿一致的姿势，面向约定方向，保持静止并口头确认。**
5. 安全员按 **B** 开始推理。**从这一刻起机器人直接跟随穿戴者，没有过渡。**
6. 穿戴者继续静止数秒。机器人稳定后，先小幅活动上肢，再逐步增加动作。

X 和 B 都是切换键，不要连按。推理过程中按 X 或 A 也会暂停推理。

不要先开始推理再启动电脑端，否则数据一到，机器人会立即跟随，穿戴者和安全员难以控制时机。

## 6. 停止、断流与重新开始

| 情况 | 结果 |
| --- | --- |
| 电脑终端按 X | 停止发布；机器人约 1 秒后开始回默认站姿，过渡约 2 秒 |
| 动捕数据中断超过 200 ms | 电脑端停止发布，之后**不会自动恢复**；机器人同样回到默认站姿 |
| 机器人手柄按 B | 暂停推理，电机仍处于使能状态 |
| 发生危险 | 立即使用物理急停 |

按 X 前，先将焦点切回启动程序的终端。断流时终端会打印 `PICO Body stale; retarget producer paused, Supervisor remains active`，文字中虽然写着 PICO，但同样适用于 PN-Link。

按 X 或断流后，按以下步骤恢复跟随：

1. **等待机器人完全回到默认站姿。** `rp1_deploy_new` 只有在超过 1 秒没有收到数据后，才会用约 2 秒过渡到恢复后的目标。按 X 后立刻按 A，机器人会直接跳到穿戴者当前的姿势。
2. 断流时先排查原因，检查供电、网线和传感器指示灯。
3. 穿戴者摆出与机器人默认站姿一致的姿势，保持静止并口头确认。
4. 将焦点切回启动程序的终端，按一次 **A**。过渡期间保持静止，机器人稳定后再逐步增加动作。
5. 机器人没有恢复跟随时，**先按 X**，再用 `ros2 topic hz /tracking/current_reference` 和动捕设备状态排查，不要连续按 A。

**断流期间不要反复按 A。** 数据没有恢复时，连按两次 A 会保留恢复请求，数据一到机器人就会自动跟随。已经多按时，按 X 取消。

以下情况需要重启电脑端程序：重新标定、更换穿戴者、修改配置，或按上述步骤仍无法恢复。重启前，安全员必须先按机器人手柄 **B** 暂停推理，否则数据到达后机器人会自动恢复跟随。重启后从第 4 节开始，核对参考后再继续第 5 节第 4 步。

## 7. 可选：手套控制灵巧手

身体加双手使用 [teleop_modular_pnlink_body_hands.yaml](../configs/teleop_modular_pnlink_body_hands.yaml)。首次使用前安装 DexPilot 依赖，保留原有的可选依赖：

```bash
uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr --extra dexpilot
```

确认依赖可以导入：

```bash
.venv/bin/python -c "import pinocchio, nlopt; print('ok')"
```

出现 `_ARRAY_API not found` 等错误时，说明 Pinocchio 与当前 NumPy 不兼容，**修复前不能使用手套配置**。

终端还需要加载提供灵巧手消息的 ROS 2 工作空间，然后启动：

```bash
.venv/bin/python -m roboparty_teleop --config configs/teleop_modular_pnlink_body_hands.yaml --run
```

第 0 节列出的限制同样适用。双手目标默认发布到 `/dexhand_left/cmd` 和 `/dexhand_right/cmd`，而 `rp1_deploy_new` 的 `start_hand.sh` 订阅 `/hand_<CAN口>/cmd`。两者不一致时，在复制出的配置中修改 `channels.left_hand.output.topic` 和 `channels.right_hand.output.topic`，例如 `/hand_can0/cmd` 和 `/hand_can3/cmd`。左右手对应的 CAN 口以机器人实际接线为准。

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
| `XR source did not produce its first Body frame before timeout` | 60 秒内没有身体数据。检查设备是否已启动采集、外部工具退出后是否仍在发送，以及两端的地址和端口 |
| 能 ping 通，但没有动捕数据 | ping 只说明网络连通，检查主节点的工作模式、目标地址和采集状态 |
| 按 X 或断流后，再按 A 没有输出 | 先按 X 取消请求，确认终端有焦点、动捕数据已恢复，再按一次 A；仍无输出时按第 6 节重启 |
| `visualization capture requires backend.scaled_human_poses` | PN-Link 不支持预览，将 `visualization.enabled` 改回 `false` |
| 电脑端有数据，机器人不动 | 检查电机使能、推理状态、两端的 `ROS_DOMAIN_ID` 和机器人网络 |
| 肢体扭曲或上下漂移 | 停止跟随，检查传感器指示灯、接头和绑带，重新标定后重启程序 |
| 按 Ctrl+C 退出时出现 `publisher's context is invalid` | 发布过程中直接退出可能触发，确认程序已经结束即可；运行期间出现则需要排查 |
| `--check-sdk` 报告 XRoboToolkit 错误 | 该选项只检查 PICO 的 SDK，与 PN-Link 无关 |

当前 PN-Link 配置**不适用于 `rp1_deploy_wbc` 的 teleop 模式**：该模式要求启动时收到静止的站姿参考，而 PN-Link 配置只发布人体实时姿态。
