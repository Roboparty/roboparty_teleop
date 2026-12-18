# Part I | 启动与现场准备

[← 返回总览](../README.md)

[下一 Part: 数据链路与系统事实 →](./02-data-flow.md)

- **目标**: 让机器人, 输入设备, 电脑端遥操和录制服务进入可录制状态.
- **输入**: 已部署的软件与设备, 以及现场网络和操作员.
- **输出**: 系统就绪; 开始录制等业务操作转入 Part III.
- **关联**: 本 Part 给出可执行步骤; 遇到链路疑问见 Part II, 前端页面方案见 Part IV.

## 1 启动流程

本节面向**数据采集操作员**, 说明从设备上电到系统进入**可录制状态**(录制服务就绪, 数据可落盘)的全部前置步骤. 程序和运行环境视为已安装完毕, 不再说明.

> **本节终点**: 机器人录制状态为 `idle`, 输入数据有效, 发布许可已开启. 开始录制, 跟随, 保存属于第 3 节业务流程, 这里不展开.

### 1.1 总览

#### 参与角色

| 角色 | 职责 |
| --- | --- |
| 采集穿戴者 | 穿戴动捕(PN-Link)或 PICO 设备, 完成标定, 做出遥操作动作 |
| 板端操作员 | 使用**机器人板端游戏手柄**使能电机, 测试灵巧手, 启动推理 |
| 电脑端操作员 | 在电脑终端启动遥操程序, 核对网络, 观察预览和录制状态 |

小团队中可由同一人兼任, 但三类操作使用的是三套不同的按键, 不要混淆.

#### 启动步骤一览

```mermaid
flowchart LR
    A["<b>1.2</b><br/>机器人上电"] --> B["<b>1.3</b><br/>板端启动驱动<br/>与录制服务"]
    B --> C["<b>1.4</b><br/>板端手柄<br/>使能 / 测试 / 推理"]
    C --> D{"<b>1.5</b><br/>接入采集设备"}
    D -->|PN-Link 动捕| D1["充电宝 + 网线<br/>穿戴 + DJ06"]
    D -->|PICO| D2["PC Service<br/>追踪器校准 + 客户端"]
    D1 --> E["<b>1.6</b><br/>核对电脑网口<br/>启动电脑端程序"]
    D2 --> E
    E --> F["<b>1.7</b><br/>(仅 PN-Link)<br/>标定"]
    F --> G(["<b>1.8</b><br/>就绪检查<br/>可录制"])
    E -.PICO 无需标定.-> G
```

**采集设备二选一**: 一次采集只使用一种输入设备(PN-Link 或 PICO), 1.5 按所用设备选择对应小节. 其余步骤两种设备相同.

#### 设备与网络关系

电脑同时连接三类对象, 它们使用**不同的网口和地址**, 填写时容易混淆:

```mermaid
flowchart LR
    subgraph PC["采集电脑 (Ubuntu 22.04 / ROS 2 Humble)"]
        P1["机器人网口<br/>192.168.137.10"]
        P2["动捕网口 (PN-Link)<br/>10.42.0.101"]
        P3["无线网卡 (PICO)<br/>电脑自身 IPv4"]
    end
    R["机器人板端 (ROS 2 Jazzy)<br/>192.168.137.250"]
    N["PN-Link 主节点<br/>10.42.0.202"]
    V["PICO 头显<br/>XRoboToolkit 客户端"]
    P1 <-->|"网线, ROS 2 DDS<br/>ROS_DOMAIN_ID=0"| R
    P2 <-->|网线, UDP| N
    V <-->|"无线, PC Service"| P3
```

| 链路 | 电脑侧地址 | 对端 | 用途 |
| --- | --- | --- | --- |
| 电脑 ↔ 机器人 | `192.168.137.10` | `192.168.137.250` | 下发目标话题, 控制并读取录制状态 |
| 电脑 ↔ PN-Link | `10.42.0.101:8002` | `10.42.0.202:8080` | 接收动捕数据 |
| 电脑 ↔ PICO | 电脑自身 IPv4 | 头显 | 接收身体和手柄数据 |

以上为当前默认值, 现场网络不同时以实际为准.

#### 开始前确认

- 机器人已固定或支撑, 周围留出身体和双手活动空间, 急停可用.
- 电脑通过网线连接机器人; 使用 PN-Link 时另有网线连接动捕主节点, 使用 PICO 时头显与电脑的无线网络可互通.
- 设备电量充足(PICO 头显, 手柄, 追踪器, PN-Link 充电宝, DJ06).
- 已明确穿戴者和板端手柄操作员.

### 1.2 机器人上电

> **使用 EGO 相机时, 必须先拔 USB, 再上电.** 当前连接着 EGO 上电会导致 USB Hub 掉线.

```mermaid
sequenceDiagram
    participant O as 操作员
    participant R as 机器人
    O->>R: 1. 拔掉 EGO 相机 USB
    O->>R: 2. 机器人上电
    R-->>O: 3. 板端系统启动完成
    O->>R: 4. 插回 EGO 相机 USB
    Note over O,R: 此时尚未启动采集程序
```

"启动完成"指机器人上电且板端系统启动完成, 不是 EGO 采集程序已启动. 不使用 EGO 时可跳过拔插.

### 1.3 启动板端驱动与录制服务

已按 Part VI 6.4 配置好机器人免密 SSH (无口令专用密钥 + `known_hosts`, `robo` 不配置免密 sudo) 后, **推荐直接在采集页准备清单第 2 项「机器人链路与录制服务」点击「启动板端服务」**:

- 「启用 EGO 双目相机 (`--ego`)」默认关闭。需要录制双目数据时，按上电顺序接好 EGO 相机，再勾选后启动。弹窗预填默认密码，可按现场配置修改，用于本次 `inference_session` 的 `sudo` 验证。
- 启动前后端会自动复核 `screen -ls`, 发现残留会话时拒绝重复启动, 可直接点击「停止板端服务」清理后再启; 启动完成后需等待录制状态上报 `idle`.
- 收尾时可在结束批次向导第 4 步 (或单段流程右上角「更多 → 停止板端服务」, 需先退出本机遥操) 直接停止板端服务.

需要人工排查或不使用网页端时, 仍可通过 SSH 在**机器人板子**上手动执行 (地址和目录以现场部署为准, 下面是当前默认值):

```bash
ssh robo@192.168.137.250
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
df -h .
./tools/start_rp1_teleop.sh --capture --ego
```

| 步骤 | 说明 |
| --- | --- |
| `df -h .` | 先检查磁盘剩余空间, 空间不足会导致录制保存失败 |
| `--capture` | 启动录制服务. **启动服务不会开始录制** |
| `--ego` | 同时打开 EGO 双目相机. 只录机器人数据时省略 |
| sudo 密码 | inference 会话可能要求输入, 按终端提示完成. 不要用 sudo 启动整个脚本 |

启动后确认以下四个 screen 会话都已运行:

```bash
screen -ls
```

| screen 会话 | 内容 |
| --- | --- |
| `inference_session` | 身体驱动与 WBC 推理 |
| `joy_session` | 板端游戏手柄 |
| `dexhand_session` | 双手驱动与手柄映射 |
| `capture_session` | EGO 与机器人数据采集, 录制服务 |

查看某个会话用 `screen -r <会话名>`, 按 `Ctrl+A` 再按 `D` 脱离并保持后台运行. 日志在板端 `log/teleop/<会话名>.log`.

常见情况:

- 已有 `capture_session` 或 `/recorder` 时, 带 `--capture` 的启动会拒绝重复运行. 启动失败后先看日志, 已启动的组件可能仍在运行.
- WBC 已正常运行, 只缺采集: 在相同 ROS 环境的新终端执行 `./tools/start_capture.sh --ego` 并保持前台, 无需重启 WBC. 只录机器人数据时同样省略 `--ego`. 同一 EGO 只运行一份采集程序.

### 1.4 板端手柄: 使能, 测试灵巧手, 开始推理

使用**机器人板端游戏手柄**, 依次操作:

```mermaid
flowchart LR
    X["<b>X</b><br/>使能电机<br/>双手自动回零"] --> W["<b>方向键左</b> → 测试左手<br/><b>方向键右</b> → 测试右手"]
    W --> A["<b>A</b><br/>复位机器人电机"]
    A --> B["<b>B</b><br/>开始推理"]
    B --> OK(["机器人处于<br/>正常站姿"])
```

1. **按 X 使能电机.** 从失能切到使能时, 左右灵巧手同时回零, 等待回零完成.
2. **测试灵巧手.** 先按方向键左, 左手动作结束后再按方向键右. 观察拇指侧摆, 拇指屈伸和四指运动是否正常.
3. **按 A 复位机器人电机**, 等待复位完成.
4. **按 B 开始推理.** 查看 `inference_session`, 确认推理已开始, 机器人状态正常.

| 板端手柄按键 | 功能 |
| --- | --- |
| X | 切换电机使能 / 失能 |
| A | 复位机器人电机 |
| B | 切换开始 / 停止推理 |
| 方向键左 / 右 | 左手 / 右手 wave 测试 |
| 方向键上 / 下 | 左手 / 右手单独回零 |

> **X 和 B 是切换键, 不要连续反复按.** 再按一次 X 会失能, 再按一次 B 会停止推理.
>
> 某只手无响应或动作异常: 等测试动作结束, 按方向键上(左手)或下(右手)让该手重新回零, 再按左 / 右键重测. 仍异常时检查灵巧手供电, CAN 接线和 `dexhand_session` 日志, **暂不进入后续步骤**.

本节使用板端手柄键位. 电脑端采集键位见 2.5 和[采集页键盘快捷键](../frontend/docs/capture/design.md#73-键盘). 例如, 板端手柄 `X` 切换电机使能 / 失能, `B` 切换推理启停. 电脑键盘和采集页的 `X` 是复原, `B` 是开始录制.

### 1.5 接入采集设备

按本次使用的输入设备选择 **1.5.1 PN-Link** 或 **1.5.2 PICO**.

#### 1.5.1 PN-Link 动捕

```mermaid
flowchart LR
    S1["接充电宝<br/>接网线"] --> S2["ping 主节点"]
    S2 -->|通| S3["穿戴动捕"]
    S2 -->|不通| S2x["检查供电, 网线<br/>电脑网卡 IP"]
    S2x --> S2
    S3 --> S4["检查传感器亮灯"]
    S4 --> S5["连接 DJ06 蓝牙"]
```

**① 接电, 接网线, 检查连通**

1. 将 PN-Link 主节点接到充电宝, 确认已供电.
2. 用网线连接主节点与电脑, 两端插牢.
3. 核对地址后执行 ping:

| 项目 | 默认配置 |
| --- | --- |
| 电脑接收地址 | `10.42.0.101:8002` |
| PN-Link 主节点地址 | `10.42.0.202:8080` |
| 主节点工作模式 | Mocap / 采集人体姿态 |

```bash
ping -c 4 10.42.0.202
```

收到回复即为通; 也可用浏览器打开 [http://10.42.0.202/](http://10.42.0.202/) 查看配置页. **确认连通后再穿戴.** 两种方式都不通时, 先检查充电宝供电, 网线和电脑有线网卡 IP; 设备或网络不同时核对 `rp_teleop/configs/teleop/pnlink.yaml` 与主节点配置.

**② 穿戴**

取下手表, 手镯等硬质饰物, 辨认左右标识, 按顺序穿戴:

| 顺序 | 部位 | 要点 |
| :-: | --- | --- |
| 1 | 上衣 | 整理肩背, 主节点固定, 线缆顺畅 |
| 2 | 腰部 | 收紧腰带, 上下半身连接线接好 |
| 3 | 左右手臂 | 上臂和前臂绑带, 传感器贴合, 抬臂不滑动 |
| 4 | 左右大腿 | 检查左右位置和传感器朝向 |
| 5 | 左右小腿 | 线缆不缠绕, 不牵拉 |
| 6 | 脚部 | 踩地, 抬脚不松动 |
| 7 | 头戴 | 按标识确认朝向, 转头不晃动 |
| 8 | 手套(最后) | 接对应袖口接口并锁紧, 整理手指, 收紧腕带 |

穿好后轻抬双臂, 屈伸双腿, 张合双手, 检查绑带, 接头和线缆. **检查每个传感器是否亮灯**; 有不亮的, 先检查该处及相连线缆的接头. 调整传感器或穿戴位置后需要重新标定.

**③ 连接 DJ06 蓝牙**

1. 打开 DJ06, 首次连接按设备说明进入配对状态.
2. 在 Ubuntu "设置 → 蓝牙" 中配对并连接, 确认系统显示已连接.
3. **先连接 DJ06, 再启动电脑端程序.** 蓝牙连接或重连后需重启遥操程序才能识别.

使用时只连接一只 DJ06, 设备名默认为 `DJ-06`. 当前用户需要有对应 `/dev/input/event*` 的读取权限. 没有 DJ06 时, 可改用键盘, 或电脑端 Xbox 蓝牙手柄(启动参数 `--gamepad`).

#### 1.5.2 PICO 头显

```mermaid
flowchart LR
    P1["电脑启动<br/>PC Service"] --> P2["佩戴<br/>脚部追踪器"]
    P2 --> P3["头显内<br/>身体校准"]
    P3 --> P4["打开 XRoboToolkit 客户端<br/>设置并 Reconnect"]
    P4 --> P5(["状态 WORKING"])
```

**① 启动电脑 PC Service**

点击桌面上的绿色头显图标(XRoboToolkit PC Service), 保持运行. 也可在独立终端执行 `/opt/apps/roboticsservice/runService.sh`. 已在运行时不要重复启动.

![PC Server 图标](../../rp_teleop/docs/assets/pico_sop/01-pc-server.png)

**② 佩戴脚部追踪器**

按现场位置固定追踪器, **灯朝上**, 绑带贴合不晃动. 唤醒追踪器和左右手柄, 戴好头显, 确认左右设备均已连接.

![脚部追踪器佩戴位置](../../rp_teleop/docs/assets/pico_sop/06-trackers.png)

**③ 头显内校准身体**

1. 打开 **PICO 体感追踪器** 页面, 确认本次佩戴的追踪器都已连接, 点击 "校准" 或 "重新校准".
2. 按头显提示完成站姿和动作, 过程中保持绑带位置不变.
3. 等待校准完成, 确认虚拟人体稳定跟随, 双脚方向, 站立高度和肢体姿态正常.

![确认追踪器连接并进入校准](../../rp_teleop/docs/assets/pico_sop/07-tracker-panel.png)

![按头显提示完成身体校准](../../rp_teleop/docs/assets/pico_sop/08-calibration.png)

PICO 的校准在头显内完成. 电脑终端的 `C` 键只用于 PN-Link.

**④ 连接头显客户端**

打开头显中的 **XRoboToolkit 客户端**, 按下表设置:

| 位置 | 设置 |
| --- | --- |
| `Tracking` | 勾选 `Head`, `Controller` |
| `PICO Motion Tracker` → `Mode` | 选择 **`FullBody`** |
| `Data & Control` | 勾选 **`Send`** |
| `Network` → `PC Server` | 填写 **PICO 能访问到的电脑 IPv4 地址** |
| `Network` | 点击 **`Reconnect`** |

选择 PICO 后，在采集页「输入设备」查看推荐的 PC Server IP。系统排除机器人网段和 PN-Link 专用网段，优先推荐采集机的无线网卡地址。若连接不上，从备用地址中选与头显同网段的地址，或在采集机上用 `ip -br -4 address` 核对。固定部署可在启动采集后端前设置 `RP_PICO_PC_SERVER_IP`，指定一个当前可用的本机候选地址为首选。截图中的地址仅为示例。

`High Acc` 和 `Switch w/ A Button` 保持不勾选。`Remote Vision` 和 `Data Collection` 保持关闭。采集系统的录制由机器人板端服务完成。

![选择 FullBody](../../rp_teleop/docs/assets/pico_sop/09-client-options.png)

等待状态显示 **`WORKING`**, 且 FPS 持续更新, 保持客户端运行.

![状态 WORKING](../../rp_teleop/docs/assets/pico_sop/10-client-ready.png)

`WORKING` 只表示客户端连接正常, 仍需在 1.8 的电脑预览中确认身体数据与左右手柄有效.

### 1.6 启动电脑端程序

#### ① 核对 DDS 网口地址

先在电脑执行:

```bash
ip -br -4 address
ip route get 192.168.137.250
```

打开 `rp_teleop/configs/ros/fastdds_robot_link.xml`, 确认白名单地址是**电脑连接机器人网口的实际 IPv4**:

```xml
<interfaceWhiteList>
  <address>192.168.137.10</address>
</interfaceWhiteList>
```

| 应填 | 不要填 |
| --- | --- |
| 电脑机器人网口 IP(当前 `192.168.137.10`), 不带 `/24` | 机器人板子地址 `192.168.137.250` |
| | 动捕网口 `10.42.0.101` |
| | PICO 客户端使用的 PC Server 地址 |

多网卡环境下, 能 ping 通或能列出话题都不代表 DDS 数据能双向到达. 地址不匹配时, 预览会动但机器人收不到目标. 修改后需重启电脑端程序.

#### ② 启动命令

**确认机器人已完成 1.4(推理已开始, 站姿正常)再执行**, 因为 `--publish` 会在启动时立即向机器人发送站姿目标. 在**电脑新终端**执行, 路径按现场实际仓库位置调整:

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
ros_humble
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_DOMAIN_ID=0
export ROS_LOCALHOST_ONLY=0
export FASTRTPS_DEFAULT_PROFILES_FILE="$PWD/configs/ros/fastdds_robot_link.xml"
```

首次部署前，另开终端进入本机仓库根目录，用 ROS 2 Humble / Python 3.10 构建接口：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop
bash scripts/build_capture_interfaces.sh
```

默认安装会自动发现。仅自定义安装时，才在遥操终端设置 `CAPTURE_SETUP=/absolute/path/to/setup.bash`。

然后按输入设备选择**一条**启动入口:

```bash
# PN-Link 动捕 + DJ06
./scripts/run_pnlink.sh --dj06 --publish --recording

# PICO 全身 + 手柄手势
./scripts/run_pico_controller.sh --publish --recording
```

| 内容 | 说明 |
| --- | --- |
| `ros_humble` | 退出默认 uv / conda 环境并加载系统 ROS 2 Humble. 启动脚本再使用项目 Python 3.10 环境 |
| `ROS_DOMAIN_ID=0` | 必须与板端一致 |
| `FASTRTPS_DEFAULT_PROFILES_FILE` | 指向 DDS 配置. 要先 `cd` 到 `rp_teleop`, `$PWD` 才正确. 只选择配置文件, 不会修改 IP |
| `CAPTURE_SETUP` | 指向**电脑本机编译**的 Humble 录制接口. 加载它不会启动采集节点, 不能复制板端 ARM64 的 install 使用 |
| `--publish` | 启动即允许发布 ROS 目标并发送站姿. 之后键盘 `E` 可开关 |
| `--recording` | **启用远端录制控制**, 此时不自动开录. 缺少该参数时, 只改 YAML 无法启用录制 |
| `--dj06` | 仅 PN-Link 使用, 启用 DJ06 |

可选配置: 录制任务名在启动前修改 `rp_teleop/configs/recording/rp1.yaml` 的 `task`, 默认 `teleop`. 同一设备只运行一个采集程序, 旧的 `run_local.sh`, `run_pico_topics.sh` 和独立双手遥操桥接应已退出.

程序启动后会向机器人发布以下目标话题:

| ROS 话题 | 内容 |
| --- | --- |
| `/tracking/current_reference` | 身体参考目标 |
| `/dexhand_left/cmd` | 左手目标命令 |
| `/dexhand_right/cmd` | 右手目标命令 |

PN-Link 的动捕采集随程序**自动开始**, 与机器人录制是两个独立状态. 在本节的终端流程中, 现有 **Viser 预览**只用于观察, 键盘操作在启动遥操的终端执行. 第 4 节另述带控制按钮的采集页设计.

### 1.7 标定(仅 PN-Link)

PICO 在 1.5.2 已于头显内完成校准, 跳过本节.

```mermaid
flowchart LR
    C0["X 复原<br/>(标定只在复原状态接受)"] --> C1["C 或 DJ06 下滑<br/>发起标定"]
    C1 --> C2["10 秒准备时间<br/>calibration starts in ...s"]
    C2 --> C3["按提示完成动作<br/>V → B 等"]
    C3 --> C4["进度 100%<br/>等待设备最终结果"]
    C4 --> C5(["calibration complete;<br/>press A to follow"])
```

1. 穿戴者站到标定位置, 确认传感器和手套固定好.
2. 按键盘 `X` 或短按 DJ06 **实体 B 键**进入复原状态.
3. 按键盘 `C` 或在 DJ06 触摸区**下滑一次**. 终端显示 `calibration starts in ...s`.
4. 按终端提示的动作名称, 准备状态, 倒计时和进度完成动作.

**VB Pose**: 准备和倒计时阶段摆好 **V-Pose** 并保持稳定; **出现采集进度百分比后**, 再缓慢, 连续地转到 **B-Pose**. 不要提前完成 V → B.

| V-Pose(起始) | B-Pose(结束) |
| --- | --- |
| ![V-Pose](../../rp_teleop/docs/assets/pnlink_sop/v_pose.webp) | ![B-Pose](../../rp_teleop/docs/assets/pnlink_sop/b_pose.webp) |
| 双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45° | 保持双手并拢, 拇指与四指约 45°, 到达图中姿势 |

设备也可能要求以下动作, 以终端提示为准:

| 动作 | 要点 | 示意 |
| --- | --- | --- |
| T-Pose | 双臂向两侧水平展开, 掌心向下 | ![T-Pose](../../rp_teleop/docs/assets/pnlink_sop/t_pose.webp) |
| A-Pose | 双臂自然下垂, 双脚平行与肩同宽, 脚尖朝前 | ![A-Pose](../../rp_teleop/docs/assets/pnlink_sop/a_pose.webp) |
| P-Pose | 双手 OK 手势, 拇指食指轻触, 不要用力 | |
| F-Pose | 自然向前走 2–3 步, 转身回到起点, 以 A-Pose 站稳(在该动作采集结束前站定) | |

进度到 100% 后**继续等待**设备返回最终结果. 只有终端出现下面这行才表示标定成功:

```text
[pn] calibration complete; press A to follow
```

随后在预览中检查站姿, 双脚朝向和双手姿态, 抬臂, 张合手指, 确认与实际动作对应. 明显扭曲或偏转时检查穿戴后重新按 `C`. 出现 `calibration failed` 时先按提示处理再重试. 此时**不要提前按 A**, 跟随属于第 3 节.

### 1.8 就绪检查

全部通过后, 系统才算进入可录制状态.

```mermaid
flowchart TB
    subgraph PCside["电脑端"]
        K1["终端无 SDK / ROS 接口 / 录制服务错误"]
        K2["预览可见人体与机器人目标"]
        K3["输入数据持续有效"]
        K4["发布许可已开启"]
    end
    subgraph Robot["机器人端"]
        K5["四个 screen 会话在运行"]
        K6["推理已开始, 站姿正常"]
    end
    K7["录制状态 idle"]
    K1 & K2 & K3 & K4 & K5 & K6 --> K7 --> OK(["可开始录制"])
```

| # | 检查项 | 通过标准 | 位置 |
| :-: | --- | --- | --- |
| 1 | 终端日志 | 没有 SDK, ROS 接口, 录制服务连接错误 | 电脑终端 |
| 2 | 输入设备 | PN-Link: 已连接并采集, 无持续报错或断流; 若用 DJ06, 终端出现 `[dj06] connected address=...` 并打印按键映射. PICO: 身体和左右手柄均有有效输入 | 电脑终端 |
| 3 | 实时预览 | 能看到人体和机器人目标模型, 缓慢活动身体与手部, 姿态对应且无明显抖动 | 浏览器 |
| 4 | 标定 | PN-Link 已出现 `calibration complete`; PICO 已在头显内校准 | 电脑终端 |
| 5 | 发布许可 | 已开启(启动参数 `--publish`), 机器人保持正常站姿 | 电脑终端 / 预览 |
| 6 | 机器人端 | 四个 screen 会话在运行, 推理已开始 | 板端 |
| 7 | **录制状态** | **显示 `idle`**, 没有接口缺失或服务未连接提示 | 终端 / 预览 |

预览地址:

| 输入设备 | 预览地址 |
| --- | --- |
| PN-Link | [http://127.0.0.1:8083](http://127.0.0.1:8083) |
| PICO | [http://127.0.0.1:8082](http://127.0.0.1:8082) |

端口被占用时以终端打印的实际地址为准.

预览中的机器人是**目标姿态**, 不是机器人反馈; "发布成功"只表示本机已调用发布接口, 不表示机器人已收到并执行. 当前也没有软件侧硬件急停, 复原和关闭发布许可不能替代机器人侧急停.

需要确认机器人确实收到目标时, 在板端另开终端核对:

```bash
cd ~/rp1_deploy_wbc
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo --once /recording/status
ros2 topic hz /tracking/current_reference
ros2 topic hz /dexhand_left/cmd
ros2 topic hz /dexhand_right/cmd
```

电脑允许发布且输入正常时, 身体和双手目标默认约 50 Hz; 录制状态应为 `idle`. 排查期间**不要**用 `ros2 topic pub` 向身体或灵巧手控制话题发送测试数据.

**到此启动流程结束.** 之后的开始录制, 跟随, 复原, 保存见第 3 节.

### 1.9 启动阶段常见问题

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 机器人上电后 EGO 掉线 | 带着 EGO USB 上电, USB Hub 掉线 | 拔掉 EGO USB, 重新上电, 启动完成后再插回, 然后再启动 `--ego` 采集 |
| `start_rp1_teleop.sh` 拒绝启动 | 已有 `capture_session` 或 `/recorder` | 先查日志, 确认已运行的组件, 不要重复启动 |
| 灵巧手无响应或动作异常 | 供电, CAN 接线, 未回零 | 方向键上 / 下单独回零后重测; 仍异常查 `dexhand_session` 日志, 暂不继续 |
| PN-Link ping 不通 | 充电宝, 网线, 电脑有线网卡 IP | 逐项检查, 通后再穿戴 |
| 动捕服传感器不亮 | 接头松动 | 检查传感器及相连线缆接头, 亮灯恢复后再标定 |
| DJ06 已配对但程序无响应 | 未连接, 无读取权限, 启动后才连接 | 确认系统显示已连接, 蓝牙连接或重连后重启程序, 临时可用键盘 |
| PICO 客户端没有 `WORKING` | PC Service 未运行, 地址填错, 未勾选 Send | 检查 PC Service, PC Server 地址, `Send`, 再 `Reconnect` |
| PICO 已连接但没有身体数据 | 追踪器未连接 / 未校准, 未选 `FullBody` | 检查追踪器, 头显校准和 FullBody; 确认只有一个 SDK 采集进程 |
| 录制状态 `unknown` 或接口导入失败 | `CAPTURE_SETUP` 错误, Python 或 ROS 版本不匹配, 板端 `/recorder` 未启动, domain 不一致 | 核对 `CAPTURE_SETUP`, `ROS_DOMAIN_ID`, 板端 `capture_session` 和 DDS 网口 IP |
| 预览在动, 机器人不动 | 发布许可关闭, 板端未使能或未推理, DDS 网口 IP 不符 | 检查键盘 `E` 状态, 板端手柄状态, `fastdds_robot_link.xml` 地址 |
| ROS 导入失败 | 未执行 `ros_humble`, 使用了默认 Python 3.11 | 按 1.6 的命令重新加载环境 |

重新校准或更换传感器位置后, PICO 需重新校准并**重启电脑端程序**; PN-Link 需重新按 `C` 标定. 录制过程中的异常处理和退出顺序不属于本节范围.


[← 返回总览](../README.md)

[下一 Part: 数据链路与系统事实 →](./02-data-flow.md)
