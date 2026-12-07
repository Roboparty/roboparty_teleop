# Part II | 数据链路与系统事实

[← 返回总览](../README.md)

[← 上一 Part: 启动与现场准备](./01-startup.md) \| [下一 Part: 业务流程与数据生命周期 →](./03-workflow.md)

- **目标**: 说明数据, 控制和观测在设备, 电脑与机器人之间如何流动.
- **输入**: Part I 中启动的组件与链路.
- **输出**: 对数据来源, 时序, 状态, 落盘和边界的共同认知.
- **关联**: 为 Part I 的配置排查, Part III 的流程规则, 以及 Part IV / V 的产品与实现设计提供事实基础.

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
    O->>P: A 接入跟随 (3.3), 过渡结束后保持站稳
    O->>P: 开始录制 (3.3)
    P->>R: /recording/start
    R->>F: 按本次配置写入 MCAP (见 2.9)
    R-->>P: /recording/status = recording
    O->>P: 执行任务动作
    O->>P: 停止录制
    P->>R: /recording/stop
    O->>P: X 复原 → 等待恢复站姿并张手
    R-->>P: saving → idle, result = saved
    O->>F: ./record 下载到电脑
```

| 阶段 | 开始产生的数据 | 说明 |
| --- | --- | --- |
| 1.3 板端启动 | 录制状态 `idle` | 录制服务就绪, **此时没有任何数据被记录** |
| 1.5 接入设备 | PICO 人体原始数据 | PICO 在 1.5.2 完成头显校准, 客户端开启 `Send` 后持续上报 |
| 1.6 电脑端启动 | 人体输入, 站姿目标, 终端和预览数据 | PN-Link 自动开始采集, PICO 通过 SDK 接收数据; `--publish` 使程序启动即发布站姿目标 |
| 1.7 标定 | PN 标定结果 | 标定完成前不应按 A |
| 按 A 之后(3.3) | 跟随目标 | 目标由人体数据驱动, 身体经 2 秒, 双手经 0.3 秒过渡接入. 此时**尚未录制**, 过渡不会被录入 |
| 板端确认开录(3.3) | **录制数据** | 过渡结束后开录, 录制开始写入板端磁盘, 看到 `recording` 后穿戴者开始执行任务 |
| 停录(3.3) | 最终录制结果 | `result=saved` 的 session 可通过 `./record` 下载, 异常结果按 3.6.4 处理 |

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


[← 返回总览](../README.md)

[← 上一 Part: 启动与现场准备](./01-startup.md) \| [下一 Part: 业务流程与数据生命周期 →](./03-workflow.md)
