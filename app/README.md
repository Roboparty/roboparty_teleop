# 数据采集系统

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

通过 SSH 在**机器人板子**上执行. 地址和目录以现场部署为准, 下面是当前默认值.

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

本节使用板端手柄键位. 电脑端采集键位见 2.5 和 4.4.4. 例如, 板端手柄 `X` 切换电机使能 / 失能, `B` 切换推理启停. 电脑键盘和采集页的 `X` 是复原, `B` 是开始录制.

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

![PC Server 图标](../rp_teleop/docs/assets/pico_sop/01-pc-server.png)

**② 佩戴脚部追踪器**

按现场位置固定追踪器, **灯朝上**, 绑带贴合不晃动. 唤醒追踪器和左右手柄, 戴好头显, 确认左右设备均已连接.

![脚部追踪器佩戴位置](../rp_teleop/docs/assets/pico_sop/06-trackers.png)

**③ 头显内校准身体**

1. 打开 **PICO 体感追踪器** 页面, 确认本次佩戴的追踪器都已连接, 点击 "校准" 或 "重新校准".
2. 按头显提示完成站姿和动作, 过程中保持绑带位置不变.
3. 等待校准完成, 确认虚拟人体稳定跟随, 双脚方向, 站立高度和肢体姿态正常.

![确认追踪器连接并进入校准](../rp_teleop/docs/assets/pico_sop/07-tracker-panel.png)

![按头显提示完成身体校准](../rp_teleop/docs/assets/pico_sop/08-calibration.png)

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

电脑上用 `ip -br -4 address` 查看地址, 填写与 PICO 无线网络互通的那块网卡. **不要填机器人板子的地址**, 截图中的地址仅为示例. `High Acc` 和 `Switch w/ A Button` 保持不勾选; `Remote Vision` 和 `Data Collection` 保持关闭. 头显的 `Data Collection` 不是本系统的录制开关, 录制由机器人板端服务完成.

![选择 FullBody](../rp_teleop/docs/assets/pico_sop/09-client-options.png)

等待状态显示 **`WORKING`**, 且 FPS 持续更新, 保持客户端运行.

![状态 WORKING](../rp_teleop/docs/assets/pico_sop/10-client-ready.png)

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
export CAPTURE_SETUP=/home/wsy/data/cwl/code/roboparty_capture/install/teleop_interfaces/setup.bash
```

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
| ![V-Pose](../rp_teleop/docs/assets/pnlink_sop/v_pose.webp) | ![B-Pose](../rp_teleop/docs/assets/pnlink_sop/b_pose.webp) |
| 双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45° | 保持双手并拢, 拇指与四指约 45°, 到达图中姿势 |

设备也可能要求以下动作, 以终端提示为准:

| 动作 | 要点 | 示意 |
| --- | --- | --- |
| T-Pose | 双臂向两侧水平展开, 掌心向下 | ![T-Pose](../rp_teleop/docs/assets/pnlink_sop/t_pose.webp) |
| A-Pose | 双臂自然下垂, 双脚平行与肩同宽, 脚尖朝前 | ![A-Pose](../rp_teleop/docs/assets/pnlink_sop/a_pose.webp) |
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

## 2 数据链路

本节说明系统中**有哪些数据**, 它们**何时产生**, **从哪里来, 到哪里去**, **途中经过哪些节点**, 以及各自的**特性**(频率, 格式, 单位, 新鲜度, 可靠性). 第 1 节的每一步启动操作, 都是在打通本节的某一段链路.

### 2.1 总览

#### 四条数据流

系统中同时存在四条方向和用途不同的数据流:

| 数据流 | 方向 | 内容 | 是否落盘 |
| --- | --- | --- | --- |
| **目标流** | 人 → 电脑 → 机器人 | 人体动作经重定向后得到的身体和双手目标 | 否, 但机器人端录制会记下 |
| **控制流** | 操作员 → 电脑 → 机器人 | 跟随, 复原, 标定, 发布开关, 开始 / 停止录制等指令 | 否 |
| **录制流** | 机器人 → 机器人磁盘 → 电脑磁盘 | 关节, IMU, 策略目标, 双手命令, EGO 视频等 | **是**(MCAP) |
| **观测流** | 电脑 → 操作员 | 浏览器预览, 终端状态, 性能日志 | 仅性能日志 |

#### 全链路图

```mermaid
flowchart LR
    subgraph IN["输入设备"]
        PN["PN-Link 动捕<br/>身体 + 双手关节"]
        PICO["PICO 头显<br/>身体 + 手柄 + 追踪器"]
        CTL["控制设备<br/>键盘 / DJ06 / Xbox 手柄"]
    end

    subgraph PC["采集电脑 (rp_teleop, 五个进程)"]
        SRC["source<br/>单一采集 owner"]
        WK["body / left / right<br/>worker 重定向"]
        MAIN["主进程<br/>RuntimePolicy + 发布"]
        REC["录制客户端"]
        VIEW["Viser 预览"]
    end

    subgraph RB["机器人板端 (ROS 2 Jazzy)"]
        WBC["WBC 推理<br/>inference_session"]
        HAND["灵巧手驱动<br/>dexhand_session"]
        CAP["capture_recorder<br/>capture_session"]
        DISK[("板端磁盘<br/>MCAP session")]
    end

    LOCAL[("电脑磁盘<br/>recordings/")]
    BROWSER["浏览器"]

    PN -->|"UDP 原始关节"| SRC
    PICO -->|"无线 → PC Service → SDK"| SRC
    SRC --> WK --> MAIN
    CTL -->|控制事件| MAIN
    MAIN ==>|"/tracking/current_reference<br/>/dexhand_left/cmd<br/>/dexhand_right/cmd"| WBC
    MAIN ==> HAND
    MAIN --> VIEW --> BROWSER
    CTL -->|"开始 / 停止录制"| REC
    REC <-->|"/recording/start, stop<br/>/recording/status"| CAP
    WBC -.->|"/action /joint_states /imu"| CAP
    MAIN -.->|目标话题| CAP
    HAND -.-> CAP
    CAP --> DISK
    DISK -->|"SSH + rsync, SHA256"| LOCAL
```

图中粗实线是目标流, 细实线是控制流和观测流, 虚线是被录制的数据, 最后一段是落盘后的下载.

**两个关键事实**:

1. **电脑到机器人是单向的.** 电脑只发布目标话题, 没有机器人关节反馈回到重定向环节, 当前也没有闭环控制和硬件急停. 机器人回传给电脑的只有**录制状态**.
2. **录制数据在机器人端产生, 不在电脑端.** 电脑只是发出开始 / 停止请求并显示状态, 数据文件保存在机器人板端, 保存后需要手动下载到电脑.

### 2.2 数据产生的时机

下面按第 1 节的启动流程和 3.3 的单段采集流程, 说明各类数据从什么时候开始产生.

```mermaid
sequenceDiagram
    autonumber
    participant O as 操作员
    participant D as 输入设备
    participant P as 电脑端程序
    participant R as 机器人板端
    participant F as 磁盘

    Note over R: 1.3 启动 capture_session, 录制服务进入 idle
    Note over O,D: 1.5 接入设备 (PICO 在 1.5.2 头显内校准, 然后开启 Send)
    Note over P: 1.6 启动电脑端程序 (--publish --recording)
    D->>P: 读取原始人体数据 (PN 随程序启动自动采集)
    P->>R: 站姿目标 (尚未跟随)
    Note over O,P: 1.7 仅 PN 标定, 1.8 两种设备均做就绪检查
    R-->>P: /recording/status = idle
    O->>P: 开始录制 (3.3)
    P->>R: /recording/start
    R->>F: 按本次配置写入 MCAP (见 2.9)
    R-->>P: /recording/status = recording
    O->>P: A 接入跟随 → 执行任务动作
    O->>P: X 复原 → 等待恢复站姿并张手
    O->>P: 停止录制
    P->>R: /recording/stop
    R-->>P: saving → idle, result = saved
    O->>F: ./record 下载到电脑
```

| 阶段 | 开始产生的数据 | 说明 |
| --- | --- | --- |
| 1.3 板端启动 | 录制状态 `idle` | 录制服务就绪, **此时没有任何数据被记录** |
| 1.5 接入设备 | PICO 人体原始数据 | PICO 在 1.5.2 完成头显校准, 客户端开启 `Send` 后持续上报 |
| 1.6 电脑端启动 | 人体输入, 站姿目标, 终端和预览数据 | PN-Link 自动开始采集, PICO 通过 SDK 接收数据; `--publish` 使程序启动即发布站姿目标 |
| 1.7 标定 | PN 标定结果 | 标定完成前不应按 A |
| 板端确认开录(3.3) | **录制数据** | 录制开始写入板端磁盘, 看到 `recording` 后才按 A |
| 按 A 之后(3.3) | 跟随目标 | 目标由人体数据驱动, 身体经 2 秒, 双手经 0.3 秒过渡接入 |
| 复原完成后停录(3.3) | 最终录制结果 | `result=saved` 的 session 可通过 `./record` 下载, 异常结果按 3.6.4 处理 |

> **采集 ≠ 录制.** PN-Link 动捕采集随程序自动开始, 机器人数据录制需要显式发出开始请求, 二者是两个独立状态. 跟随, 发布许可, 录制三者也互相独立.

### 2.3 输入层: 人体数据从哪里来

输入层只有一个**采集 owner**(source 进程), 独占 SDK, 负责读取原始数据, 校验, 打时间戳和代次, 再分发给下游. 两种输入设备二选一.

#### PN-Link 动捕

```mermaid
flowchart LR
    A["PN-Link 传感器<br/>身体 + 手套"] --> B["主节点<br/>10.42.0.202:8080"]
    B -->|"网线, UDP"| C["电脑 10.42.0.101:8002<br/>PN SDK wrapper"]
    C --> D["source 进程<br/>复制原始关节记录"]
    D --> E["PNFrame<br/>timestamp_ns, generation<br/>body, hands"]
    F["命令 N / F / C / R"] -.->|"同一 owner 串行执行"| C
```

| 项目 | 内容 |
| --- | --- |
| 产生时机 | 程序启动后**自动开始**(`auto_start_capture: true`); 键盘 `F` 停止, `N` 恢复 |
| 采集频率 | 100 Hz 轮询(`source.rate_hz`), 按固定截止时间调度, 超时跳过时隙, 不追赶旧帧 |
| 内容 | 身体关节, 以及左右手各 20 个局部手关节 |
| 单个关节 | `position`(SDK 原生局部坐标, 厘米), `wxyz` 四元数, `parent` 父节点 |
| 附带信息 | `timestamp_ns` 时间戳, `generation` 数据代次 |
| 传输 | 网线 UDP, 电脑接收地址 `10.42.0.101:8002` |
| 反向数据 | 电脑通过同一个 owner 向设备发送开始 / 停止采集, 标定, 恢复手姿态命令 |

**数据代次(generation)**: 重连, 标定, 采集重启或源时钟倒退时代次加一, 下游据此清除历史和滤波状态, 避免新旧数据混用.

#### PICO

```mermaid
flowchart LR
    A["头显 + 左右手柄<br/>+ 脚部追踪器"] -->|"FullBody 合成人体<br/>勾选 Send"| B["头显 XRoboToolkit 客户端"]
    B -->|"无线网络"| C["电脑 PC Service"]
    C --> D["xrobotoolkit_sdk<br/>Python 扩展"]
    D -->|"callback"| E["source 进程<br/>按键边沿 + 手部六点"]
```

| 项目 | 内容 |
| --- | --- |
| 产生时机 | 客户端显示 `WORKING` 且 `Send` 已勾选后持续上报 |
| 采集方式 | SDK callback, 配置节拍 50 Hz(`source.rate_hz`); callback 不可用时启动报错 |
| 身体 | 头显, 手柄, 脚部追踪器合成的全身人体姿态 |
| 手 | controller 模式: 左右手柄的 `trigger`, `grip` 两个数; skeleton 模式: 26 点骨骼手 |
| 按键 | 手柄按键(右 A / 右 B / 左 X / 左 Y)在输入适配器中提取为**边沿事件** |
| 时间戳 | 旧版 SDK 缺少单侧独立时间戳, 此时根据位姿, trigger / grip, 按键变化判断是否为新数据, 手柄完全静止时可能被保守判为过期 |

### 2.4 电脑端处理层: 原始数据如何变成目标

#### 进程与数据流

电脑端遥操程序由**五个进程**组成: 主进程, source, body, left, right. SDK, MuJoCo, DexPilot 等原生资源各自在所属进程内初始化, 进程之间不传递对象.

```mermaid
flowchart TB
    SRC["<b>source</b><br/>唯一采集 owner<br/>身体先于双手分发"]
    SRC -->|"body 最新原始帧"| B["<b>body worker</b><br/>预处理 → PreparedBody → IK"]
    SRC -->|"left 最新原始帧"| L["<b>left worker</b><br/>FK / 六点 → PreparedHand → DexPilot"]
    SRC -->|"right 最新原始帧"| R["<b>right worker</b><br/>FK / 六点 → PreparedHand → DexPilot"]
    B -->|"TargetCandidate"| M
    L -->|"TargetCandidate"| M
    R -->|"TargetCandidate"| M
    EV["控制事件队列"] --> M
    M["<b>主进程</b><br/>RuntimePolicy 决策<br/>→ 同周期 ROS 发布"]
    M --> ROS["ROS 2 目标话题"]
    M -->|"发布后整理 TargetSnapshot"| VZ["Viser 预览"]
```

#### 各节点的处理

| 节点 | 输入 | 处理 | 输出 |
| --- | --- | --- | --- |
| source | 设备原始数据 | 校验, 复制原始关节, 维护时间戳和代次, 分发 | 三路最新原始帧 |
| body worker | 原始身体帧 | PN: 坐标转换, 标定目标, 单步 mink IK; PICO: 人体预处理, GMR 重定向 | 身体候选: 根位姿 + 28 关节角 |
| left / right worker | 原始手部帧 | 局部 FK, 取手腕局部**六点**, DexPilot 求解, 联动查表, 换算 counts | 手候选: 六路 counts |
| 主进程 | 三路候选, 控制事件 | 状态机决策, 过渡, ROS 发布, 整理预览 | ROS 消息, TargetSnapshot |

**手部的两种来源**:

| 模式 | 适用 | 数据路径 |
| --- | --- | --- |
| skeleton | PN-Link 必用, PICO 可选 | 局部骨架 → 手腕局部六点 → DexPilot → 六个主动角(弧度) → 线性映射 → 六路 counts |
| controller | PICO 默认 | `trigger` / `grip` → 张开 / 抓握 / 捏合预设 → 六路 counts |

骨骼手六点按 `wrist, thumb, index, middle, ring, pinky` 排列, 单位为米, 手腕位置为零. 求解结果的六路顺序固定为 `finger11, finger12, finger21, finger31, finger41, finger51`.

#### 处理层的数据特性

| 特性 | 说明 |
| --- | --- |
| **有界单槽邮箱** | 进程之间用只保存最新一帧的邮箱传递数据, 新帧**覆盖**中间帧. 算得慢时丢帧而不是排队, 不补算历史 |
| **三路独立** | 身体, 左手, 右手各自有独立的 worker, 新鲜度和恢复状态. 一路失效不影响其他两路 |
| **不保证同一采样时刻** | 身体与双手分别取各自最新帧, 显示时校验时效和采集批次, 但不保证来自同一时刻 |
| **求解频率** | PN 身体按 `solve_hz`(当前 50 Hz) 限制求解启动间隔; PICO 身体由新输入驱动; 手 worker 空闲时每 2 ms 检查一次输入 |
| **历史清除** | 代次变化, 输入无效, 超时, 求解失败时, 对应通路的滤波和求解历史被清除 |
| **失败隔离** | 求解失败不会抹掉已成功准备好的人体骨架(预览仍可显示) |

PN 身体与 PICO 身体的重定向算法不同, 差异见下表:

| 对比项 | PN-Link | PICO |
| --- | --- | --- |
| 身体重定向 | 分段标定目标 + 单步 MuJoCo / mink IK | GMR |
| 地面处理 | `root_z_offset_m` 补偿根高度, IK 内有足底地面约束 | 启动时用最低点 bootstrap(前 30 个有效新帧) |
| 标定 | 终端 `C`, 设备内完成 | 头显内校准 |
| 手 | 25 点骨架展示, 六点求解 | 手柄 trigger / grip 或 26 点骨架 |

### 2.5 控制层: 操作员指令如何进入系统

控制事件与数据流**相互独立**: 即使没有输入数据, 按键也能被处理.

```mermaid
flowchart LR
    K["键盘<br/>启动终端"] --> Q
    J["DJ06<br/>/dev/input/event*"] --> Q
    G["Xbox 手柄<br/>evdev"] --> Q
    P["PICO 手柄按键<br/>SDK 边沿"] --> Q
    Q["控制事件队列<br/>容量 256"] --> M["主进程<br/>排序, 去重, 串行处理"]
    M --> POL["RuntimePolicy<br/>A / X / E 状态"]
    M --> REC["录制客户端<br/>开始 / 停止录制"]
    M --> PNC["PN 命令 N / F / C / R<br/>转交 source owner"]
```

| 项目 | 内容 |
| --- | --- |
| 事件结构 | 来源, 序号, 单调时间, 动作 |
| 触发方式 | 按下触发一次, 长按不重复; 启动或重连时已按住的键需松开再按 |
| 处理方式 | 主线程对本轮已收到的事件排序, 去重, 串行处理 |
| 队列溢出 | 队列容量 256, **溢出会停止运行** |
| 设备断开 | DJ06 与 Xbox 手柄断开后键盘仍可用; Xbox 每秒重新查找设备, DJ06 需重启程序识别 |

控制事件对应的动作. 同一动作在不同设备上的按键不同, 对照见下方映射表:

| 动作 | 去向 | 作用 |
| --- | --- | --- |
| 跟随 | RuntimePolicy | 接入当前**新鲜, 有效, 当前代次**的候选 |
| 复原 | RuntimePolicy | 在当前目标的 XY / yaw 处恢复站姿并张手 |
| 发布许可开关 | RuntimePolicy | 只门控目标是否发给机器人, 不停止采集, 计算和预览 |
| 开始录制 / 停止并保存 | 录制客户端 | 发起 ROS 服务请求, 见 2.8 |
| 标定 / 开始采集 / 停止采集 / 恢复手姿态 | PN source owner | 作为设备命令串行执行(仅 PN-Link) |

**各设备的按键对照**:

| 动作 | 键盘(启动终端) | DJ06 | Xbox 手柄(电脑端, `--gamepad`) | PICO 手柄 |
| --- | :-: | :-: | :-: | :-: |
| 跟随 | `A` | 实体 A | `A` | 右 `A` |
| 复原 | `X` | 实体 B 短按 | `X` | 左 `X` |
| 开始录制 | `B` | 右滑 | `B` | 右 `B` |
| 停止并保存 | `S` | 左滑 | `Y` | 左 `Y` |
| 发布许可开关 | `E` | 无 | 无 | 无 |
| 标定(仅 PN-Link) | `C` | 下滑 | 方向键下 | 无, 在头显内校准 |
| 开始 / 停止 PN 采集, 恢复手姿态 | `N` / `F` / `R` | 无 | 无 | 无 |

开始 / 停止录制还需要启动参数 `--recording`. **`S` 只是键盘上的停止键**, 手柄(Xbox 和 PICO)只有 `A` `B` `X` `Y`, 停止录制对应的是 `Y`. 板端机器人手柄的 X, A, B 是另一套功能(使能, 复位, 推理), 不在上表中.

### 2.6 发布层: 目标如何发给机器人

#### 决策与节拍

主进程拥有**唯一**的控制和发布节拍(`runtime.tick_hz`, 当前 50 Hz). 每个周期依次完成: 取三路最新候选 → 处理控制事件 → 状态机决策 → 立即调用 ROS 发布 → 整理预览和诊断. 周期内耗时超出时跳过时隙, **不补发历史目标**.

```mermaid
stateDiagram-v2
    [*] --> 站姿: 程序启动
    站姿 --> 过渡接入: A (候选新鲜, 有效)
    过渡接入 --> 跟随: 过渡结束
    跟随 --> 复原过渡: X
    复原过渡 --> 站姿: 过渡结束
    跟随 --> 该路保持: 输入超时 / 失效
    该路保持 --> 复原过渡: X
    该路保持 --> 过渡接入: 输入恢复后重新 A
```

| 状态 | 发布的目标 |
| --- | --- |
| 站姿 | 配置的站姿, 双手张开 |
| 过渡 | 从当前目标平滑过渡, 身体 2000 ms(PN 与 PICO 相同), 双手 300 ms |
| 跟随 | 候选目标, 并保留相对 A 接入时刻的 XY / yaw 对齐变换 |
| 该路保持 | 该路保持最后目标并**停止跟随发布**, 其他健康的通路继续 |

#### 时效约束

数据是否"新鲜"由多层期限共同保证, 过期数据不会被发布:

| 参数 | PN-Link | PICO | 含义 |
| --- | --- | --- | --- |
| `source.rate_hz` | 100 | 50 | 采集节拍 |
| `runtime.tick_hz` | 50 | 50 | 控制与发布节拍 |
| `timeout_ms`(身体 / 左手 / 右手) | 300 | 1000 | 超过该时间没有新数据, 该路判为失效 |
| `output_lease_ms` | 100 | 100 | 决策租约, 发布前复核, 超期不再重复发送旧决策 |

PICO 的超时更宽, 是因为旧版 SDK 的手柄新鲜度判断较保守. 输入失效后恢复, 人体和候选会自动恢复, 但**需要重新按 A** 才继续跟随; 无有效输入时按 A 不会预约后续恢复.

**发布许可 E**: 只决定目标是否发给机器人. `--publish` 使 E 在启动时为开启, 此时站姿目标即开始发布. 关闭 E 后采集, 计算, 预览继续更新.

> 已交给 DDS 的消息**无法撤回**. 关闭发布许可, 复原, 都不等于机器人停机, 机器人可能继续执行最后一个目标. 它们不能替代机器人侧急停.

### 2.7 传输层与机器人端: 目标到达哪里

#### ROS 目标话题

| 话题 | 类型 | 内容 | QoS |
| --- | --- | --- | --- |
| `/tracking/current_reference` | `Float32MultiArray`, 35 项 | 根位置 xyz(米) + 根姿态四元数 wxyz + 28 个关节角(弧度) | RELIABLE, VOLATILE, KEEP_LAST(21) |
| `/dexhand_left/cmd` | `Int32MultiArray`, 6 项 | 左手六路电机 counts, 范围 0 到 10000 | RELIABLE, VOLATILE, KEEP_LAST(1) |
| `/dexhand_right/cmd` | `Int32MultiArray`, 6 项 | 右手六路电机 counts | 同左手 |

- **发布频率**: 与主循环相同, 有效输入下默认约 **50 Hz**, 可在板端用 `ros2 topic hz` 核对.
- **counts**: 10000 表示硬件满行程, 六路固定正向, 没有逐电机反向.
- **四元数顺序**: 统一为 `wxyz`.
- **每路可单独关闭**: 在 YAML 的 `ros.body / left / right.enabled` 中配置, 关闭的通路不创建 publisher.
- **修改话题名**需同时调整机器人订阅端, 以及录制的话题映射.

#### 网络传输

```mermaid
flowchart LR
    A["电脑<br/>192.168.137.10"] -->|"网线<br/>Fast DDS, RELIABLE"| B["机器人板端<br/>192.168.137.250"]
```

| 项目 | 内容 |
| --- | --- |
| 协议 | ROS 2 DDS(电脑端 Humble, 板端 Jazzy, 通过 Fast DDS 互通) |
| 域 | 两端统一 `ROS_DOMAIN_ID=0`, `ROS_LOCALHOST_ONLY=0` |
| 网口绑定 | 电脑端通过 `fastdds_robot_link.xml` 的白名单限定使用机器人网口, 地址必须是电脑**该网口**的 IP |
| 方向 | 目标话题电脑 → 机器人; 录制状态机器人 → 电脑 |

多网卡环境下能 ping 通或能列出话题, 不代表 DDS 数据能双向到达, 网口地址不匹配时的表现是**预览在动, 机器人不动**.

#### 机器人端的接收与执行

```mermaid
flowchart LR
    T1["/tracking/current_reference"] --> W["inference_session<br/>身体驱动 + WBC 推理"]
    W -->|"/action<br/>平滑下发前的 WBC 目标"| M["电机"]
    T2["/dexhand_left/cmd<br/>/dexhand_right/cmd"] --> H["dexhand_session<br/>双手驱动"]
    H -->|"CAN: 左 can0, 右 can3"| F["灵巧手"]
    PAD["板端手柄<br/>joy_session"] -->|"使能 / 复位 / 推理 / 手测试"| W
    PAD --> H
```

- 身体: `/tracking/current_reference` 是**参考**, 经 WBC 推理后输出策略目标 `/action`, 再下发到电机(板端内部细节以 `rp1_deploy_wbc` 为准). 板端手柄使能和开始推理是前提, 否则目标发了也不会产生动作.
- 双手: `/dexhand_*/cmd` 经双手驱动下发, 左手 `can0`, 右手 `can3`, 两只手 node ID 均为 1. 需要先按板端 X 使能完成回零.
- 板端手柄是另一条**独立的控制通道**, 不经过电脑端程序.

> 预览中的机器人是**目标姿态**, "发布成功"只表示电脑端已调用发布接口, 二者都不是机器人反馈.

### 2.8 录制层: 录制指令与状态

录制由**机器人板端**的 `capture_recorder` 服务执行. 电脑端的录制客户端只发送请求并显示状态, 不阻塞目标发布.

```mermaid
sequenceDiagram
    participant O as 操作员
    participant C as 电脑 录制客户端
    participant S as 板端 capture_recorder
    participant D as 板端磁盘

    O->>C: 开始录制
    C->>S: ROS 服务 /recording/start (request_id, task)
    S-->>C: 响应 success, session_id, path
    S-->>C: /recording/status = recording
    S->>D: 按本次配置持续写入录制话题 (见 2.9)
    O->>C: 停止并保存
    C->>S: ROS 服务 /recording/stop (session_id)
    S-->>C: /recording/status = saving
    S->>D: 收尾, 写 session.json 与 metadata.yaml
    S-->>C: /recording/status 返回最终结果 saved 或 incomplete
```

| 数据 | 方向 | 通道 | 内容 |
| --- | --- | --- | --- |
| 开始请求 | 电脑 → 板端 | 服务 `/recording/start` | `request_id`(随机 ID), 任务名 `task`(默认 `teleop`) |
| 停止请求 | 电脑 → 板端 | 服务 `/recording/stop` | `request_id`, `session_id` |
| 录制状态 | 板端 → 电脑 | 话题 `/recording/status` | `state`, `result`, `error`, `elapsed_seconds`, `session_id`, `path`, `missing_topics`, `counts_final` |

**状态机**:

```mermaid
stateDiagram-v2
    [*] --> unknown: 无状态或超过 3 秒未更新
    unknown --> idle: 收到状态
    idle --> starting: 开始录制
    starting --> recording: 板端确认
    starting --> error: 开始失败
    recording --> saving: 停止录制
    saving --> idle: 收尾完成, 核对 result
    saving --> error: 收尾报错, 核对 result
    error --> idle
```

| 项目 | 内容 |
| --- | --- |
| 请求关联 | 每次开始生成新的 `request_id`, 响应和状态按它匹配; 客户端只能停止**自己**发起的录制, 别人的录制只显示 |
| 允许开始 | 仅在连接正常, 状态为 `idle` 或 `error`, 且没有待处理请求时 |
| 状态过期 | 超过 3 秒(`status_timeout_s`)没有状态消息, 显示 `unknown` |
| 请求超时 | 45 秒(`request_timeout_s`); 超时表示结果**未知**, 不等于已停止, 不自动换 ID 重开 |
| 停止的含义 | 停止服务返回成功后仍需等待最终状态, 不能据此认为已保存 |
| 退出遥操 | **不会**自动停止板端录制 |

### 2.9 落盘层: 录制了什么数据

#### 录制话题与 EGO 配置

仅用 `--capture` 启动时, 预期录制下表前六路机器人和遥操话题. 加上 `--ego` 时, 再录制后四路 EGO 数据, 共十路. 段验收和回放质检按本次录制的预期话题检查, 参见 3.3.1 和 3.5.3.

| 话题 | 内容 | 产生位置 | 与遥操的关系 |
| --- | --- | --- | --- |
| `/joint_states` | 机器人关节状态 | 机器人本体 | **实际反馈** |
| `/imu` | 机器人 IMU | 机器人本体 | **实际反馈** |
| `/action` | WBC 策略目标(平滑下发前) | 板端 WBC | 不等于最终电机命令 |
| `/tracking/current_reference` | 身体参考目标 | **电脑端**发布 | 遥操输出的副本 |
| `/dexhand_left/cmd` | 左手六路 counts | **电脑端**发布 | 遥操输出的副本, 不是手指反馈 |
| `/dexhand_right/cmd` | 右手六路 counts | **电脑端**发布 | 同上 |
| `/ego/left/video` | 左目 H264 视频 | EGO 相机 | 第一视角画面 |
| `/ego/right/video` | 右目 H264 视频 | EGO 相机 | 第一视角画面 |
| `/ego/accel` | EGO 加速度 | EGO 相机 | |
| `/ego/gyro` | EGO 角速度 | EGO 相机 | |

```mermaid
flowchart LR
    subgraph PCs["电脑端发布"]
        A1["/tracking/current_reference"]
        A2["/dexhand_left/cmd"]
        A3["/dexhand_right/cmd"]
    end
    subgraph Rbs["机器人板端产生"]
        B1["/joint_states"]
        B2["/imu"]
        B3["/action"]
    end
    subgraph EGO["EGO 相机 (USB)"]
        C1["/ego/left/video<br/>/ego/right/video"]
        C2["/ego/accel<br/>/ego/gyro"]
    end
    A1 & A2 & A3 -->|DDS| REC
    B1 & B2 & B3 --> REC
    C1 & C2 --> REC
    REC["capture_recorder<br/>capture_session"] --> M[("MCAP")]
```

#### 数据特性

- **EGO 四路只存在于 MCAP**, 不会出现在运行中的 ROS 话题列表里, 无法用 `ros2 topic list` 查到.
- **电脑端发布的三路是目标副本**: 它们是板端录制时*收到*的目标, 能说明"发了什么", 不能说明机器人"做到了什么". 关节反馈和 IMU 才是实际状态.
- **时间戳**: 录制以板端接收时间(MCAP `log_time`)建立时间轴. EGO 与机器人时钟**没有自动跨设备同步**, 接收时间一致不能证明物理同步.
- **完整性**: `saved` 只表示正常收尾, 不保证所有预期数据齐全或全程无丢包. 需另外核对 `counts_final: true`, `missing_topics: []` 和各话题的 `message_counts`.
- **`incomplete`**: EGO 断流, 写盘失败, 队列溢出等情况下会得到 `incomplete`, 数据保留, 需要排查.

#### 文件结构与位置

| 项目 | 内容 |
| --- | --- |
| 板端位置 | `~/rp1_deploy_wbc/recordings/raw/<session>/`, 以状态中的 `path` 为准 |
| session 名称 | 形如 `20261103_110858_931f78f7`(开始日期 + 时间 + 随机后缀) |
| 目录内容 | `session.json`(元数据, 含开始 / 关闭时间), `bag/`(MCAP 文件和 `metadata.yaml`) |
| 交接要求 | 保留**整个目录**, 不要只拷贝 MCAP |

### 2.10 回传层: 数据如何从机器人到电脑

`saved` 的录制仍在板端, 可通过 `./record` 下载到电脑, 再离线回放检查. 下载**不会**自动发生, 也不依赖 ROS. `incomplete` 的保留和取证见 3.6.4.

```mermaid
flowchart LR
    A[("板端<br/>recordings/raw/&lt;session&gt;")] -->|"SSH + rsync<br/>先读源端 SHA256"| B[".incoming/&lt;session&gt;<br/>暂存, 可续传"]
    B -->|"逐文件校验<br/>大小 + SHA256"| C[("raw/&lt;session&gt;<br/>校验完成的原始数据")]
    C --> D["transfers/&lt;session&gt;.json<br/>传输记录"]
    C -->|"解码 + 生成缓存"| E["replay/&lt;session&gt;<br/>replay.rrd + report.json"]
    E --> F["Rerun 窗口<br/>曲线 + 双目视频 (启用 EGO 时)"]
```

本机目录结构(位于 `rp_teleop/recordings/`):

```text
recordings/
  .incoming/<session>/      暂存与续传, 尚未交付
  raw/<session>/            校验完成的原始目录: session.json, bag/
  replay/<session>/         replay.rrd, report.json
  transfers/<session>.json  最近一次传输的来源与完整文件哈希
```

| 环节 | 特性 |
| --- | --- |
| 传输方式 | SSH 读取机器人文件, rsync 传输; 默认 `robo@192.168.137.250:/home/robo/rp1_deploy_wbc/recordings/raw` |
| 完整性 | 传输前后各读取一次源端 SHA256, 确认源录制没有变化, 再逐文件比对本地, 通过后才移入 `raw/` |
| 可恢复 | 中断后重新选择同一段即可续传, 机器人上的原始文件保留 |
| 只读 | 下载不删除机器人文件, 也不修改源端元数据 |
| 范围 | `./record` 仅下载元数据可读取的 `saved` 段 |
| 回放 | 离线读取本机文件, 不加载 ROS, 不向机器人发送任何指令; 以 MCAP `log_time` 为相对时间轴, 保留原始采样点, 不降采样 |
| 新鲜度标注 | 普通话题超过 100 ms, 双手超过 250 ms 没有新样本, 质量状态记为 0 并在曲线中断开 |
| 报告 | `report.json` 记录输入哈希, 每路频率, 最大间隔, 序号缺口, 视频帧数和告警 |

回放中三路关节曲线的含义: `reference`(绿)是 `/tracking/current_reference`, `wbc`(黄)是 `/action`, `actual`(蓝)是 `/joint_states`. `status=complete` 只代表缓存完整生成, **不代表数据适合训练**, 质量仍需看报告和曲线.

### 2.11 观测层: 操作员如何看到数据

```mermaid
flowchart LR
    M["主进程<br/>TargetSnapshot"] --> V["Viser 观察线程<br/>异步渲染"]
    V -->|"render_hz 30"| B["浏览器预览<br/>PN :8083 / PICO :8082"]
    M --> T["终端<br/>按键表, 状态, 录制结果"]
    M --> L["性能日志<br/>logs/performance/*.log"]
    R["录制客户端"] --> T
    R --> B
```

| 观测通道 | 内容 | 特性 |
| --- | --- | --- |
| Viser 预览 | 人体骨架, 机器人**目标**模型, 运行模式, 发布许可, 三个通道状态, 录制状态, 实时链路指标 | 对遥操和录制状态只读, 可调整视角等显示设置. 独立线程异步渲染, 不影响发布. 约 30 Hz, 链路面板 5 Hz 刷新 |
| 终端 | 启动开关, 按键表, 按键处理结果, 录制请求和保存结果 | 键盘控制必须在**该终端**操作 |
| 性能日志 | 每个进程每秒一行汇总: 频率, 最大间隔, 数据年龄, 各阶段耗时 | 写入 `logs/performance/{source,body,left,right,runtime}.log`, 每个文件最多 5 MiB, 保留两份备份 |

预览中的**实时链路**面板会显示三路输入 Hz, 输入距今 ms, 发布 Hz 和本机发布延迟. 其中本机发布延迟只统计从本机收到输入到调用发布接口的时间, **不含**设备无线传输, 浏览器渲染和机器人接收执行. 配置文件中的频率是设定值, 不等于实测值, 实际频率以面板和性能日志为准.

### 2.12 数据特性汇总

#### 全部数据一览

| 数据 | 源头 | 产生时机 | 经过节点 | 目的 | 频率 / 周期 | 载体 |
| --- | --- | --- | --- | --- | --- | --- |
| PN 原始关节 | PN-Link 传感器 | 程序启动后自动 | 主节点 → UDP → source | body / left / right worker | 100 Hz | 局部关节 cm + wxyz + parent |
| PICO 原始人体与手 | 头显, 手柄, 追踪器 | 客户端 `Send` 后 | 无线 → PC Service → SDK → source | worker | 50 Hz | 位姿, 六点 / trigger, grip |
| 控制事件 | 键盘, DJ06, Xbox, PICO 手柄 | 按键时 | 事件队列 → 主进程 | RuntimePolicy / 录制客户端 / PN source | 事件触发 | 来源, 序号, 动作 |
| 身体目标 | body worker | 输入有效后 | IK → 主进程决策 | `/tracking/current_reference` | 约 50 Hz | 35 个 Float32 |
| 双手目标 | left / right worker | 输入有效后 | DexPilot → 主进程决策 | `/dexhand_left/cmd`, `/dexhand_right/cmd` | 约 50 Hz | 6 个 Int32(0 到 10000) |
| 站姿目标 | 主进程 | 启动 / 复原 | 主进程 | 同上三个话题 | 约 50 Hz | 同上 |
| 录制请求 | 录制客户端 | 开始 / 停止录制 | ROS 服务 | 板端 capture_recorder | 事件触发 | request_id, session_id |
| 录制状态 | capture_recorder | 持续 | `/recording/status` | 电脑录制客户端, 终端, 预览 | 持续 | state, result, path 等 |
| 录制数据(六路, 启用 EGO 时十路) | 机器人和遥操话题, 可选 EGO | 录制期间 | capture_recorder | 板端 MCAP | 各话题自身频率 | MCAP |
| 回传数据 | 板端 session | 下载时 | SSH + rsync | 本机 `recordings/raw/` | 一次性 | 原始目录 |
| 预览数据 | 主进程 | 持续 | Viser | 浏览器 | 约 30 Hz | 只读场景 |

#### 数据语义与边界

| 容易误解的点 | 实际含义 |
| --- | --- |
| 预览里的机器人在动 | 只表示**目标**在更新, 不表示机器人收到或执行 |
| "发布成功" | 只表示电脑已调用发布接口, 不是机器人反馈 |
| 录制状态 `saved` | 正常收尾, 不保证数据齐全, 需核对 `missing_topics` 和消息数 |
| `/dexhand_*/cmd` | 目标命令, 不是手指实际位置 |
| `/action` | 平滑下发前的 WBC 目标, 不等于最终电机命令 |
| 三路输入同时刻 | 身体, 左手, 右手各取最新帧, **不保证**同一采样时刻 |
| 机器人时钟与 EGO 时钟 | 没有自动跨设备同步 |
| 关闭发布许可 / 复原 | 不等于停机, 机器人可能继续执行最后一个目标 |
| 退出遥操程序 | 不会停止板端录制, 数据也不会自动复制回电脑 |
| 下载校验通过 | 只代表复制一致, 不代表数据质量合格 |

#### 容易丢失或失效的环节

| 环节 | 现象 | 原因与处理方向 |
| --- | --- | --- |
| 邮箱覆盖 | 中间帧被丢弃 | 设计如此, 保证低延迟, 不补算历史 |
| 输入超时 | 该路保持并停止发布 | PN 300 ms, PICO 1000 ms; 恢复后需重新 A |
| 控制队列溢出 | 程序停止运行 | 容量 256, 排查按键输入源 |
| DDS 网口不匹配 | 预览动, 机器人不动 | 核对 `fastdds_robot_link.xml` 地址 |
| 录制状态 3 秒无更新 | 显示 `unknown` | 检查板端 `/recorder`, domain, DDS |
| EGO 断流或写盘失败 | 录制 `incomplete` | 数据保留, 检查磁盘和设备 |
| 话题缺失 | `missing_topics` 非空 | 检查推理, 发布许可, 输入和 DDS |

## 3 业务流程

本节面向**采集负责人, 各岗位操作员和数据管理员**, 说明系统进入可录制状态(1.8)之后, **谁**在**什么时候**做**什么**: 一段数据如何采出来, 多段数据如何连续采集, 采到的数据如何回传, 检查, 追溯和清理, 以及出现异常时如何处置. 按键, 话题, 文件结构的技术细节见第 1, 2 节, 这里只给出业务动作, 确认信号和判断规则.

> **本节起点**: 1.8 就绪检查全部通过, 录制状态 `idle`.
> **本节终点**: 数据经过质检, 完成归档或清理, 采集现场安全收尾.

### 3.1 总览

#### 业务术语

| 术语 | 含义 |
| --- | --- |
| **一次数据采集**(一段) | 从**开始录制**到**停止并保存**的一个完整过程, 在板端产生**一个** session 目录, 以 `录制编号` 标识, 如 `20261103_110858_931f78f7` |
| **一个批次** | 一次启动(1.2 - 1.8 只做一遍)之后连续完成的多段采集, 通常对应同一任务, 同一穿戴者, 同一天的一个场次 |
| 采集 / 录制 / 跟随 | 三个**互相独立**的状态: 采集是输入设备在出数据, 跟随是机器人目标由人体驱动, 录制是板端把数据写盘. 只有**录制**产生可交付数据 |
| 采集记录单 | 现场人工填写的台账, 记录每段的任务, 人员, 结果和备注. 系统只保存机器数据, **不保存**这些业务信息, 见 3.3.2 |

#### 业务全景

```mermaid
flowchart LR
    P["<b>第 1 节</b><br/>启动与标定<br/>就绪检查"] --> S["<b>3.3</b><br/>单次采集<br/>开录 → 跟随 → 复原 → 停录"]
    S --> V{"段验收"}
    V -->|"通过, 还有任务"| S
    V -->|"不通过"| X["<b>3.6</b><br/>异常处置 / 重采"]
    X --> S
    V -->|"批次完成"| E["<b>3.4.4</b><br/>批次收尾与退出"]
    E --> D["<b>3.5</b><br/>回传 → 回放质检<br/>→ 归档 / 后处理 / 清理"]
    S -.->|"阶段抽检"| D
```

| 阶段 | 场所 | 主要角色 | 产出 |
| --- | --- | --- | --- |
| 准备(第 1 节) | 现场 | 全体 | 可录制状态 |
| 单次 / 多次采集(3.3, 3.4) | 现场 | 穿戴者, 电脑端操作员, 板端操作员 | 板端 session 目录, 采集记录单 |
| 数据回传与质检(3.5) | 电脑端, 可离线 | 数据管理员 | 本机原始数据, 回放缓存, 质检结论 |
| 归档, 后处理, 清理(3.5) | 电脑端, 板端 | 数据管理员 | 保留的数据集, 释放的空间 |
| 状态监视与异常处置(3.6) | 贯穿全程 | 全体 | 异常记录, 重采决策 |

### 3.2 角色与分工

#### 角色定义

第 1.1 节的三类现场操作角色在采集阶段继续沿用, 另增加两个**业务角色**, 使任务安排和数据责任有明确归属.

| 角色 | 所在位置 | 业务职责 | 使用的控制手段 | 决策权 |
| --- | --- | --- | --- | --- |
| **采集负责人** | 现场 | 确定任务, 动作脚本和目标段数; 安排人员; 审阅记录单; 决定重采, 暂停, 收工 | 无 | 任务范围, 重采, 收工 |
| **采集穿戴者** | 采集区 | 完成标定, 做出遥操作动作; 对自己的就绪状态负责; 用设备发出跟随, 复原, 开录, 停录 | PN: DJ06 / 键盘; PICO: 手柄; 或 Xbox 手柄 | 本人是否就绪, 随时喊停 |
| **板端操作员** | 机器人旁 | **现场安全第一责任人**: 使能 / 失能, 电机复位, 推理启停, 手测试, 急停; 观察机器人是否稳定, 是否跟随; 兜底停止板端录制 | 板端游戏手柄, 板端终端 | **紧急停止, 失能, 终止本次采集** |
| **电脑端操作员** | 电脑前 | 运行遥操程序; 观察预览, 链路面板和录制状态; 控制发布许可 E; 做段验收; 填写记录单 | 现有流程用终端键盘和 Viser 预览(只读), 采集页交互见第 4 节 | 开录和停录的最终确认, 发布许可 |
| **数据管理员** | 电脑前, 采集后 | 数据回传, 回放质检, 追溯, 归档, 后处理, 清理 | `./record` 菜单, 回放工具 | 数据是否合格, 保留还是清理 |

板端手柄指令直接进入板端, 不经过电脑端程序(2.7). 采集设备按键和终端键盘的指令进入电脑端遥操程序(2.5). 第 4 节的采集页通过后端调用电脑端的遥操和录制能力, 板端就绪由电脑端操作员向板端操作员确认后勾选(4.4.2).

#### 职责分工矩阵

R = 负责执行, A = 最终确认, C = 需被告知或配合, 空 = 无关.

| 业务活动 | 负责人 | 穿戴者 | 板端操作员 | 电脑端操作员 | 数据管理员 |
| --- | :-: | :-: | :-: | :-: | :-: |
| 确定任务, 动作脚本, 目标段数 | A, R | C | C | C | |
| 机器人使能, 开始推理, 站姿确认 | | C | A, R | C | |
| 穿戴, 标定, 就绪 | | A, R | | C | |
| 启动遥操程序, 发布许可 | | | C | A, R | |
| 开始 / 停止录制 | | R | C | A, R | |
| 跟随, 复原 | | A, R | C | R(备用) | |
| 监视机器人安全与稳定 | | C | A, R | C | |
| 监视输入, 预览, 录制状态 | | | | A, R | |
| 段验收与记录单 | A | C | C | R | |
| 重采, 暂停, 收工决策 | A, R | C | C | C | |
| 紧急停止 | | C | **A, R** | C | |
| 数据回传, 回放质检 | C | | | | A, R |
| 归档, 后处理 | A | | | | R |
| 清理(板端, 本机) | C | | | | A, R |

**最小配置**: 小团队可兼任, 例如负责人兼板端操作员, 穿戴者用 DJ06 或手柄兼顾开录和停录, 电脑端操作员兼数据管理员. 但**板端操作员必须始终有人**, 且不能同时被穿戴者占用, 因为穿戴者和板端手柄不在同一位置.

#### 现场协同约定

当前系统没有软件急停, 复原和关闭发布许可也不等于机器人停机(2.6), 所以现场的安全和节奏主要靠**人与人之间的口令**保证.

| 口令 | 发出者 | 含义 | 接收者的动作 |
| --- | --- | --- | --- |
| "机器人就绪" | 板端操作员 | 已使能, 推理中, 站姿正常, 周围无人 | 电脑端操作员可进入开录 |
| "开录" | 电脑端操作员 / 穿戴者 | 即将发开始录制请求 | 其余人保持不动, 等确认 |
| "录制中" | 电脑端操作员 | 状态已显示 `recording` | 穿戴者可按 A 开始跟随 |
| "开始跟随" / "复原" | 穿戴者 | 即将按 A / X | 板端操作员注意机器人 |
| **"停"** | **任何人** | 发现任何异常 | **立即执行 3.6.1 的第一步**, 板端操作员判断是否急停 |
| "已保存" | 电脑端操作员 | 状态 `saved`, 段验收通过 | 穿戴者可休整, 准备下一段 |

约定同一时刻**只有一人**发出开录和停录请求(默认由穿戴者用设备发出, 电脑端操作员兜底), 避免重复操作. 重复请求不会重复创建录制, 但会让状态判断混乱.

### 3.3 单次数据采集流程

一次数据采集指**一段**录制. 下面是标准顺序, 每一步给出执行角色和**确认信号**, 没有看到确认信号不进入下一步.

#### 3.3.1 标准步骤

```mermaid
sequenceDiagram
    autonumber
    participant W as 穿戴者
    participant C as 电脑端操作员
    participant B as 板端操作员
    participant S as 系统

    Note over W,S: 起点: 录制状态 idle, 站姿目标, 发布许可开启
    B->>C: 机器人就绪
    C->>S: 开始录制 (B / 右滑 / 手柄 B)
    S-->>C: starting → recording
    C->>W: 录制中
    W->>S: 跟随 (A), 身体 2 s, 双手 0.3 s 过渡
    Note over W,B: 过渡结束后, 先小幅缓慢确认响应
    W->>S: 执行任务动作
    C-->>W: 持续观察预览, 链路, 录制时长
    B-->>W: 持续观察机器人
    W->>S: 复原 (X), 回站姿并张手
    C->>S: 停止并保存 (S / 左滑 / 手柄 Y)
    S-->>C: saving → idle, result = saved
    C->>C: 段验收并填记录单
    C->>W: 已保存
```

| # | 步骤 | 执行角色 | 操作 | 确认信号 | 不满足时 |
| :-: | --- | --- | --- | --- | --- |
| 0 | 本段准备 | 负责人, 全体 | 说明任务和动作脚本; 穿戴者站位并确认设备固定; 板端确认机器人和周围安全; 电脑端确认录制状态 `idle`, 预览中人体与目标对应, 发布许可已开启 | 各角色口头确认, 终端无错误 | 先排除, 不开录 |
| 1 | **开始录制** | 电脑端操作员 / 穿戴者 | 键盘 `B` / DJ06 右滑 / Xbox `B` / PICO 右 `B`(需 `--recording`) | 终端或预览显示 **`recording`**, 时长开始增长 | 按 3.6.2 确认结果; 启用了 EGO 且相机未就绪时, 等设备出数后重试 |
| 2 | **接入跟随** | 穿戴者 | 键盘 `A` / DJ06 实体 A / Xbox `A` / PICO 右 `A` | 预览目标开始跟随, 板端观察机器人动作; 过渡期(身体约 2 s)内保持站稳 | 输入无效时按 A 不生效, 先查输入; 见 3.6.3 |
| 3 | **执行任务** | 穿戴者执行, 其他人监视 | 从小幅, 缓慢的动作开始, 确认响应正常后做完整任务 | 预览与实际动作一致, 链路面板三路输入有数, 无输入超时, 机器人稳定 | 任何人喊"停", 进入 3.6.1 |
| 4 | **复原** | 穿戴者 | 键盘 `X` / DJ06 实体 B 短按 / Xbox `X` / PICO 左 `X` | 目标回到站姿并张手(身体约 2 s 过渡) | 复原未完成不要停录 |
| 5 | **停止并保存** | 电脑端操作员 / 穿戴者 | 键盘 `S` / DJ06 左滑 / Xbox `Y` / PICO 左 `Y` | 状态 `saving` → `idle`, 结果 `saved` | 停止请求返回成功**不等于**已保存, 必须等最终状态, 见 3.6.2 |
| 6 | **段验收** | 电脑端操作员 | 读取录制结果, 按 2.9 核对本次预期话题 | `result: saved`, `counts_final: true`, `missing_topics: []`, 有保存路径 | 见 3.6.4 |
| 7 | **记录与决策** | 电脑端操作员, 负责人 | 填采集记录单, 决定下一段, 重采或暂停 | 记录单已填 | |

要点:

1. **先开录, 再跟随.** 这样能在穿戴者开始动作**之前**发现开录失败, 也能把跟随过渡录进本段.
2. **先复原, 再停录.** 一段以站姿结束, 下一段才有一致的起点. 复原不会停止录制, 停录也不会停止跟随: 如果只停录不复原, 机器人仍在跟随穿戴者.
3. **等最终状态再动下一步.** `saving` 期间不要退出程序, 不要关闭板端采集, 不要发起新的开录.
4. 键盘 `B` 是开录, 而 DJ06 实体 B 是复原, Xbox 和 PICO 手柄用 `Y` 停录, 键盘用 `S`. 现场口令不要说"按 B", 说动作名.

#### 3.3.2 采集记录单

系统只保存机器数据. 为了日后能**追溯**这段数据是谁, 在什么条件下, 为什么这样采的, 每段结束后由电脑端操作员在记录单中补一行(表格, 在线文档均可, 当前系统不提供该功能):

| 字段 | 内容 | 来源 |
| --- | --- | --- |
| 批次 | 日期 + 场次, 如 `20261103-下午` | 负责人 |
| **录制编号** | 完整目录名 | 终端 / 预览显示的 `session_id` 或 `path` |
| 任务 | 动作脚本名称或编号 | 负责人 |
| 穿戴者, 输入设备 | 姓名, PN-Link / PICO | 现场 |
| 开始, 结束时间, 时长 | | 录制结果 |
| 录制结果 | `saved` / `incomplete` / 其他 | 状态 |
| 完整性核对 | `counts_final`, `missing_topics` 是否正常 | 状态 |
| 任务完成情况 | 成功 / 失败 / 中断 | 穿戴者, 负责人 |
| 现场备注 | 抖动, 输入超时, 手滑, 机器人异常等, 及发生的大致时刻 | 全体 |
| 质检结论 | 合格 / 有条件可用 / 不合格, 见 3.5.3 | 数据管理员 |

> 录制编号是记录单与数据之间**唯一**的关联键, 务必逐段记录, 事后凭时间猜测容易对错.

### 3.4 多次数据采集流程

多段采集 = **一次**启动和标定 + 多次重复 3.3. 重点是**哪些东西可以复用, 什么情况必须重做**, 以及中间如何保证数据质量不被批量拖垮.

#### 3.4.1 批次流程

```mermaid
flowchart TB
    A(["批次开始<br/>1.8 就绪检查通过"]) --> A1["批次前检查<br/>磁盘空间, 记录单, 任务清单"]
    A1 --> B["<b>首段试采</b><br/>按 3.3 采集一段"]
    B --> C["下载并回放首段<br/>3.5 快速质检"]
    C --> D{"首段合格?"}
    D -->|否| E["调整: 穿戴, 标定, 参数, 设备<br/>必要时按 3.6 处置"] --> B
    D -->|是| F["<b>正式采集循环</b>"]
    F --> G["单次采集 3.3"]
    G --> H{"段验收"}
    H -->|不通过| I["记录 → 3.6 处置 → 是否重采"] --> J
    H -->|通过| J["填记录单<br/>段间检查 3.4.3"]
    J --> K{"到抽检点?"}
    K -->|是| L["回传并回放抽检<br/>3.5"] --> M{"质量正常?"}
    M -->|否| E
    M -->|是| N
    K -->|否| N{"任务完成<br/>或收工?"}
    N -->|否| G
    N -->|是| Z["批次收尾与退出 3.4.4"]
    Z --> Y(["进入数据回传与质检 3.5"])
```

#### 3.4.2 批次前检查

| 检查项 | 要求 |
| --- | --- |
| 任务清单 | 任务名, 动作脚本, 目标段数, 穿戴者顺序已确定 |
| 任务名 | 录制任务名默认 `teleop`, 在 `configs/recording/rp1.yaml` 的 `task` 配置, 修改后**重启电脑端程序**才生效; 需要区分任务时在启动前改好 |
| 磁盘空间 | 板端和电脑端剩余空间足够容纳本批次预计的段数. 含 EGO 视频的录制体积较大, 回放缓存可能比源视频更大. 空间不足会导致写盘失败, 录制变成 `incomplete` |
| 记录单 | 已准备, 能记录录制编号 |
| 旧数据 | 上一批次的数据已回传或明确保留, 避免板端积压 |

#### 3.4.3 段间检查与复用规则

每段结束后, 下一段开录前做一次简短检查, **不需要**重新启动或标定:

- 录制状态回到 `idle`, 上一段结果已记录.
- 目标回到站姿, 双手张开, 机器人姿态正常.
- 三路输入持续有效, 预览与穿戴者动作对应.
- 机器人位置和周围空间仍满足安全要求. 复原默认保持当前目标的水平位置和朝向, 机器人位置漂移或姿态不理想时, 由板端操作员按实机流程处理后再确认.

| 情形 | 重启电脑端程序 | 重新标定 | 其他动作 |
| --- | :-: | :-: | --- |
| 正常进入下一段 | 否 | 否 | 段间检查 |
| 同一批次更换任务名 | **是** | 否 | 修改 YAML `task` 后重启, 再按 1.8 核对 |
| 穿戴者调整传感器, 手套, 或预览明显扭曲 | PN: 否; PICO: **是** | PN: **重新按 `C`**(先 `X`); PICO: 头显内重新校准 | 重新校准后检查站姿和手部姿态, 并重新确认就绪 |
| 更换穿戴者 | PN: 否; PICO: **是** | PN: **重新标定**; PICO: 头显重新校准 | 同上 |
| 输入中断后已恢复 | 否 | 否 | 人体和候选自动恢复, **需要重新按 `A`** 才继续跟随 |
| DJ06 断连后重连 | **是** | 否 | **先确认当前没有进行中的录制**, 有则先在原终端用键盘 `S` 停录并保存 |
| 长时间暂停, 机器人被断电或失能 | 视情况 | 视情况 | 回到 1.4 和 1.8 重新使能, 推理, 就绪检查 |

#### 3.4.4 批次收尾与退出

批次完成, 或当天收工时, 按下面顺序退出, **不要颠倒**:

| # | 动作 | 角色 | 确认 |
| :-: | --- | --- | --- |
| 1 | 核对录制状态. 如果仍在录制且现场安全, 先复原(`X`), 再停录(`S` / 左滑 / `Y`), 等待最终结果 | 穿戴者, 电脑端操作员 | 已确认板端没有进行中的录制或待完成的开录、保存, 末段结果已记录 |
| 2 | 按实机流程支撑机器人, 用板端手柄**停止推理并失能** | 板端操作员 | 机器人静止, 已失能 |
| 3 | 退出电脑端遥操程序(`Esc` 或 `Ctrl+C`) | 电脑端操作员 | 程序退出 |
| 4 | 板端关闭遥操, 再退出采集服务(`capture_session` 中 `Ctrl+C`) | 板端操作员 | 采集服务正常退出 |
| 5 | 整理记录单, 通知数据管理员本批次的录制编号清单 | 电脑端操作员 | 清单完整 |

末段 `saved` 时做段验收, `incomplete` 等异常结果按 3.6.4 处理. 状态未知或请求超时时, 先在板端核实 `/recording/status`, 确认录制已结束后再关闭采集. 现场有安全风险时, 优先执行 3.6.1.

> 退出电脑端程序**不会**自动停止板端录制, 也**不会**自动把数据拷回电脑. 板端关闭命令见 PN-Link SOP 的 7.3.

### 3.5 数据管理与回溯流程

数据管理员负责把板端数据变成**可信, 可查, 可用**的数据: 回传 → 质检 → 归档 / 后处理 → 清理. 每一步都以录制编号为主线.

#### 3.5.1 数据生命周期

```mermaid
flowchart LR
    A[("板端<br/>raw/&lt;编号&gt;")] -->|"saved: 下载 + 校验"| B[("本机 raw/&lt;编号&gt;<br/>原始数据")]
    A -->|"incomplete"| X["板端保留 / 按需另行取证<br/>见 3.6.4"]
    B -->|"回放"| C["replay/&lt;编号&gt;<br/>回放缓存 + 报告"]
    C --> D{"质检结论"}
    D -->|合格| E["归档 / 交付"]
    D -->|有条件可用| F["标注告警后使用<br/>或后处理"]
    D -->|不合格| G["标注原因 → 重采<br/>→ 清理"]
    F -.->|"后处理"| H[("processed/&lt;新目录&gt;")]
    E & G --> I["清理板端 / 本机"]
```

| 阶段 | 数据位置 | 数据状态 | 责任人 |
| --- | --- | --- | --- |
| 板端产生 | 板端 `recordings/raw/<编号>/` | 录制中 → 保存中 → `saved` / `incomplete` | 系统, 电脑端操作员确认结果 |
| 下载中 | 本机 `recordings/.incoming/<编号>/` | 暂存, 可续传, **尚未交付** | 数据管理员 |
| 已回传 | 本机 `recordings/raw/<编号>/` | 逐文件校验通过的原始数据, 下载记录在 `transfers/<编号>.json` | 数据管理员 |
| 已检查 | 本机 `recordings/replay/<编号>/` | `replay.rrd` + `report.json`, 可重新生成 | 数据管理员 |
| 已后处理(可选) | 本机 `recordings/processed/<新目录>/` | 派生的新 session, **不改动**原始数据 | 数据管理员 |

#### 3.5.2 回传流程

回传不会自动发生, 也不依赖 ROS. 在电脑 `rp_teleop/` 目录执行 `./record`, 进入交互菜单(不支持子命令, 非交互环境只输出帮助).

```mermaid
flowchart TB
    A["确认板端最终状态 saved<br/>并拿到本批次编号清单"] --> B["./record → 1 机器人录制"]
    B --> C["列表按开始时间倒序<br/>核对编号, 状态, 时长, 大小"]
    C --> D{"选功能"}
    D -->|"1 下载"| E["输入序号<br/>1 3 5 / 2-6 / all"]
    D -->|"2 下载并回放"| F["一次选一段"]
    E --> G["SSH + rsync 暂存<br/>读取源端 SHA256"]
    F --> G
    G --> H{"逐文件校验<br/>大小 + SHA256"}
    H -->|通过| I["移入 raw/<br/>写 transfers 记录"]
    H -->|失败 / 中断| J["保留暂存<br/>重新选择同一段续传"] --> G
    I --> K["刷新列表<br/>核对本机副本状态"]
```

| 规则 | 说明 |
| --- | --- |
| 前提 | `./record` 仅下载 `session.json` 状态为 `saved` 且可读取的段. `incomplete` 按 3.6.4 在板端保留或另行取证 |
| 批量 | 支持多选, 逐项执行, 一段失败继续其他段, 最后汇总未完成项 |
| 续传 | 中断后重新选择同一段, 机器人上的原始文件保留 |
| 只读 | 下载不删除也不修改机器人上的数据 |
| 连接失败 | 返回主菜单, 本机入口(回放, 清理)仍可使用 |
| 回传状态 | 机器人列表显示的"下载时已校验"来自成功的传输记录, 只代表下载那一刻校验通过, **不是**实时完整性校验; "本机存在, 未确认"只说明本机有该目录 |

#### 3.5.3 回放质检流程

质检的目的是回答"这一段数据**能不能用**". 下载校验通过只代表**复制一致**, `report.json` 的 `status=complete` 只代表**缓存完整生成**, 都不代表数据适合训练.

入口: `./record` → 本机录制 → 回放, 或机器人录制 → 下载并回放. 回放离线进行, 不加载 ROS, 不向机器人发送任何指令, 可在任何时候重复打开.

以 `session.json` 的 `topics` 和本次启动配置核对预期话题(见 2.9). 未启用 EGO 时, EGO 四路和视频质检项均标记为不适用.

| 层级 | 检查内容 | 依据 | 执行 |
| --- | --- | --- | --- |
| **L1 完整性** | 下载校验通过; 板端结果为 `saved`; `missing_topics` 为空, 各预期话题的消息数合理; 回放报告状态 `complete` 且告警可解释 | 状态, `session.json`, `report.json` | 数据管理员 |
| **L2 信号质量** | 各预期话题的频率和最大间隔正常, 无大段序号缺口和长段质量状态为 0; 启用 EGO 时检查视频帧数与时长是否匹配 | `report.json`, 回放 `Quality` | 数据管理员 |
| **L3 内容目检** | 身体和双手曲线连续; `reference`(目标)与 `actual`(实际)基本跟随, 无异常发散; 段头段尾为站姿; 启用 EGO 时检查双目视频是否连续清晰 | Rerun 回放 | 数据管理员 |
| **L4 任务结果** | 动作是否完成, 是否有中断或失误 | 记录单, 启用 EGO 时结合视频 | 负责人 |

**质检结论**:

| 结论 | 判定 | 处置 |
| --- | --- | --- |
| **合格** | L1 - L4 均通过, 告警为空或已确认无影响 | 归档, 标记可交付 |
| **有条件可用** | 数据完整, 但有告警或局部瑕疵(如短时输入超时, 个别话题短时断流, 抖动) | 在记录单写明时间段和原因, 由使用方决定是否使用, 或经 3.5.5 后处理 |
| **不合格** | 关键话题缺失, 启用 EGO 时视频损坏, 目标与机器人明显脱节, 或动作失败 | 写明原因, 安排重采, 再按 3.5.6 清理 |

数据适合训练的具体门槛(频率, 间隔, 缺口的数值)由数据使用方确定, 本流程只规定要检查什么. **当前系统不记录质检结论, 以记录单为准.**

回放中三路关节曲线: `reference`(绿)是遥操目标, `wbc`(黄)是 WBC 策略目标, `actual`(蓝)是机器人实际关节. 双手曲线是**命令**, 不是手指实际位置. 机器人时钟与 EGO 时钟没有自动同步, 不要据此评判两者的同步精度.

#### 3.5.4 回溯: 从一段数据查清来龙去脉

以**录制编号**为主线, 可以把一段数据的各类信息串起来:

```mermaid
flowchart LR
    ID(["录制编号"]) --> N["采集记录单<br/>谁, 何时, 什么任务, 现场情况"]
    ID --> S["session.json<br/>任务名, 开始 / 关闭时间"]
    ID --> M["bag/metadata.yaml<br/>消息数"]
    ID --> T["transfers/&lt;编号&gt;.json<br/>下载来源, 文件哈希"]
    ID --> R["replay/&lt;编号&gt;/report.json<br/>输入哈希, 频率, 间隔, 缺口, 告警"]
    ID --> P["processed/&lt;目录&gt;/<br/>smoothing_report.json<br/>对应的原始数据与参数"]
```

| 要回答的问题 | 查哪里 |
| --- | --- |
| 这段是谁, 什么时候, 为什么采的 | 记录单, `session.json` 的任务名和时间 |
| 这段数据完整吗 | 录制结果的 `counts_final`, `missing_topics`, `message_counts`; `report.json` 的告警 |
| 本机副本和板端一致吗 | `transfers/<编号>.json` 记录的来源和哈希; 回放报告的输入哈希 |
| 当时发给机器人什么, 机器人做到什么 | 回放的 `reference`, `wbc`, `actual` 三路曲线对比 |
| 这段为什么 `incomplete` | 板端录制状态的 `error`, 板端 `session.json` 和采集日志, 记录单备注; 处理见 3.6.4 |
| 平滑后的数据从哪来 | `smoothing_report.json`, 以及它的输出目录名(含原编号和参数, 如 `<编号>_upper_gaussian60ms`) |
| 板端还有没有这段 | `./record` 机器人入口的列表 |

#### 3.5.5 后处理(可选): 上半身平滑

需要对比平滑前后的动作, 或给后续实验使用更平滑的上半身目标时使用.

- 输入是本机 `raw/<编号>`, 输出是一个**新的** session 目录(如 `recordings/processed/<编号>_upper_gaussian60ms`), 不修改原始数据.
- 只改变 `/tracking/current_reference` 中的腰部和双臂关节; 根位姿, 腿, 双手命令, 机器人反馈, WBC 输出, IMU, 视频均保持不变.
- 属于**离线**处理, 会使用未来样本, 不能用于实时控制. 平滑会同时抑制快速动作, 需要对比后再决定是否采用.
- 处理后的 `/joint_states` 和 `/action` 仍描述**原始执行**, 不是机器人对平滑目标的响应. 需要验证响应时, 须单独再执行并录制.
- 输出目录由脚本生成, **不在 `./record` 菜单的管理范围内**, 由数据管理员手工管理, 见 3.5.6.
- 操作命令与回放对比见 `rp_teleop/docs/SMOOTH_RECORDING.md`.

#### 3.5.6 清理与保留

删除是**永久**的, 没有回收站, 且板端和本机**分别**删除. 需要交付或留存的原始录制先确认副本, 明确废弃的录制先记录原因.

| 要清理的数据 | 入口 | 何时可以做 | 影响 |
| --- | --- | --- | --- |
| 板端录制 | `./record` → 机器人录制 → 3 删除 | 正常回传的数据已校验和质检, 需保留的数据已有可靠副本; 明确废弃的段已记录原因, `incomplete` 按 3.6.4 处理 | 只清理板端选中的 session, **本机副本保留**. 菜单允许在没有本机副本时执行删除 |
| 本机回放缓存 | `./record` → 本机录制 → 3 仅清理回放缓存 | 随时, 释放空间 | 只删 `replay/<编号>/`, 原始数据保留, 之后可重新生成 |
| 本机整段数据 | `./record` → 本机录制 → 2 删除本机录制及缓存 | 数据已归档到外部, 或确认废弃 | 清理 `raw/`, `replay/`, `.incoming/`, `transfers/` 中该编号的内容, **板端数据保留** |
| 未完成下载, 孤立缓存 | 同上, 列表中单独列出 | 确认不再需要 | |
| 后处理输出 | 手工 | 实验结束或不再需要 | 脚本生成, 菜单不管理 |

删除操作的规则:

1. **只能删已明确结束的原始录制**(`saved`, `incomplete`, `failed` 且有关闭时间). 录制中, 保存中, 状态未知, 元数据损坏的原始目录拒绝删除.
2. 选择数据后, 确认页展示位置, 录制编号, 完整路径, 段数和预计释放空间. 核对后输入 `y` 才永久删除, 直接回车取消. **不要默认选最新一段.**
3. 批量删除逐项执行, 失败项会显示编号; 已成功删除的**不会回滚**. 出现文件系统错误时, 刷新列表检查是否有部分文件已删除.
4. 机器人删除需要机器人具备 `flock`, 与本工具的下载共用锁; 手工文件操作不受这把锁保护, 不要在删除或下载时手工操作同一目录.
5. **"下载时已校验"不是备份保证.** 当前系统不提供备份和上传功能. 需要长期保存的数据, 由数据管理员在清理板端之前, 按团队约定拷贝到团队存储.

常规回传后的清理顺序: 质检 → 将需保留的数据归档到团队存储 → 清理板端 → (需要时)清理本机缓存. 不合格数据先在记录单写明原因, 再清理.

### 3.6 状态与异常处理流程

#### 3.6.1 异常处置总原则

```mermaid
flowchart TB
    A["发现异常<br/>(任何人喊 '停')"] --> B{"有人员或设备<br/>安全风险?"}
    B -->|是| C["<b>板端操作员立即处置</b><br/>急停 / 板端手柄失能 / 断电"]
    B -->|否| D{"正在录制?"}
    C --> D
    D -->|是| E["尽可能复原 X<br/>停止并保存 S<br/>等待最终状态"]
    D -->|否| F["保持现场, 记录现象"]
    E --> F
    F --> G["按 3.6.2 - 3.6.5 定位并排除"]
    G --> H["回到 idle 和站姿<br/>重新做段间检查"]
    H --> I{"可继续?"}
    I -->|是| J["本段在记录单标注<br/>继续或重采"]
    I -->|否| K["暂停批次<br/>负责人决策"]
```

1. **先安全, 再数据, 后排障.** 危险时优先板端急停和失能; **软件的复原 X 和关闭发布许可 E 不能替代急停**, 已交给 DDS 的目标无法撤回, 机器人可能继续执行最后一个目标.
2. **不确定就先查状态, 不要重复请求.** 超时代表结果未知, 不代表已停止; 同一客户端可重试停止, 不要换客户端反复开录.
3. **异常数据保留, 不立即删除.** 先记录原因, 再由数据管理员在质检时决定.
4. **退出程序不能解决录制状态问题.** 退出遥操不会停止板端录制, 新启动的客户端也不能停止旧客户端创建的录制(处理见 3.6.3).

#### 3.6.2 状态与业务含义

**需要持续观察的状态**:

| 状态 | 取值 | 在哪里看 | 主要观察者 |
| --- | --- | --- | --- |
| 录制状态 | `unknown` / `idle` / `starting` / `recording` / `saving` / `error`, 结果 `saved` / `incomplete` | 终端, 预览顶部, 板端 `/recording/status` | 电脑端操作员 |
| 运行状态 | 站姿 / 过渡 / 跟随 / 该路保持 | 预览顶部 | 电脑端操作员, 穿戴者 |
| 三路输入(身体, 左手, 右手) | 有效 / 超时 / 失效, 输入 Hz, 距今 ms | 预览链路面板, 终端 | 电脑端操作员 |
| 发布许可 | 开 / 关 | 预览, 键盘 `E` 提示 | 电脑端操作员 |
| 机器人状态 | 使能, 推理, 站姿, 是否稳定 | 机器人本体, 板端手柄, 板端终端 | 板端操作员 |
| 采集设备 | PN 已连接, DJ06 / Xbox 已连接, PICO `WORKING` | 终端, 头显 | 穿戴者, 电脑端操作员 |

**录制状态的业务含义与处置**:

| 状态 | 含义 | 允许的业务动作 | 异常处置 |
| --- | --- | --- | --- |
| `unknown` | 电脑端无状态, 或超过 3 秒未更新 | **不要开录**; 检查板端 `/recorder`, domain, DDS 网口 | **录制中出现 `unknown` 不代表录制停止**, 板端可能仍在写盘, 先恢复连接并读取状态, 不要重启板端采集 |
| `idle` | 就绪, 没有录制 | 可开始录制 | |
| `starting` | 开始请求已发出, 等待板端确认 | 等待; 开始未确认时请求停止, 会等确认后再停 | 超过 45 秒结果未知, 见下 |
| `recording` | 正在写盘 | 跟随, 执行任务, 复原, 停止 | 观察输入, 链路, 机器人 |
| `saving` | 正在收尾 | **只等待**; 不要退出, 关闭采集或开新录制 | 迟迟不结束时查板端磁盘和进程 |
| `idle` + `saved` | 正常收尾 | 做段验收(现有流程见 3.3.1, 采集页段验收卡见 4.4.5) | 核对 `counts_final`, `missing_topics` |
| `idle` 或 `error`, 且 `result=incomplete` | 收尾完成但数据不完整 | 数据保留, 进入异常数据处置(3.6.4) | 查 EGO, 磁盘, 队列 |
| `error`(无最终录制结果) | 开始失败或服务出错 | 确认板端录制状态, 排除原因后重新开始(允许从 `error` 开始) | 看终端、预览和板端状态 |

#### 3.6.3 常见异常场景与处置

| # | 场景 | 现象 | 责任角色 | 处置 | 对数据的影响 |
| :-: | --- | --- | --- | --- | --- |
| 1 | **输入中断或超时** | 该路目标保持并停止跟随发布(PN 300 ms, PICO 1000 ms); 预览该路异常 | 电脑端操作员, 穿戴者 | 检查设备, 网线, 无线, 追踪器; 恢复后人体自动恢复, **穿戴者需重新按 `A`**. 长时间不恢复则复原并停录 | 录制继续, 但该时段目标不跟随人体; 质检重点检查该时段, 记录单写明 |
| 2 | **标定偏差或动作扭曲** | 预览人体扭曲, 站姿偏转, 手姿态与实际不符 | 穿戴者, 电脑端操作员 | 复原 `X` → 停录(如在录) → PN 重新按 `C` 标定, PICO 头显重新校准并重启 → 检查姿态后再开始 | 该段通常不合格, 重采 |
| 3 | **开录无响应或超时** | 长时间 `starting`, 或 45 秒超时, 或接口缺失 | 电脑端操作员 | 超时**结果未知**, 先在板端核对 `/recording/status`; 确认是否已有录制; 不自动换 ID 重开; 修复 `CAPTURE_SETUP`, domain, DDS 后再开 | 未确认前不要让穿戴者开始动作 |
| 4 | **录制中状态 `unknown`** | 状态 3 秒未更新 | 电脑端操作员, 板端操作员 | 检查 DDS 网口, 板端 `/recorder`, domain. 恢复后读取状态, 正常则继续或停止 | 板端可能仍在写盘, 不要重启板端采集 |
| 5 | **停止后结果 `incomplete`** | EGO 断流, 写盘失败, 队列溢出 | 板端操作员, 数据管理员 | 数据保留; 查 EGO 连接, 磁盘空间; 设备断开后重连并重启采集, 再开始下一段 | 按 3.6.4 处置, 默认不直接使用 |
| 6 | **`saved` 但 `missing_topics` 非空** | 话题缺失 | 电脑端操作员 | 检查推理是否开始, 发布许可是否开启, 输入, DDS; 记录缺失话题 | 按 3.6.4 处置, 通常重采 |
| 7 | **电脑端程序崩溃, 误退出, 或控制队列溢出停止运行** | 电脑端无响应, 板端录制仍在进行 | 电脑端操作员, 板端操作员 | **新启动的客户端不能停止旧客户端创建的录制.** 在板端读取当前 `session_id`, 用 `/recording/stop` 服务停录, 再读取 `/recording/status` 确认最终保存结果, 之后再重启电脑端程序 | 数据保留, 通常段尾缺少复原, 记录单标注 |
| 8 | **DJ06 断连** | 按键无反应 | 电脑端操作员 | 键盘仍可用: 在原终端 `S` 停录并确认保存, 再重连 DJ06 并**重启程序**. Xbox 手柄每秒自动重连, 断连不会自动复原或停录 | 录制不受影响, 需主动处理 |
| 9 | **预览在动, 机器人不动** | 机器人无响应 | 板端操作员 | 检查发布许可, 板端使能和推理, DDS 网口地址. 排查期间**不要**用 `ros2 topic pub` 向身体或手发送测试数据 | 如在录制, 数据中目标和实际明显脱节, 该段作废 |
| 10 | **机器人或灵巧手故障** | 动作异常, 手无响应, 失稳 | 板端操作员 | 安全优先, 必要时失能; 灵巧手先回零重测, 查日志 | 视现象标注或重采 |
| 11 | **EGO 掉线** | 视频缺失, 录制 `incomplete` | 板端操作员 | 拔掉 EGO USB, 机器人重新上电, 启动完成后再插回并重启采集 | 视频缺失的段按 3.6.4 处置 |
| 12 | **磁盘空间不足** | 写盘失败, `incomplete` | 数据管理员 | 先回传并清理已确认的数据(3.5.6), 再继续采集 | 该段数据不完整 |
| 13 | **回传中断, SSH 失败** | 下载中断, 连接失败返回主菜单 | 数据管理员 | 检查网络和机器人在线状态; 重新选择同一段续传; 非 `saved` 的段不会被拉取, 先排查原因 | 板端数据不受影响, 本机暂存可续传 |
| 14 | **误删风险** | 选错编号, 或没有备份就清理板端 | 数据管理员 | 删除前按 3.5.6 核对编号和路径; 需要保留的段先确认副本及备份 | 删除后无法恢复 |

#### 3.6.4 异常数据的处置规则

| 录制结果 | 回传 | 质检 | 默认处置 |
| --- | --- | --- | --- |
| `saved`, `missing_topics` 为空 | 是 | 按 3.5.3 | 合格 → 归档 |
| `saved`, 但告警或有局部输入超时 | 是 | 重点看告警时段 | 有条件可用, 标注时段 |
| `saved`, `missing_topics` 非空 | 是 | 核对缺失话题 | 通常不合格, 重采 |
| `incomplete` | 板端保留, 按需另行取证 | 在板端核对缺失话题、错误和采集日志 | 默认不直接使用, 保留原因后重采 |
| 已确认无有效 session | 无数据 | | 排除原因后重开 |
| 状态未知, 超时未确认 | **先确认状态**, 不能确认就先不要清理板端 | | 确认结果后再归类 |

`./record` 仅回传 `saved` 的段. 遇到 `incomplete`, 先在板端按状态中的 `path` 保留原 session 目录, 记录编号和原因. 如需在电脑上留证, 确认录制已结束后, 由数据管理员通过 SSH/rsync 单独复制完整目录(含 `session.json` 和 `bag/`), 放在 `recordings/raw/` 之外, 并核对副本. 取证完成或明确废弃后, 按 3.5.6 清理.

#### 3.6.5 异常记录

出现任何异常(包括已自行恢复的), 在采集记录单的**备注**中记录: 发生时间(尽量对应录制内时刻), 现象, 处置动作, 结果, 以及是否影响当前段. 这是后续质检和问题追溯的重要依据, 比如判断某一时段为什么输入保持, 为什么 `incomplete`. 现场排障的启动阶段问题见 1.9, 数据链路的失效环节见 2.12.

## 4 前端交互

本节面向**产品, 前端和后端设计者, 以及现场操作员**, 说明系统的网页前端如何把第 1 - 3 节的"启动, 采集, 数据管理"流程收敛成**三个页面**: 每一步用户看什么, 点什么, 页面如何响应, 页面之间如何衔接. 视觉规范见 `frontend/DESIGN.md`, 本节只在必要处说明界面形态. 环境变量, 话题, 进程, 文件目录等底层细节**不出现在前端**, 由第 5 节的后端封装.

> **本节起点**: 操作员在电脑上打开网页.
> **本节终点**: 一个批次的数据在三个页面内完成采集, 回传, 质检, 归档和清理, 电脑端不再需要终端命令, 键盘焦点切换或 `./record` 菜单. 机器人上电, 板端手柄操作, 穿戴设备等现场动作仍在现场完成, 页面只负责**引导和确认**.

### 4.1 设计目标与原则

#### 用户与页面

**采集页**是第 4 节设计的电脑端操作界面, 内嵌现有的只读 Viser 预览, 并提供开录, 跟随, 复原, 停止并保存, 发布许可等控制入口(4.4.4). 采集设备按键(DJ06, Xbox, PICO 手柄)触发的遥操和录制状态变化由后端推送到页面.

板端操作员用板端手柄执行电机使能 / 失能, 复位, 推理启停和灵巧手测试, 并在现场核对实机状态(5.6). 采集页在准备清单和结束批次向导中记录人工确认(4.4.2, 4.4.6).

| 角色(见 3.2) | 使用的页面 | 典型场景 |
| --- | --- | --- |
| 电脑端操作员 | 采集, 设置 | 准备, 开批次, 开录停录, 段验收, 结束批次. **主要用户** |
| 数据管理员 | 数据, 设置 | 回传, 质检, 归档, 清理 |
| 采集负责人 | 采集(只读), 数据 | 看进度, 看质检结论, 决定重采和收工 |
| 采集穿戴者 | 不操作页面 | 用设备按键控制, 可选看只读大屏 |
| 板端操作员 | 不操作页面 | 用板端手柄控制. 页面不提供急停, 只常驻安全提示 |

#### 设计原则

| 原则 | 具体做法 | 降低的负担 |
| --- | --- | --- |
| **三个页面, 一条主线** | 采集 → 数据, 设置只在出问题或换配置时去. 状态栏的待办计数告诉用户"现在该去处理什么"(侧边导航栏只负责导航, 不显示状态) | 不用记流程, 不用想"下一步去哪" |
| **状态驱动, 只突出一个主按钮** | 任一时刻页面只高亮**下一步**动作, 其余动作降级或收进"更多" | 不用判断"现在该按哪个" |
| **"就绪"是结论, 不是一串步骤** | 第 1.8 节的检查项汇总成一个就绪状态, 全部通过自动进入, 失败时只展开未通过的项和处置办法 | 不用逐项对照 SOP |
| **同一动作, 同一名称, 同一位置, 同一按键** | 动作名与第 2.5 节一致, 按钮上显示当前设备的对应按键, 网页快捷键与原终端按键相同 | 页面, 设备, 口令三者说同一种话 |
| **以系统确认为准** | 点击控制按钮后先显示"处理中", 再按后端回传更新状态. 采集设备按键触发的遥操和录制状态变化同样同步显示并标明来源 | 不会出现"我点了, 但不知道成没成" |
| **日常一键, 不可逆才确认** | 开录, 跟随, 复原一次点击完成. 只有删除, 违反推荐顺序时才二次确认 | 不被反复弹窗打扰 |
| **能算的不让人填** | 批次, 任务, 穿戴者, 设备沿用上次. 录制编号, 时长, 完整性核对自动带出 | 记录单只剩下"人才知道的"两三项 |
| **如实表达边界** | 页面不使用"急停""停止机器人"字样. 预览标明显示的是**目标**. 复原, 关闭发布许可旁标明"不等于停机" | 不制造安全错觉(见 2.6, 3.6.1) |

### 4.2 页面结构与关联

#### 信息架构

```mermaid
flowchart LR
    subgraph NAV["左侧导航栏 + 顶部全局状态栏 (所有页面常驻)"]
        P1["<b>采集</b><br/>准备 → 批次 → 一段四拍 → 段验收"]
        P2["<b>数据</b><br/>回传 → 质检 → 归档 → 清理"]
        P3["<b>设置</b><br/>默认值 / 连接 / 一键诊断"]
    end
    P1 -->|"每段保存后<br/>产生一条录制"| P2
    P2 -->|"不合格: 安排重采"| P1
    P3 -.->|"配置生效, 重新检查就绪"| P1
    P1 -.->|"准备项失败: 查看诊断"| P3
    P2 -.->|"回传失败: 查看诊断"| P3
```

| 页面 | 一句话职责 | 对应业务 | 取代的现有手段 |
| --- | --- | --- | --- |
| **采集** | 从"设备没准备好"到"一段一段录下来" | 1.5 - 1.8, 3.3, 3.4, 3.6 | 启动命令, 终端键盘操作, 单独打开 Viser 预览, 记录单的采集部分 |
| **数据** | 从"录好了"到"可交付并清理" | 3.5 | `./record` 菜单, 回放工具, 记录单的质检部分, 手工追溯 |
| **设置** | 很少改的配置, 出问题时的诊断 | 1.6 ①, 1.9 | 编辑 YAML, 环境变量, `ip` 命令排查 |

#### 页面间的关联

| # | 从 | 触发 | 到 | 传递的内容 | 用户感受 |
| :-: | --- | --- | --- | --- | --- |
| 1 | 采集 | 段验收确认 | 数据 | 新增一条录制: 编号, 批次, 任务, 穿戴者, 采集结论, 备注, 现场异常标记 | 状态栏的待办计数 +1(待回传), 记录单不用再抄一遍 |
| 2 | 采集 | 结束批次 | 数据 | 本批次编号清单, 自动筛选到本批次 | 点一下就进入"回传本批次" |
| 3 | 数据 | 质检结论为不合格, 点"安排重采" | 采集 | 批次条的"待重采"计数 +1, 附原因 | 回到采集页时知道还要补几段 |
| 4 | 采集 / 数据 | 准备项失败, 回传失败 | 设置 | 打开诊断, 自动定位到相关自检项 | 不用自己猜是网口, 网线还是服务 |
| 5 | 设置 | 修改配置并应用, 或诊断全部通过 | 采集 | 返回采集页, 自动重新检查就绪 | 改完即回到原来的位置 |
| 6 | 任一页面 | 点击状态栏的录制状态 | 采集 | 回到正在进行的录制 | 去数据页看数据时, 不会"丢了"正在录的那段 |
| 7 | 采集 | 录制中, 保存中 | 数据 | 数据页的回传, 清理按钮置灰并说明"录制期间不回传, 避免占用链路和磁盘"(默认策略) | 采集期间不会被数据操作干扰 |

#### 典型使用路径

```mermaid
flowchart TB
    S(["打开网页"]) --> A1
    subgraph CAP["采集页"]
        A1["准备清单<br/>全部通过 = 就绪"] --> A2["批次<br/>任务, 磁盘, 目标段数"]
        A2 --> A3["一段四拍<br/>开录 → 跟随 → 复原 → 保存"]
        A3 --> A4{"段验收"}
        A4 -->|"还有任务"| A3
        A4 -->|"批次完成"| A5["结束批次"]
    end
    subgraph DAT["数据页"]
        D1["回传本批次"] --> D2["质检工作区<br/>合格 / 有条件可用 / 不合格"]
        D2 --> D3["标记已归档"] --> D4["清理板端 / 本机"]
    end
    A5 --> D1
    D2 -->|"不合格: 安排重采"| A2
    A1 -.->|"某项失败: 查看诊断"| T["设置页 · 诊断"]
    T -.->|"通过后返回"| A1
```

### 4.3 全局组件

所有页面共用以下组件, 位置和含义固定, 用户只需学一次.

#### 全局状态栏

状态栏常驻页面顶部, 把 `DESIGN.md` 第 5 节规定的**连接, 遥操作控制, 录制, 遥测**四个维度分开显示, 外加发布许可开关. 任何一项异常, 都在这里第一时间可见, 点击进入对应页面或诊断.

| 维度 | 显示内容 | 界面文字 | 对应第 2 - 3 节的状态 |
| --- | --- | --- | --- |
| 连接 | 机器人, 输入设备, 辅助设备(DJ06, Xbox) | 未连接 / 连接中 / 已连接 / 连接断开 | 录制状态是否可读, 输入设备在线 |
| 遥操作控制 | 运行状态 | 待启动 / 启动中 / 控制中 / 复原中 / **输入中断, 保持** | 站姿 / 过渡接入 / 跟随 / 复原过渡 / 该路保持 |
| 录制 | 录制状态与计时 | 见下表 | `/recording/status` |
| 遥测 | 三路输入 Hz, 距今 ms | 实时 / 数据过期 / 数据不可用(显示 `—`) | 输入超时判定 |
| 发布许可 | 开关 | 开 / 关. 旁注"是否向机器人发送目标, 不等于停机" | RuntimePolicy 的 E |

**录制状态词表**(对应 3.6.2):

| 后端状态 | 界面文字 | 色彩角色 | 页面行为 |
| --- | --- | --- | --- |
| `unknown` | 状态未知 | 警告 | 开始录制置灰并说明"无法读取录制状态, 请检查机器人连接". **若正在录制中出现**, 计时变灰并标注"板端可能仍在录制", 保留"停止并保存"入口, **不提示"录制已停止"** |
| `idle` | 待录制 | 中性 | 可开始录制 |
| `starting` | 开始中… | 处理中 | 按钮转圈, 防重复点击. 超过 45 秒显示"结果未知"卡(见 4.3 反馈规则) |
| `recording` | 录制中 + 计时 | 强调 | 四拍进入进行态 |
| `saving` | 保存中… | 处理中 | 锁定开始录制, 结束批次, 切换设备, 清理 |
| `idle` + `saved` | 待录制, 上一段"已保存" | 成功 | 弹出段验收卡(4.4.5) |
| `idle` / `error` + `incomplete` | 保存不完整 | 错误 | 段验收卡进入错误形态, 数据保留 |
| `error`(无最终结果) | 出错 | 错误 | 显示原因和下一步, 允许从 `error` 重新开始 |

#### 反馈与防错规则

| 规则 | 页面表现 |
| --- | --- |
| 点击即反馈 | 点击后按钮立即转为"处理中"并禁用, 直到后端确认或失败. 同一动作不会重复提交 |
| 超时 = 结果未知 | 请求 45 秒无结果, 显示"结果未知"卡, 只提供**刷新状态**, **不提供"重试开始"**. 同一客户端可重试"停止" |
| 不可用要说明 | 灰色按钮下方用一行小字写原因, 如"输入已超时, 无法开始跟随", 不让用户猜 |
| 异常文案三要素 | 对象 + 问题 + 下一步. 例: "PN-Link 输入已中断. 请检查网线和电源, 恢复后点击'重新跟随'" |
| 硬限制与软限制 | **硬限制**: 事实上做不了, 直接禁用(状态未知时开录, 录制中删除数据). **软限制**: 违反推荐顺序但可行, 允许, 但需要一次确认并说明后果 |
| 不可逆要确认 | 删除类操作进入独立确认页(见 4.5.4) |
| 安全如实 | 采集页底部常驻"紧急情况请使用机器人板端手柄急停, 本页没有急停按钮". 全站不出现"急停""停止机器人"按钮 |

#### 任务中心与待办计数

- **任务中心**位于状态栏右侧, 汇总回传, 回放生成, 清理, 平滑等**长任务**: 排队 / 进行中 / 完成 / 失败(可续传). 任务由后端执行, 刷新或关闭页面不影响. 完成时给出一次提示.
- **待办计数**位于状态栏(任务中心旁), 是待办总数: 待回传 + 待质检 + 待补记 + 可清理, 点击进入数据页的"待处理"标签. 采集页的批次条同理显示"待补记", "待重采". 用户的下一步永远能从计数读出来. 侧边导航栏不显示任何状态, 也没有徽标.

#### 操作端与只读端

同一时刻只有**一个操作端**可发送网页控制指令, 其余浏览器自动进入**只读观看**(例如给穿戴者, 负责人的大屏), 可随时"接管". 这对应 3.2 节"同一时刻只有一人发出开录和停录请求". 操作端令牌只约束浏览器命令. 采集设备按键触发的遥操和录制状态变化仍推送到所有页面.

### 4.4 采集页

采集页覆盖**准备 → 批次 → 单段采集 → 异常处理**. 用户始终停留在同一个页面, 页面随系统状态切换模式, 而不是让用户在多个页面之间跳转.

#### 4.4.1 页面模式

```mermaid
stateDiagram-v2
    [*] --> 未就绪
    未就绪 --> 就绪: 准备清单全部通过
    就绪 --> 采集中: 开始录制
    采集中 --> 保存中: 停止并保存
    保存中 --> 待验收: 录制回到 idle 并给出最终结果
    待验收 --> 就绪: 确认验收, 或选择稍后补记
    就绪 --> 未就绪: 某项失效
    采集中 --> 采集中: 某项失效, 只告警, 不退出
```

| 模式 | 主区域 | 主按钮 | 说明 |
| --- | --- | --- | --- |
| 未就绪 | **准备清单**(主), 预览(缩略) | 无, 每个未通过项各有自己的操作 | 通过项自动折叠, 只展开未通过项 |
| 就绪 | 预览, 批次条, 一段四拍 | **开始录制** | 状态栏就绪标识为绿色, 点击可展开全部检查项复查 |
| 采集中 | 预览放大, 一段四拍, 链路面板, 计时 | 随拍变化, 始终是**下一拍** | 点击预览可全屏 |
| 保存中 | 四拍第 4 拍显示进行中 | 无 | 所有会改变状态的操作锁定 |
| 待验收 | 段验收卡(代替四拍面板) | **确认, 准备下一段** | 预览保持可见 |

**采集中不会被"踢回"未就绪**: 输入中断, 状态未知等只以告警条显示, 因为录制不会因此停止(见 3.6.3 的 1, 4), 页面要保证录制控制入口始终可用.

#### 4.4.2 准备清单

准备清单合并第 1.4 - 1.8 节的检查. **自动项**由后端实时判定, **人工项**由现场人员确认. 全部通过后页面自动进入"就绪", **不需要额外的"完成"按钮**.

| # | 检查项 | 方式 | 通过标准 | 未通过时页面提示 | 对应 |
| :-: | --- | --- | --- | --- | --- |
| 1 | 机器人链路与录制服务 | 自动 | 读到录制状态 `idle` | "未连接到机器人. 请检查网线, 然后查看诊断", 附"查看诊断"入口 | 1.8 #1, #7, 1.9 |
| 2 | 机器人已就绪 | **人工** | 勾选"已使能, 推理中, 站姿正常, 周围无人". 这是对板端操作员口令"机器人就绪"的电子确认 | 提示"请向板端操作员确认". **链路重连, 长时间暂停后自动取消勾选**, 需重新确认 | 1.4, 3.2 |
| 3 | 输入设备 | 选择 + 自动 | 已选 PN-Link 或 PICO, 已连接且三路数据有效. DJ06, Xbox 自动识别, 显示为辅助设备 | 说明具体哪一路无数据. PICO 提示"请在头显内完成校准并点击 Send" | 1.5, 1.8 #2 |
| 4 | 标定 | 引导(PN-Link) / 人工(PICO) | PN-Link: 标定完成. PICO: 勾选"已在头显内校准" | PN-Link 点"开始标定"进入 4.4.3 | 1.7, 1.8 #4 |
| 5 | 预览核对 | **人工** | 缓慢活动身体和双手, 预览中人体与目标对应且无明显抖动, 勾选"预览正常" | 预览放大显示, 提示"出现扭曲请重新标定" | 1.8 #3, 1.7 |
| 6 | 发布许可与站姿 | 自动 | 发布许可为开, 且目标处于站姿 | 许可关闭时提示"打开发布许可". 不在站姿时给出一键"复原" | 1.8 #5 |

要点:

- **输入设备二选一**, 在第 3 项选择. 更换设备仅在"待录制"时可用, 更换后第 4 - 5 项自动重置(对应 3.4.3 中"更换穿戴者, 设备"的规则).
- 设备选择, 就绪判定, 服务启动的参数拼装全部由后端完成. 用户看不到 `--publish`, `--recording`, `--dj06` 等参数.
- 后续每一段开录前, 页面**自动复核**第 1, 3, 6 项(即 3.4.3 的段间检查), 不要求重做人工项.

#### 4.4.3 标定引导(仅 PN-Link)

点击准备清单第 4 项的"开始标定"进入全屏引导, 把 1.7 节的终端文字变成可跟随的步骤. 页面会**先自动让目标复原**(标定只在复原状态接受), 用户不用先按 `X`.

| 阶段 | 页面显示 | 用户动作 | 失败 / 中断 |
| --- | --- | --- | --- |
| ① 就位 | 提示"传感器和手套已固定, 站到标定位置", 勾选确认 | 勾选, 点"开始" | |
| ② 倒计时 | 大号倒计时(约 10 秒), 当前要求的动作名和示意图. VB Pose 显示 **V-Pose**, 提示"保持稳定" | 摆好 V-Pose 并保持 | |
| ③ 采集 | 进度环, 示意图切换到 **B-Pose**, 提示"缓慢, 连续地转到 B-Pose, 不要提前" | 缓慢完成动作 | 提示"请重试", 回到 ① |
| ④ 等待结果 | 进度 100% 后显示"请保持不动, 等待设备结果", **不显示成功** | 保持不动 | |
| ⑤ 完成 | "标定完成", 自动回到准备清单并展开第 5 项预览核对 | 核对预览 | 出现 `calibration failed` 时显示原因, 提供"重试" |

设备要求其他动作(T-Pose, A-Pose, P-Pose, F-Pose)时, 页面以**设备返回的动作名**为准显示对应示意图和要点. 标定成功页**不出现"按 A 跟随"**, 因为跟随属于采集, 且应在开录之后(见 4.4.4).

#### 4.4.4 一段四拍

一段采集被固定成**四拍**: **开录 → 跟随 → 复原 → 保存**. 页面右侧用一条进度轨表示当前所处的拍, 主按钮永远是**下一拍**. 这既对应 3.3.1 的"先开录, 再跟随; 先复原, 再停录", 也让用户形成固定的节奏.

![采集页示意: 采集中, 已开录, 正在跟随](frontend/assets/wireframes/capture-page.svg)

*上图为"已开录, 正在跟随"时的采集页示意, 只表达布局和信息层级, 视觉按 `DESIGN.md`.*

| 标号 | 说明 |
| :-: | --- |
| 1 | 全局状态栏: 连接, 遥操作控制, 录制, 发布许可, 任务中心 |
| 2 | 批次条: 批次, 任务, 穿戴者, 进度, 待重采, 待补记 |
| 3 | 一段四拍进度轨, 由系统状态驱动 |
| 4 | 主按钮: 永远是下一拍, 并标出当前设备的对应按键 |
| 5 | 常驻安全提示, 页面没有急停按钮 |
| 6 | 只读预览, 并标明显示的是目标, 实时链路面板在其下方 |

| 拍 | 主按钮文字 | 后端动作 | 设备按键(只显示当前设备) | 完成信号 |
| :-: | --- | --- | --- | --- |
| 1 | 开始录制 | 发起开录请求 | 键盘 `B` / DJ06 右滑 / Xbox `B` / PICO 右 `B` | 录制状态 **录制中**, 计时增长 |
| 2 | 开始跟随 | 接入跟随, 身体约 2 s, 双手约 0.3 s 过渡 | 键盘 `A` / DJ06 实体 A / Xbox `A` / PICO 右 `A` | 遥操作控制 **控制中**. 过渡期按钮显示"过渡中", 提示保持站稳 |
| 3 | 复原 | 回站姿并张手, 身体约 2 s 过渡 | 键盘 `X` / DJ06 实体 B 短按 / Xbox `X` / PICO 左 `X` | 遥操作控制 **待启动**(站姿) |
| 4 | 停止并保存 | 发起停止请求, 等待最终状态 | 键盘 `S` / DJ06 左滑 / Xbox `Y` / PICO 左 `Y` | 录制状态回到 **待录制**, 并出现"已保存"或"保存不完整" |

行为规则:

1. **采集页和采集设备均可触发四拍动作.** 后端推送确认后的状态, 进度轨据此更新, 并在"最近操作"里显示来源, 如"12:03:20 穿戴者(DJ06) 开始跟随".
2. **第 2 拍到第 3 拍之间是"执行任务"**. 页面显示"执行任务中"和录制时长, 主按钮是"复原", 任务做完再点. 同时展示三路输入的链路状态, 任何一路异常以告警条提示.
3. **顺序保护(软限制)**:
   - 还没开录就点"开始跟随": 确认"尚未开始录制, 本次跟随过渡不会被录入, 仍要跟随?"
   - 还没复原就点"停止并保存": 确认"尚未复原, 机器人会继续跟随, 且下一段起点不一致. 仍要停止录制?"
4. **输入中断后恢复**: 人体和候选自动恢复, 但按钮文案变为"**重新跟随**", 并提示"输入已恢复, 需要重新跟随"(见 2.6, 3.6.3 的 1).
5. **标记异常**: 录制中随时点"标记异常", 从常见标签中选一个(抖动, 输入超时, 手滑, 机器人异常, 其他), 页面自动带上录制内时刻, 并计入该段备注. 对应 3.6.5 "尽量对应录制内时刻".
6. **更多菜单**: "一键收尾"(复原 → 等过渡结束 → 停止并保存), "重新标定", "更换穿戴者", "仅停止录制"(不复原, 带确认). 一键收尾旁标注"不等于停机, 紧急情况请用板端手柄".
7. **采集页键盘快捷键沿用电脑端终端键位**(`B` 开录, `A` 跟随, `X` 复原, `S` 停录, `E` 发布许可, `C` 标定). 板端手柄键位见 1.4. 快捷键仅在页面获得焦点且不在输入框内时生效, 可在设置中关闭.
8. **发布许可** 是状态栏上的独立开关, 不属于四拍. 关闭后预览, 计时, 录制照常, 只是目标不再发给机器人. 页面在关闭时给出持续的警告色提示.

#### 4.4.5 段验收

保存结束后, 右侧的四拍面板切换为**段验收卡**, 不弹窗, 不遮挡预览. 它把 3.3.1 第 6 - 7 步和 3.3.2 记录单合并成一张卡片, **机器能算的自动带出, 人只补两三项**.

| 区域 | 内容 | 来源 | 用户动作 |
| --- | --- | --- | --- |
| 自动核对(只读) | 录制编号(可复制), 时长, 结果 `saved`, 完整性(`counts_final`), 缺失话题, 输入设备, 批次, 任务 | 后端 | 无 |
| 任务完成情况 | 成功 / 失败 / 中断, 单选, 不预选 | 穿戴者, 负责人口头反馈 | 点一下 |
| 穿戴者 | 默认上一次的穿戴者 | 记忆 | 换人时选择 |
| 备注 | 录制中的"标记异常"自动列出(带时刻); 常用标签; 自由文本 | 系统 + 人 | 可选 |
| 操作 | 主按钮"**确认, 准备下一段**"; 次按钮"**稍后补记**" | | 一般 2 次点击完成 |

- **异常形态**: 结果为 `incomplete`, 缺失话题非空或保存出错时, 卡片为错误样式, 写明原因和建议, 并提供"标记需重采". 对应 3.6.4: `saved` 但 `missing_topics` 非空通常需重采; `incomplete` 数据保留, 默认不直接使用.
- **下一段的软门槛**: 上一段既未确认也未选"稍后补记"时, "开始录制"置灰并提示"请先确认上一段". "稍后补记"的段计入数据页的"待补记", 不会丢.
- **首段试采**: 每个批次的第一段默认标记为"试采", 验收卡提示"建议先回传并回放首段, 再继续正式采集"(对应 3.4.1), 附"去质检"入口, 非强制.

#### 4.4.6 批次

批次对应 3.4 节的"一次启动 + 多段采集". 用户不需要手动"创建批次".

- **自动建批次**: 采集页首次进入就绪时, 若没有当前批次, 自动创建一个 `draft` 批次, 名称为日期 + 场次(如 `20261201-下午`), 可改名. 用户不需要手动创建批次.
- **批次条**: 常驻采集页上方, 显示批次名, 任务名, 穿戴者, 进度("已完成 3 / 目标 20", 目标段数可选), 待重采和待补记计数. 任务名仅在"待录制"时可改, **随批次提交**, 如何生效由后端处理, 前端不出现"重启"概念.
- **批次前检查**(对应 3.4.2): `draft` 批次就绪后出现一张卡片, 一键"开始本批次"提交后, 任务名在此生效; 若与当前遥操生效值不同, 后端先按 5.5 的守卫重启遥操并确认新配置生效, 成功后才将批次置为 `open` 并开放开录:

| 项 | 页面显示 | 异常时 |
| --- | --- | --- |
| 磁盘空间 | 板端, 本机剩余空间, 按历史平均体积估算"约可再录 N 段" | 空间偏低时提示"先去数据页回传并清理", 附入口 |
| 旧数据 | "上一批次还有 N 段未回传" | 附入口"去回传", 可忽略 |
| 任务名 | 当前任务名, 可就地修改 | |

- **结束批次**(对应 3.4.4): 批次条上的"结束批次"打开一个**按固定顺序执行的向导**, 前一步未完成时后一步锁定, 因为退出顺序不能颠倒:

| 步骤 | 页面行为 | 方式 |
| :-: | --- | --- |
| 1 | 核对没有进行中或待完成的录制. 仍在录制时引导"先复原, 再停止并保存"; 保存中则等待 | 自动 |
| 2 | "已按实机流程支撑机器人, 并用板端手柄停止推理, 失能" | 人工勾选 |
| 3 | 点"退出遥操". 前置核对已保证无录制, 页面同时提示"退出遥操不会停止板端录制" | 自动执行 |
| 4 | "板端已关闭遥操并退出采集服务" | 人工勾选 |
| 5 | 显示本批次摘要: 段数, 成功 / 失败 / 中断, 待补记, 待重采, 待回传. 主按钮"**去回传本批次**", 跳转数据页并筛选本批次 | 自动 |

可选的**抽检提醒**: 每完成设定段数, 提示"建议回传并抽检一段"(默认关闭, 在设置中开启).

#### 4.4.7 异常的页面表现

下表只列出**前端能感知并需要表现**的情形, 处置动作与第 3.6.3 节一致. 页面的统一原则: **不确定就先查状态, 不要重复请求; 录制中不退出采集模式**.

| 场景(3.6.3) | 页面表现 | 用户下一步 |
| --- | --- | --- |
| 输入中断或超时(#1) | 状态栏遥操作控制变为"输入中断, 保持", 对应那一路在链路面板标红, 告警条写明哪一路, 距今多少毫秒. 并提示是否"标记异常" | 检查设备. 恢复后点"重新跟随". 长时间不恢复则一键收尾 |
| 标定偏差, 动作扭曲(#2) | 无法自动识别, 由用户在预览中发现. "更多"菜单提供"重新标定", 并提示"该段通常不合格" | 复原 → 停录(如在录) → 重新标定 → 重新核对预览 |
| 开录无响应或超时(#3) | "结果未知"卡: 说明"未能确认是否已开始录制", 只提供"刷新状态". **不提供重试开录**, 也不让穿戴者开始动作 | 在状态确认前不动作; 仍不确定时查看诊断 |
| 录制中状态未知(#4) | 计时变灰, 标注"板端可能仍在录制", 保留停止入口 | 恢复连接后读取状态再决定, 不要重启采集 |
| 保存不完整(#5) / 缺失话题(#6) | 段验收卡进入错误形态, 见 4.4.5 | 记录原因, 标记重采 |
| 页面或后端重启时已有录制(#7) | 显示"发现一段进行中的录制 `<编号>`". 能否从页面停止取决于后端能否接管该录制(见第 5 节); 不能时停止按钮置灰, 给出"在板端处理"的指引 | 先确认并保存录制, 再继续 |
| DJ06 断连(#8) | 辅助设备显示"连接断开", 页面按钮和键盘快捷键仍可用, 并提示"如有进行中的录制, 先用页面停止并保存" | 保存后重连设备 |
| 预览在动, 机器人不动(#9) | 页面**无法检测**机器人是否执行. 预览下方常驻标注"显示的是目标, 不是机器人实际姿态". 若发布许可为关, 在预览上叠加醒目提示 | 板端操作员检查使能, 推理, 网口 |
| 磁盘空间不足(#12) | 采集页顶部提示剩余空间低, 附"去数据页清理"; 保存结果为不完整时按 #5 处理 | 回传并清理后再继续 |

### 4.5 数据页

数据页覆盖**回传 → 质检 → 归档 → 清理**, 把 `./record` 的"机器人录制"和"本机录制"两个入口合并为**一个列表**: 用户只面对"一段数据", 不需要区分它在板端还是本机.

#### 4.5.1 列表与阶段

![数据页示意: 待处理列表](frontend/assets/wireframes/data-page.svg)

| 标号 | 说明 |
| :-: | --- |
| 1 | 待办计数(可点击筛选)和存储概览 |
| 2 | 标签页, 批次筛选, 批量操作 |
| 3 | 一行一段, 进度四格, 位置不区分板端与本机的入口 |
| 4 | 主按钮(深蓝)总是该行的下一步 |
| 5 | 点击任意行, 右侧滑出详情抽屉 |

- **一行一段**, 以录制编号为主键(编号可复制, 长编号中间省略, 悬停显示全名), 默认按开始时间倒序. 来自采集页的批次, 任务, 采集结论, 备注自动显示, 与 3.5.1 的数据生命周期一一对应.
- **进度四格**: 已保存(板端) → 已回传(本机) → 已质检 → 已归档. 用户一眼知道每段走到了哪.
- **三个标签页**: **待处理**(默认, 即待回传, 待质检, 待补记, 可清理) / 全部 / 异常(`incomplete`, 状态未知, 未完成下载, 孤立缓存). 顶部的待办计数可直接点击筛选.
- **多选与批量**: 勾选后"回传选中", "清理…", 取代原来的序号输入(`1 3 5` / `2-6` / `all`). 提供"全选待回传".
- **存储概览**: 顶部显示板端, 本机剩余空间. 空间偏低时给出"清理建议", 点击筛选出"可清理"的行.
- **板端离线时数据页仍可用**: 只显示本机数据, 板端列标"未连接", 回传按钮置灰并附"查看诊断", 回放, 质检, 本机清理不受影响(对应 3.5.2 "连接失败返回主菜单, 本机入口仍可使用").
- **位置列的措辞**: "已回传 · 下载时已校验". 不使用"完整""正常"等字样, 避免把"复制一致"误读成"质量合格"(见 2.12).

每一行的**主按钮由状态决定**, 引导"回传 → 质检 → 归档 → 清理"的固定顺序:

| 行状态 | 主按钮 | 次要操作 |
| --- | --- | --- |
| 板端 `saved`, 本机没有 | **回传** | 查看详情 |
| 回传中 / 中断(`.incoming` 有暂存) | 进度条 / **继续**(续传) | 取消 |
| 已回传, 未质检 | **回放质检** | 重新回放, 清理回放缓存 |
| 已质检, 合格 | **标记已归档** | 生成平滑版本(高级) |
| 已质检, 有条件可用 | **查看告警**(时间段与原因) | 标记已归档, 生成平滑版本 |
| 已质检, 不合格 | **安排重采** | 清理 |
| 已归档 | **清理…** | 查看详情 |
| 板端 `incomplete` | **查看原因与取证指引** | 清理…(需确认已取证或确认废弃) |
| 录制中, 保存中, 状态未知, 元数据损坏 | 无, 置灰并写明原因 | |
| 本机孤立项(未完成下载, 孤立缓存) | **清理…** | 继续下载 |

#### 4.5.2 回传

点击"回传"后, 任务进入任务中心, **不阻塞页面**, 用户可继续处理其他行或离开.

- **逐段执行, 互不影响**: 一段失败继续其他段, 最后汇总"成功 4, 失败 1(原因, 重试)". 状态依次为: 排队 → 传输中 → 校验中 → 完成.
- **断点续传**: 中断后该行显示"继续", 机器人上的原始文件保留. 页面不出现 SSH, rsync, 哈希等词.
- **只回传 `saved`**: `incomplete` 的行回传按钮置灰, 写明"仅已保存的录制可回传, 请先查看原因与取证指引"(见 3.6.4).
- **回传后顺势质检**: 单段回传完成时, 行内主按钮自动变为"回放质检", 取代原来的"下载并回放"两个菜单项. 多段回传不自动打开回放.
- **录制期间不回传**(默认策略): 采集中, 保存中时回传和清理置灰, 说明"录制期间不回传, 避免占用链路和磁盘".

#### 4.5.3 质检工作区

点击"回放质检"进入全屏**质检工作区**, 回答一个问题: "**这一段能不能用**". 页面固定提示"校验通过只代表复制一致, 回放生成完整只代表缓存完整, 都不代表适合训练". 回放为离线, 页面标明"不向机器人发送指令".

![质检工作区示意](frontend/assets/wireframes/qc-workspace.svg)

| 标号 | 说明 |
| :-: | --- |
| 1 | 离线回放视图: 三路曲线, 双目视频(启用 EGO 时), 时间轴, 现场异常标记 |
| 2 | L1 - L4 检查清单 |
| 3 | L3 人工目检项, 提供"全部正常"一键 |
| 4 | 结论(含建议值), 原因 / 时间段, 保存 |

| 层级(3.5.3) | 页面形态 | 填写者 |
| --- | --- | --- |
| **L1 完整性** | 自动打勾: 下载校验, 板端结果 `saved`, 无缺失话题且消息数合理, 回放报告完整. 报告中的告警逐条列出, 管理员逐条标记"已确认无影响" | 自动 + 管理员确认告警 |
| **L2 信号质量** | 表格显示各路频率, 最大间隔, 序号缺口, 质量为 0 的时长; 启用 EGO 时加视频帧数与时长. **只展示数值与报告告警, 不判定通过与否**(阈值由数据使用方确定). 点击一行, 回放跳到对应位置 | 管理员浏览 |
| **L3 内容目检** | 检查项: 曲线连续; `reference` 与 `actual` 基本跟随无发散; 段头段尾为站姿; (EGO)双目视频连续清晰. 提供"全部正常"一键 | 管理员 |
| **L4 任务结果** | 只读显示段验收的采集结论, 备注, **现场异常标记**(带时刻, 点击跳转回放对应时刻) | 来自采集页 |

- 未启用 EGO 时, 视频, EGO 相关项整体隐藏(对应 3.5.3 "不适用").
- **结论**: 合格 / 有条件可用 / 不合格. 页面根据 L1 - L4 给出**建议值**(L1 不通过 → 不合格; 有告警 → 有条件可用; 否则合格), 管理员可改. 非"合格"必须写原因; "有条件可用"必须写**时间段和原因**. 采集结论为"失败"时提示"任务失败, 通常不合格".
- 保存结论即记录时间和人, 同步到数据页该行和详情时间线. 选"不合格"时出现"安排重采"按钮(见 4.2 关联 3).

#### 4.5.4 归档与清理

系统不提供备份和上传(见 3.5.6), 页面对此如实表达:

- **标记已归档**: 管理员在团队存储留存数据后, 在页面勾选"我已将该数据留存", 可选填存放位置. 这只是**记录**, 页面不会拷贝文件. 标记后该行的主按钮变为"清理…".

**清理流程**: 选择行 → 选择范围 → 确认页 → 执行 → 结果汇总.

| 范围 | 影响 | 说明文字 |
| --- | --- | --- |
| 删除板端副本 | 只删板端选中的录制, 本机副本保留 | "板端释放空间, 本机不受影响" |
| 仅清理回放缓存 | 只删本机 `replay`, 原始数据保留 | "可随时重新生成" |
| 删除本机录制及缓存 | 清理本机原始数据, 缓存, 暂存, 传输记录, 板端保留 | "板端不受影响" |

规则(对应 3.5.6 的删除操作规则):

1. 只有**已明确结束**的录制可选; 录制中, 保存中, 状态未知, 元数据损坏的行置灰并说明原因.
2. **不预选任何行**, 不默认选中最新一段.
3. **确认页**展示: 位置(板端 / 本机), 录制编号, 完整路径, 段数, 预计释放空间.
4. **风险提示**写在确认页: 删除板端而本机没有副本; 该段尚未标记已归档; `incomplete` 尚未取证(需额外勾选"已取证或确认废弃"); 一句固定文案"下载时已校验不是备份. 删除永久, 没有回收站".
5. 确认按钮默认不可点, 需要**输入"删除"**后才可点击. 点遮罩, 按 `Esc` 都视为取消(对应命令行"直接回车取消").
6. **批量逐项执行**, 结果汇总显示成功, 失败项及编号; 已删除的**不回滚**, 出现部分失败时提示"请刷新列表核对".
7. **软引导**: "清理板端"只有在已质检, 并已归档(或不合格且已记录原因)时才作为主按钮出现; 其他情况仍可从"更多"进入, 但确认页会加重风险提示(对应 3.5.6 "质检 → 归档 → 清理板端 → 清理本机缓存").
8. 正在被回传占用的目录, 页面只提示"该段正在回传, 请稍后再试", 锁与并发细节由后端处理.

#### 4.5.5 详情与回溯

点击任意行, 右侧滑出**详情抽屉**(不跳页), 用一条**时间线**回答 3.5.4 的所有问题, 主线是录制编号:

```mermaid
flowchart LR
    A["采集<br/>谁, 何时, 任务, 批次<br/>结论, 备注, 异常标记"] --> B["回传<br/>时间, 来源, 校验"]
    B --> C["质检<br/>结论, 原因, 时间, 人"]
    C --> D["后处理<br/>派生的平滑版本"]
    D --> E["归档 / 清理<br/>留存位置, 清理记录"]
```

| 区域 | 内容 |
| --- | --- |
| 头部 | 完整录制编号(可复制), 批次, 任务, 位置, 当前阶段 |
| 时间线 | 上图各阶段, 每一阶段显示时间, 操作人, 结果. 可点开查看细节 |
| 关键数据 | 完整性(`counts_final`, 缺失话题, 各话题消息数); 本机副本与板端是否一致(来自传输记录); 回放报告摘要 |
| 记录单 | 采集结论, 备注, 现场异常标记. **"待补记"的段在这里补填**, 修改保留历史 |
| 位置 | 板端和本机的路径, 仅在此处和清理确认页展示 |
| 不完整的原因 | `incomplete` 的段显示板端录制状态里的错误原因, 并指引"查看板端日志"(见 3.6.4) |

**后处理(上半身平滑, 可选)**: 在详情"更多 → 生成平滑版本"进入, 属于高级功能, 默认不突出. 打开时固定提示: "离线处理, 使用未来样本, 不能用于实时控制; 原始数据不变; 平滑会同时抑制快速动作, 请对比后再决定是否采用". 产物作为**子条目**缩进显示在原录制下方, 标注"派生: 平滑 60ms", 并可回溯到原编号(见 3.5.5).

### 4.6 设置页

设置页的目标是**少**: 日常使用不需要进入. 只有出问题或换环境时才来.

| 分组 | 内容 | 默认状态 |
| --- | --- | --- |
| **诊断**(置顶) | 一键自检, 逐项显示通过 / 未通过, 原因和可执行的修复 | 展开 |
| 常用 | 默认输入设备, 默认任务名, 键盘快捷键开关, 完成 / 异常提示音, 抽检提醒间隔 | 展开 |
| 数据 | 本机存储位置与占用, 低空间提醒 | 展开 |
| 连接(高级) | 机器人地址, 电脑连接机器人的网口, 回传目标, 输入设备地址 | **折叠**, 一般自动识别 |

**一键自检**把 1.6 ①, 1.8, 1.9 中容易出错的环节变成检查项, 每项给出人话的结论和下一步:

| 自检项 | 未通过时的表述 | 修复方式 |
| --- | --- | --- |
| 机器人网口地址 | "电脑连接机器人的网口地址与配置不一致, 预览会动但机器人收不到目标" | 自动识别正确网口, 提供"使用建议地址并应用" |
| 机器人可达与录制服务在线 | "无法读取机器人录制状态" | 提示检查网线, 板端采集服务 |
| 录制接口已加载 | "电脑端缺少录制接口, 无法开始录制" | 提示联系管理员, 附诊断信息 |
| 回传通道可用 | "无法连接机器人的回传通道" | 提示检查网络, 机器人在线 |
| 输入设备服务 | PN-Link: 动捕网口是否连通; PICO: 服务是否在线 | 提示对应排查步骤 |
| 磁盘空间 | 板端, 本机剩余空间 | 链接到数据页的清理建议 |

- 所有修改统一用"**应用**"提交. 若修改需要重启遥操服务, 弹出一次确认并说明"将中断当前输入, 约需数秒"; **录制中和保存中不允许应用**, 避免产生无法由页面接管的录制.
- 其他页面通过"查看诊断"进入时, 自动滚动到相关自检项. 全部通过后显示"返回采集".

### 4.7 习惯养成机制

交互的目标不止是"能用", 而是让操作员**自然形成**第 3 节要求的良好习惯.

| 要养成的习惯 | 机制 | 业务依据 |
| --- | --- | --- |
| 先开录, 再跟随; 先复原, 再停录 | 四拍进度轨 + 主按钮永远是下一拍 + 违序时二次确认 | 3.3.1 要点 1, 2 |
| 每段都验收并留痕 | 验收卡紧跟保存, 两次点击完成; 下一段前的软门槛; 批次条的"待补记"计数 | 3.3.2, 录制编号是唯一关联键 |
| 看状态再动作 | 状态栏常驻; 不可用按钮就近写原因; 以系统确认为准 | 3.6.1, 3.6.2 |
| 现场口令不省略 | "机器人已就绪"勾选是口令的电子确认, 链路重连后自动失效, 需重新确认 | 3.2 现场协同约定 |
| 首段先质检 | 批次首段标记"试采", 验收卡提示去质检 | 3.4.1 |
| 当天数据当天回传, 不积压 | 状态栏待办计数; 结束批次一键"去回传"; 批次前显示旧数据和剩余空间 | 3.4.2 |
| 先质检, 再归档, 再清理 | 行主按钮顺序 + 清理软引导 + 确认页风险提示 | 3.5.6 |
| 异常必记 | 录制中一键"标记异常"带时刻; 验收卡自动带出; 质检页可跳转 | 3.6.5 |
| 少记按键 | 按钮上显示当前设备按键; 网页快捷键与原终端一致 | 2.5 |
| 固定节奏感 | 主操作的位置, 颜色, 文案固定; 完成时给出明确反馈, 如"已保存 · `<编号>`" | `DESIGN.md` 第 5 节 |

### 4.8 前后端职责边界

#### 对用户屏蔽的底层内容

| 底层内容 | 由谁处理 | 前端看到的 |
| --- | --- | --- |
| 环境变量, ROS 域, DDS 网口白名单, 录制接口加载 | 后端自动识别和生成 | 诊断结论: 通过 / 不通过及原因 |
| 启动命令及参数(`--publish`, `--recording`, `--dj06` 等) | 后端按所选设备拼装 | "输入设备"一个选项 |
| 开录请求的 `request_id`, 只能停自己的录制, 45 秒超时 | 后端维护 | "处理中", "结果未知" |
| 多设备控制事件, 队列, 去重, 排序 | 后端汇聚 | 动作事件 + 来源 |
| 3 秒状态过期判定 | 后端 | 状态 `unknown` |
| SSH, rsync, SHA256 校验, 暂存目录, 文件锁 | 后端任务 | 进度, 结果, 续传 |
| 回放缓存和报告生成 | 后端任务 | 报告摘要, 回放视图 |
| 目录结构(`raw`, `replay`, `transfers`...) | 后端 | "位置: 板端 / 本机", 路径仅在详情和确认页展示 |

#### 前端依赖后端提供的能力

以下能力需在第 5 节落实. 其中**第 3 项在第 3 节中目前由人工记录单承担**, 前端把它内置进段验收和质检流程, 属于新增能力.

| # | 能力 | 说明 |
| :-: | --- | --- |
| 1 | **状态推送** | 实时推送录制状态, 运行状态, 三路输入, 发布许可, 设备连接, 控制事件(含来源), 以及由后端汇总的"段阶段", 前端只渲染, 不自行推断 |
| 2 | **控制命令** | 开始录制, 停止并保存, 跟随, 复原, 发布许可, 标定, 一键收尾, 选择输入设备, 退出遥操. 每个命令有"已受理 / 已确认 / 失败"的回执 |
| 3 | **批次与记录单存储** | 批次, 目标段数, 任务, 穿戴者, 采集结论, 备注, 现场异常标记, 质检结论, 归档标记, 补记历史. 全部以录制编号关联 |
| 4 | **统一录制库** | 合并板端与本机列表, 提供阶段, 状态, 空间, 本机副本一致性 |
| 5 | **长任务** | 回传, 回放生成, 清理, 平滑: 排队, 进度, 结果, 续传, 取消 |
| 6 | **诊断与修复** | 自检项列表, 原因, 一键修复, 应用配置时的服务重启 |
| 7 | **任务名随批次生效** | 前端不暴露"修改配置后重启"的概念 |
| 8 | **回放视图** | 可嵌入页面的回放视图, 支持按时刻跳转 |

#### 术语对照

前端使用面向操作员的用语. 开发和排障时, 第 1 - 3 节的原始术语仍然适用.

| 前端用语 | 第 1 - 3 节术语 |
| --- | --- |
| 待录制 / 录制中 / 保存中 | `idle` / `recording` / `saving` |
| 状态未知 | `unknown` |
| 保存不完整 | `result = incomplete` |
| 控制中 / 待启动 / 输入中断, 保持 | 跟随 / 站姿 / 该路保持 |
| 开始跟随 / 复原 | 电脑端终端键盘 `A` / `X` |
| 发布许可 | 电脑端终端键盘 `E` |
| 就绪 | 1.8 就绪检查全部通过 |
| 已回传 · 下载时已校验 | `raw/<编号>` + `transfers/<编号>.json` |
| 回放质检 | `replay/<编号>` + `report.json` + 3.5.3 L1 - L4 |

## 5 后端功能

本节面向**后端和前端开发者, 以及产品设计者**, 说明第 4 节三个页面背后的后端: 它由哪些模块组成, 各模块**负责什么, 不负责什么**, 模块之间如何协作, 以及如何**复用 `rp_teleop` 现有实现而不改变其行为**. 前端只渲染状态, 发送意图; 规则, 判定, 顺序, 防错和状态推导都在后端.

> **本节起点**: 第 4.8 节"前端依赖后端提供的能力"中的 8 项清单.
> **本节终点**: 每项能力都有明确的责任模块, 数据来源, 接口形态和降级方式. 前端不需要知道环境变量, ROS, SSH, 目录结构和命令行参数.

### 5.1 设计目标与原则

后端要同时满足三件事: **把第 1 - 3 节的人工流程变成可靠的自动流程**, **让第 4 节的前端几乎不含业务逻辑**, **不破坏 `rp_teleop` 已经验证过的实现**.

| 原则 | 做法 | 带来的效果 |
| --- | --- | --- |
| **权责单一** | 每个模块只有一个变化原因. **一个事实只有一个写入者**, 与 `rp_teleop` 的单写者风格一致(2.4, 2.6) | 出问题时知道该看哪个模块, 修改不会波及其他模块 |
| **复用而不重写** | 对 `rp_teleop` 的入口做适配(启动脚本, `transfer.py`, `replay.py`, `smooth_recording.py`), 不复制它们的规则: 删除规则, 哈希校验, 录制请求关联, 回放缓存签名 | 规则只有一份, 不会出现"页面和 `./record` 行为不一致" |
| **前端无逻辑** | 后端直接给出**当前主动作, 每个动作是否可用及原因, 是否需要确认, 异常文案(对象 + 问题 + 下一步)** | 前端不拼状态, 不判顺序, 不维护状态机 |
| **事实与派生分离** | 适配层只发布自己观察到的**事实**; 就绪, 拍, 阶段, 待办计数等**派生状态**由持有规则的领域模块计算 | 换一种采集设备或数据来源时, 规则不用改 |
| **机器数据以文件为准, 业务数据以库为准** | 不把 `session.json`, `report.json` 的内容复制进库, 只存业务信息和引用, 以录制编号关联 | 没有"两份数据不一致"的问题; 库损坏不影响数据 |
| **注册式扩展** | 输入设备, 检查项, 长任务类型, 质检项, 清理范围都是注册项 | 新增能力不修改已有模块, 前端按列表渲染 |
| **如实表达边界** | 后端不提供也不伪装急停; 无法确认的事实标为"未知"(如机器人是否执行了目标); 不替使用方给出数据质量阈值 | 与 2.6, 2.12, 3.6.1 一致, 不制造安全错觉 |
| **故障隔离与降级** | 模块独立失败, 只影响自己的域, 并向前端说明 | 板端离线时本机回放, 质检, 清理照常可用(4.5.1) |

**后端不做的事**:

| 不做 | 原因 | 谁来做 |
| --- | --- | --- |
| 机器人上电, 电机使能 / 失能与复位, 推理启停, 手测试 | 在机器人旁, 属现场安全操作(1.4, 3.2) | 板端操作员执行, 采集页记录就绪和收尾的**人工确认**(4.4.2, 4.4.6) |
| 急停, 停止机器人 | 当前没有软件急停, 软件开关也不等于停机(2.6) | 板端手柄 / 急停 |
| 备份, 上传到团队存储 | 当前系统不提供(3.5.6) | 数据管理员, 后端只记录"已留存"标记 |
| 质检阈值判定, 训练数据转换 | 阈值由数据使用方决定(3.5.3) | 数据使用方 |
| 多用户账号, 远程多机部署 | 现场是单机单操作端(4.3) | 通过"操作端令牌"保证同一时刻一个操作端 |

### 5.2 总体架构

#### 分层与模块

后端分为**接入层, 领域层, 平台层, 适配层**. 依赖只能**自上而下**: 适配层不知道页面存在; 领域层不直接操作 ROS, SSH 或解析 repository 文件格式, 通过适配层取得规范化事实. 本机录制文件也经录制数据适配器读取, 不由 B7 / B8 直接解析目录和 JSON.

```mermaid
flowchart TB
    FE["<b>前端</b> 采集 / 数据 / 设置<br/>只渲染状态, 发送意图"]

    subgraph ACC["接入层"]
        B1["<b>B1 接入网关</b><br/>REST + WebSocket<br/>操作端令牌 · 命令回执 · 预览反代"]
    end

    subgraph DOM["领域层 (业务规则在这里)"]
        B5["<b>B5 就绪与诊断</b><br/>检查项 · 人工确认 · 一键自检"]
        B6["<b>B6 采集编排</b><br/>批次 · 段 · 四拍 · 守卫 · 验收"]
        B7["<b>B7 录制库</b><br/>合并板端与本机 · 阶段 · 下一步动作"]
        B8["<b>B8 质检</b><br/>L1 - L4 · 结论 · 回放视图"]
    end

    subgraph PLAT["平台层 (无业务规则)"]
        B2["<b>B2 状态中枢</b><br/>事实汇聚 · 增量推送"]
        B9["<b>B9 任务引擎</b><br/>队列 · 锁 · 进度 · 续传"]
        B10["<b>B10 存储与配置</b><br/>记录单库 · 设置 · 覆盖层"]
    end

    subgraph ADP["适配层 (对接 repository 与机器人)"]
        B3["<b>B3 遥操服务</b><br/>进程 · 命令 · 设备 · 遥测"]
        B4["<b>B4 机器人链路</b><br/>ROS 探针 · SSH 通道"]
        ADP_DATA["<b>录制数据适配器</b><br/>目录 / JSON / repository 工具<br/>→ 规范化录制事实"]
    end

    EXT1["rp_teleop 遥操进程<br/>(五个进程, 键盘 / 日志)"]
    EXT2["机器人板端<br/>capture_recorder · 磁盘"]
    EXT3[("recordings/<br/>raw · replay · transfers")]
    EXT3 --> ADP_DATA
    ADP_DATA --> B7 & B8
    EXT4["离线工具<br/>transfer · replay · smooth · rerun"]

    FE <-->|"REST / WebSocket"| B1
    B1 --> B5 & B6 & B7 & B8 & B9 & B10
    B2 -.->|"推送"| B1
    B3 & B4 -.->|"事实"| B2
    B5 & B6 & B7 & B8 -.->|"派生状态"| B2
    B6 -->|"命令"| B3
    B6 --> B10
    B5 --> B3 & B4
    B7 --> B4 & B10
    B8 --> B10
    B9 --> B4 & EXT4
    EXT4 --> EXT3
    B3 <--> EXT1
    B4 <-->|"DDS · SSH"| EXT2
```

图中实线是**调用**, 虚线是**事实 / 事件发布**或**只读访问**. 模块只通过两种方式协作: **接口调用**(命令)和**状态中枢**(事实). **不共享存储, 不直接读取对方的文件**.

#### 模块职责与数据主权

"数据主权"指该数据**只有这个模块能写**, 其他模块只能读或订阅.

| ID | 模块 | 负责 | **不**负责 | 数据主权(唯一写入者) | 服务的前端位置 |
| :-: | --- | --- | --- | --- | --- |
| B1 | 接入网关 | 协议适配, 操作端令牌, 命令回执, 统一错误, 预览反向代理 | 任何业务判断 | 操作端令牌, 命令回执表 | 全部 |
| B2 | 状态中枢 | 汇聚各模块发布的事实和派生状态, 生成全量快照与增量推送 | 产生或改写状态 | 内存快照, 版本号 | 状态栏, 全部页面的实时更新 |
| B3 | 遥操服务 | 遥操进程的启停与参数, 向遥操注入控制命令, 解析遥操输出为事实, 设备与遥测 | 业务顺序, 录制状态权威, 就绪判定 | 遥操进程, 设备事实, 运行状态, 遥测 | 状态栏, 采集页 |
| B4 | 机器人链路 | 读取机器人录制状态, 板端文件与磁盘, 接管孤立录制 | 录制的发起(由遥操内的录制客户端完成, 见 5.3) | 录制状态镜像, 板端清单缓存 | 状态栏, 采集页, 数据页 |
| B5 | 就绪与诊断 | 检查项注册与评估, 人工确认的有效期, 一键自检与修复 | 页面模式切换(由 B6 决定) | 检查结果, 人工确认记录 | 准备清单, 设置页 |
| B6 | 采集编排 | 批次, 段, 四拍推导, 组合命令(一键收尾), 软 / 硬限制, 段验收 | 如何按键(B3), 如何读录制状态(B4) | 批次, 段, 验收, 标记 | 采集页 |
| B7 | 录制库 | 合并板端与本机, 阶段推导, 下一步动作与可用性, 待办计数, 追溯时间线 | 执行回传, 清理(B9) | 无(纯派生, 只读视图) | 数据页, 详情抽屉 |
| B8 | 质检 | L1 - L4 清单, 结论建议与校验, 回放视图服务 | 数据传输, 缓存生成(B9) | 质检结论(经 B10 持久化) | 质检工作区 |
| B9 | 任务引擎 | 长任务的排队, 资源锁, 进度, 取消, 续传, 重启恢复; 清理的"计划 - 确认 - 执行" | 任务的业务含义 | 任务记录 | 任务中心, 数据页 |
| B10 | 存储与配置 | 记录单库, 设置, 配置覆盖层, 导出 | 业务规则 | 全部业务元数据, 设置 | 设置页, 各页面的持久化 |

#### 协作规则

1. **事实走状态中枢, 命令走显式接口.** B6 要开始录制, 调 `B3.command("record.start")`, 不知道对应哪个按键; B7 要知道板端有哪些录制, 调 `B4.list_recordings()`, 不知道用了 SSH.
2. **所有写操作带 `command_id`**, 重复提交返回同一回执, 不重复执行(对应 4.3 "同一动作不会重复提交").
3. **派生状态只由规则持有者计算, 且可重算.** 重启后端后, 由事实(状态中枢)加库(B10)重建全部派生状态, 不依赖进程内缓存.
4. **适配层可替换.** B3 和 B4 各自定义接口, 实现可以更换(见 5.3 的两档实现), 上层不改.

### 5.3 与 rp_teleop 的集成方式

**后端是 `rp_teleop` 的使用者, 不是它的改写者.** `rp_teleop` 的五进程结构, 单写者的 `RuntimePolicy`, 录制客户端和离线工具都已验证过, 后端在它们之外封装一层.

#### 复用清单

| 现有资产 | 后端如何使用 | 使用方 | 是否需要改动 repository |
| --- | --- | --- | :-: |
| `scripts/run_pnlink.sh`, `scripts/run_pico_controller.sh` 及参数 `--publish --recording --dj06 --gamepad` | 作为子进程启动, 参数按所选设备由 B3 拼装(1.6) | B3 | 否 |
| 键盘控制: 标准输入为管道时, `keyboard_worker` 按字节读取, 与终端按键同义 | B3 向子进程写入单个字符 `A X E B S C N F R` | B3 | 否 |
| 终端结构化日志 `[control] [state] [recording] [pn] [dj06] [worker]` | B3 逐行解析为事实(见 5.5 日志契约) | B3 | 否 |
| `logs/performance/*.log`(每个进程每秒一行 JSON) | B3 读取输入频率, 发布频率和耗时, 生成遥测 | B3 | 否 |
| Viser 只读预览 `127.0.0.1:8083`(PN) / `:8082`(PICO) | 前端用 iframe 嵌入, 由 B1 反向代理, **端口对前端不可见** | B1 | 否 |
| `/recording/status` 话题, `/recording/start`, `/recording/stop` 服务 | B4 的**只读 ROS 探针**订阅状态; 开始 / 停止仍由遥操内的录制客户端发起 | B4 | 否 |
| `src/rp_teleop/recording/transfer.py`(仅标准库; 远端辅助代码经 SSH 传入) | 导入 `list_recordings`, `Remote.query`, `deletion_plan`, `delete_recording`, `transfer_lock`; 下载以子进程执行 `--session` | B4, B7, B9 | 否 |
| `scripts/replay_recording.sh <session> --output <dir> --save-only` | 子进程生成 `replay.rrd` 与 `report.json`, 不打开查看器 | B9 | 否 |
| `scripts/smooth_recording.py` | 子进程生成 `processed/<新目录>` | B9 | 否 |
| `configs/**/*.yaml`, `fastdds_robot_link.xml` | 作为**只读基线**; 需要变更时生成**覆盖层副本**(绝对路径引用), 不改仓库文件(见 5.13) | B10 | 否 |
| `recordings/{raw,replay,.incoming,transfers}` 目录布局, `session.json`, `report.json`, `transfers/<编号>.json` | 事实来源. 录制数据适配器调用 repository 工具或解析文件, 向 B7 / B8 提供规范化事实; 布局, 命名, 文件锁仍由 repository 工具维护 | 录制数据适配器 → B7 / B8 | 否 |

#### 不改变的实现

后端**不重新实现, 不绕过**下列规则, 只调用并把结果翻译给前端:

- 遥操的五进程结构, `RuntimePolicy` 的 A / X / E 语义, 输入超时后需重新 A(2.6).
- 录制客户端的请求关联: 每次开始生成新的 `request_id`, **只能停止自己发起的录制**, 45 秒请求超时表示结果未知, 3 秒状态过期显示 `unknown`(2.8).
- 传输: 先读源端 SHA256, 暂存到 `.incoming`, 逐文件校验后才进入 `raw/`, 全程持有本地传输锁(2.10).
- 删除: 只删明确结束的录制, 删除计划带文件指纹, 确认后复核, 路径越界和符号链接拒绝(3.5.6).
- 回放: 离线, 不加载 ROS, 缓存以输入哈希和参数签名为准(2.10).

#### 遥操桥的两档实现

B3 向外只暴露一个接口: **发送命令并得到回执, 订阅遥操事实**. 内部有两种实现, 可以切换, **其余模块感知不到差别**:

```mermaid
flowchart LR
    subgraph IF["B3 对外接口 (不变)"]
        C["command(name, args)<br/>→ 回执 accepted / confirmed / failed"]
        F["facts()<br/>→ 运行状态, 设备, 遥测, 控制事件"]
    end
    subgraph A["档位 A · 进程管道 (默认, 零改动)"]
        A1["向子进程 stdin<br/>写单字节按键"]
        A2["解析 stdout 日志<br/>+ 读性能日志"]
    end
    subgraph B["档位 B · 控制接口 (可选增量)"]
        B1["本机 Unix socket<br/>结构化命令"]
        B2["每个 tick 导出<br/>状态快照"]
    end
    C --> A1 & B1
    A2 & B2 --> F
    A1 --> K["键盘源<br/>(已有 control 源)"]
    B1 --> N["api 源<br/>(新增 control 源,<br/>与 keyboard / dj06 / gamepad 同级)"]
    K & N --> Q["同一个控制事件队列<br/>→ RuntimePolicy"]
```

| 对比 | 档位 A: 进程管道(默认) | 档位 B: 控制接口(可选) |
| --- | --- | --- |
| 命令入口 | 写 stdin. 遥操以 `source=keyboard` 接收 | 新增 `api` 控制源, 带 `command_id`. 与 DJ06, Xbox 同样进入控制事件队列 |
| 回执依据 | 匹配 `[control-received]` 与 `[control]` 行的 `source + seq` | 命令回执直接携带处理结果 |
| 状态来源 | 解析日志和性能日志 | 遥操每个 tick 导出快照: 运行状态, 三路输入, 链路指标, 录制诊断, 最近控制事件 |
| 后端重启 | **无法重新接管**子进程 stdin, 需要重启遥操(见 5.16) | 可重新连接, 不中断遥操 |
| 对 repository 的改动 | **无** | 新增一个控制源和一个快照导出. 均为增量, **不改 `RuntimePolicy`, 不改既有控制源** |
| 主要风险 | 日志格式是隐式契约, 用**契约测试**(真实日志样本)锁定 | 需随 repository 发版 |

档位 A 使后端**今天就能落地**; 档位 B 是稳定性升级, 不是前置条件.

### 5.4 状态模型与推送

#### 状态域

B2 汇聚下表各域的事实或派生状态, 与 4.3 全局状态栏的维度一一对应:

| 状态域 | 发布者 | 内容 | 状态栏维度(4.3) |
| --- | --- | --- | --- |
| 连接 | B3, B4 | 机器人(ROS, SSH), 输入设备, 辅助设备(DJ06, Xbox), 遥操进程 | 连接 |
| 遥操作控制 | B3 | 站姿 / 过渡接入 / 跟随 / 复原过渡 / 该路保持; 三路通道状态; 发布许可 | 遥操作控制, 发布许可 |
| 录制 | B4 | `unknown / idle / starting / recording / saving / error`, 结果, 时长, 编号, 缺失话题 | 录制 |
| 遥测 | B3 | 三路输入 Hz, 距今 ms, 发布 Hz, 本机发布延迟 | 遥测 |
| 就绪 | B5 | 每个检查项结果, 总体是否就绪, 阻塞项 | 就绪标识 |
| 采集流程 | B6 | 页面模式, 当前拍, 批次, 当前段, 待补记 / 待重采 | 批次条, 四拍进度轨 |
| 任务 | B9 | 各长任务的状态与进度 | 任务中心 |
| 库待办计数 | B7 | 待回传 / 待质检 / 待补记 / 可清理 | 状态栏待办计数 |

#### 录制状态的权威规则

录制状态是全系统最关键的事实, 来源和冲突处理固定如下:

1. **以 B4 的 ROS 探针为准**(镜像 `/recording/status`), B3 从遥操日志解析的 `[recording]` 行只作交叉验证. 两者冲突时以 B4 为准.
2. **3 秒无更新 → `unknown`**(与 `status_timeout_s` 一致). 若此前是 `starting / recording / saving`, 同时标记 `last_known`, 前端据此显示"板端可能仍在录制", **不提示"录制已停止"**(3.6.2).
3. `result`, `counts_final`, `missing_topics` 只在状态回到 `idle` 或 `error` 后才构成**最终结果**; 一次录制只发布**一次** `recording_finished` 事件, 供 B6, B7 驱动验收和待办计数.
4. 状态与遥操的跟随状态**相互独立**(2.2 "采集 ≠ 录制"), B2 不合并, 只并列发布.

#### 推送协议

`GET /api/v1/stream`(WebSocket). 连接后先发**全量快照**, 之后只发**增量**; 前端始终只是渲染.

| 消息 | 内容 |
| --- | --- |
| `snapshot` | 全量状态, 带版本号 `rev` |
| `delta` | `{topic, rev, data}`, 只含变化的状态域 |
| `event` | 一次性事件: `control_event`(含来源, 如"穿戴者(DJ06) 开始跟随"), `recording_finished`, `job_update`, `notice`(提示音, 完成提示) |

断线重连携带 `since=rev`; 缺口过大时后端重发全量. 多个浏览器同时连接, 后端只对**操作端**接受命令, 其余为只读(见 5.14).

#### 视图模型: 前端只渲染

采集页, 数据页的每个动作都由后端给出**是否可用, 为什么不可用, 是否需要确认**, 前端不做判断. 采集页"采集中, 正在执行任务"时的状态示例:

```json
{
  "rev": 18342,
  "capture": {
    "mode": "capturing",
    "beat": 3,
    "beat_label": "执行任务中",
    "primary": {
      "id": "restore", "label": "复原", "key_hint": "DJ06 实体 B 短按",
      "enabled": true
    },
    "actions": [
      {"id": "record_start", "label": "开始录制", "enabled": false,
       "reason": "正在录制中"},
      {"id": "stop_save", "label": "停止并保存", "enabled": true,
       "confirm": {"code": "STOP_BEFORE_RESTORE",
                   "text": "尚未复原, 机器人会继续跟随, 且下一段起点不一致. 仍要停止录制?"}}
    ],
    "segment": {"id": "20261201_143015_a1b2c3d4", "elapsed_s": 42.3, "trial": true},
    "banners": [
      {"level": "warn", "object": "PN-Link 右手", "problem": "输入已中断 320 ms",
       "next_step": "检查手套连接, 恢复后点击「重新跟随」"}
    ]
  },
  "statusbar": {
    "connection": {"robot": "connected", "input": "connected", "aux": [{"name": "DJ06", "state": "connected"}]},
    "teleop": "following",
    "recording": {"state": "recording", "text": "录制中", "elapsed_s": 42.3},
    "telemetry": [{"channel": "body", "hz": 49.8, "age_ms": 12, "state": "live"}],
    "publish": {"enabled": true}
  }
}
```

说明: `mode` 对应 4.4.1 的页面模式, `beat` 对应 4.4.4 的四拍, `key_hint` 只显示**当前设备**的对应按键. 所有可见文案(含异常的"对象 + 问题 + 下一步")由后端按第 4 节词表给出.

### 5.5 遥操服务(B3)

B3 是后端与 `rp_teleop` 之间**唯一**的接口. 它负责让遥操进程"按所选设备启动, 能被控制, 状态可观察", 不关心这些状态在业务上意味着什么.

#### 进程生命周期

```mermaid
stateDiagram-v2
    [*] --> stopped
    stopped --> starting: start(设备)
    starting --> running: 五个进程均 ready
    starting --> failed: 启动超时 60 秒 / 进程异常退出
    running --> stopping: stop / restart
    stopping --> stopped: 进程退出
    running --> failed: 进程异常退出 / 控制队列溢出
    failed --> stopped: 清理
```

- **启动成功的判定**: 日志依次出现 `[worker] name=... ready`(source, body, left, right), 与遥操自身的 `startup_timeout_s` 一致. 之后 B3 向 B2 发布 `teleop.running`.
- **进程异常退出**: 遥操的控制队列溢出会使其停止运行(2.5). B3 发布 `failed` 和原因, 由 B6 决定页面表现, **B3 不自动重启**, 以免在录制中重复拉起遥操.
- **退出的硬限制**: 录制中, 保存中, 或状态未知且此前在录制时, B3 拒绝 `stop`, 返回 `RECORDING_ACTIVE`. 因为**退出遥操不会停止板端录制**(2.8). 仅崩溃恢复路径可强制清理.

#### 启动参数与环境装配

这些内容对前端完全不可见(4.8). B3 根据"所选输入设备 + 当前事实"拼装:

| 项 | 取值规则 | 对应 |
| --- | --- | --- |
| 入口脚本 | PN-Link → `run_pnlink.sh`; PICO → `run_pico_controller.sh` | 1.6 ② |
| `--recording` | **始终带上**, 否则无法远端控制录制 | 1.6 ② |
| `--publish` | **仅当** B5 中"机器人已就绪"的人工确认有效时才带上; 否则不带(发布许可关闭), 确认后再由 B6 发布 `publish.set(on)` | 1.6 ②, 4.4.2 #2 |
| `--dj06` | 启动时探测到 `DJ-06` 设备可读才带上 | 1.5.1 ③ |
| `--gamepad` | 启动时探测到 Xbox 手柄才带上 | 2.5 |
| `ROS_DOMAIN_ID`, `ROS_LOCALHOST_ONLY`, `RMW_IMPLEMENTATION` | 取设置(默认 `0 / 0 / rmw_fastrtps_cpp`) | 1.6 ② |
| `FASTRTPS_DEFAULT_PROFILES_FILE` | 默认指向仓库的 `fastdds_robot_link.xml`; 经诊断修复后指向**覆盖层**副本 | 1.6 ①, 5.7 |
| `CAPTURE_SETUP` | 取设置或自动发现(本机编译的 Humble 接口), 不使用板端 ARM64 的 install | 1.6 ② |
| `NO_COLOR=1` | 让日志没有颜色转义, 便于解析 | - |
| 环境 | 以**干净环境**启动, 不继承 conda / uv 的激活环境, 作用等同 1.6 的 `ros_humble` | 1.6 ② |
| 配置文件 | 仓库基线; 任务名变更时使用**覆盖层**(5.13) | 3.4.2 |

> **启动顺序保护**: `--publish` 会在遥操启动时**立即向机器人发送站姿目标**(1.6). 所以"启动遥操并发布"必须晚于"机器人已就绪"的人工确认, 这条规则由 B3 在启动前强制检查, 而不是靠前端控制按钮顺序.

#### 重启策略

对应 3.4.3 的"复用规则". 前端只看到"处理中", 是否重启, 何时重启由后端决定:

| 触发 | 是否重启遥操 | 前置守卫 |
| --- | :-: | --- |
| 切换输入设备 | 是 | 待录制, 无进行中的录制 |
| 修改任务名(随批次提交) | 是 | 同上. 在"开始本批次"时自动完成 |
| PICO 重新校准 / 更换穿戴者 | 是 | 同上 |
| DJ06 蓝牙重连 | 是(重连后才能被识别) | **无进行中的录制**; 有则先走停止流程 |
| 应用网口 / 连接类配置 | 是 | 录制中, 保存中**不允许应用**(4.6) |
| PN-Link 重新标定 | 否 | 作为 `C` 命令执行 |
| 输入中断后恢复 | 否 | 候选自动恢复, 由 B6 提示"重新跟随" |

重启流程: 优雅停止(发 `Esc` 字符, 等待 `shutdown_timeout_s`, 超时发 SIGTERM)→ 清理 → 按新参数启动 → 等待 ready.

#### 命令目录

B3 对外暴露**语义命令**, 内部映射为按键. 其他模块只使用左列.

| 命令 | 注入(档位 A) | 确认信号 | 失败信号 |
| --- | --- | --- | --- |
| `follow` | `A` | `[control]` 行 `action=A`, `mode=follow`, 且至少一路为 `armed` | 无有效输入时所有通路均非 `armed` → 回执带 `NO_FRESH_INPUT`(2.6: 无输入时 A 不预约恢复) |
| `restore` | `X` | `action=X`, `mode=stand` | `ignored` / `rejected` |
| `publish.set(on/off)` | `E`(仅当当前状态与目标不同时发送, **按状态而不是按切换**) | `E=on/off` 与目标一致 | 超时未变化 |
| `record.start` | `B` | `result=recording request queued`; 最终以 B4 的 `recording` 为准 | `recording request ignored: ...`, `recording disabled` |
| `record.stop` | `S` | `recording request queued`; 最终以 B4 的 `saving → idle + result` 为准 | 同上 |
| `pn.calibrate` | 若非站姿先 `X`, 待 `mode=stand` 后 `C` | `[pn] calibration starts in Ns` → 进度 → `calibration complete` | `calibration failed: <原因>`, `rejected: calibration requires stand mode` |
| `pn.capture.start / stop` | `N` / `F` | `[pn] command=n/f result=...` | 对应 `code != 0` |
| `pn.hand_reset` | `R` | `[pn] command=r result=...` | 同上 |
| `exit` | `Esc`(或 SIGINT) | 进程退出 | 超时后 SIGTERM, 仍存活 SIGKILL |

**回执三态**(对应 4.1 "以系统确认为准"):

| 回执 | 含义 | 判定 |
| --- | --- | --- |
| `accepted` | 后端已受理并送达遥操 | 已写入 stdin, 并看到对应 `[control-received] source=keyboard seq=N` |
| `confirmed` | 系统确认生效 | 对应 `[control] source=keyboard seq=N` 的 `result` 为应用成功, 且运行状态符合预期; **录制类命令还需 B4 的状态变化** |
| `failed` | 失败, 或超时未确认 | `ignored / rejected`, 超时(录制类 45 秒, 与录制客户端一致, 其余 3 秒) |

**发布许可状态**: 初始值取自启动参数(`--publish`), 之后以 `[control]` 行中的 `E=on/off` 为准(档位 B 由快照直接给出). `publish.set` 因此是按目标状态幂等的, 不会因重复点击而来回切换.

**命令串行**: 同一遥操的命令逐条发送, 每两条之间至少间隔两个控制周期(`tick_hz` 50 → 40 ms), 避免落入同一个控制批次: 同批次内 `RECORD_STOP` 会优先于 `RECORD_START`, 事件按来源与序号去重排序(2.5). 后端是 `keyboard` 源的**唯一写入者**, 因此事件序号 `seq` 与后端发出的有效按键数一一对应, 用于匹配回执.

#### 日志契约(档位 A)

B3 把遥操输出逐行解析为事实. 这是隐式契约, 由契约测试覆盖(见 5.17):

| 日志前缀 | 示例 | 提取的事实 |
| --- | --- | --- |
| `[worker]` | `name=body ready: ...` | 各进程是否就绪 |
| `[control-received]` | `source=dj06 ... action=RECORD_START` | 设备按键已被接收(**含来源**) |
| `[control]` | `source=keyboard seq=7 action=A result=applied mode=stand E=on -> mode=follow E=on; body=armed left=armed right=armed` | 控制结果, 运行状态, 发布许可, 每路通道的资格 |
| `[state]` | `body: live; publication permitted` | 通道新鲜度与原因 |
| `[recording]` | `recording: saving; pending=- ... \| recording session: ... \| recording path: ...` | 录制客户端视角的状态(交叉验证) |
| `[pn]` | `calibration starts in 7s`, `V-Pose: 35%`, `calibration complete; press A to follow`, `calibration failed: ... (code=...)`, `capture stream detected` | 标定阶段, 进度, 结果; 动捕数据流 |
| `[dj06]`, `[gamepad]` | `connected name=...`, `device disconnected` | 辅助设备在线状态 |
| `[pico]`, `[pico-button]` | 数据模式, 按键边沿 | PICO 输入与按键 |
| `[control] action=STOP result=publication-revoked` | - | 遥操正在退出 |

#### 遥测与设备事实

- **遥测**: 读取 `logs/performance/{source,body,left,right,runtime}.log` 的最新一行(每秒一行 JSON), 得到三路输入频率, 输入距今, 发布频率和本机发布延迟. 超过 2 秒(默认, 可配置)没有更新 → `数据过期`; 文件缺失或遥操未运行 → `数据不可用`(前端显示 `—`). 配置频率只是设定值, **以实测为准**(2.11).
- **输入设备事实**: PN-Link 来自 `[pn] capture stream detected`, `avatar stream resumed` 和三路通道的 `[state]`; PICO 来自三路通道的 `[state]`. 头显客户端是否显示 `WORKING`, 后端**看不到**, 只能是人工确认项(4.4.2 #3).
- **辅助设备**: `[dj06] connected`, `[dj06] device disconnected`, `[gamepad] ...`. DJ06 断连后重连需要重启遥操才能识别, B3 发布 `aux.dj06 = reconnected_needs_restart`, 由 B6 按重启策略处理.

### 5.6 机器人链路(B4)

B4 负责与机器人板端的所有通信, 并**把它们隐藏成与具体协议无关的接口**: `recording_status()`, `list_recordings()`, `disk_usage()`, `read_session(id)`, `takeover_stop(id)`.

```mermaid
flowchart LR
    B4["<b>B4 机器人链路</b>"]
    subgraph ROS["ROS 探针 (独立小进程)"]
        P["Humble + CAPTURE_SETUP<br/>订阅 /recording/status<br/>RELIABLE · TRANSIENT_LOCAL · depth 1"]
    end
    subgraph SSH["SSH 通道 (BatchMode, 仅密钥 / agent)"]
        S["可达性 · 磁盘 df<br/>录制清单 · session.json<br/>(经 B9: 下载 · 删除)"]
    end
    R1["板端 capture_recorder<br/>(DDS)"]
    R2["板端 recordings/raw<br/>(SSH + rsync)"]
    B4 --> P --> R1
    B4 --> S --> R2
```

#### ROS 探针

| 项 | 内容 |
| --- | --- |
| 进程 | 独立进程, 加载 Humble 与 `CAPTURE_SETUP`. **不依赖遥操是否运行**, 所以准备阶段(遥操还没启动)就能读到录制状态, 支撑就绪项 1(4.4.2) |
| 订阅 | `/recording/status`, QoS 与遥操内的录制客户端一致 |
| 输出 | `state, result, error, elapsed_seconds, session_id, path, request_id, missing_topics, counts_final`, 以及消息时间戳 |
| 过期 | 3 秒无消息 → `unknown`(与 `status_timeout_s` 一致) |
| 写能力 | **默认只读**. 唯一的写操作是 `takeover_stop`(见下) |
| 不可用 | 接口导入失败 / DDS 不通 → `probe.unavailable(原因)`, 进入诊断项"录制接口已加载", 采集页对应准备项失败 |

**为什么探针独立, 而不是复用遥操里的录制客户端**: 遥操里的录制客户端保留了请求关联, 只停自己的录制, 超时语义, 这些**都不改**. 探针只补充三件它做不到的事: 遥操未运行时读状态; 遥操崩溃或后端重启后发现孤立录制; 完整读取 `counts_final`, `missing_topics`, `request_id` 等字段.

#### SSH 通道

| 能力 | 实现 | 说明 |
| --- | --- | --- |
| 可达性 | `ssh` + `BatchMode=yes` + `ConnectTimeout` | 后端没有交互终端, **必须使用密钥 / agent**. 未配置时进入诊断"回传通道可用" |
| 板端清单 | `Remote.query("list")` | 每项: 编号, `session.json` 状态, 开始时间, 时长, 字节数, 是否可读; 不做哈希 |
| 读取元数据 | 读 `session.json` | 任务名, 话题, 各话题消息数, `ego_enabled`, `queue_dropped`, 错误 |
| 磁盘 | 板端 `df` | 供批次前检查和诊断 |
| 下载, 删除 | 经 B9 | 见 5.10 |

SSH 结果**缓存并限频**(清单默认 15 秒内复用, 保存完成, 任务结束时主动失效); 连接失败时 B4 返回最近一次缓存和 `offline` 标记, 本机相关功能不受影响.

#### 接管孤立录制

对应 4.4.7 "页面或后端重启时已有录制"和 3.6.3 #7.

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant RL as B4 机器人链路
    participant RB as 板端 capture_recorder
    Note over RL,RB: 探针看到 state=recording, 其 request_id 不属于当前遥操
    RL->>WF: 事实 orphan_recording(session_id)
    WF-->>FE: 显示 "发现一段进行中的录制 编号"
    FE->>WF: 命令 takeover_stop (需确认)
    WF->>RL: takeover_stop(session_id)
    RL->>RB: /recording/stop (新 request_id, session_id)
    RB-->>RL: /recording/status = saving → idle + result
    RL->>WF: recording_finished
    WF-->>FE: 段验收卡 (标注 "经接管停止, 段尾可能缺少复原")
```

- 判定孤立: 状态为 `starting / recording / saving`, 且其 `request_id` 不是当前遥操的录制客户端所发起(遥操未运行, 或遥操重启过).
- 守卫: 只允许操作端发起; 需用户确认; 同一时刻只处理一个; 超时视为结果未知, **不重试开始**, 先刷新状态. 确认仍在录制后, 只有 B3 仍持有该请求时才经 B3 停止; 请求已孤立时才经 B4 尝试接管停止. 接管未经验证或失败时, 停止入口置灰并提示在板端处理.
- 记录: 段事件中写入 `takeover`, 验收卡标注"段尾缺少复原"(3.6.3 #7).
- **待现场验证**: 板端 `/recording/stop` 是否接受非发起方以 `session_id` 发起的停止, 目前依据是 3.6.3 #7 的人工做法. 若板端拒绝, 接管按钮置灰并给出"在板端处理"的指引(4.4.7 的既定降级).

#### 能知道与不能知道

| 后端**能**确认 | 后端**不能**确认, 只能由人确认或如实标注 |
| --- | --- |
| 录制状态, 时长, 编号, 保存结果 | 实机是否已使能, 是否在推理, 实际站姿是否正常 → **人工确认项**(4.4.2 #2) |
| 板端录制文件, 磁盘空间, 链路是否可达 | 机器人是否收到并**执行**了目标 → 预览常驻标注"显示的是目标"(4.4.7) |
| 遥操的运行状态, 三路输入, 发布许可 | 头显客户端是否 `WORKING`, 追踪器是否校准 → 人工确认项 |
| 本机数据, 回放缓存 | 数据是否适合训练 → 由人质检 |

### 5.7 就绪与诊断(B5)

B5 把 1.8 的就绪检查和 1.9 的常见问题, 变成**可注册, 可评估, 可修复**的检查项. 就绪是**结论**, 不是步骤列表(4.1).

#### 检查项模型

每个检查项是一个注册项, 自带判定逻辑:

| 字段 | 含义 |
| --- | --- |
| `id`, `scope` | 标识, 适用的设备(`pnlink` / `pico` / `both`) |
| `mode` | `auto`(后端判定) / `manual`(人工确认) |
| `depends_on` | 依赖的检查项, 依赖未通过时本项显示"等待" |
| `evaluate()` | 返回 `pass / fail / unknown / pending`, 以及 **对象, 问题, 下一步** |
| `invalidate_on` | 使人工确认**失效**的事件(见下) |
| `fixes[]` | 可执行的修复动作(诊断用) |

新增检查项只需注册, 前端按列表渲染.

#### 就绪检查的组成

```mermaid
flowchart LR
    C1["<b>C1 机器人链路</b><br/>auto · 读到录制状态 idle"] --> C2["<b>C2 机器人已就绪</b><br/>manual · 板端口令确认"]
    C2 --> C3["<b>C3 输入设备</b><br/>auto · 已选且三路数据有效"]
    C3 --> C4["<b>C4 标定</b><br/>PN: 引导 · PICO: manual"]
    C4 --> C5["<b>C5 预览核对</b><br/>manual"]
    C3 --> C6["<b>C6 发布许可与站姿</b><br/>auto"]
    C5 & C6 --> R(["ready"])
```

| 检查项 | 类型 | 判定依据 | 人工确认的失效条件 |
| --- | --- | --- | --- |
| C1 机器人链路与录制服务 | auto | B4 探针 3 秒内读到 `idle` | - |
| C2 机器人已就绪 | **manual** | 勾选"已使能, 推理中, 站姿正常, 周围无人". 是对板端口令"机器人就绪"的电子确认(3.2) | **链路重连**, 遥操重启, 长时间无活动(默认 30 分钟, 可配置) |
| C3 输入设备 | auto + 选择 | B3 中三路通道均 `live`; DJ06, Xbox 自动识别并显示为辅助设备 | 更换设备时重置 |
| C4 标定 | PN: 引导(B3 的 `[pn]` 进度); PICO: manual | PN 出现 `calibration complete`; PICO 勾选"已在头显内校准" | 更换穿戴者, 更换设备, 重新标定, 遥操重启(PICO) |
| C5 预览核对 | **manual** | 勾选"预览正常" | 更换设备或穿戴者, 重新标定 |
| C6 发布许可与站姿 | auto | 发布许可为开且运行状态为站姿 | - |

#### 评估规则

- `ready` = C1 - C6 全部通过. 全部通过自动发布 `readiness: ready`, 不需要"完成"按钮.
- **开录前快检**(3.4.3): 每段开录前只复核 C1, C3, C6, 不要求重做人工项.
- **采集中不退回未就绪**(4.4.1): 录制进行中某项失效时, B5 发布 `degraded` 和失效项, **不撤销 `ready`**; 页面如何表现由 B6 决定. 这样 B5 不需要知道页面有哪些模式.
- 评估由事实变化触发, 不轮询; 人工确认记录入库, 后端重启后保留有效期内的确认.

#### 一键自检与修复(设置页)

对应 4.6. 每项自检都同样走检查项模型, 并附修复动作:

| 自检项 | 判定实现 | 修复动作 |
| --- | --- | --- |
| 机器人网口地址 | 用 `ip -4 route get <机器人地址>` 得到电脑连接机器人的网口 IP, 与当前生效的 DDS 白名单地址比较. 多网卡下 ping 通不代表 DDS 通, 因此只做地址一致性判定(1.6 ①) | **使用建议地址并应用**: 生成覆盖层 DDS 配置(白名单为识别到的地址), 应用时重启遥操和探针 |
| 机器人可达与录制服务在线 | 探针 3 秒内有状态 | 无自动修复, 提示检查网线与板端 `capture_session` |
| 录制接口已加载 | 探针能导入 `capture_recorder` | 无自动修复, 附诊断信息(`CAPTURE_SETUP` 路径与错误), 提示联系管理员 |
| 回传通道可用 | SSH `BatchMode` 可连接, 且板端有 `python3`, `rsync`, `flock` | 提示检查网络, 配置免密登录 |
| 输入设备服务 | PN-Link: 本机动捕网口地址存在, 且主节点可 ping 通; PICO: PC Service 进程在运行 | 提示对应排查步骤(1.5) |
| 输入设备权限 | DJ06 / Xbox 对应 `/dev/input/event*` 当前用户可读(1.5.1 ③) | 提示授权方法 |
| 磁盘空间 | 板端 `df`, 本机 `local_root` 所在磁盘 | 链接到数据页的清理建议 |
| 回放环境 | 项目独立的回放环境是否就绪. 首次生成缓存会自动安装依赖, **离线环境会失败** | **准备回放环境**: 作为长任务预热(B9) |

返回结果格式统一为 `{status, object, problem, next_step, fixes[]}`, 前端只负责显示和提供"应用 / 重试"按钮.

### 5.8 采集编排(B6)

B6 是采集页的"大脑": 它把 B3(怎么按键), B4(录制状态), B5(是否就绪)组合成**批次 → 段 → 四拍**的业务流程, 并持有全部**顺序规则和防错规则**. 前端不需要知道"先开录再跟随"这类规则, 只渲染 B6 给出的 `mode`, `beat`, `primary`, `actions`.

#### 实体

| 实体 | 关键字段 | 说明 |
| --- | --- | --- |
| **批次** | `id`, 名称, 任务名, 输入设备, 目标段数, 状态(`draft / open / ending / closed`), 开始 / 结束时间 | 对应 3.4 的"一次启动 + 多段采集"; 用户不手动创建(4.4.6) |
| **段** | `session_id`(录制编号, 绑定后才有), `request_id`, 批次, 序号, 是否试采, 来源(`page / device:<源> / external / takeover`), 状态, 所属运行 `run_id` | 一次开始到停止并保存, 与板端 session 目录一一对应 |
| **验收** | 任务完成情况, 穿戴者, 备注, 修订历史 | 对应记录单的人工项(3.3.2) |
| **标记** | 标签, 备注, 墙钟时间, 录制内秒数 | 对应"标记异常"(4.4.4) |

段的状态: `pending_accept`(待验收), `accepted`, `deferred`(稍后补记), `redo`(标记需重采). 待补记 = `deferred` 的段, 待重采 = `redo` 的段, 供批次条使用.

#### 段状态机

```mermaid
stateDiagram-v2
    [*] --> Ready: 就绪 且 上一段已处理
    Ready --> Starting: record.start
    Starting --> Recording: B4 状态 recording, 绑定 session_id
    Starting --> Unknown: 45 秒无结果
    Unknown --> Recording: 刷新后确认已开始
    Unknown --> Ready: 刷新后确认未开始
    Unknown --> Saving: B3 仍持有请求时由 B3 停止
    Unknown --> Saving: 确认请求孤立后由 B4 takeover_stop
    Recording --> Saving: record.stop
    Saving --> Review: idle 且给出最终结果
    Review --> Ready: 确认 / 稍后补记
    Review --> Ready: 标记需重采
```

录制进行中不会因为输入中断或状态变为未知而退出, 只增加告警(4.4.1); 状态流过期时, 段仍保持 `Recording`, 按拍的推导表保留停止入口. 段状态机中的 `Unknown` **仅表示开录请求超时、是否生效尚不确定**; 此时禁止重试开录, 只允许刷新状态. 刷新确认已开始后, 若 B3 仍持有发起请求则通过 B3 停止; 若遥操 / 后端重启导致请求不再归当前客户端所有, 则按 5.6 的孤立录制流程经确认后由 B4 尝试接管停止. B4 接管能力未验证或不可用时, 停止入口置灰并引导在板端处理(4.4.7).

#### 拍的推导

"拍"由 B6 根据**录制状态 × 遥操运行状态 × 段内标志**推导, 前端只读 `beat` 和 `primary`:

| 录制状态 | 遥操状态 | 段内标志 | 拍 | 主动作 |
| --- | --- | --- | :-: | --- |
| `idle` | - | - | 1 | **开始录制** |
| `starting` | - | - | 1(处理中) | 无 |
| `recording` | 站姿 | 未跟随过 | 2 | **开始跟随** |
| `recording` | 跟随 | 已跟随 | 3 | **复原**. 跟随确认后的过渡窗口内按钮显示"过渡中" |
| `recording` | 站姿 | 已复原, 过渡未结束 | 3 | "复原中…", 置灰 |
| `recording` | 站姿 | 已复原, 过渡已结束 | 4 | **停止并保存** |
| `saving` | - | - | 4(进行中) | 无 |
| `idle` + 最终结果 | - | - | 验收 | **确认, 准备下一段** |
| `unknown` 且此前在录制 | 请求仍由 B3 持有 | - | 保持当前拍, 变灰 | B3 停止入口可用, 标注"板端可能仍在录制" |
| `unknown` 且录制请求已孤立 | 请求不再由 B3 持有 | - | 保持当前拍, 变灰 | 经确认后由 B4 尝试接管停止; 未验证 / 不可用时置灰并提示在板端处理 |

- **过渡窗口**: 遥操没有"过渡结束"信号, B6 以命令确认时刻加配置的 `transition_ms`(身体 2000 ms, 双手 300 ms)再加一个小余量计算. 该值来自生效的配置, 不写死.
- **设备按键同样推进拍**: 穿戴者用 DJ06 按 A, B3 解析出 `source=dj06 action=A` 并确认 `mode=follow`, B6 同样把 `followed` 置位. 页面与设备**同一套状态**, 页面不假设自己是唯一的控制者(4.4.4 规则 1).

#### 守卫: 软限制与硬限制

所有"能不能做"的判断都在 B6. 命令被拒或需要确认时返回**结构化结果**, 前端只展示, 不需要知道规则:

| 守卫码 | 触发 | 级别 | 后端返回 |
| --- | --- | --- | --- |
| `NOT_READY` | 未就绪时开录 | 硬 | 未通过的检查项, 各自的对象 / 问题 / 下一步 |
| `RECORD_UNKNOWN` | 录制状态未知时开录 | 硬 | "无法读取录制状态, 请检查机器人连接" |
| `PENDING_ACCEPT` | 上一段未确认也未选稍后补记 | 硬 | "请先确认上一段" |
| `RESULT_UNKNOWN` | 开录请求超时(45 秒)结果未知 | 硬 | 仅允许刷新状态, **不允许重试开录** |
| `NO_FRESH_INPUT` | 输入无效时跟随 | 硬 | 具体哪一路无数据(2.6) |
| `RECORDING_ACTIVE` | 录制 / 保存中切换设备, 应用配置, 退出遥操, 回传, 清理 | 硬 | "录制期间不可执行" |
| `FOLLOW_BEFORE_RECORD` | 尚未开录就点开始跟随 | **软** | "尚未开始录制, 本次跟随过渡不会被录入, 仍要跟随?" |
| `STOP_BEFORE_RESTORE` | 尚未复原就停止并保存 | **软** | "尚未复原, 机器人会继续跟随, 且下一段起点不一致. 仍要停止录制?" |
| `PUBLISH_OFF` | 发布许可关闭时跟随 | 软 | "发布许可已关闭, 目标不会发给机器人" |

**软限制的确认流程**: 命令返回 `409 confirm_required {code, text, token}`; 前端展示一次确认后, 带 `confirm_token` 重发同一命令. 令牌**单次有效**(60 秒), 并绑定命令与状态版本 `rev`, 状态变化后失效, 防止过期确认. 前端不持有任何规则.

#### 一键收尾

"一键收尾"是 B6 的**组合命令**: 复原 → 等过渡结束 → 停止并保存. B6 逐步调用 B3 / B4, 每一步都有回执, 任一步失败就停在该步并报告, 不自动继续.

```mermaid
flowchart LR
    S(["一键收尾"]) --> G{"已跟随<br/>且未复原?"}
    G -->|是| R["restore<br/>(X)"] --> W["等待过渡结束<br/>transition_ms + 余量"]
    G -->|否| ST
    W --> ST["record.stop<br/>(S)"]
    ST --> F{"B4 最终状态"}
    F -->|"idle + saved / incomplete"| V(["进入验收"])
    F -->|"45 秒无结果"| U["结果未知<br/>只允许刷新<br/>按请求所有权选择停止路径"]
```

页面旁标注"不等于停机"(4.4.4 规则 6): 一键收尾只是软件动作, 不是急停.

#### 录制与段的绑定, 标记异常

- **页面开录**: B6 先创建待绑定的段并记录 `request_id`; B4 的状态里 `request_id` 匹配后, 绑定 `session_id`.
- **设备按键开录**: B3 的控制事件(`source=dj06 action=RECORD_START`)触发 B6 创建 `origin=device:dj06` 的待绑定段, 同样以录制状态绑定.
- **无来源的录制**(其他客户端, 其他机器, 后端未观察到开始): 创建 `origin=external` 的段并标记"待补记", 不丢弃.
- **标记异常**: `mark(tag, note)` 记录墙钟时间和**录制内秒数**(取 B4 最近状态的 `elapsed_seconds` 加本机单调时钟推算). 该时刻**近似到秒级, 用于定位**, 不等同于 MCAP 时间戳; 回放里以录制开头为零点, 与回放零点可能相差数百毫秒到秒(2.9: 时间轴以接收时间为准).

#### 段验收卡

保存结束后, B6 生成验收卡数据(4.4.5): **机器能算的自动带出, 人只补两三项**.

| 区域 | 来源 | 模块 |
| --- | --- | --- |
| 录制编号, 路径, 结果, `counts_final`, 缺失话题 | `recording_finished` 事件 | B4 |
| 时长, 任务名, 各话题消息数, `ego_enabled`, `queue_dropped` | 板端 `session.json` | B4 读取 |
| 批次, 输入设备, 是否试采 | 批次与运行记录 | B6 / B10 |
| 任务完成情况, 穿戴者, 备注 | 用户输入; 穿戴者默认上一次; 备注自动列出本段"标记异常" | 前端提交, B6 写入 |

- **异常形态**: `incomplete`, 缺失话题非空或保存出错时, B6 将卡片标为错误形态, 附原因和建议, 并允许"标记需重采". 规则与 3.6.4 一致.
- **补记**: "稍后补记"的段进入 `deferred`; 之后在数据页详情补填, 修订**追加历史**不覆盖(5.12).
- **首段试采**: 每个批次第一段默认 `trial=true`, 验收卡附"去质检"入口, 不强制(3.4.1).

#### 批次

- **自动创建草稿**: 第一次 `readiness: ready` 且没有当前 `draft / open / ending` 批次时创建 `draft` 批次, 名称为 `日期-上午 / 下午 / 晚上`(按本地时间 12 点, 18 点分段), 可改名. 这一步不启动录制, 也不表示批次已经开始.
- **批次前检查**(3.4.2)由 B6 聚合: 板端与本机磁盘(B4, B10), 按历史平均体积估算"约可再录 N 段"; 上一批次未回传段数(B7); 任务名. 用户提交"开始本批次"后, B6 应用任务名; 若任务名与遥操当前生效值不同, 先请求 B3 重启遥操并确认配置生效, 成功后才将批次从 `draft` 置为 `open` 并允许开录(5.5). 重启失败时批次保持 `draft`, 不开始采集.
- **结束批次向导**(3.4.4)的顺序由后端强制, 前一步未完成时后一步锁定:

| 步骤 | 内容 | 方式 | 后端执行 |
| :-: | --- | --- | --- |
| 1 | 核对没有进行中或待完成的录制 | 自动 | B6 读取 B4; 仍在录制时引导走一键收尾 |
| 2 | 机器人已支撑, 板端已停止推理并失能 | 人工确认 | 写入确认记录 |
| 3 | 退出遥操 | 自动 | B3 `exit`, 前置守卫 `RECORDING_ACTIVE` |
| 4 | 板端已关闭遥操并退出采集服务 | 人工确认 | 写入确认记录 |
| 5 | 批次摘要, 跳转数据页并筛选本批次 | 自动 | B7 生成本批次编号清单 |

向导进度持久化, 刷新页面或后端重启后从当前步骤继续.

### 5.9 录制库(B7)

B7 把 `./record` 的"机器人录制"和"本机录制"两个入口合并为**一个列表**(4.5). 它是**纯派生**的只读视图: 不保存自己的数据, 不执行任何写操作, 因此可以随时丢弃重建.

#### 数据来源与合并

```mermaid
flowchart LR
    R["板端<br/>B4.list_recordings()<br/>编号 · 状态 · 开始 · 时长 · 字节"]
    L["本机目录 (只读)<br/>raw/ · .incoming/ · replay/ · transfers/"]
    S["B10 业务库<br/>批次 · 验收 · 标记 · 质检 · 归档 · 派生"]
    J["B9 任务引擎<br/>进行中的任务"]
    R & L & S & J --> M["按录制编号合并"]
    M --> V["Recording 视图模型<br/>阶段 · 下一步动作 · 动作可用性"]
```

#### 视图模型

| 字段 | 来源 | 说明 |
| --- | --- | --- |
| `id` | 目录名 | 录制编号, 唯一主键 |
| `batch, task, wearer, outcome, notes, marks` | B10(验收, 标记) | 无记录的录制显示"无记录单", 计入待补记 |
| `robot.state` | 板端 `session.json` | `saved / incomplete / failed / recording / unreadable`; 板端离线时为 `offline` 并沿用最近缓存 |
| `local.state` | `raw/`, `.incoming/` | `none / partial(暂存, 可续传) / present` |
| `local.verified` | `transfers/<编号>.json` | 仅当记录 `status=complete` 且来源主机与路径匹配当前配置时为"下载时已校验", 逻辑与 `./record` 的 `backup_label` 一致. **文案不使用"完整""正常"** |
| `replay.state` | `replay/<编号>/report.json` | `none / building / complete / failed`; `complete` 还要求 `.rrd` 大小与哈希匹配 |
| `qc` | B10 | 无 / 合格 / 有条件可用 / 不合格(含原因, 时间, 人) |
| `archive` | B10 | 是否已标记留存, 存放位置 |
| `derived[]` | `processed/` 与 B10 | 平滑等派生版本, 作为**子条目** |
| `flags` | 合并结果 | `cache_only`(只有缓存), `partial_download`, `unreadable`, `locked_by_job` |
| `stage`, `progress_cells`, `next_action`, `actions[]` | **B7 推导** | 见下 |

#### 阶段与进度四格

进度四格(4.5.1): **已保存 → 已回传 → 已质检 → 已归档**. 阶段按下表**自上而下**取第一条匹配的规则:

| 顺序 | 条件 | 阶段 |
| :-: | --- | --- |
| 1 | 板端 `recording / saving` 或状态未知 | 进行中(不可操作) |
| 2 | 元数据不可读取 | 异常: 元数据损坏 |
| 3 | 板端 `incomplete / failed`, 或本机只有 `.incoming` / `replay` | 异常 |
| 4 | 有进行中的回传任务 | 回传中 |
| 5 | 板端 `saved`, 本机没有 | 待回传 |
| 6 | 本机 `present`, 无质检 | 待质检 |
| 7 | 已质检, 未归档 | 待归档 |
| 8 | 已归档 | 待清理 |

#### 下一步动作与可用性

主按钮和次要操作的规则**与 4.5.1 的表完全一致**, 由 B7 的 `next_action(row)` 实现. 在此之上, 后端统一附加**可用性守卫**, 不满足时返回 `enabled=false` 和 `reason`:

| 守卫 | 影响的动作 | `reason` |
| --- | --- | --- |
| 录制中, 保存中, 录制状态未知(此前在录制) | 回传, 所有清理 | "录制期间不回传, 避免占用链路和磁盘"(默认策略, 可在设置中放开) |
| 板端离线 | 回传, 清理板端 | "未连接到机器人", 附"查看诊断" |
| 该段有进行中的任务 | 回传, 清理, 回放生成 | "该段正在回传, 请稍后再试"(4.5.4 规则 8) |
| 板端 `incomplete` | 回传 | "仅已保存的录制可回传, 请先查看原因与取证指引"(3.6.4) |
| 录制未明确结束, 元数据损坏 | 清理 | 与 `deletion_plan` 的规则一致 |
| 未质检 | "标记已归档" | "请先质检" |

#### 标签页与待办计数

| 项 | 定义(由 B7 计算) |
| --- | --- |
| **待回传** | 板端 `saved` 且本机不是 `present` |
| **待质检** | 本机 `present` 且无质检结论 |
| **待补记** | 段为 `deferred`, 或录制无验收记录 |
| **可清理** | 已归档且仍有板端 / 本机副本; 或质检不合格且已记录原因 |
| **异常**(标签页) | 板端 `incomplete / failed / unreadable`, 未完成下载, 孤立缓存, 状态未知 |
| 状态栏待办计数 | 待回传 + 待质检 + 待补记 + 可清理(4.3) |

所有筛选, 排序, 计数都在后端完成: `GET /recordings?tab=pending&batch=...`.

#### 刷新策略

- 板端清单走 B4 的缓存(默认 15 秒); `recording_finished`, 任务结束, 用户点击刷新时**主动失效**.
- 本机目录扫描很轻, 每次请求都读. 同一请求内先拍一份快照再合并, 避免合并过程中数据变化造成行状态不一致.
- 板端离线时返回最近缓存并标 `robot: offline`, 数据页仍可用(4.5.1).

#### 追溯时间线

详情抽屉(4.5.5)的时间线由 B7 按录制编号组装, **每个阶段的数据只从它的权威来源读取**:

| 阶段 | 来源 |
| --- | --- |
| 采集: 谁, 何时, 任务, 批次, 结论, 备注, 异常标记, 所用运行与配置 | B10(段, 验收, 标记, 运行记录) |
| 回传: 时间, 来源, 文件哈希 | `transfers/<编号>.json` |
| 完整性: `counts_final`, 缺失话题, 各话题消息数 | 板端 / 本机 `session.json` |
| 回放报告摘要 | `replay/<编号>/report.json` |
| 质检: 结论, 原因, 时间, 人 | B10(质检记录) |
| 后处理: 派生版本, 参数 | `processed/<目录>/smoothing_report.json` |
| 归档, 清理: 留存位置, 清理记录 | B10(归档标记, 事件) |
| 不完整的原因 | 板端 `session.json` 的错误信息, 并指引查看板端日志(3.6.4) |

### 5.10 任务引擎(B9)

回传, 回放生成, 清理, 平滑这些**长任务**都由 B9 统一调度(4.3 任务中心). B9 只关心"任务如何排队, 加锁, 执行, 报告进度, 恢复", **不关心任务的业务含义**; 业务规则(能不能传, 能不能删)由发起方模块给出前置条件.

#### 任务模型与状态

| 字段 | 说明 |
| --- | --- |
| `id`, `kind`, `targets[]`, `options` | 任务类型, 目标录制, 参数 |
| `state` | 见下图 |
| `progress` | 当前阶段, 百分比, 已完成 / 总数 |
| `children[]` | 批量任务为每个目标生成一个子任务, **一段失败继续其他段**, 父任务汇总"成功 4, 失败 1" |
| `resumable`, `error` | 是否可续传; 错误为 `{code, object, problem, next_step}` |

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> waiting: 资源锁被占用 / 录制闸门关闭
    waiting --> queued: 条件满足
    queued --> running
    running --> succeeded
    running --> failed
    running --> interrupted: 取消 / 后端重启 / 网络中断
    interrupted --> queued: 继续 (续传)
    queued --> cancelled: 取消
    failed --> queued: 重试
    succeeded --> [*]
    cancelled --> [*]
```

任务记录持久化到 B10. **后端重启后**: `running` 的任务一律转为 `interrupted`, 回收残留子进程; 可续传的任务由用户点"继续"重新入队. 页面刷新, 关闭都不影响任务(4.3).

#### 任务类型(注册式)

| 类型 | 执行体 | 前置条件(发起方给出) | 进度来源 | 取消与续传 |
| --- | --- | --- | --- | --- |
| `transfer` 回传 | `transfer.py --session <编号> --batch-mode` 子进程 | 板端 `saved`, 无进行中录制, SSH 可用 | 解析输出阶段 `Checking source hashes → Downloading → Verifying → Ready` 与 rsync `progress2` 百分比, 映射为"排队 → 传输中 → 校验中 → 完成" | **取消 = SIGINT**, 保留暂存; 再次提交同一段即**续传** |
| `replay_build` 回放生成 | `replay_recording.sh <raw/编号> --output <replay/编号> --save-only` | 本机 `raw/<编号>` 存在 | 解析 `Read N messages (t s)` | 取消 = 终止子进程. 失败后**先清理失败缓存再重来**(`replay.py` 拒绝复用不完整的输出目录) |
| `cleanup_robot / cleanup_local / cleanup_cache` 清理 | 导入 `deletion_plan`, `delete_recording`; 板端经 `Remote.query("delete", 计划)` | 见下"清理协议" | 逐段完成数 | 只能在段与段之间取消; **已删除的不回滚** |
| `smooth` 上半身平滑 | `smooth_recording.py raw/<编号> processed/<编号>_upper_gaussian60ms` | 本机 `raw/<编号>` 为 `saved` 且单个 MCAP | 脚本输出 | 取消 = 终止并删除未完成输出 |
| `prepare_replay_env` | 预热回放环境(首次需联网安装依赖) | 网络可用 | 阶段 | 可重试 |
| `cleanup_processed`(新增能力) | 同清理协议, 范围限于本系统生成的 `processed/` 目录 | 同清理协议 | 同上 | 同上 |

> 平滑输出目录目前**不在 `./record` 菜单管理范围内**(3.5.5). `cleanup_processed` 是后端新增的能力, 仅限 B10 登记过的派生目录, 不影响仍可手工管理的约定.

新增任务类型只需注册: `kind`, 执行体, 资源声明, 进度解析器. 任务中心按列表渲染.

#### 并发控制

B9 在**队列层**预判资源冲突, 避免执行体报"另一个传输正在使用". 执行体自身仍保留 repository 的文件锁, 作为最后一道保护:

| 资源 | 模式 | 持有者 | 与 repository 的对应 |
| --- | --- | --- | --- |
| `local-root`(`recordings/`) | 独占 | `transfer`, `replay_build`, `cleanup_*` | 同一把 `.transfer.lock`; 工具内 `flock` 为非阻塞, 冲突会直接报错, B9 将其映射为 `waiting` 并稍后重试 |
| `robot-ssh` | 同时最多 1 个重操作 | `transfer`, `cleanup_robot` | 板端 `flock -n` 与 `.transfer.lock` |
| `session:<编号>` | 读 / 写 | `smooth` 读 `raw`; `cleanup` 写 | 避免平滑中途被删除 |
| **录制闸门** | 闸门而非锁 | B4 的录制状态 | 录制 / 保存中, `transfer` 与 `cleanup` 进入 `waiting`(默认拒绝并说明), 对应 4.5.2 |

手工使用 `./record` 或手工拷贝同一目录**不受 B9 控制**, 与 3.5.6 规则 4 一致. B9 遇到外部持锁时给出"该段正在回传, 请稍后再试".

#### 回传管线

```mermaid
sequenceDiagram
    participant FE as 前端
    participant B9 as B9 任务引擎
    participant TR as transfer.py 子进程
    participant RB as 板端 (SSH + rsync)
    FE->>B9: POST jobs (transfer, 编号清单)
    B9-->>FE: 父任务 + 每段子任务 (queued)
    loop 逐段, 一段失败继续下一段
        B9->>TR: 启动 (取得 local-root 与 robot-ssh)
        TR->>RB: 读取源端 SHA256 (第一次)
        TR->>RB: rsync 到 .incoming/<编号>
        B9-->>FE: 进度 (传输中 xx%)
        TR->>RB: 逐文件校验 + 再读源端 SHA256
        TR->>TR: 移入 raw/<编号>, 写 transfers/<编号>.json
        B9-->>FE: 完成, 行主按钮变为 "回放质检"
    end
    B9-->>FE: 汇总 成功 N, 失败 M (原因, 重试)
```

#### 清理协议: 计划 → 确认 → 执行

清理是不可逆操作, 后端强制**两阶段**, 且**规则在后端, 前端不能绕过**:

```mermaid
sequenceDiagram
    participant FE as 前端 (确认页)
    participant B9 as B9 任务引擎
    participant B7 as B7 录制库
    participant RT as repository 工具
    FE->>B9: POST cleanup/plans (范围, 编号清单)
    B9->>B7: 逐项资格检查 (已明确结束? 有进行中的任务?)
    B9->>RT: deletion_plan (路径, 字节数, 文件指纹)
    B9-->>FE: plan (位置, 编号, 完整路径, 预计释放, 风险 risks, 被拒项 blocked)
    Note over FE: 展示确认页. 用户核对并输入 "删除"
    FE->>B9: POST plans/{plan_id}/execute (ack_risks, confirm_text)
    B9->>B9: 校验 plan 未过期, 风险已逐项确认, confirm_text 为 "删除"
    B9->>RT: delete_recording (复核指纹, 变化则拒绝)
    B9-->>FE: 逐项结果 (成功 / 失败项与编号), 不回滚
```

- **风险由后端计算**并随计划返回, 每项带 `requires_ack`: `NO_LOCAL_COPY`(删板端而本机没有副本), `NOT_ARCHIVED`, `NOT_INSPECTED`, `INCOMPLETE_NOT_FORENSIC`(`incomplete` 尚未取证, 需额外勾选), 以及固定文案"下载时已校验不是备份. 删除永久, 没有回收站".
- **执行条件**: `plan_id` 未过期(默认 10 分钟), 所有 `requires_ack` 风险都在 `ack_risks` 中, `confirm_text` 为"删除". 前端的"输入删除后才可点击"是体验层, **后端同样校验**.
- **指纹复核**: 计划里的文件指纹与执行时不一致(期间数据有变化)→ 拒绝并返回 `DATA_CHANGED`, 提示"请刷新列表核对", 与 `delete_recording` 行为一致.
- **被拒项**: 录制中, 保存中, 状态未知, 元数据损坏的行不会进入计划, 并写明原因(3.5.6 规则 1).
- **不预选**: 计划接口只接受显式编号, 没有"最新一段"这类快捷选项.

### 5.11 质检(B8)

B8 回答"**这一段能不能用**"(4.5.3). 它自动算出能算的, 把需要人判断的留给管理员, 并**校验结论的完整性**. 它不判定通过与否的阈值, 阈值由数据使用方决定(3.5.3).

#### L1 - L4 的后端产出

| 层级 | 后端产出 | 数据来源 | 判定方式 |
| --- | --- | --- | --- |
| **L1 完整性** | 下载校验(记录 `complete`, 来源匹配); 板端结果 `saved`; 预期话题齐全且消息数大于 0; `report.json` 状态 `complete`; **告警列表** | `transfers`, `session.json`, `report.json` | 自动 `pass / fail`; 每条告警需管理员**逐条标记"已确认无影响"** |
| **L2 信号质量** | 每路话题: 频率, 最大间隔, 序号缺口, 超阈值断流次数, 无效数值; 启用 EGO 时视频帧数与时长 | `report.json` 的 `topics`, `videos` | **只给数值和告警, 不判定通过与否** |
| **L3 内容目检** | 检查项: 曲线连续; `reference` 与 `actual` 基本跟随无发散; 段头段尾为站姿; 双目视频连续清晰(启用 EGO 时) | 回放 | 管理员勾选; 提供"全部正常"一次提交 |
| **L4 任务结果** | 采集结论, 备注, 现场异常标记(带录制内秒数) | B10(验收, 标记) | 只读, 来自采集页 |

- **预期话题**依据 `session.json` 的 `topics` 和 `ego_enabled` 确定; 未启用 EGO 时, EGO 四路与视频相关项整体标记"不适用", 不显示(3.5.3).
- **机器人时钟与 EGO 时钟没有自动跨设备同步**, B8 不据此给同步精度结论(2.9).

#### 结论建议与校验

| 项 | 规则 |
| --- | --- |
| 建议值 | L1 不通过 → **不合格**; L1 通过但存在告警 → **有条件可用**; 否则 **合格**. 采集结论为"失败"时附"任务失败, 通常不合格"提示 |
| 可改 | 管理员可改变建议值 |
| 必填校验 | 非"合格"必须写原因; "有条件可用"必须写**时间段和原因**; 告警未逐条确认时不能选"合格" |
| 留痕 | 每次保存追加一条**质检记录**(结论, 原因, 时间段, 时间, 操作人), 不覆盖历史 |
| 联动 | 选"不合格"时, B6 可接收"安排重采", 批次条"待重采"加一(4.2 关联 3) |

#### 回放视图服务

"可嵌入页面的回放视图"(4.8 #8)由 B8 提供:

```mermaid
flowchart LR
    A["前端: 打开回放质检"] --> B{"replay/&lt;编号&gt; 已 complete?"}
    B -->|否| C["B9: replay_build 任务"] --> D
    B -->|是| D["B8: 启动 Rerun 查看器<br/>(rrd + serve-web, 仅 127.0.0.1)"]
    D --> E["返回可嵌入地址<br/>(经 B1 反向代理)"]
    E --> F["前端 iframe 嵌入"]
    D -.->|"空闲超时 / 页面关闭"| G["B8 回收查看器进程"]
```

- 回放离线读取本机文件, **不加载 ROS, 不向机器人发送指令**(2.10); 页面据此固定提示.
- 查看器进程由 B8 管理, 空闲超时自动回收; **查看器打开期间, 该段的缓存清理被拒绝**(`locked_by_viewer`).
- **按时刻跳转**(点击异常标记跳到对应时刻)依赖查看器的 URL 参数能力, 待验证(见 5.18). 回退方案: 质检页展示带录制内秒数的标记列表, 并提示在回放时间轴上手动定位.

### 5.12 元数据存储(B10)

B10 保存**只有人才知道**的业务信息, 取代 3.3.2 的人工记录单. 原则: **录制编号是唯一关联键; 修订追加不覆盖; 机器数据不进库**.

```mermaid
erDiagram
    BATCH ||--o{ SEGMENT : contains
    RUN ||--o{ SEGMENT : "produced during"
    SEGMENT ||--o{ ACCEPTANCE : "revisions"
    SEGMENT ||--o{ MARK : flags
    SEGMENT ||--o{ QC_RECORD : "judged by"
    SEGMENT ||--o| ARCHIVE_MARK : "kept as"
    SEGMENT ||--o{ DERIVED : "smoothed into"
    SEGMENT ||--o{ SEGMENT_EVENT : timeline
    BATCH ||--o{ ACK : confirms
    BATCH {
        string id PK
        string name
        string task
        string device
        int target_count
        string state
        datetime started_at
        datetime ended_at
    }
    RUN {
        string run_id PK
        string device
        string config_hash
        string args
        datetime started_at
        datetime ended_at
    }
    SEGMENT {
        string session_id PK
        string request_id
        string batch_id FK
        string run_id FK
        int seq
        bool trial
        string origin
        string status
    }
    ACCEPTANCE {
        string session_id FK
        int revision
        string outcome
        string wearer
        string notes
        datetime at
    }
    MARK {
        string session_id FK
        string tag
        string note
        float elapsed_s
        datetime wall_time
    }
    QC_RECORD {
        string session_id FK
        string conclusion
        string reason
        string ranges
        string operator
        datetime at
    }
    ARCHIVE_MARK {
        string session_id FK
        string location
        string operator
        datetime at
    }
    DERIVED {
        string session_id FK
        string kind
        string path
        string params
    }
    ACK {
        string batch_id FK
        string item
        bool checked
        datetime valid_until
    }
    SEGMENT_EVENT {
        string session_id FK
        string kind
        string detail
        datetime at
    }
```

| 原则 | 说明 |
| --- | --- |
| **以录制编号关联** | 板端 / 本机 / 库中同一段始终是同一个编号. 库里没有的录制(其他来源, 历史数据)仍出现在录制库中, 显示"无记录单", 可补记 |
| **运行记录 `RUN`** | 每次启动遥操记录输入设备, 参数, 生效配置的哈希. 段通过 `run_id` 追溯到"当时用什么配置采的", 补上 3.5.4 中原本只能靠记录单回答的问题 |
| **只追加** | 验收, 质检, 事件都按修订追加, "补记"保留历史(4.5.5) |
| **不复制机器数据** | 时长, 话题, 消息数, 哈希, 告警永远从 `session.json`, `report.json`, `transfers` 读取, 库里只存引用 |
| **可重建的派生数据不入库** | 阶段, 待办计数, 动作可用性由 B7 实时推导 |
| **存储形态** | 本机单文件 SQLite(开启 WAL), 位于后端数据目录, 与 `recordings/` 分开. 版本化迁移, 定期自动备份到数据目录 |
| **写入失败** | 库不可写时不阻止录制(数据比记录单重要), 业务写入进入内存缓冲和补写队列, 页面提示"记录单暂不可保存"(见 5.16) |

**记录单导出**: 3.3.2 的记录单字段全部可由后端生成, 导出为 CSV 供团队存储或外部系统使用:

| 记录单字段 | 来源 |
| --- | --- |
| 批次, 任务 | `BATCH` |
| **录制编号** | `SEGMENT.session_id` |
| 穿戴者, 输入设备 | `ACCEPTANCE`, `BATCH` / `RUN` |
| 开始, 结束时间, 时长 | `session.json` |
| 录制结果, 完整性核对 | 录制最终结果(`counts_final`, 缺失话题) |
| 任务完成情况, 现场备注 | `ACCEPTANCE`, `MARK` |
| 质检结论 | `QC_RECORD` 最新一条 |

### 5.13 配置与覆盖层

配置分四层, **自下而上覆盖**, 仓库文件始终只读:

```mermaid
flowchart BT
    L1["<b>L1 仓库基线</b><br/>configs/**/*.yaml, fastdds_robot_link.xml<br/>(只读, 随 repository 发版)"]
    L2["<b>L2 后端设置</b><br/>B10 · 设置页 (输入设备默认值, 网口, 地址, 阈值...)"]
    L3["<b>L3 批次参数</b><br/>任务名, 目标段数 (随批次提交)"]
    L4["<b>L4 运行覆盖层</b><br/>由 L1 + L2 + L3 生成的配置副本, 供遥操进程使用"]
    L1 --> L2 --> L3 --> L4
```

#### 设置项如何生效

| 设置(4.6) | 落点 | 生效方式 | 守卫 |
| --- | --- | --- | --- |
| 默认输入设备, 键盘快捷键开关, 提示音, 抽检提醒间隔 | B10 设置 | 立即 | - |
| 默认任务名 | B10 设置 → 新批次 | 随批次提交, 必要时重启遥操 | 待录制 |
| 本机存储位置, 低空间提醒 | B10 设置 → B7 / B9 | 对新任务立即生效 | 无进行中的任务 |
| 机器人地址, SSH 端口, 板端录制目录(回传目标) | B10 设置 → B4 / B9(以 `--host --port --remote-root` 方式传给传输工具) | 立即 | 无进行中的传输 |
| 电脑连接机器人的网口 | 覆盖层 DDS 配置 | **重启遥操与探针** | 录制 / 保存中不可应用 |
| 输入设备地址(PN-Link 本机与主节点地址) | 覆盖层实时配置 | **重启遥操** | 同上 |
| `ROS_DOMAIN_ID`, `CAPTURE_SETUP`(高级) | B3 环境装配 | 重启遥操与探针 | 同上 |

所有修改统一用"应用"提交(4.6). 需要重启时, B3 按 5.5 的重启策略执行, 前端只展示"将中断当前输入, 约需数秒"的确认.

#### 覆盖层的生成

遥操用 `_resource(owner, value)` 以**配置文件所在目录**解析相对路径, 绝对路径原样生效. 因此覆盖层**不需要修改仓库文件**:

1. 读取基线配置(如 `configs/teleop/pnlink.yaml`).
2. 把顶层的相对引用(`robot, hands, body, controller, dexpilot, dj06, gamepad, recording`, 以及 `pn.provider.path` 等)改写为仓库内的**绝对路径**.
3. 应用覆盖: 录制任务名(生成独立的 `recording.yaml`), PN 地址与端口, 预览端口, 性能日志目录.
4. 写入 `data/overlays/<哈希>/`, 同时记录基线版本和差异清单; 覆盖层**不可变**, 内容变化则生成新目录, 过期目录定期回收.
5. B3 以 `--config <覆盖层>` 启动遥操, 并把哈希写入 `RUN`(5.12).

DDS 网口白名单同理: 生成覆盖层 `fastdds_robot_link.xml`, 并让 `FASTRTPS_DEFAULT_PROFILES_FILE` 指向它.

> 凭据: 后端**不保存任何密码**. SSH 使用密钥或 agent; 设置页只存主机, 端口和路径.

### 5.14 对外接口(B1)

B1 只做协议适配和通用能力, **不含业务判断**: 每个接口把请求转交给对应模块, 并把结果统一成同一种形态.

#### 约定

| 项 | 约定 |
| --- | --- |
| 形态 | REST(`/api/v1/...`)用于查询和命令, WebSocket(`/api/v1/stream`)用于推送(5.4) |
| 命令 | `POST /api/v1/commands/{name}`, 带 `command_id`(幂等键). 回执 `accepted / confirmed / failed`, 状态变化经推送送达; 同时支持同步等待 `?wait=accepted` |
| 软限制确认 | `409 {code: "confirm_required", confirm: {code, text, token}}`, 带 `confirm_token` 重发(5.8) |
| 错误 | `{code, object, problem, next_step}`, 与 4.3 的"对象 + 问题 + 下一步"一致, 前端直接展示 |
| 操作端令牌 | 同一时刻只有**一个操作端**可发送网页命令, 其余自动为只读观看, 可"接管"(4.3). 令牌与浏览器会话绑定. 未持有令牌的网页命令返回 `NOT_OPERATOR`. 采集设备按键触发的遥操和录制状态变化推送给所有页面 |
| 预览 | `/preview/` 反向代理到遥操的只读 Viser 页面; 前端不知道端口 |
| 版本 | 路径带版本号; 状态快照带 `rev` |

#### 命令回执流程

```mermaid
sequenceDiagram
    participant FE as 前端
    participant GW as B1 网关
    participant WF as B6 采集编排
    participant TS as B3 遥操服务
    participant TP as 遥操进程
    FE->>GW: POST commands/follow (command_id)
    GW->>GW: 校验操作端令牌, 幂等检查
    GW->>WF: follow
    WF->>WF: 守卫检查 (硬 / 软限制)
    WF->>TS: follow
    TS->>TP: 写入按键 A
    GW-->>FE: 回执 accepted
    TP-->>TS: 日志 control-received 与 control (mode=follow)
    TS-->>GW: 确认, 经状态中枢
    GW-->>FE: 推送 回执 confirmed + 状态 delta
```

#### 接口一览

下表按前端页面列出, 并标注责任模块:

| 页面 | 方法与路径 | 模块 | 说明 |
| --- | --- | --- | --- |
| 全局 | `WS /stream`, `GET /state` | B2 | 快照与增量推送 |
| 全局 | `POST /operator/claim`, `/operator/release` | B1 | 获取 / 释放操作端 |
| 全局 | `GET /preview/*` | B1 | 预览反向代理 |
| 采集 | `GET /readiness`, `POST /readiness/acks/{item}` | B5 | 准备清单, 人工确认 |
| 采集 | `POST /commands/select_device` | B6 → B3 | 选择输入设备(必要时重启遥操) |
| 采集 | `POST /commands/calibrate_start` | B6 → B3 | PN-Link 标定, 进度经推送 |
| 采集 | `POST /commands/{record_start, follow, restore, stop_save, one_click_finish, publish_set}` | B6 → B3 / B4 | 四拍与发布许可 |
| 采集 | `POST /commands/{takeover_stop, teleop_exit}` | B6 → B4 / B3 | 孤立录制接管, 退出遥操 |
| 采集 | `POST /commands/mark_anomaly` | B6 | 标记异常 |
| 采集 | `GET /batches/current`, `PATCH /batches/{id}`, `POST /commands/{batch_start, batch_end_step}` | B6 | 批次, 批次前检查, 结束向导 |
| 采集 | `GET /segments/{id}/acceptance`, `PUT ...`, `POST /commands/{segment_accept, segment_defer, segment_redo}` | B6 | 段验收 |
| 数据 | `GET /recordings?tab=&batch=&q=`, `GET /recordings/{id}` | B7 | 统一列表, 详情与时间线 |
| 数据 | `POST /jobs`, `GET /jobs`, `POST /jobs/{id}/{cancel, resume}` | B9 | 回传, 回放生成, 平滑等 |
| 数据 | `POST /cleanup/plans`, `POST /cleanup/plans/{pid}/execute` | B9 | 清理计划与执行 |
| 数据 | `GET /recordings/{id}/qc`, `PUT .../qc`, `POST .../qc/checks/{item}` | B8 | 质检清单与结论 |
| 数据 | `POST /recordings/{id}/replay/open` | B8 | 打开回放视图 |
| 数据 | `POST /recordings/{id}/{archive, redo}` | B10 / B6 | 标记已归档, 安排重采 |
| 数据 | `GET /exports/sheet.csv?batch=` | B10 | 记录单导出 |
| 设置 | `GET /diagnostics`, `POST /diagnostics/{id}/fix` | B5 | 一键自检与修复 |
| 设置 | `GET /settings`, `PUT /settings`, `POST /settings/apply` | B10 | 设置与应用 |

### 5.15 关键场景时序

#### 场景 1: 从选择设备到就绪

重点是**启动顺序保护**: 机器人已就绪的人工确认**早于**遥操启动, 因为 `--publish` 会立即发送站姿目标(1.6).

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant RD as B5 就绪
    participant TS as B3 遥操服务
    participant RL as B4 机器人链路
    participant TP as 遥操进程
    RL-->>RD: 录制状态 idle (C1 通过)
    FE->>WF: 选择输入设备 PN-Link
    FE->>RD: 勾选 "机器人已就绪" (C2)
    RD-->>WF: C2 有效, 允许启动并发布
    WF->>TS: start(pnlink)
    TS->>TP: 启动脚本, 参数 --publish --recording (--dj06)
    TP-->>TS: worker ready (source, body, left, right)
    TS-->>RD: 三路通道 live (C3)
    FE->>WF: 开始标定
    WF->>TS: pn.calibrate
    TS->>TP: X, 等待站姿, 再 C
    TP-->>TS: 倒计时, 进度, calibration complete
    TS-->>RD: C4 通过
    FE->>RD: 勾选 "预览正常" (C5)
    RD-->>WF: ready (C1 - C6 全部通过)
    WF->>WF: 自动创建批次
    WF-->>FE: 页面进入 "就绪"
```

#### 场景 2: 一段四拍(页面与设备共同驱动)

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant TS as B3 遥操服务
    participant RL as B4 机器人链路
    participant TP as 遥操进程
    participant RB as 板端 capture_recorder
    FE->>WF: 开始录制
    WF->>TS: record.start
    TS->>TP: B
    TP->>RB: /recording/start (request_id)
    RB-->>RL: /recording/status = recording
    RL-->>WF: 事实 recording + session_id, 绑定到段
    Note over FE,WF: 穿戴者用 DJ06 按 A
    TP-->>TS: control-received source=dj06 action=A
    TS-->>WF: 控制事件 (来源 dj06), 确认 mode=follow
    WF-->>FE: 拍进入 3, 最近操作 "穿戴者(DJ06) 开始跟随"
    FE->>WF: 复原
    WF->>TS: restore
    Note over WF: 等待过渡结束 (transition_ms + 余量)
    FE->>WF: 停止并保存
    WF->>TS: record.stop
    TS->>TP: S
    TP->>RB: /recording/stop
    RB-->>RL: saving, 然后 idle + saved
    RL-->>WF: recording_finished
    WF-->>FE: 段验收卡 (自动带出编号, 时长, 完整性)
```

#### 场景 3: 保存之后到质检完成

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant LB as B7 录制库
    participant JB as B9 任务引擎
    participant QC as B8 质检
    FE->>WF: 确认验收
    WF-->>LB: 段已验收 (经 B10)
    LB-->>FE: 状态栏待办计数 +1 (待回传)
    FE->>JB: 回传 (选中编号)
    JB-->>FE: 任务中心: 排队, 传输中, 校验中, 完成
    LB-->>FE: 行主按钮变为 "回放质检"
    FE->>QC: 打开质检
    QC->>JB: replay_build (如缓存不存在)
    JB-->>QC: 缓存完成 (report.json)
    QC-->>FE: L1 - L4 清单 + 嵌入回放
    FE->>QC: 保存结论 (合格 / 有条件可用 / 不合格)
    QC-->>LB: 质检记录 (经 B10)
    LB-->>FE: 行主按钮变为 "标记已归档" 或 "安排重采"
```

### 5.16 异常与降级

故障按模块隔离. 每一行都给出**影响域, 降级行为, 前端表现**, 与 3.6.3, 4.4.7 的处置一致:

| 故障 | 影响域 | 降级行为 | 前端表现 | 对应 |
| --- | --- | --- | --- | --- |
| 遥操进程崩溃, 控制队列溢出 | B3 → `failed` | **不自动重启**. 若 B4 显示录制仍在进行 → 按"孤立录制"处理, 用户确认后接管停止 | 状态栏"遥操已停止"; "发现一段进行中的录制"(4.4.7) | 3.6.3 #7 |
| 后端进程重启 | 全部模块重建派生状态 | 从 B10 恢复批次, 任务, 确认; B4 重新读取录制状态. 档位 A 下遥操子进程**无法重新接管**: 标为残留, 若正在录制先接管停止, 再回收并重启遥操 | 采集页进入"恢复中"; 发现进行中的录制时同上 | 4.4.7 |
| ROS 探针不可用 | B4 录制状态 → `unknown` | 开录被硬限制; B3 的 `[recording]` 行仍可展示但**不作权威**; 数据页不受影响 | 准备项 1 失败, 附"查看诊断" | 3.6.3 #3 |
| SSH 不可用 / 板端离线 | B4 板端清单, B9 回传, 板端清理 | 返回最近缓存并标 `offline`; 本机回放, 质检, 本机清理照常 | 板端列"未连接", 回传按钮置灰并附"查看诊断" | 3.5.2, 3.6.3 #13 |
| 录制中状态变为未知 | B4 | 保留 `last_known` 与停止入口; 不提示"录制已停止"; 不允许退出遥操 | 计时变灰, "板端可能仍在录制" | 3.6.3 #4 |
| 输入中断 | B3 通道状态 | B6 发布告警, 不退出采集模式, **不自动停录** | 状态栏"输入中断, 保持", 告警条写明哪一路 | 3.6.3 #1 |
| 日志格式变化(档位 A) | B3 解析 | 发布 `facts.degraded`; **未解析的状态不用于推进 B6**; 回执按超时判 `failed`; 契约测试在发布前拦截 | 诊断项报"遥操状态解析异常" | - |
| 业务库不可写 | B10 | 不阻止录制; 写入进入缓冲与补写队列 | "记录单暂不可保存" | - |
| 回传中断 | B9 | 任务转 `interrupted`, 保留暂存, 可续传; 板端文件不受影响 | 行显示"继续" | 3.6.3 #13 |
| 本机磁盘不足 | B9 | 回传失败 `NO_SPACE`, 保留已有数据 | 提示先清理, 附入口 | 3.6.3 #12 |
| 清理计划过期, 数据变化 | B9 | 拒绝执行, 要求重新选择 | "数据已变化, 请刷新列表核对" | 3.5.6 |
| 回放环境缺失(离线首次) | B9 `replay_build` | 失败并给出原因 | 诊断项"回放环境"提供"准备回放环境" | - |

### 5.17 部署与测试

#### 运行形态

后端**部署在采集电脑上**, 与遥操同机, 单实例. 进程与环境相互隔离, 失败互不牵连:

```mermaid
flowchart TB
    BR["浏览器<br/>操作端 / 只读观看"]
    subgraph PC["采集电脑 (Ubuntu 22.04)"]
        MAIN["<b>后端主进程</b><br/>B1 · B2 · B5 - B10 · B3 · B4(SSH)<br/>(Python 3.10+)"]
        PROBE["<b>ROS 探针</b><br/>系统 Python + ROS 2 Humble<br/>CAPTURE_SETUP"]
        TELEOP["<b>rp_teleop 遥操</b><br/>uv 环境 · 五个进程<br/>Viser 预览 127.0.0.1"]
        OFFLINE["<b>离线工具</b> (按需启动)<br/>transfer · replay (.venv-replay) · smooth · rerun"]
        DB[("data/<br/>app.db · overlays · jobs · logs")]
        REC[("recordings/")]
    end
    ROBOT["机器人板端 (ROS 2 Jazzy)"]
    BR <-->|"HTTP / WebSocket"| MAIN
    MAIN <-->|"stdin / stdout / 日志"| TELEOP
    MAIN <-->|"本机 IPC"| PROBE
    MAIN --> OFFLINE
    MAIN --> DB
    OFFLINE --> REC
    PROBE <-->|"DDS"| ROBOT
    TELEOP ==>|"目标话题"| ROBOT
    MAIN <-->|"SSH"| ROBOT
```

- 后端语言和框架不在本节约束. 建议使用 **Python 3.10+(asyncio)**, 便于直接导入 `transfer.py` 等标准库工具; ROS 探针必须使用系统 Python 与 Humble; 离线工具保持各自的独立环境, **后端不改变遥操 `.venv` 和回放 `.venv-replay`**.
- 后端只监听 `127.0.0.1`. 需要给穿戴者或负责人看大屏时, 在受控局域网中显式开启, 仍只有一个操作端.

#### 建议目录

```text
app/backend/
  gateway/     B1  REST, WebSocket, 操作端令牌, 预览反向代理
  hub/         B2  状态中枢
  teleop/      B3  supervisor, bridge (档位 A / B), 日志解析, 遥测
  robotlink/   B4  ssh 通道, probe/ (ROS 探针, 独立进程)
  readiness/   B5  检查项注册, 诊断与修复
  workflow/    B6  批次, 段, 守卫, 一键收尾
  library/     B7  合并, 阶段, 动作可用性
  qc/          B8  清单, 结论, 回放视图服务
  jobs/        B9  队列, 锁, 执行体 (transfer / replay / cleanup / smooth)
  store/       B10 SQLite, 设置, 覆盖层生成
  data/        运行数据 (app.db, overlays/, jobs/, logs/), 不入版本库
  tests/       契约测试, 假遥操, 假机器人
```

#### 测试策略

| 测试 | 方法 | 保护的风险 |
| --- | --- | --- |
| **日志契约测试** | 用真实遥操日志样本(含 `[control]`, `[recording]`, `[pn]`, `[dj06]`)校验解析结果 | 遥操日志格式变化(档位 A 的主要风险) |
| **假遥操** | 一个小脚本: 读 stdin 按键, 输出与真实遥操相同格式的日志 | 不接硬件即可测 B3, B6 的全部命令, 回执, 守卫 |
| **假机器人** | 本机目录模拟板端 `recordings/raw`, 模拟录制状态消息 | 测 B4, B7, B9 的回传, 删除, 续传(repository 的传输测试也用合成文件) |
| **状态机测试** | 对"拍的推导", 段状态机, 阶段规则做穷举 / 属性测试 | 规则回归 |
| **任务引擎测试** | 假执行体, 注入中断, 锁冲突, 后端重启 | 并发与恢复 |
| **现场验收** | 5.18 的待验证事项不能用模拟替代 | 与 STATUS.md "待现场验收" 同类 |

### 5.18 能力对照与交付

#### 对照第 4.8 节的 8 项能力

| # | 前端依赖的能力(4.8) | 责任模块 | 接口 | 降级 |
| :-: | --- | --- | --- | --- |
| 1 | **状态推送** | B2(汇聚), 各模块(发布事实) | `WS /stream`, `GET /state` | 断线重连带 `since`, 缺口重发全量 |
| 2 | **控制命令**, 含回执 | B6(编排与守卫), B3 / B4(执行) | `POST /commands/{name}` | 回执 `accepted / confirmed / failed`; 超时 = 结果未知 |
| 3 | **批次与记录单存储**(新增能力) | B6(业务), B10(存储) | 批次, 验收, 标记, 质检, 归档接口; CSV 导出 | 库不可写时缓冲补写, 不阻止录制 |
| 4 | **统一录制库** | B7 | `GET /recordings` | 板端离线返回缓存并标记 |
| 5 | **长任务** | B9 | `POST /jobs`, `GET /jobs`, 取消 / 继续 | 重启后转 `interrupted`, 可续传 |
| 6 | **诊断与修复** | B5, B10(覆盖层), B3(重启) | `GET /diagnostics`, `POST .../fix` | 修复失败时保留原配置 |
| 7 | **任务名随批次生效** | B6(提交), B10(覆盖层), B3(重启) | `PATCH /batches/{id}` | 前端不出现"重启"概念 |
| 8 | **回放视图** | B8 | `POST /recordings/{id}/replay/open` | 回退为标记列表加手动定位 |

#### 交付顺序

模块的解耦使得后端可以**分期交付**, 每期都能独立使用:

| 期 | 内容 | 依赖 | 价值 |
| :-: | --- | --- | --- |
| P1 | **数据页后端**: B1, B2, B4(SSH 部分), B7, B8, B9, B10 | **不需要遥操和 ROS** | 先取代 `./record` 菜单, 回放工具和记录单的质检部分 |
| P2 | **设置与诊断**: B5(诊断), 配置覆盖层 | P1 的存储 | 取代 YAML, 环境变量和 `ip` 命令排查 |
| P3 | **采集页后端**: B3(档位 A), B4(ROS 探针), B5(就绪), B6 | P1, P2 | 取代启动命令, 键盘控制和记录单的采集部分 |
| P4 | **增强**: 档位 B 控制接口, 孤立录制接管强化, 抽检提醒, 回放按时刻跳转 | P3 | 提高稳定性, 补足体验 |

#### 待验证事项

以下假设依据现有文档和代码推出, 需要在真机或现场环境验证, 验证结果回填本节:

| # | 待验证 | 依据 | 若不成立 |
| :-: | --- | --- | --- |
| 1 | 板端 `/recording/stop` 接受非发起方以 `session_id` 发起的停止 | 3.6.3 #7 的人工做法 | 接管按钮置灰, 给出"在板端处理"指引(4.4.7) |
| 2 | Rerun 查看器可通过 URL 参数跳转到指定时刻, 并可被 iframe 嵌入 | `replay.py --mode web` 已提供 `--serve-web` | 回退为标记列表加手动定位 |
| 3 | 覆盖层配置中的绝对路径对遥操内所有资源引用生效(含 `pn.provider.path`, 性能日志目录) | `_resource` 以配置所在目录拼接, 绝对路径原样生效 | 覆盖层与基线放在同一目录结构下, 用符号链接引用 |
| 4 | `logs/performance/*.log` 每行 JSON 的字段足以得出输入 / 发布频率, 数据年龄和发布延迟 | 2.11 的性能日志描述 | 档位 B 的快照导出补足 |
| 5 | 后端进程用户可读取 DJ06 / Xbox 的 `/dev/input/event*`, 并能按名称探测 | 1.5.1 ③ | 诊断项提示授权 |
| 6 | 板端具备 `python3`, `rsync`, `flock`, 且已配置免密 SSH | 回传文档的要求 | 诊断项"回传通道可用"失败并给出指引 |
| 7 | 删除 `processed/` 派生目录作为新增能力与团队现有的手工管理约定不冲突 | 3.5.5 | 保持手工管理, 不提供该清理类型 |
