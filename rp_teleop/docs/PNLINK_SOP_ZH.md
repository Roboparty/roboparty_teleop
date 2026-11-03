# PN-Link 动捕遥操与录制 SOP

操作顺序：**机器人上电准备（使用 EGO 时先拔 USB，启动完成后再插回）→ 连接充电宝和网线 → 检查网络连通 → 穿戴动捕 → 连接 DJ06 → 启动机器人板端和电脑端程序 → C 标定 → 右滑开录 → A 跟随 → X 复原 → 左滑保存 → 下载与回放检查**。

本文适用于已完成环境安装的现场操作。启动命令在 `roboparty_teleop/rp_teleop/` 目录执行。

本文包含 PN-Link 全身与双手遥操、WBC 板端 EGO 与机器人数据录制。电脑端为 Ubuntu 22.04 / ROS 2 Humble，板端为 ROS 2 Jazzy，两端统一 `ROS_DOMAIN_ID=0`。
文中的 A/X/C 为电脑键盘操作；DJ06 实体 A 对应跟随，实体 B 短按对应 X 复原。板端游戏手柄是另一套控制。

**当前实机上电注意事项：机器人连接着 EGO 相机上电启动时，会出现 USB Hub 掉线。需要使用 EGO 时，先拔掉 EGO 的 USB，再给机器人上电；等机器人启动完成后，再插回 EGO 的 USB。随后再启动带 `--ego` 的采集程序，具体顺序见第 4.1 节。**

## 1. 穿戴前：接电、接网线并检查连通

1. **连接充电宝。** 将 PN-Link 主节点接到充电宝，确认充电宝有电且主节点已供电。
2. **网线连接电脑。** 用网线连接 PN-Link 主节点与电脑，确认两端插牢。
3. **检查网络。** 电脑与主节点应处于同一网段。按下表核对配置，再用 ping 或浏览器确认主节点可以访问。

当前项目默认配置如下：

| 项目 | 默认配置 |
| --- | --- |
| 电脑接收地址 | `10.42.0.101:8002` |
| PN-Link 主节点地址 | `10.42.0.202:8080` |
| 主节点工作模式 | Mocap／采集人体姿态 |

在终端执行：

```bash
ping -c 4 10.42.0.202
```

收到主节点回复即表示 ping 通。也可以在浏览器打开 [http://10.42.0.202/](http://10.42.0.202/)，确认配置页面能够正常显示。

**确认 ping 通或网页可访问后，再开始穿戴。** 若两种方式都不通，先检查充电宝供电、网线和电脑有线网卡 IP。设备更换或网络不同，核对 [pnlink.yaml](../configs/teleop/pnlink.yaml) 与主节点配置。

## 2. 穿戴 PN-Link 动捕

取下手表、手镯等硬质饰物，辨认装置和接口的左右标识。按以下顺序穿戴：

1. **穿上衣。** 套好动捕上衣，整理肩部和背部，确认主节点固定、线缆顺畅。
2. **绑腰。** 调整腰部位置并收紧腰带，固定腰部装置；确认上下半身连接线接好。
3. **绑左右手臂。** 依次固定左、右手臂的上臂和前臂绑带，确保传感器贴合，抬臂时不滑动。
4. **绑左右大腿。** 依次固定左、右大腿绑带，检查左右位置和传感器朝向。
5. **绑左右小腿。** 一条腿一条腿地整理、固定小腿绑带，确保线缆不缠绕、不牵拉。
6. **固定脚部。** 整理并固定左右脚部装置，确认踩地、抬脚时不会松动。
7. **佩戴头戴。** 按实物标识确认头部传感器的朝向和佩戴位置，戴好头带并调整松紧，接好连接线。轻轻转头，确认头戴不会晃动或滑移。
8. **最后戴手套。** 左右手套分别接到对应袖口接口，确认插头到位并锁紧。戴好后整理每根手指，收紧腕带，避免手套滑移。

穿戴完成后，轻抬双臂、屈伸双腿、张合双手，检查绑带、接头和线缆。发现移位、松脱或牵拉时先调整，再进行标定。

检查动捕服各传感器是否亮灯。发现不亮的传感器时，先检查该处及相连线缆的接头是否松动，确认连接到位、亮灯恢复后再标定。

传感器位置和朝向以套装原有安装位、实物标识为准。重新调整传感器或穿戴位置后，需要重新标定。

## 3. 连接 DJ06 蓝牙

1. 打开 DJ06。首次连接时，按设备自身说明进入蓝牙配对状态。
2. 在 Ubuntu 的“设置 → 蓝牙”中打开蓝牙，选择对应 DJ06，完成配对并连接。已配对的设备直接连接即可。
3. 确认系统显示设备已连接，再启动遥操程序。
4. 核对 [dj06.yaml](../configs/controls/dj06.yaml) 中的 `address`。当前设备地址是 `68:89:75:D6:69:CA`，更换 DJ06 时填写新设备的实际地址。

程序通过 Linux 输入设备读取 DJ06，当前用户需要有对应 `/dev/input/event*` 的读取权限。蓝牙连接或重连后，需重启遥操程序以重新识别设备。

## 4. 启动遥操程序

### 4.1 机器人板端

`rp1_deploy_wbc` 是部署在机器人板子上的项目，本机源码在 `/home/wsy/data/cwl/code/rp1_deploy_wbc`。
以下命令通过 SSH 在**机器人板子**上执行；板端地址与目录按当前部署填写，现场不同则替换。
使用 EGO 相机时，按以下顺序准备：

1. **机器人上电前，先拔掉 EGO 相机的 USB。** 当前连接 EGO 上电启动会出现 USB Hub 掉线。
2. **给机器人上电，等待板端系统启动完成。** 此时保持 EGO 的 USB 拔出。
3. **启动完成后，再插回 EGO 的 USB。** 这里的“启动完成”指机器人上电及板端系统启动完成，不是先启动 EGO 采集程序。
4. **再执行下面的板端启动命令。** 带 `--ego` 的采集程序应在相机 USB 插回后启动。

检查磁盘空间，准备好机器人支撑、急停与动作空间，再继续。

```bash
ssh robo@192.168.137.250
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
df -h .
./tools/start_rp1_teleop.sh --capture --ego
```

`--capture` 启动录制服务，`--ego` 同时打开 EGO；**启动服务不会立即开始录制**。
只录机器人数据时省略 `--ego`；完全不录制时省略 `--capture --ego`。
双手驱动默认开启，左手 `can0`、右手 `can3`，两只手 node ID 均为 1。

首次部署缺少采集依赖时，先在板端仓库运行 `./tools/setup_capture.sh`；采集代码更新后运行 `./tools/build_capture.sh`。
日常组合入口会构建并重启身体、手柄与双手，不会构建 capture。
默认实时隔离模式可能要求在 inference 会话中输入 sudo 密码，按终端提示完成，不要用 sudo 启动整个脚本。

确认以下四个后台会话均已启动：

| screen 会话 | 内容 |
| --- | --- |
| `inference_session` | 身体驱动与 WBC 推理 |
| `joy_session` | 板端游戏手柄 |
| `dexhand_session` | 双手驱动与手柄映射 |
| `capture_session` | EGO 与机器人数据采集、录制服务 |

```bash
screen -ls
screen -r capture_session
# Ctrl+A，再 D：脱离会话，后台继续运行。
```

其他会话用相同方式查看；组合入口日志在板端 `log/teleop/<会话名>.log`。
已有 `capture_session` 或 `/recorder` 时，带 `--capture` 的启动会拒绝重复运行。启动失败后先检查日志，已启动组件可能仍在运行。
若 WBC 已正常运行、只需补开采集，在相同板端 ROS 环境的新终端执行 `./tools/start_capture.sh --ego` 并保持前台运行，无需重启 WBC。
同一 EGO 只运行一份采集程序。

接着使用**机器人板端手柄**，依次操作：

1. **按 X 使能电机。** 从失能切换到使能时，左右灵巧手会同时执行回零，等待双手回零完成。
2. **测试左右灵巧手。** 按方向键左，观察左手测试动作；等动作结束后再按方向键右，观察右手测试动作。确认两只手的拇指侧摆、拇指屈伸和四指运动都正常，再继续复位身体与启动推理。
3. **按 A 复位机器人电机。** 等待复位完成。
4. **按 B 开始推理。** 确认机器人状态正常，再继续电脑端遥操。

| 板端手柄按键 | 功能 |
| --- | --- |
| X | 切换电机使能／失能；本流程用于从失能进入使能 |
| A | 复位机器人电机 |
| B | 切换开始／停止推理；本流程用于开始推理 |
| 方向键左／右 | 左手／右手 wave 测试 |
| 方向键上／下 | 左手／右手单独回零 |

某只手无响应或动作异常时，等测试动作结束，按方向键上（左手）或下（右手）让对应手重新回零。等待完成后，再按左／右键重测；仍异常时检查灵巧手供电、CAN 接线及驱动日志，暂不进入遥操跟随。

**这里的 X、A、B 和方向键均指机器人板端手柄。** 后文电脑终端及 DJ06 的 A 跟随、X 复原是另一套操作，功能不同。

### 4.2 电脑端

**启动前先核对 DDS 配置中的 IP，必须与电脑连接机器人网口的实际 IPv4 地址一致。**

在电脑终端执行 `ip -br -4 address`，找到连接机器人的网口及其 IP，然后打开 [fastdds_robot_link.xml](../configs/ros/fastdds_robot_link.xml)，检查：

```xml
<interfaceWhiteList>
  <address>192.168.137.10</address>
</interfaceWhiteList>
```

这里填写的是**电脑端机器人网口的 IP**。当前为 `192.168.137.10`；如果该网口实际配置为 `192.168.137.20`，就把 `<address>` 改成 `192.168.137.20`，不带 `/24`。不要填写机器人板子的 `192.168.137.250`，也不要填写动捕网口的 `10.42.0.101`。地址不匹配时，DDS 无法通过预期网口通信。

确认机器人周围留有动作空间，再在**连接 PN-Link 的电脑终端**中执行：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
ros_humble
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_DOMAIN_ID=0
export ROS_LOCALHOST_ONLY=0
export FASTRTPS_DEFAULT_PROFILES_FILE="$PWD/configs/ros/fastdds_robot_link.xml"
export CAPTURE_SETUP=/home/wsy/data/cwl/code/roboparty_capture/install/teleop_interfaces/setup.bash
./scripts/run_pnlink.sh --dj06 --publish --recording
```

`FASTRTPS_DEFAULT_PROFILES_FILE` 指定 Fast DDS 启动时读取的配置文件，`$PWD` 是当前目录，因此先进入 `rp_teleop` 再执行。此命令只选择配置文件，不会自动修改电脑 IP 或 XML 内的地址。

电脑同时连接机器人和动捕时，上述配置将 ROS 网络通信限定到 XML 中指定的电脑网口地址。机器人接 PCIe 网口或 USB 网口均可；PN-Link 网口使用 `10.42.0.101`。`ROS_DOMAIN_ID` 必须与板端一致，当前使用 `0`。

这份 XML 只供电脑端使用。换网口或修改 IP、DDS 配置后，重新启动电脑端遥操程序。其他终端运行 ROS 检查命令时，也需设置相同环境；若 CLI 仍显示旧信息，在该终端执行 `ros2 daemon stop` 后重试。

`ros_humble` 退出默认 uv/conda 环境并加载系统 ROS；启动脚本再使用项目自己的 uv / Python 3.10 环境。
`--dj06` 启用 DJ06；`--publish` 在启动时打开发布许可并发送站姿目标；`--recording` 启用远端录制控制，右滑才开始录制。
程序启动后默认开始 PN 动捕采集，按 A 后才进入跟随。PN 动捕采集与板端数据录制是两个独立状态。

`CAPTURE_SETUP` 指向**电脑本机编译的 Humble 录制接口**，加载它不会启动采集节点。
脚本也可自动发现上述同级路径，其他安装位置需显式指定；不能复制板端 ARM64 的 install 到电脑使用。
当前本机 `roboparty_capture` 与 WBC 的 `StartRecording`、`StopRecording`、`RecordingStatus` 字段一致，更新后需保持一致。
如果本机尚未构建接口，可在新终端 `ros_humble` 后进入 `/home/wsy/data/cwl/code/rp1_deploy_wbc`，执行 `./tools/setup_capture.sh`，再将 `CAPTURE_SETUP` 改为 `/home/wsy/data/cwl/code/rp1_deploy_wbc/install/setup.bash`。
该安装会安装依赖和 SDK 并构建，不打开设备，也不启动 WBC，无需每次执行。

任务名在启动前修改 [recording/rp1.yaml](../configs/recording/rp1.yaml) 的 `task`，默认 `teleop`。
必须显式传入 `--recording`；只改 YAML 的 enabled 不会启用实时入口录制。
当前程序已包含身体和双手目标发布，不需要另外启动旧全身或双手遥操桥接。

启动后检查：

- 终端出现 `[dj06] connected address=...`，并打印按钮、滑动映射。
- PN-Link 已连接并开始采集，没有持续报错或断流。
- 打开 [实时预览](http://127.0.0.1:8083)，能看到人体和机器人目标模型。终端若显示不同地址，以终端为准。
- 机器人录制状态显示 `idle`，没有接口缺失或服务未连接错误。

键盘操作应在**启动程序的终端**中进行，先将焦点切回终端。预览网页用于观察。

## 5. 标定

### 5.1 发起标定

1. 穿戴者站到标定位置，确认传感器和手套固定好。
2. 按键盘 **X**，或短按 DJ06 **实体 B 键**，进入复原状态。标定只在复原状态接受。
3. 按键盘 **C**，或在 DJ06 触摸区域**下滑一次**。
4. 程序默认提供 **10 秒准备时间**，终端显示 `calibration starts in ...s`。随后按设备返回的动作名称、准备状态、倒计时和采集进度完成动作。

### 5.2 VB Pose：先 V，再慢慢转到 B

**准备阶段先摆好 V-Pose，等该动作进入采集阶段后，再缓慢、连续地过渡到 B-Pose。**

**V-Pose 起始姿势**

双手在身前并拢，四指伸直并与地面保持平行，拇指与四指约呈 45°。注意这里的 V-Pose 是图中的双手姿势。

![V-Pose：双手并拢，四指平行地面](assets/pnlink_sop/v_pose.webp)

**B-Pose 结束姿势**

保持双手并拢，拇指与四指约 45°，到达下图姿势。

![B-Pose：保持双手并拢，向上抬起](assets/pnlink_sop/b_pose.webp)

实际操作时按下面的时机完成：

| 程序提示阶段 | 穿戴者动作 |
| --- | --- |
| VB Pose 准备／`preparing` | 摆好 V-Pose，保持稳定 |
| VB Pose 倒计时／`countdown ...` | 继续保持 V-Pose |
| VB Pose 采集开始，出现该动作的百分比进度 | 从 V-Pose 慢慢转到 B-Pose，动作连续、平稳 |
| 到达 B-Pose | 保持姿势，等待该阶段结束或下一个动作提示 |

当前终端用“动作名 + 百分比”表示采集进度，不一定显示中文“采集中”。不要在准备或倒计时阶段就提前完成 V → B，也不要把程序刚启动时的普通动捕采集当成 VB 标定开始。

### 5.3 其他标定动作

设备要求的动作组合和顺序以本次终端提示为准。出现以下动作时按对应要求完成：

| 动作 | 要点 |
| --- | --- |
| T-Pose | 双臂向两侧水平展开，掌心向下 |
| A-Pose | 双臂自然竖直向下，双脚平行、与肩同宽，脚尖朝前 |
| P-Pose | 双手做 OK 手势，拇指和食指轻轻接触，不要用力挤压 |
| F-Pose | 自然向前走 2–3 步，转身回到起点，以 A-Pose 站稳；在该动作采集结束前完成站定 |

| T-Pose | A-Pose |
| --- | --- |
| ![T-Pose](assets/pnlink_sop/t_pose.webp) | ![A-Pose](assets/pnlink_sop/a_pose.webp) |

### 5.4 确认标定成功

进度达到 100% 后，继续等待设备返回最终结果。看到下面的提示，才表示本次标定成功：

```text
[pn] calibration complete; press A to follow
```

在预览中检查站姿、双脚朝向和双手姿态；抬臂、张合手指，确认与实际动作对应。出现明显扭曲、偏转或手指异常时，检查穿戴后重新按 C 标定。若显示 `calibration failed`，先根据错误处理，再重试。

## 6. 跟随与复原

| 操作 | 键盘 | DJ06 |
| --- | --- | --- |
| 标定 | C | 下滑 |
| 跟随 | A | 实体 A 键 |
| 复原 | X | 实体 B 键短按 |
| 开始机器人录制 | B | 右滑 |
| 停止录制并保存 | S | 左滑 |

1. **开始跟随：** 标定成功且姿态正常后，按 A 或 DJ06 实体 A 键。从小幅、缓慢的动作开始，确认机器人响应正常后再继续操作。
2. **复原：** 按 X 或短按 DJ06 实体 B 键，机器人目标回到原地站姿并张手，默认保留目标的水平位置与朝向。
3. **再次跟随：** 确认动捕数据正常后，再按 A。
4. **结束本段：** 先按 X，待机器人完成复原，再左滑或按键盘 S 停录，等 `saved`。完整退出顺序见第 7 节。

X 不会关闭发布许可；复原期间仍会发布站姿目标。需要切换发布许可时使用键盘 E。软件复原不能替代机器人侧急停。

**DJ06 实体 B 是复原，键盘 B 才是开录；键盘停录用 S。** DJ06 上滑和触摸单击无绑定。
A/X、E 与录制独立：复原不停止录制，停录不停止跟随；关闭发布许可也不等于硬件停机，双手驱动可能继续下发最后目标。

DJ06 当前设置 `swipe_invert_x: true`、`swipe_invert_y: false`，穿戴方向改变时需核对滑动方向。
可在正式启动前，使用第 4.2 节的电脑目录和环境执行：

```bash
./scripts/run_dj06.sh --no-recording
```

右滑应打印 `action=RECORD_START`，左滑应打印 `action=RECORD_STOP`。方向相反时修改 `dj06.yaml` 的 `swipe_invert_x/y`。
测试结束 Ctrl+C，再启动 PN 程序；同一时间只运行一份 DJ06 读取进程。蓝牙重连后需重启识别，正在录制时先在原终端按 S 保存。

## 7. 录制与保存

### 7.1 每段操作

1. 确认标定成功、机器人站姿正常，机器人录制状态为 `idle`。
2. **DJ06 右滑**，或按键盘 **B**，等终端或网页显示 `recording`。请求已排队不代表开录成功；EGO 未就绪时等待设备出数后再重试。
3. **DJ06 实体 A** 或键盘 **A** 开始跟随，完成本段任务。
4. **DJ06 实体 B 短按**或键盘 **X** 复原，等待回站姿并张手。
5. **DJ06 左滑**或键盘 **S** 停录，等 `saving` 结束，确认最终 `result=saved`。出现 `incomplete` 或错误时保留记录并排查。
6. 检查缺失话题、消息数量与保存路径，再右滑开始下一段。

停止请求返回成功后仍需等待最终状态。退出电脑遥操不会自动停止板端录制，数据也不会自动复制回电脑。

### 7.2 板端检查与文件

在板端另开检查终端：

```bash
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo --once /recording/status
ros2 topic hz /tracking/current_reference
# Ctrl+C 结束单项检查，再检查左右手命令。
ros2 topic hz /dexhand_left/cmd
ros2 topic hz /dexhand_right/cmd
```

电脑允许发布且输入正常时，身体参考与双手命令默认约 50 Hz。
保存后确认 `counts_final: true`、`result: saved`、`missing_topics: []`，并核对 `topics` 对应的 `message_counts`。
`saved` 只表示正常收尾，不保证所有预期数据齐全或全程无丢包。

默认文件在**板端** `~/rp1_deploy_wbc/recordings/raw/<session>/`，以状态中的 `path` 为准。
交接时保留整个目录，包括 `session.json` 和 `bag/` 内的 MCAP、`metadata.yaml`。

**电脑端统一使用 `./record` 下载和回放。** 确认板端最终状态为 `saved` 后，在电脑执行：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
./record list --remote
./record pull --replay
```

第一条 `list --remote` 查看机器人录制及本地是否已有，第二条 `pull --replay` 下载最新一段并打开本地回放。
常用命令如下，均在上面的 `rp_teleop/` 目录执行：

| 命令 | 用途 |
| --- | --- |
| `./record` | 打开交互菜单，可按序号选择操作或本地录制 |
| `./record list` | 查看本地录制 |
| `./record list --remote` | 查看机器人录制，标出本地是否已有 |
| `./record pull` | 只下载机器人最新一段已保存录制 |
| `./record pull <录制编号>` | 下载指定录制 |
| `./record pull --all` | 下载全部已保存录制 |
| `./record replay` | 离线回放本地最新一段已保存录制 |
| `./record replay <录制编号>` | 离线回放本地指定录制 |
| `./record pull --replay` | 下载最新一段，校验通过后直接回放 |

录制编号是完整目录名，例如 `20261103_110858_931f78f7`，填写时不包含尖括号。
不填编号时按录制开始时间选择最新一段；`pull` 只下载，`replay` 只回放，`--replay` 才把两步连起来。
下载中断后重跑相同命令即可续传，机器人上的原始文件保留。

默认从 `robo@192.168.137.250:/home/robo/rp1_deploy_wbc/recordings/raw` 拉取到
`rp_teleop/recordings/raw/`，校验通过后打开原始双目视频、身体与双手曲线，无需先转 LeRobot。
回放缓存自动写入 `rp_teleop/recordings/replay/<录制编号>/`，默认打开本地 Rerun 窗口，已有缓存会校验后复用。
本地查看和回放不需要机器人在线，也不需要先运行 `ros_humble`。
连接配置、指定 session、批量拉取和中断续传见[机器人录制拉取与回放](REPLAY.md)。

`--capture --ego` 记录十路数据：

| 数据 | 内容 |
| --- | --- |
| `/joint_states`、`/imu` | 机器人关节状态与 IMU |
| `/action`、`/tracking/current_reference` | 策略目标与身体参考 |
| `/dexhand_left/cmd`、`/dexhand_right/cmd` | 双手目标命令 |
| `/ego/left/video`、`/ego/right/video` | 左右 H264 视频 |
| `/ego/accel`、`/ego/gyro` | EGO 加速度与角速度 |

EGO 四路仅存在于 MCAP，**不会出现在运行中的 ROS topic 列表里**。
策略目标与双手命令不等于电机反馈；EGO 与机器人时钟未自动完成跨设备同步。

### 7.3 正常退出

1. DJ06 B 或键盘 X 复原，左滑或键盘 S 停录，确认 `saved`。
2. 按实机流程支撑机器人，用板端手柄停止推理并失能。
3. 在电脑遥操终端按 Esc 或 Ctrl+C。
4. 板端关闭遥操，再关闭采集：

```bash
cd ~/rp1_deploy_wbc
./tools/stop_rp1_teleop.sh
screen -r capture_session
# 在 capture 会话中按 Ctrl+C，正常退出采集。
```

停止脚本保留 `capture_session`；独立前台启动的采集就在原终端 Ctrl+C。
关闭 SSH 或脱离 screen 不会停止后台进程。

### 7.4 异常恢复

| 现象 | 处理 |
| --- | --- |
| 录制 `unknown` 或接口导入失败 | 检查 `CAPTURE_SETUP`、Python 3.10/Humble、板端 `/recorder`、domain 和电脑 DDS 网口 IP |
| 开始或停止超时 | 状态未知不代表已停止；先检查板端状态，同一客户端可再次请求停止，不要换客户端反复开录 |
| DJ06 断连 | 原终端键盘 S 停录并确认保存，再处理重连与重启 |
| 最终有 `missing_topics` | 检查推理、发布许可、输入数据与 DDS 连通；保留缺失标记 |
| EGO 断流、写盘失败或队列溢出 | 等自动收尾，检查 `incomplete`、磁盘和设备；设备断开后重连并重启采集 |

如果电脑遥操已经退出，新的客户端不能停止旧客户端创建的段。在第 7.2 节的板端检查终端读取当前 `session_id`，替换下面的值再停录：

```bash
ros2 service call /recording/stop capture_recorder/srv/StopRecording \
  "{session_id: '替换为当前段的session_id'}"
ros2 topic echo --once /recording/status
```

确认最终保存结果后再关闭采集。本文启动参数、DJ06 映射与接口已按两端代码核对；此次文档更新未执行实机联合录制验收。

## 8. 常见问题

### USB 网口能 ping 通，但 ROS 话题通信异常

先确认机器人网口上的电脑 IP 为 `192.168.137.10`，并执行 `ip route get 192.168.137.250`，检查输出接口是否为实际连接机器人的网口。

多网卡环境下，能 ping 通、能列出话题，都不代表 DDS 数据能双向到达。按第 4.2 节加载 `fastdds_robot_link.xml` 并重启电脑端程序，使 DDS 只使用机器人网络。不要将这份电脑端 XML 直接用于机器人板端。

检查实际数据时可在机器人板端订阅 `/tracking/current_reference`；必须等电脑端已启动并允许发布后再检查。排查期间不要用 `ros2 topic pub` 向身体或灵巧手控制话题发送测试数据。

### 上下漂移或骨骼显示异常

出现人体上下漂移、骨骼扭曲或肢体姿态明显异常时，先检查动捕服传感器和连接：

1. 如果正在跟随，先按 X 或短按 DJ06 实体 B 键复原。
2. 逐一查看动捕服传感器，检查是否有不亮的传感器。
3. 不亮可能是接头松动。检查对应传感器及相连线缆的接头，确认连接到位、线缆没有被拉扯，观察亮灯是否恢复。
4. 同时检查绑带和传感器位置是否滑移。调整好后重新按 C 标定。
5. 确认标定成功、预览姿态恢复正常，再按 A 跟随；若仍异常，继续排查供电、线缆和传感器，暂不恢复跟随。

### 其他问题

| 现象 | 处理 |
| --- | --- |
| DJ06 已配对但程序无响应 | 确认系统显示“已连接”、地址匹配且输入设备可读；连接或重连后重启程序；临时使用键盘 C/A/X |
| 按 C 后提示先 X | 当前处于跟随状态，先 X 复原，再 C 标定 |
| 按 C 后提示等待采集 | 确认 PN-Link 网络和数据已恢复；若之前按 F 停止过采集，按 N 恢复 |
| 进度到 100% 但还没成功 | 等待最终 `calibration complete` 提示，不要提前按 A |
| 断流恢复后机器人不再跟随 | 确认实时数据恢复且姿态正常，再重新按 A |
| 预览在动，实机不动 | 检查发布许可与机器人端接收状态；预览显示的是目标姿态，不是机器人反馈 |
