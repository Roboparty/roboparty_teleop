# 全身遥操重构需求

> 历史档案，2026-10-30 归档。下文按原记录保留，包含当时的计划、参数、测试结果与路径，
> 不作为当前操作手册或完成承诺。现行行为见[运行手册](../OPERATIONS.md)、
> [重定向](../RETARGETING.md)和[状态](../STATUS.md)。文中源码路径以项目根目录为基准；
> /tmp 和外部项目路径仅用于追溯，不保证新环境可用。

状态：本次重构范围说明。

本次工作新建独立的 `rp_teleop` 项目，开发期间放在旧 `roboparty_teleop` 仓库的
同名子目录中，吸收 `nyt/hand_demo` 和 `roboparty_pnlink` 中需要的采集、retarget、
控制和 RP1 录制能力。新项目必须能够整体迁出旧仓库独立安装和运行。

## 一、总体数据流与控制流

系统明确分为两条相互独立的流：

```text
数据流：PICO / 动捕服
             -> 身体、左手、右手原始跟踪数据
             -> retarget
             -> 身体与双手目标
             -> Viser 预览 / ROS2 发布

控制流：终端键盘 / PICO 手柄 / 蓝牙手柄
             -> 统一 ControlEvent
             -> runtime 状态机
             -> 跟随、站立、发布、录制、退出等控制动作
```

控制流只改变运行状态或发起服务请求，不作为人体/手部 retarget 的输入。数据流持续
采集和计算，是否向外部机器人发布由控制流设置的状态决定。

## 二、数据流

- 启动时选择一种数据源：PICO 或 PN-Link 动捕服；第一版不做运行中切换。
- PICO 和动捕服提供身体、左右手的原始跟踪数据，系统负责 retarget 到 RP1 身体和灵巧手目标。
- PN-Link 只允许一个 SDK/source owner，身体和左右手从同一采集入口分流。
- 身体、左手、右手分别进行 retarget，互不阻塞。
- 保留现有身体 RP1 GMR/重定向能力，吸收 `hand_demo` 的双手 FK/DexPilot 和手部目标映射能力。
- 输入、算法和模型继续使用已有坐标系、单位、关节顺序和配置，不在本次重构中重写算法。
- Viser 持续显示人体、双手、retarget 结果和 RP1 目标；显示不能阻塞采集或计算。

身体、左手、右手分别检查数据是否有效和新鲜。一路失效时停止该路外部发布，其他有效
通道继续运行；不能继续发送该路过期的跟随目标。

## 三、手部 DexPilot 组织

当前项目和 `hand_demo` 使用的是同一类 DexPilot 核心。当前项目的 vendored solver 与
`hand_demo/vendor/dex_retargeting` 的核心文件一致，不应继续维护两份实现。

但两种手部模式的职责不同：

```text
PICO controller trigger/grip -> 预设姿态与 counts 直接映射

PICO 手部骨骼 PoseArray       -> 坐标/关节适配 -> DexPilot -> counts
PN 局部手部骨骼                -> FK/指尖提取 -> DexPilot -> counts
                                      \
                                       -> HandCommandSelector -> 外部手部命令
```

- `controller` 模式不是 DexPilot。它没有完整手部骨骼，只表达抓取意图，应保留当前的
  trigger/grip、open/grasp/pinch 预设、限位和 counts 映射。
- `skeleton` 模式才调用 DexPilot。PICO 和 PN 可以有不同的输入适配器，但共享同一份
  求解器核心和统一的六路输出契约。
- PICO 适配器负责 26 点 PoseArray、坐标系和四元数转换；PN 适配器负责局部骨骼 FK、
  单位转换和腕部/指尖提取。两者不能直接交换原始输入格式。
- controller / skeleton 在启动时选择；公共 `TargetSelector` 处理跟随、保持和复原过渡，
  controller 输入不进入 DexPilot。

项目内保留带来源与许可证的唯一 DexPilot 核心，不运行时导入旧项目目录。
PN 局部骨骼 FK 和左右手 worker 保持独立；PN/PICO skeleton 与预览已共用
`rphand.yaml` 的主动限位和非线性从动关系。六路 counts 固定正向，不保留旧模型
回退或反向配置；PN 与 PICO 的滤波系数仍分别配置。

## 四、控制流

所有控制输入先转换为统一的语义事件，再由一个 runtime controller 处理。控制来源包括：

### 终端键盘

保留终端快捷键，至少支持：

- `A`：身体和左右手进入实时跟随目标。
- `X`：身体回到站立目标，左右手回到复原目标。
- `E`：开启或关闭外部机器人命令发布。
- `B`：请求开始 RP1 录制。
- `S`：请求结束 RP1 录制。
- `Esc`：退出程序。

### PICO 手柄

PICO 手柄只作为控制输入时，接收其按键/摇杆/扳机消息并映射为统一控制事件。PICO
手柄产生的控制消息与 PICO 身体、手部跟踪消息分开处理；不能因为跟踪数据暂停而阻塞
控制事件，也不能把控制事件误当作 retarget 数据。

### 蓝牙手柄（DJ-06 demo）

`/home/wsy/data/cwl/codex/dj/dj06_commands.py` 展示的是一个 Linux evdev 输入适配器：

- 设备通过蓝牙连接，在系统中表现为 `/dev/input/event*`。
- 程序根据蓝牙地址查找设备，并独占读取匹配的输入接口。
- 触摸滑动/点击可解析为 `LEFT`、`RIGHT`、`UP`、`DOWN`、`CONFIRM`。
- 当前 demo 将音量减键映射为 `A`，电源键映射为 `B`。
- 它只产生离散控制事件，不提供身体或手部骨骼数据，也不执行 retarget。

因此本项目应把它实现为可替换的 `DJ06ControlSource`，再通过配置把其事件映射为
跟随、站立、发布、录制或退出等语义。具体设备名称、蓝牙地址和按键映射必须配置化，
不能写死在 runtime 中。

## 五、运行状态

启动默认状态为 `X + E关闭`：

- `A/X` 只改变当前身体和双手目标模式。
- `E` 只控制是否向外部机器人发布。
- 采集、retarget、Viser 和录制状态不因 `E` 关闭而停止。
- 控制输入来自任意一种控制源时，效果应一致；同一时刻多个控制源可同时存在，但必须由
  一个状态机串行处理事件。

2026-10-21 确认的目标与恢复语义，后续阶段必须沿用：

- 默认画面仅显示一个机器人和人体骨架。机器人显示 A/X 选择、空间对齐和过渡后的最终
  目标，位于 E 发布门控之前；A + E 关闭即可检查重定向。移除第二个候选机器人，
  内部身体/左右手候选计算和最新邮箱保留。缩放点仅作可选诊断层，默认关闭。
- 跟随模式中某路失效后，该路最终目标保持最后姿态并停止外部跟随发布；输入恢复时
  人体骨架自动恢复，内部候选恢复计算，唯一机器人对应目标必须等新的 A 才能继续。
- A 只恢复当时具有新鲜有效候选的通道，失效期间的 A 不预约未来恢复；正常通道不重启过渡。
- X 默认保持最终身体目标的水平 XY 和 yaw，在原地恢复站姿关节、站立高度和直立姿态，
  双手各自恢复 open。X 不是回世界原点，也不是停止发布；发布仍由 E 等条件决定。
- 从 X 进入 A 或身体失效后重新 A，以当前保持的最终目标 XY/yaw 对齐当时身体候选，
  再平滑跟随后续相对位移与转身；不锁定后续 yaw，也不抹去身体 roll/pitch 和高度变化。
- 位置/朝向基准由主进程的目标选择层管理，不能在 GMR、DexPilot 或 SDK 按键回调中
  各自实现一套 A/X 状态机。重新跟踪代次不得把原点重置直接传给最终目标。
- E 不清除恢复锁存，不改变模式或空间基准；采集、候选计算和诊断显示保持运行。
- 身体、左手、右手独立恢复，单路失败不得重新对齐或打断其他健康通道。
- 本地站姿不依赖跟踪在线，但明确失败的计算进程对应通道仍停止输出；当前不自动重启 worker。
- 实时前端支持重叠、前后并排和世界坐标；前后模式仅在渲染时各自减去当前 pelvis/root XY，人体在 +X 固定比较位置，
  机器人在原点；保留 Z 与实时 yaw/roll/pitch。可切换世界坐标视图检查实际位移。
  原地显示不是传感器去漂移，不得写回输入、最终目标或 ROS 消息。
- 人体在新跟踪代次建立显示基准；有新鲜身体候选时，人体使用同一条候选到最终目标的
  XY/yaw 参考，避免启动时原始 Pelvis 四元数约定与 GMR 根约定不一致。身体有效 A
  重新接入时，以被接受候选的源帧同步重建人体参考。X/E 不冻结人体，不逐帧强制人体
  朝向等于机器人。
- PICO 默认地面沿用 bootstrap：开始若干有效帧逐次更新最低点偏移，随后固定最后一次值。
  PN 保留规范世界输入，由旧 demo 的机器人参考和分段标定处理高度，见 PN_MIGRATION.md。

这里的“当前位置/朝向”来自最后选定的软件目标，不是机器人实测反馈；软件连续过渡
不能代替真机闭环状态确认。仅关闭 E 时最终预览仍跟随，之后打开 E 也不负责从真机
实际姿态重新规划运动。具体实现、配置与限制见 [架构说明](../ARCHITECTURE.md)。

## 六、RP1 录制

实现状态（2026-10-26）：远端开始/停止录制和状态展示已完成；下列自动复制文件与复制进度仍是后续需求。

本次只保留 RP1 侧录制，不实现本地原始输入录制和回放。

复用现有 RP1 `roboparty_capture` 接口：

- 开始录制：调用 `/recording/start`。
- 结束录制：调用 `/recording/stop`。
- 状态获取：订阅 `/recording/status`。
- 录制完成后，按现有配置复制 RP1 侧生成的数据到本地指定目录。
- Viser/网页显示录制状态、请求结果、保存路径、复制进度和错误。

录制由控制流触发，与 `A/X/E` 独立。远端请求超时只表示状态未知，不能直接认为录制
已经结束；结束操作必须针对已知 request/session。录制内容由 RP1 侧负责，本项目只负责
请求、状态展示和数据复制。

## 七、新核心包与外围资源

本次重构新建独立的 `rp_teleop/` 项目（早期讨论名为 `teleop_core`），核心代码放在
`src/rp_teleop/`，配置、资源、脚本、测试和文档均放在新项目根目录内。
旧仓库的 `unified_teleop/` 和 `dexhand/` 先冻结，保留现有启动方式和可运行版本；
新项目稳定后再决定是否切换入口或删除旧实现。不直接把旧目录整体复制到新包。
新项目有自己的 `pyproject.toml`、`uv.lock`、`.gitignore` 和虚拟环境，
不依赖父仓库的安装配置、Python 导入路径或资源路径。

核心代码建议按职责组织：

```text
src/rp_teleop/
  __init__.py / __main__.py
  contracts/       frame、target、control、health 数据契约
  sources/         PICO、PN-Link 数据 source
  control/         keyboard、PICO controller、DJ-06、事件路由和状态机
  processors/      body、hand、DexPilot 和输入适配器
  runtime/         session、supervisor、latest-frame、生命周期
  outputs/         ROS 2 body/hand command sink
  recording/       RP1 录制请求、状态和数据复制
  visualization/   Viser 与状态面板
  integrations/    PN SDK、XRobot、capture ROS 接口适配
```

以下外围目录均位于新项目 `rp_teleop/` 内，只保存运行资源和工具：

```text
configs/           teleop、source、hand、robot、recording 配置
assets/            RP1/手部 URDF、MJCF、mesh、GMR 标定文件
scripts/           启动、环境准备和检查脚本
third_party/       DexPilot 原始依赖及许可证
tests/             核心接口、适配器、状态机和集成测试
docs/              设计、部署和操作说明
```

核心代码通过配置传入资源路径，不在 Python 模块中写死 URDF、mesh 或标定文件路径。
本次新核心只保留 ROS 2 输出，不实现 ZeroMQ sink、mock source、本地录制和 replay；
测试中的 fake source 可以放在 `tests/fakes/`，不作为产品运行能力。

开发期间仍由父仓库统一管理版本，不创建嵌套 Git 仓库。父仓库 `.gitignore` 保留，
新项目也完整维护自己的忽略规则，以便后续整体迁出。

## 八、软件分层与进程边界

```text
TeleopSession
  ├─ SourceWorker             PICO 或 PN-Link，PN SDK 唯一 owner
  ├─ PNBodyProcessor / PicoBodyProcessor   各自身体算法、共用候选契约
  ├─ LeftHandProcessor         controller / skeleton -> hand target
  ├─ RightHandProcessor        controller / skeleton -> hand target
  ├─ ControlRouter             键盘、PICO 手柄、DJ-06
  ├─ RuntimePolicy             A/X/E、有效性和生命周期
  ├─ RP1RecordingClient         远端录制请求和数据复制
  ├─ Ros2Sinks                 身体和双手目标发布
  └─ ViserObserver              非阻塞可视化
```

数据流通过每个通道的 latest-frame 有界队列传递，慢消费者只丢中间帧，不阻塞采集。
控制流使用独立事件队列，控制事件不能和高频骨骼帧共用队列。算法只产生候选目标，
最终 sink 根据 `RuntimePolicy`、输入新鲜度和目标有效性决定是否发布。

依赖方向固定为：`contracts` 不依赖设备和 ROS；`sources`、`control`、`processors`
只依赖 contracts；`runtime` 组装各模块；ROS、PN SDK、Viser 和 capture 都通过
`integrations` 或 sink/observer 接入。处理器不能直接读取键盘、调用录制服务或创建
自己的全局 publisher。

## 九、输出与重构边界

```text
sources       PICO、PN-Link、keyboard、PICO controller、DJ-06
processors    身体、左手、右手 retarget
control       ControlEvent、状态机、录制请求
sinks         ROS 2
recording     RP1 远程录制请求、状态和数据复制
visualization Viser 和运行状态
```

外部输出继续通过现有 ROS 2 sink，具体发布格式先保持兼容。不修改机器人驱动、
控制策略、消息协议或已有身体/手部 retarget 算法。

## 十、本次不做

- 不做本地原始输入录制和本地输入回放。
- 新核心不实现 mock source 和 ZeroMQ sink。
- 不做跨机器时间同步和录制数据逐帧对齐。
- 不做运行中切换 PICO/PN-Link 数据源。
- 不把蓝牙手柄作为人体/手部数据源。
- 不为身体、左手、右手增加三个独立的用户发布开关。
- 不实现机器人驱动、急停、反馈闭环或轨迹规划。

## 十一、完成标准

1. PICO 或动捕服能持续提供身体和双手原始数据，并完成 retarget 与 Viser 显示。
2. 终端键盘、PICO 手柄、DJ-06 蓝牙手柄都能触发统一控制事件。
3. `A/X/E` 的目标模式和外部发布语义一致，与控制来源无关。
4. 身体、左手、右手单路失效时互不拖停。
5. 能通过控制流开始/结束 RP1 录制，显示状态并复制完成数据。
6. 将整个 `rp_teleop/` 目录复制到旧仓库之外后，仍能独立安装依赖、运行测试和启动入口。
