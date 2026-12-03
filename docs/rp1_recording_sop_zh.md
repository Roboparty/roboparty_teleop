# RP1 全身 + 双手遥操 + 录制 SOP

> 本页保留旧版 `unified_teleop` + 独立 `roboparty_capture` 的 PICO 流程。
> 当前 PICO + `rp_teleop` / WBC 流程请使用 [PICO 遥操与录制 SOP](../rp_teleop/docs/PICO_SOP_ZH.md)，包含头显连接、校准和 `run_pico_controller.sh --publish --recording` 启动步骤。
> 当前 PN-Link 动捕 + `rp1_deploy_wbc` 的启动命令、DJ06 操作与 EGO 录制请使用[PN-Link 遥操与录制 SOP](../rp_teleop/docs/PNLINK_SOP_ZH.md)，不要混用两套启动入口。

按顺序开 5 个终端：RP1 3 个，本机 2 个。命令按 Bash 写；统一 `ROS_DOMAIN_ID=0`。
板端地址 `robo@192.168.137.250`，板端 ROS **Jazzy**，本机 **Humble**。

启动前打开本机 XRoboToolkit PC Service，连接 PICO、开启 Full Body、连接左右手柄。
下面使用手柄控制双手；手节点启动会使能并回零。原有 mock 和重复的遥操进程先退出。

## 1. RP1：全身部署

```bash
ssh robo@192.168.137.250

source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
cd ~/rp1_deploy_new
./tools/start_rp1_motion_tracking_teleop.sh
```

不需要额外传 `rp1_deploy_new` 参数。脚本会构建并后台启动 `inference_session` 和 `joy_session`；重复执行会重启这两个会话。

```bash
screen -r inference_session
# Ctrl+A，再 D：脱离 screen，进程继续运行。
```

## 2. RP1：双手 ROS

```bash
ssh robo@192.168.137.250

source /opt/ros/jazzy/setup.bash
source /opt/roboparty/setup.bash
source ~/roboparty_dexhand_ros/install/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp

ip -brief link show can0
ip -brief link show can3

ros2 launch roboparty_dexhand_ros dual_dexhand.launch.py \
  left_interface:=can0 right_interface:=can3 node_id:=1 \
  velocity:=7000 home_on_start:=true
```

确认 CAN 为 UP，左右节点均输出 `hand detected and initialized: initialized (enable=True, home=True)`。

## 3. RP1：EGO + capture

```bash
ssh robo@192.168.137.250
source /opt/ros/jazzy/setup.bash
cd ~/roboparty_capture
source install/hardware/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp

ros2 launch capture_recorder ego_recording.launch.py \
  preset:=all output_dir:="$PWD/recordings/raw"
```

保持运行；这里只启动 EGO 和录制管理，按 PICO B 才开始录制。不要同时启动另一份 EGO 驱动。
`all` 录九路：EGO 双目图像与 IMU、`/joint_states`、`/imu`、`/action`、`/tracking/current_reference`、左右 `/dexhand_*/cmd`。

## 4. 本机：全身 teleop + B/Y 录制

```bash
source /opt/ros/humble/setup.bash
source /home/wsy/data/cwl/code/roboparty_capture/install/teleop_interfaces/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp

cd /home/wsy/data/cwl/code/roboparty_teleop
unset RP1_DEPLOY_CONFIG
./scripts/rp1_deploy/run_local_recording.sh
```

这里 source 本机独立构建的 `teleop_interfaces` 环境，供 teleop 加载 `StartRecording`、`StopRecording` 和 `RecordingStatus` 接口；不会启动节点。实际录制服务运行在第 3 步的 RP1 上。不要复制板端 ARM64 install 来用。

`run_local_recording.sh` 和 `run_local_full.sh` 现在也会在启用录制且当前环境没有可用接口时，
自动加载同级 `roboparty_capture/install/teleop_interfaces/setup.bash`，因此同级安装可省略手动 source。
其他位置可用 `CAPTURE_SETUP=/absolute/path/to/setup.bash` 指定。

本机环境已构建。如需重新构建，在新终端执行以下命令，仅构建 `capture_recorder` 包，不构建 EGO 驱动；该包同时安装录制脚本与 launch 文件，但 source 不会运行它们：

```bash
cd /home/wsy/data/cwl/code/roboparty_capture
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 bash --noprofile --norc -c '
  source /opt/ros/humble/setup.bash &&
  colcon --log-base log/teleop_interfaces build \
    --paths src/capture_recorder \
    --build-base build/teleop_interfaces \
    --install-base install/teleop_interfaces \
    --cmake-args -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3
'
```

网页：[http://localhost:8080](http://localhost:8080)。等录制面板显示“空闲”。任务名称在 `configs/rp1_deploy/teleop_ros2_28dof_recording.yaml` 的 `recording.task` 修改。

## 5. 本机：双手 teleop

新终端，不激活全身 GMR 的 Python 环境：

```bash
source /opt/ros/humble/setup.bash
source /home/wsy/data/cwl/roboparty_ws/install/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp

ros2 launch roboparty_dexhand_teleop dual_dexhand_teleop.launch.py \
  input_mode:=controller grasp_scale:=0.7
```

该节点复用全身 teleop 发布的 `/pico/controller/*/joy`。不要另启 `run_pico_topics.sh` 或其他 PICO SDK 进程。
沿用旧 SOP 的小行程参数，确认后可在加载相同 ROS 环境的终端调整：

```bash
ros2 param set /dexhand_teleop_left grasp_scale 0.6
ros2 param set /dexhand_teleop_right grasp_scale 0.6
```

## 6. 检查与操作

在 RP1 另开检查终端：

```bash
ssh robo@192.168.137.250
source /opt/ros/jazzy/setup.bash
source ~/roboparty_capture/install/hardware/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp

ros2 topic echo --once /recording/status
ros2 topic hz /tracking/current_reference
# Ctrl+C 结束单项检查，再检查左右手命令。
ros2 topic hz /dexhand_left/cmd
ros2 topic hz /dexhand_right/cmd
```

参考应接近 50 Hz；双手命令仅在输入保持新鲜时以约 50 Hz 发布。当前 Joy 按值变化发布，手部桥接 250 ms 无新输入即停发，不能把静止时无命令直接判断为录制丢包。板端能看到参考、双手命令且本机录制面板已连接后，再进入实机操作。

| 设备           | 按键           | 作用                                            |
| -------------- | -------------- | ----------------------------------------------- |
| 机器人游戏手柄 | X / A / B | 使能切换 / 复位 / 推理启停 |
| PICO           | 右 A / 左 X    | 开始全身遥操 / 过渡回站姿                       |
| PICO           | 右 B / 左 Y    | 开始录制 / 停止并保存                           |

机器人游戏手柄与 PICO 是两套控制，勿混淆。部署启动后推理仍需按原实机流程使能、复位、启动；PICO A 不负责使能电机。当前已核对的策略为 `tracking_live_reference=true`、`has_motion_policy=false`，无需按 LB 切换动作参考。
双手桥接独立响应手柄，PICO A/X 不控制双手启停。

一段采集：PICO **A 开始遥操 → 等过渡结束并站稳 → B 开始录制 → 确认“录制中” → 执行任务 → Y 停止并保存 → X 回站姿（不必等保存结果）→ 等“已保存”**。
先跟随再开录，录制不含站姿静止和跟随过渡；停录不会停止遥操，Y 之后应立即按 X，段尾因此是任务结束时的姿态，而不是站姿。
开录无响应或结果未知时，机器人已在跟随：让穿戴者保持站稳，先确认录制状态；需要放弃本段时按 X 回站姿。
板端文件：`/home/robo/roboparty_capture/recordings/raw/<session>/`。检查网页是否提示缺失话题；`saved` 不等于九路均有数据。

## 7. 结束

1. PICO Y 停录，X 回站姿，等网页“已保存”。
2. 停止本机双手 teleop（终端 5，Ctrl+C）。
3. 按原实机流程支撑机器人、停止推理并失能，再退出本机全身 teleop（终端 4）。
4. RP1 的 capture、双手 ROS 各 Ctrl+C；最后关闭部署后台会话：

```bash
# RP1 执行；关闭 SSH 或启动脚本退出不会自动停止这些会话。
screen -S inference_session -X quit
screen -S joy_session -X quit
```

路径、launch 参数及录制接口已按两端文件核对。2026-09-22 本机 mock 与 Jazzy/Humble 跨机 B/Y 录制均已验证，板端两段 saved MCAP 可完整读取；两段均为左手命令 2 条、右手 0 条，九路完整性尚未通过。跟随卡顿原因仍待定位。

两段样本已复制到本仓库 `recordings/raw/`，整个 `recordings/` 由 Git 忽略；`recordings/SHA256SUMS` 保存与板端核对一致的文件校验值。后续 ROS 转 LeRobot 可使用这些原始样本，需保留双手数据缺失标记。
参考原 SOP：[全身与手柄](../../roboparty_ws/src/roboparty_dexhand_teleop/docs/FULL_BODY_CONTROLLER_SOP.md)、[双手遥操](../../roboparty_ws/src/roboparty_dexhand_teleop/docs/HAND_TELEOP_SOP.md)。
