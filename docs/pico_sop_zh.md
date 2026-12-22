# PICO 全身遥操作现场 SOP

操作顺序：**启动 PC Service → 佩戴追踪器并在头显内校准 → 连接客户端 → 启动电脑端，确认站姿和预览 → 机器人使能、复位、开始推理 → 右 A 跟随 → 左 X 回站姿 → 停止推理并失能 → 退出电脑端**。

本文对应本仓库的 `./scripts/rp1_deploy/run_local.sh` 与机器人端 `rp1_deploy_new`。环境安装见 [README_zh.md](../README_zh.md#实机与实时环境构建ubuntu--ros-2--xrobotoolkit-sdk)，按键的完整说明见 [PICO 手柄按键](pico_buttons_zh.md)。

现场有两只手柄，不要混淆：

| 手柄 | 操作者 | 作用 |
| --- | --- | --- |
| **PICO 手柄** | 头显穿戴者 | 右 A 跟随，左 X 回站姿 |
| **机器人手柄** | 机器人旁的安全员 | X 使能/失能，A 关节复位，B 开始/暂停推理 |

> 软件回站姿、停止发布和暂停推理都**不能代替物理急停**。首次实机测试使用吊架，安全员全程守在急停旁。

## 1. 开始前检查

1. PICO 头显、左右手柄、追踪器电量充足。
2. PICO 与电脑的无线网络互通，电脑与机器人的网络互通。
3. 机器人已吊挂或支撑，周围留出动作空间，急停可用。
4. 穿戴者与安全员约定好口令：开始、回站姿、急停。
5. [teleop_ros2_28dof.yaml](../configs/rp1_deploy/teleop_ros2_28dof.yaml) 中的 `actual_human_height` 默认为 `1.75`（米），应改为穿戴者的实际身高。

## 2. 启动 PC Service

点击桌面上的绿色头显图标，或在独立终端执行以下命令。已经运行时跳过。

```bash
/opt/apps/roboticsservice/runService.sh
```

![PC Service 的绿色头显图标](assets/pico_sop/01-pc-server.png)

## 3. 佩戴、校准和连接

以下操作在头显内完成。应用版本不同时，界面可能与截图有差异。

### 3.1 佩戴追踪器

将追踪器固定在左右脚踝，**指示灯朝上**，绑带贴合、不晃动。随后唤醒追踪器和左右手柄，戴好头显。

![追踪器佩戴位置](assets/pico_sop/06-trackers.png)

### 3.2 身体校准

1. 打开“PICO 体感追踪器”，确认本次佩戴的追踪器都已连接。
2. 点击“开始校准”，按头显提示完成站姿和动作。
3. 校准后活动身体，确认虚拟人体的双脚方向、站立高度和四肢姿态正常。

![确认追踪器连接并开始校准](assets/pico_sop/07-tracker-panel.png)

![按头显提示完成校准](assets/pico_sop/08-calibration.png)

追踪器移位或重新穿戴后，需要重新校准，并**重启电脑端程序**。

### 3.3 连接客户端

在电脑上查看本机地址：

```bash
ip -br -4 address
```

打开头显中的 XRoboToolkit 客户端，按下表设置：

| 位置 | 设置 |
| --- | --- |
| `Network` → `PC Service` | 点击 `Enter`，填写 **PICO 能访问到的电脑 IPv4 地址**，不是机器人地址 |
| `Tracking` | 勾选 `Head`、`Controller`；`Hand` 可选，仅用于显示手部骨架和发布 `/pico/*` 话题 |
| `PICO Motion Tracker` → `Mode` | 选择 **`FullBody`** |
| `Data & Control` | 勾选 **`Send`**，不勾选 `Switch w/ A Button` |
| `High Acc`、`Remote Vision`、`Data Collection` | 保持关闭 |

![在 Mode 中选择 FullBody](assets/pico_sop/09-client-options.png)

点击 `Reconnect`，等待状态显示 **`WORKING`**，并确认 FPS 有数值且持续更新。截图中的 IP 地址仅为示例。

![检查 WORKING、FPS、FullBody 和 Send](assets/pico_sop/10-client-ready.png)

`WORKING` 只表示连接正常，身体数据仍需在第 4 节的预览中确认。

## 4. 启动电脑端

在仓库根目录先做检查：

```bash
./scripts/rp1_deploy/run_local.sh --check
```

输出的 JSON 中不应出现任何 `*_error` 字段。检查通过后启动：

```bash
./scripts/rp1_deploy/run_local.sh
```

脚本会加载 ROS 2 和项目环境，默认使用 `ROS_DOMAIN_ID=0`，机器人端必须一致。同一台电脑上不要同时运行 `start_rp1_motion_tracking_teleop_local.sh`。

**程序启动后立即向 `/tracking/current_reference` 发布站姿目标**，按右 A 之前不会跟随人体。

继续之前确认：

1. 终端没有持续报错。
2. 打开 [http://localhost:8080](http://localhost:8080)，人体骨架稳定跟随穿戴者，没有扭曲或漂移。
3. 机器人参考保持站姿。预览显示的是目标姿态，不是机器人的实际反馈。

需要核对话题时，新开终端，在仓库根目录执行：

```bash
project_root="$PWD"; source scripts/lib/source_ros.sh; export ROS_DOMAIN_ID=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
```

```bash
ros2 topic info /tracking/current_reference --verbose
```

应当只有一个发布者。再查看频率，配置值为 50 Hz：

```bash
ros2 topic hz /tracking/current_reference
```

## 5. 启动机器人端

通过 SSH 登录机器人，按实际部署替换用户名、地址和目录：

```bash
ssh <用户名>@<机器人IP>
```

```bash
cd ~/rp1_deploy_new && export ROS_DOMAIN_ID=0 && ./tools/start_rp1_motion_tracking_teleop.sh
```

程序运行在 `inference_session` 和 `joy_session` 两个 screen 会话中。用 `screen -r inference_session` 查看日志，按 Ctrl+A 再按 D 返回。

安全员使用**机器人手柄**依次操作，每一步确认完成后再进行下一步：

1. 按 **X** 使能电机。
2. 按 **A** 复位关节，等待动作完成。
3. 按 **B** 开始推理，日志显示 `Inference started with the default reference`。
4. 确认机器人稳定保持站姿。

X 和 B 都是切换键，不要连按。推理过程中按 X 或 A 也会暂停推理。

## 6. 跟随与回站姿

| 操作 | PICO 手柄 | 电脑终端键盘 |
| --- | --- | --- |
| 开始跟随 | 右 A | A |
| 回到站姿 | 左 X | X |
| 退出程序 | 无 | Ctrl+C |

1. 穿戴者自然站立，面向约定方向，身体保持静止。
2. 按**右 A**。目标用约 2 秒从站姿过渡到人体姿态，过渡期间不要做大动作。
3. 先小幅活动上肢，确认左右和方向正确，再逐步增加下肢动作。
4. 按**左 X**。目标用约 2 秒回到站姿，保留当前水平位置和朝向，程序继续发布站姿目标。
5. 再次跟随时，松开按键后重新按右 A。

注意：

- 键盘操作前，先将焦点切回启动程序的终端。
- **没有新鲜数据时按 A，请求会保留，数据到达后自动开始跟随。** 不想跟随时按 X，不要在断流时反复按 A。
- 身体数据中断超过 1 秒时，目标自动回到站姿。数据恢复后需要重新按 A。

## 7. 可选功能

以下功能需要修改配置。先复制一份现场配置，不要直接改动仓库里的默认文件。

### 7.1 远端录制

默认关闭，需要机器人端提供 `/recording/start`、`/recording/stop` 服务，并且电脑端已加载 `capture_recorder` 接口。

```bash
cp configs/rp1_deploy/teleop_ros2_28dof.yaml configs/rp1_deploy/teleop_site.yaml
```

在 `teleop_site.yaml` 末尾加入：

```yaml
recording:
  enabled: true
  task: "teleop"
```

加载接口后启动，替换为本机的接口路径：

```bash
source <接口工作空间>/install/setup.bash && RP1_DEPLOY_CONFIG="$PWD/configs/rp1_deploy/teleop_site.yaml" ./scripts/rp1_deploy/run_local.sh
```

| PICO 按键 | 功能 |
| --- | --- |
| 右 B | 开始录制 |
| 左 Y | 停止并保存；与右 B 同时按下时以 Y 为准 |

每段的顺序是：**右 B → 终端显示 `state=recording` → 右 A 跟随 → 左 X 回站姿 → 左 Y → 确认 `result=saved`**。同时检查 `error` 和 `missing` 是否为空。

跟随和录制相互独立：X 不会停止录制，**退出电脑端也不会停止机器人端的录制**，退出前必须先按 Y 并确认保存。

### 7.2 灵巧手

第 4 节的入口只控制身体。身体加双手使用另一份配置：

```bash
TELEOP_CONFIG="$PWD/configs/teleop_modular_pico_body_hands.yaml" ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp ./scripts/run_ros2.sh
```

trigger 对应抓握，grip 对应捏合，幅度见 [controller.yaml](../configs/hands/controller.yaml)。

**该配置的行为与第 6 节不同，使用前必须了解：**

- 没有站姿和 2 秒过渡。数据有效后**立即发布人体姿态，不需要按 A**。机器人开始推理前，穿戴者必须先摆好与机器人一致的站姿并保持静止。
- 左 X 只停止发布，不发送站姿。`rp1_deploy_new` 约 1 秒收不到数据后，自行回到默认站姿。
- 右 A 恢复发布，`rp1_deploy_new` 随后自动恢复跟随。
- 预览默认关闭，终端仍会打印预览地址，可以忽略。

双手目标默认发布到 `/dexhand_left/cmd` 和 `/dexhand_right/cmd`，而 `rp1_deploy_new` 的 `start_hand.sh` 订阅 `/hand_<CAN口>/cmd`。两者不一致时，在复制出的配置中修改 `channels.left_hand.output.topic` 和 `channels.right_hand.output.topic`，例如 `/hand_can0/cmd` 和 `/hand_can3/cmd`。左右手对应的 CAN 口以机器人实际接线为准。

### 7.3 使用 rp1_deploy_wbc

机器人端改用 `rp1_deploy_wbc` 时，将 `wbc.yaml` 中的 `wbc_runtime_mode` 设为 `teleop`。电脑端改用该仓库的 `tools/start_wbc_teleop_local.sh`，它会以 WBC 专用配置调用本仓库的 `run_local.sh`。启动顺序和按键以该仓库的文档为准。

## 8. 正常退出

1. 穿戴者按 PICO **左 X**，等待机器人回到站姿。
2. 正在录制时按**左 Y**，确认 `result=saved`。
3. 安全员支撑好机器人，按机器人手柄 **B** 暂停推理，确认日志显示 `Inference paused`。
4. 按机器人手柄 **X** 失能电机。
5. 在电脑端终端按 Ctrl+C，再关闭头显客户端和 PC Service。

如果先退出电脑端，`rp1_deploy_new` 会在约 1 秒后回到默认站姿并继续推理，此时电机仍处于使能状态。

## 9. 常见问题

| 现象 | 处理 |
| --- | --- |
| 客户端没有显示 `WORKING` | 检查 PC Service、填写的电脑 IP 和无线网络，再点击 `Reconnect` |
| 已显示 `WORKING`，但没有人体骨架 | 检查 `FullBody`、`Send`、追踪器连接和校准，并确认没有其他程序占用 SDK |
| 提示 `XR source did not produce its first Body frame before timeout` | 60 秒内没有收到身体数据，按上一行检查后重新启动 |
| 人体扭曲、漂移或双脚方向错误 | 先按左 X，再检查追踪器、重新校准并重启电脑端 |
| 按右 A 没有反应 | 松开后重按，检查 `Controller`、`Send` 和手柄连接；也可以在终端按键盘 A |
| `/start_teleop` 返回 `No fresh XR/GMR reference frame is available` | 身体数据未就绪。与按键不同，该服务不会保留请求，数据恢复后需重新调用 |
| 预览正常，机器人不动 | 检查电机使能、推理状态、两端的 `ROS_DOMAIN_ID` 和网络，再查看话题发布者与频率 |
| 8080 端口被占用 | 关闭重复启动的程序，或修改配置中的 `visualization.port` |
| 提示缺少 `xrobotoolkit_sdk` | 按 README 编译 SDK；安装 PC Service 不包含 Python SDK |
