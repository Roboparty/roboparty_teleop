# PICO 全身与手柄遥操、录制 SOP

操作顺序：**机器人上电准备 → 启动 PC Service → 佩戴追踪器、头显内校准 → 连接客户端并开启 FullBody → 启动机器人板端 → 启动电脑端 → 右 B 开录 → 右 A 跟随 → 左 X 复原 → 左 Y 保存 → 下载与回放检查**。

本文适用于已安装好环境的现场操作，电脑端使用 Ubuntu 22.04 / ROS 2 Humble，机器人板端使用 ROS 2 Jazzy 和 `rp1_deploy_wbc`，两端统一 `ROS_DOMAIN_ID=0`。电脑端命令在 `roboparty_teleop/rp_teleop/` 下执行，入口固定为：

```bash
./scripts/run_pico_controller.sh --publish --recording
```

该入口包含身体 GMR 与双手手柄映射，双手使用 trigger/grip。本文中的“右 A、右 B、左 X、左 Y”均指 **PICO 手柄**；机器人板端游戏手柄另有使能、复位和推理操作。

## 1. 开始前准备

1. 准备 PICO 头显、左右手柄、脚部追踪器，确认电量充足。
2. 电脑通过网线连接机器人，PICO 与电脑的无线网络可以互通。
3. 确认电脑已安装 XRoboToolkit PC Service，以及匹配项目 Python 3.10 的 XRobot SDK。首次安装见[运行手册](OPERATIONS.md#pico)。
4. 固定或支撑机器人，留出身体和双手活动空间，明确 PICO 穿戴者与板端手柄操作人员。
5. **使用 EGO 时，机器人上电前先拔 EGO USB，等板端系统启动完成后再插回，随后启动采集。** 当前连接 EGO 上电可能导致 USB Hub 掉线。

日常保留三个运行窗口：电脑 PC Service、机器人板端 SSH、电脑遥操终端。板端驱动和录制服务由组合脚本启动到 screen 会话。

## 2. 启动电脑 PC Service

点击桌面上的绿色头显图标，打开 **XRobotToolkit PC Server / XRoboToolkit PC Service**，保持运行。也可以在独立终端执行：

```bash
/opt/apps/roboticsservice/runService.sh
```

已经运行时跳过，不重复启动。

![旧版桌面的 PC Server 图标](assets/pico_sop/01-pc-server.png)

## 3. 佩戴 PICO、校准和连接

本节在 **PICO 头显内**操作。应用版本不同可能导致布局变化；截图中的电脑地址仅为示例，实际按第 3.3 节填写。

### 3.1 佩戴脚部追踪器

1. 按现场位置固定脚部追踪器，**灯朝上**，绑带贴合、不晃动。
2. 唤醒追踪器与左右手柄，戴好头显，确认左右设备均已连接。

![脚部追踪器佩戴位置](assets/pico_sop/06-trackers.png)

### 3.2 在头显内完成身体校准

1. 打开 **PICO 体感追踪器**页面。
2. 确认本次佩戴的追踪器都已连接，点击“校准”或“重新校准”。
3. 按头显提示完成站姿和动作，过程中保持绑带位置不变。
4. 等待校准完成，确认虚拟人体能够稳定跟随身体，双脚方向、站立高度和肢体姿态正常。

![确认追踪器连接并进入校准](assets/pico_sop/07-tracker-panel.png)

![按头显提示完成身体校准](assets/pico_sop/08-calibration.png)

**PICO 校准在头显内完成，电脑终端 C 键只用于 PN-Link。** 追踪器移位、重新穿戴或人体姿态明显异常时，重新执行本节。运行中重新校准的处理见第 8 节。

### 3.3 连接头显客户端

打开头显中的 **XRobotToolkit 客户端**，按下表设置：

| 位置 | 设置 |
| --- | --- |
| `Tracking` | 勾选 `Head`、`Controller`；旧流程还勾选 `Hand`，本手柄模式不依赖手部骨骼 |
| `PICO Motion Tracker` → `Mode` | 选择 **`FullBody`** |
| `Data & Control` | 勾选 **`Send`** |
| `Network` → `PC Server` | 填写 **PICO 能访问到的电脑 IPv4 地址** |
| `Network` | 点击 **`Reconnect`** |

电脑可执行 `ip -br -4 address` 查看地址。这里通常填写与 PICO 无线网络互通的电脑网卡地址；旧截图的 `192.168.31.221` 仅是示例，不能直接照抄，也不要填写机器人板子的地址。

![选择 FullBody](assets/pico_sop/09-client-options.png)

`High Acc` 和 `Switch w/ A Button` 保持不勾选；`Remote Vision` 和 `Data Collection` 保持关闭。本文使用机器人板端录制服务，头显的 `Data Collection` 不是本流程的录制开关。

等待状态显示 **`WORKING`**，确认 FPS 有数值且持续更新，保持客户端运行。

![检查 Send、PC Server 地址和 WORKING 状态；图中地址需替换](assets/pico_sop/10-client-ready.png)

`WORKING` 表示客户端连接正常，仍需在电脑预览中检查身体数据与左右手柄。

## 4. 启动机器人板端

### 4.1 上电与 EGO 准备

使用 EGO 相机时，按以下顺序操作：

1. **机器人上电前先拔掉 EGO USB。** 当前连接 EGO 上电可能导致 USB Hub 掉线。
2. **给机器人上电，等待板端系统启动完成。** 此时保持 EGO USB 拔出。
3. **系统启动完成后插回 EGO USB。** 不需要先启动采集程序。
4. 检查机器人支撑、急停和动作空间，再启动下面带 `--ego` 的程序。

### 4.2 启动驱动与录制服务

通过 SSH 在**机器人板子**执行，地址和目录按实际部署调整：

```bash
ssh robo@192.168.137.250
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
df -h .
./tools/start_rp1_teleop.sh --capture --ego
```

`--capture` 启动录制服务，`--ego` 同时打开 EGO；此时尚未开始录制。只录机器人数据时省略 `--ego`。
双手驱动默认开启：左手 `can0`、右手 `can3`，node ID 均为 1。

首次缺少采集依赖时在板端运行 `./tools/setup_capture.sh`，采集代码更新后运行 `./tools/build_capture.sh`。日常组合入口不会构建 capture。若 inference 会话要求 sudo 密码，按提示输入，不要用 sudo 启动整个脚本。

```bash
screen -ls
screen -r capture_session
# Ctrl+A，再 D：脱离会话，后台继续运行。
```

确认以下四个会话均已启动：

| screen 会话 | 内容 |
| --- | --- |
| `inference_session` | 身体驱动与 WBC 推理 |
| `joy_session` | 板端游戏手柄 |
| `dexhand_session` | 双手驱动与手柄映射 |
| `capture_session` | EGO 与机器人数据采集、录制服务 |

其他会话用 `screen -r <会话名>` 查看，Ctrl+A 再 D 返回终端。日志在板端 `log/teleop/<会话名>.log`。
已有 `capture_session` 或 `/recorder` 时，带 `--capture` 的启动会拒绝重复运行。启动失败后先检查日志，已启动组件可能仍在运行。
若 WBC 已正常运行、只缺采集，可在相同 ROS 环境的新终端运行 `./tools/start_capture.sh --ego` 并保持前台运行，无需重启 WBC。同一 EGO 只运行一份采集程序。

### 4.3 板端手柄使能、双手测试与推理

使用 **机器人板端游戏手柄**依次完成：

1. **按 X 使能电机。** 从失能切换到使能时，左右灵巧手会同时回零，等待两只手回零完成。
2. **按方向键左测试左手。** 等动作结束后再按**方向键右测试右手**。观察两只手的拇指侧摆、拇指屈伸和四指运动，确认正常后再继续。
3. **按 A 复位机器人电机。** 等待身体复位完成。
4. **按 B 开始推理。** 查看 `inference_session`，确认推理已开始、机器人状态正常，再启动电脑端 ROS 目标发布。

| 板端游戏手柄按键 | 功能 |
| --- | --- |
| X | 切换电机使能／失能；本流程从失能进入使能 |
| A | 复位机器人电机 |
| B | 切换开始／停止推理；本流程用于开始推理 |
| 方向键左／右 | 左手／右手 wave 测试 |
| 方向键上／下 | 左手／右手单独回零 |

某只手无响应或动作异常时，等待测试结束，按方向键上（左手）或下（右手）让对应手重新回零。等待完成后再按左／右键重测；仍异常时检查灵巧手供电、CAN 接线及 `dexhand_session` 日志，暂不进入跟随。

**本节 X、A、B 和方向键均指机器人板端游戏手柄。** PICO 右 A 是跟随、左 X 是复原，不负责使能电机或启动推理。板端 X、B 是切换操作，不要连续反复按；再次按 X 可能失能，再次按 B 会停止推理。

## 5. 启动电脑端发布与录制控制

### 5.1 核对电脑机器人网口

在电脑执行：

```bash
ip -br -4 address
ip route get 192.168.137.250
```

打开 [fastdds_robot_link.xml](../configs/ros/fastdds_robot_link.xml)，将 `interfaceWhiteList` 中的地址设为**电脑连接机器人网口的实际 IPv4 地址**，当前配置为：

```xml
<interfaceWhiteList>
  <address>192.168.137.10</address>
</interfaceWhiteList>
```

地址不带 `/24`。这与头显客户端 `PC Server` 使用的地址分开核对：PC Server 用于 PICO 连接电脑，DDS 白名单用于电脑与机器人通信。不要在白名单里填机器人地址 `192.168.137.250`。

### 5.2 启动命令

确认机器人已经准备好接收站姿目标，在**电脑新终端**执行：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
ros_humble
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_DOMAIN_ID=0
export ROS_LOCALHOST_ONLY=0
export FASTRTPS_DEFAULT_PROFILES_FILE="$PWD/configs/ros/fastdds_robot_link.xml"
export CAPTURE_SETUP=/home/wsy/data/cwl/code/roboparty_capture/install/teleop_interfaces/setup.bash
./scripts/run_pico_controller.sh --publish --recording
```

`ros_humble` 退出默认 uv/conda 环境并加载系统 ROS，启动脚本再使用项目 uv / Python 3.10 环境。`CAPTURE_SETUP` 指向电脑本机编译的 Humble 录制接口，加载它不会启动采集节点；其他安装路径需替换，不能复制板端 ARM64 install 使用。

`--publish` **启动即允许向机器人发布 ROS 话题，并发送站姿目标**；右 A 才接入身体与双手跟随。发布的目标话题如下：

| ROS 话题 | 内容 |
| --- | --- |
| `/tracking/current_reference` | 身体参考目标 |
| `/dexhand_left/cmd` | 左手目标命令 |
| `/dexhand_right/cmd` | 右手目标命令 |

**运行中的 ROS 目标发布开关目前只配置了电脑键盘 E。** 将焦点切回启动遥操的终端，按 E 关闭，再按 E 开启；PICO 手柄和预览网页没有配置这个开关。关闭发布后，采集、计算和预览仍会更新，但不再发送上述目标；重新开启后，仍需满足有效输入和跟随状态要求。

不传 `--publish` 时，发布许可默认关闭，可在终端按 E 开启。`--recording` 启用远端录制控制，右 B 才开录；录制控制不受目标发布开关代替或控制。当前命令不启用 DJ06。
任务名在启动前修改 [recording/rp1.yaml](../configs/recording/rp1.yaml) 的 `task`，默认 `teleop`。

程序已包含身体和双手目标发布。同一 PICO 只运行一个采集 session，旧的 `run_local.sh`、`run_pico_topics.sh` 和独立双手遥操桥接应提前退出。

### 5.3 启动后检查

1. 终端没有 SDK、ROS 接口或录制服务连接错误。
2. 打开 [实时预览](http://127.0.0.1:8082)，确认人体数据稳定；端口冲突时以终端打印地址为准。
3. 身体和左右手柄均有有效输入。缓慢活动身体与手柄，确认没有持续断流或明显姿态异常。
4. 机器人录制状态为 `idle`，发布许可已开启，机器人保持正常站姿。

跟随前机器人目标保持站姿是正常的。预览显示目标姿态，不是机器人反馈。网页是只读观察端，键盘控制需要将焦点切回启动遥操的终端。

## 6. 跟随、手势与复原

| 操作 | PICO 手柄 | 电脑终端键盘 |
| --- | --- | --- |
| 开始身体与双手跟随 | 右 A | A |
| 恢复站姿并张手 | 左 X | X |
| 开始机器人录制 | 右 B | B |
| 停止录制并保存 | 左 Y | S |
| 开关 ROS 目标话题发布 | 无绑定，目前仅配置键盘 | E |
| 查看操作提示 | 无绑定 | H |
| 退出程序 | 无绑定 | Esc / Ctrl+C |

1. 输入正常后按**右 A**，从小幅缓慢动作开始，观察机器人响应。
2. 双手跟随各自手柄：**trigger 对应抓握，grip 对应捏合**，松开回到张手预设。映射和幅度见 [controller.yaml](../configs/hands/controller.yaml)。
3. 按**左 X**回到原地站姿并张手，默认保持目标水平位置和朝向；需要继续时重新按右 A。

启动时已经按住的键应松开再按。断流恢复后也需要重新按右 A，无有效输入时提前按 A 不会预约自动跟随。

**A/X、发布许可和录制相互独立。** X 不关闭发布许可、不停止录制；Y 停录不停止跟随。E 关闭发布也不等于电机失能，驱动可能继续执行最后目标。复原和发布开关不能替代机器人侧急停。

## 7. 每段录制、保存与回放

### 7.1 一段完整操作

1. 确认校准完成、输入正常、机器人站姿正常，录制服务就绪。
2. 按 **PICO 右 B**（键盘 B），等待状态变为 `recording`。请求已排队不代表开录成功。
3. 按 **PICO 右 A**（键盘 A）跟随，完成本段任务。
4. 按 **PICO 左 X**（键盘 X）复原，等待机器人回站姿并张手。
5. 按 **PICO 左 Y**（键盘 S）停录，等待 `saving` 结束，确认最终 `result=saved`。
6. 核对保存路径、缺失话题和消息数量；出现 `incomplete` 或错误时保留记录并排查。服务就绪后可开始下一段。

**右 B 开录 → 确认 recording → 右 A 跟随 → 左 X 复原 → 左 Y 保存 → 确认 saved。**

退出电脑遥操不会自动停止板端录制，数据也不会自动复制回电脑。

### 7.2 板端验收

在机器人板端另开终端：

```bash
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo --once /recording/status
ros2 topic hz /tracking/current_reference
# Ctrl+C 结束单项检查，再依次检查左右手。
ros2 topic hz /dexhand_left/cmd
ros2 topic hz /dexhand_right/cmd
```

有效输入且允许发布时，身体和双手目标默认约 50 Hz。保存后检查 `counts_final: true`、`result: saved`、`missing_topics: []`，核对 `topics` 对应的 `message_counts`。`saved` 表示正常收尾，不保证数据全程完整。

默认文件在板端 `~/rp1_deploy_wbc/recordings/raw/<session>/`，以状态中的 `path` 为准。保留完整目录，包括 `session.json` 和 `bag/` 中的 MCAP、`metadata.yaml`。

带 `--capture --ego` 时记录机器人关节、IMU、策略目标、身体参考、左右手命令，以及 EGO 双目 H264 视频、加速度和角速度，共十路。EGO 四路只在 MCAP 中，不出现在运行中的 ROS topic 列表。目标命令不等于电机反馈，EGO 与机器人时钟未自动完成跨设备同步。

### 7.3 下载、回放和清理

确认板端最终 `saved` 后，在电脑执行：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
./record
```

先选入口，进入后显示录制列表，**先选功能，再输入录制序号**：

| 主菜单入口 | 功能 |
| --- | --- |
| 1 机器人录制 | 1 下载、2 下载并回放、3 删除机器人录制 |
| 2 本机录制 | 1 回放、2 删除本机录制及缓存、3 仅清理回放缓存 |

例如下载并检查一段：主菜单选 **1** → 功能选 **2** → 输入录制序号。
默认下载到 `rp_teleop/recordings/raw/`，回放查看双目视频及身体、双手曲线。
下载、删除和清理支持 `1 3 5`、`2-6` 或 `all`；回放、下载并回放一次只选一段。
功能菜单按 `r` 刷新、`0` 返回；数据选择时输入 `0` 取消。操作后刷新当前列表。

清理时先核对显示的机器、录制编号、完整路径和预计释放空间。看到 `确认删除？[y/N]` 后，输入 **y** 确认永久删除，直接回车取消。
删除机器人数据保留本机副本；删除本机整段数据会同时清理原始数据、默认回放缓存、下载暂存及传输记录，机器人数据保留。
只清理回放缓存时原始数据保留，历史上生成在其他位置的自定义缓存不自动清理。
正在录制、保存中或无法确认已结束的原始录制禁止删除。机器人端没有本机副本的段也允许确认删除；列表中的“下载时已校验”不是当前备份完整性保证，删除前确认需要的数据已妥善保留。

下载中断后重新进入机器人菜单，选择同一段下载即可续传，机器人原始文件保留。详情见[机器人录制拉取与回放](REPLAY.md)。

## 8. 异常恢复与正常退出

### 8.1 重新校准或断连

1. 正在跟随时先按左 X 复原；正在录制时再按左 Y，等待保存完成。
2. 检查追踪器位置、电量、客户端连接与 `Send`、`FullBody` 设置，必要时在头显重新校准。
3. **重新校准后重启电脑遥操程序**，按第 5 节重新启动。SDK 未暴露的标定事件不能由程序可靠识别，需要重启清除历史。
4. 确认人体姿态和输入正常，再按右 A；下一段重新按右 B 开录。

仅短暂断流、未重新校准时，数据恢复正常后重新按右 A 即可。旧 SDK 缺少独立手柄时间戳时，手柄完全静止可能被保守判过期，详见[运行手册](OPERATIONS.md)。

### 8.2 常见问题

| 现象 | 处理 |
| --- | --- |
| 客户端没有 `WORKING` | 检查 PC Service、电脑无线网卡地址、网络互通、Send，再 Reconnect |
| 已连接但没有身体数据 | 确认追踪器连接、头显校准、FullBody 已开启，且只有一个 SDK 采集进程 |
| 人体漂移、肢体扭曲 | 先 X 复原并保存录制，检查追踪器固定，重新校准并重启电脑遥操 |
| PICO 按键无响应 | 松开再按，检查 Controller/Send 和左右手柄连接；临时使用原终端键盘 |
| 预览在动，实机不动 | 检查发布许可、板端使能/推理、DDS 网口 IP 和身体/双手目标实际接收 |
| 录制状态 `unknown` 或接口导入失败 | 检查 CAPTURE_SETUP、Python 3.10/Humble、板端 `/recorder`、domain 和 DDS 配置 |
| 开始或停止超时 | 读取板端录制状态；超时不代表已经停止，同一客户端可再次请求停止 |
| EGO 未就绪或断流 | 检查 USB 上电顺序、采集日志和磁盘；断流后检查最终 incomplete/saved，再处理设备重连 |
| 有 missing_topics | 检查板端推理、发布许可、输入新鲜度和 DDS，保留缺失标记 |

电脑已退出时，新客户端不能停止旧客户端创建的段。使用第 7.2 节板端终端，先读取 `/recording/status` 的当前 `session_id`，替换后执行：

```bash
ros2 service call /recording/stop capture_recorder/srv/StopRecording \
  "{session_id: '替换为当前段的session_id'}"
ros2 topic echo --once /recording/status
```

### 8.3 正常退出

1. PICO 左 X 复原，左 Y 停录，确认最终 `saved`。
2. 按实机流程支撑机器人，在**板端游戏手柄**上按 B 停止推理并确认状态，再按 X 失能。B/X 是切换操作，已停止或已失能时不要重复按，以免重新启动或使能。
3. 电脑遥操终端按 Esc 或 Ctrl+C。
4. 在板端关闭遥操，再正常退出采集：

```bash
cd ~/rp1_deploy_wbc
./tools/stop_rp1_teleop.sh
screen -r capture_session
# 在 capture 会话中按 Ctrl+C，正常退出采集。
```

停止脚本保留 `capture_session`；独立前台采集就在原终端 Ctrl+C。关闭 SSH 或脱离 screen 不会停止后台进程。最后退出头显客户端和 PC Service，按现场流程下电。
