# rp_teleop 项目架构与实施路线

状态：第一至第五阶段的软件路径已实现；真实 PICO/PN 穿戴动作、硬件方向和机器人联调仍待验收。
2026-10-26 更新 PN-Link owner、PN 身体标定和 PN 骨骼手。

需求依据：[全身遥操重构需求](REQUIREMENTS.md)。

## 一、定位与范围

新项目统一命名为 `rp_teleop`，运行时核心位于 `src/rp_teleop/`，负责模块组装、
调度、状态管理和资源生命周期，不作为设备代码与算法代码的杂项集合。
早期讨论中的 `teleop_core` 是旧名称，现已迁移，不再保留兼容入口。

- 新项目并行开发，外层旧仓库的 `unified_teleop/` 和 `dexhand/` 暂时冻结，保留原有入口。
- 新包稳定后再决定入口切换与旧代码清理。
- 只保留 ROS 2 输出和 RP1 远端录制，不增加 ZMQ、产品 mock source、本地录制或 replay。
- 配置、模型、mesh 和 GMR 标定文件位于外围，通过配置引用。
- 身体、左手、右手独立处理；PN SDK 只有一个 owner。

核心入口保持简单：

```python
session = TeleopSession.from_config(...)
session.run()
```

`TeleopSession` 负责整体生命周期，具体资源由所属进程创建和释放，不直接实现算法。

## 二、外层目录

开发期间，整个新项目放在旧仓库的 `rp_teleop/` 中。旧项目代码、资源、依赖配置和
入口保留；新项目使用独立的依赖清单、锁文件与虚拟环境，不作为旧项目的 extra。
以下路径均相对于新项目根目录，尚未用到的规划目录不要求提前创建。

```text
rp_teleop/
├── pyproject.toml / uv.lock     独立依赖、打包与命令入口
├── README.md / .gitignore       使用入口与独立忽略规则
├── src/
│   └── rp_teleop/               Python 运行时核心
├── configs/                     配置及资源引用
│   ├── teleop/                  pico.yaml、pnlink.yaml：选择组件
│   ├── sources/                 PICO topics、PN 网络与设备参数
│   ├── robots/                  rp1.yaml：关节布局、站立目标、模型路径
│   ├── hands/                   rphand.yaml：映射、限位、滤波参数
│   └── recording/               rp1_capture.yaml：服务与复制配置
├── assets/                      URDF、MJCF、mesh、GMR 标定等
├── third_party/                 外部算法源码、来源信息和许可证
├── scripts/                     启动、环境准备、资源检查
├── tests/                       与核心模块对应的测试及 fakes/
└── docs/                        需求、架构、部署、操作说明
```

启动配置主要负责选择 source、robot、hand mode、控制来源及录制能力。
设备连接参数、机器人参数和资源路径分别由对应配置承载，不写死在业务代码中。

独立边界要求：

- 脚本、测试和文档只在外层套一次项目目录，不再嵌套同名分类目录。
- Python 通过项目安装加载，不通过 `sys.path` 引入父仓库；不导入旧运行时。
- 模型和配置必须在新项目内完整落地，不用符号链接指回旧资源。
- 第一阶段以整个项目目录为部署单位；wheel 只包含 Python 包，外部配置与资源显式传入。
- 开发阶段保留父仓库和新项目各自的 `.gitignore`；当前不创建嵌套 `.git/`。
- 将整个目录复制到旧仓库外后，必须能重新安装、测试和启动预览。

## 三、核心包目录

省略各目录的 `__init__.py`。文件名和拆分粒度可随实现调整，以实际职责为准。

```text
src/rp_teleop/
├── __main__.py                  命令行入口，只解析参数并启动 session
├── config.py                    配置解析、校验、资源路径解析
├── contracts/
│   ├── frames.py                SourceFrame、通道元数据、输入 payload
│   ├── targets.py               身体/手部目标、TargetCandidate
│   ├── events.py                用户命令、设备状态和异步操作结果事件
│   ├── state.py                 RuntimeState、录制和标定状态
│   └── health.py                通道健康、故障原因、统计快照
├── sources/
│   ├── base.py                  Source 接口
│   ├── pico.py                  PICO 数据组装为输入帧
│   └── pnlink.py                PN 数据组装为输入帧
├── control/
│   ├── keyboard.py              键盘输入
│   ├── pico.py                  PICO 按键边沿与命令映射
│   ├── dj06.py                  evdev 输入与命令映射
│   └── router.py                事件归一化、去重和入队
├── processors/
│   ├── base.py                  Processor 接口，不绑定进程模型
│   ├── body.py                  RP1 GMR 调用与结果转换
│   └── hands/
│       ├── processor.py         单手计算流程，按 left/right 实例化
│       ├── controller.py        trigger/grip → 预设手势候选目标
│       ├── pico_adapter.py      PICO 骨骼 → 求解器输入
│       ├── pn_adapter.py        PN 局部骨骼 → FK → 求解器输入
│       ├── solver.py            DexPilot 封装与求解器生命周期
│       └── mapping.py           求解结果 → 六路手部目标
├── runtime/
│   ├── session.py               TeleopSession，资源组装与生命周期
│   ├── workers.py               采集/计算 worker 入口与进程通信
│   ├── buffers.py               latest-frame 与事件通道
│   ├── supervisor.py            ready、健康监测、故障与退出管理
│   ├── policy.py                状态转移、动作请求、发布条件
│   └── selection.py             stand/follow、手部候选选择与过渡
├── outputs/
│   └── ros2.py                  身体/手部消息转换与发布
├── recording/
│   ├── client.py                RP1 请求协调、超时与状态核对
│   └── transfer.py              录制数据复制、进度与错误
├── visualization/
│   ├── observer.py              快照消费、限频更新
│   └── viser.py                 场景、模型与状态面板
└── integrations/
    ├── pn_sdk.py                SDK 加载、回调、标定和关闭
    ├── pico_transport.py        PICO/XRobot 接收接口
    ├── ros2_context.py          ROS context、node、executor 生命周期
    └── rp1_capture.py           capture 服务和状态消息适配
```

## 四、职责与依赖边界

### 数据契约与运行状态

`contracts` 不依赖 ROS、PN SDK、Viser 或具体设备实现。
公共元数据统一，但 PN 局部骨骼与 PICO 骨骼可使用明确区分的 payload 类型，
不为统一接口而强行改变已有算法输入。坐标系、单位和关节布局必须可识别。

`RuntimeState` 是不可变状态快照，放在 `contracts/state.py`。
`RuntimePolicy` 是决策逻辑，放在 `runtime/policy.py`，消费事件和健康信息，
计算新状态及待执行动作。只有一个执行上下文可以提交运行状态变更。

`TeleopSession` 协调动作执行，异步结果通过事件返回；ROS 回调、控制线程和录制线程
不能直接修改运行状态。

### Source 与底层集成

`sources` 负责将设备数据组装成输入帧，`integrations` 封装 SDK 或传输接口。
设备调用通过明确边界接入，不能泄漏到 contracts 或运行策略中。

PN source 和 SDK 适配器均运行在唯一采集 owner 内。标定命令也由该 owner 串行执行，
唯一 owner 不仅指唯一读取者。

`integrations` 不收纳所有第三方调用：ROS 输出留在 `outputs`，Viser 留在
`visualization`，这里只放有独立边界或需要共享的底层接口。

### 处理器、目标选择与输出

处理器只产生候选目标，不读取键盘、不判断全局发布开关、不创建 publisher。
左右手共用处理器代码，运行时分别实例化并启动独立 worker，不维护两份算法。

```text
输入人体 / GMR 缩放点 / 同 qpos 的机器人 FK → 只读点集快照 → Viser 诊断层
内部候选 → A/X + 每路恢复锁存 + XY/yaw 对齐 + 过渡 → 最终目标
                                                     ├→ Viser 唯一机器人（显示坐标变换）
                                                     └→ E + 发布资格/租约 → ROS 2
```

`policy.py` 是模式、每路恢复锁存、跟随周期和空间基准的唯一写入者；
`selection.py` 提供 BodyAnchor 的固定 XY/yaw 变换、原地站姿生成及时间过渡。
`outputs/ros2.py` 只转换最终目标并在发送前复核资格和期限，不读取 preview 点集。
发布受阻时应能提供原因，供状态面板观察。

2026-10-21 已确认并实现：恢复输入后人体自动显示、内部候选继续计算，最终目标保持，直到新的有效 A。
X 默认保留最后选定目标 XY/yaw；进入跟随或受影响通道重新 A 时建立新锚点，
正常跟随中重复 A 不重建锚点、不重新过渡。E 只影响外部发布资格。
这些规则属于公共 runtime，第三阶段 DexPilot、第四/五阶段 PN 不得在 processor 内覆盖。

采集进程的 `HumanPreprocessor` 对新人体帧统一解析、空间对齐和高度校准，输出不可变
`PreparedBody`，分别供实时人体显示和 GMR 最新邮箱使用。RuntimePolicy 不解析骨架或维护校准器。
`TargetCandidate` 保留对应 SourceFrame，并可附带该次求解使用的 human、求解产生的 scaled
human 和 robot FK 点集；robot FK 来自该候选的完整 qpos 和 GMR MuJoCo model，不由 Viser
再次推导。`TargetSnapshot`
的 body/left_hand/right_hand 始终表示最终目标，preview: PreviewLayers 仅承载可选
human/scaled/robot_fk 点集，不再包含 body/left/right 候选。对齐后的候选只在 policy 内供选择使用。
诊断层过期即隐藏；人体显示只依赖新鲜身体输入，不依赖 GMR 成功或 A/X/E 状态。
人体按代次建立 XY/yaw 基准；启动或运行中只要有新鲜身体候选，就复用同一条候选到
最终目标的 BodyAnchor，避免原始 Pelvis 与 GMR 的中性朝向约定分叉。身体有效 A 重新
接入时使用被接受候选的 BodyAnchor；正常重复 A 不重建基准。实时人体始终显示最新
PreparedBody，可领先于 GMR 候选；候选附带的 human 保留同帧诊断依据。缩放点与内部身体
候选使用相同的身体对齐变换。没有候选时使用预处理人体自身 yaw 作为临时展示基准。

Viser 只创建一套机器人模型。pico.yaml 默认 centered：机器人和 robot_fk 减去自身 root/base
XY，人体减去自身 pelvis XY 后加 comparison_spacing_m 的 Y 间距；缩放点原地覆盖机器人一侧。
world 模式不做原地化或并排偏移，保留各自 runtime 坐标。两种模式都保留 Z 与完整姿态。
模式、间距和图层 GUI 更新在同一渲染锁内重绘最后快照，不能写回快照或 ROS。
第一阶段独立 preview 未配置 display_mode 时保持 world，根位置调试仍然有效。

人体显示与 GMR 使用同一份预处理结果，不共享求解器，也不等待 GMR。
默认在采集进程观察到的前 30 个新有效人体帧更新最低点偏移并保留最后一次，此后固定；
重复读取同一帧不计数。新代次重建唯一校准器，A/X/E 不重置地面。此规则保留固定地面后的
跳跃高度，不实现接触估计、传感器去漂移或真机跳跃控制。详细限制见 STAGE2.md。

### 录制与可视化

`recording/client.py` 协调远端请求与状态核对，`integrations/rp1_capture.py`
适配具体 ROS 服务和消息。请求超时表示状态未知，不能直接推断录制已结束。
数据复制独立执行，不阻塞控制事件处理。

可视化消费独立快照并限频刷新，不与处理器竞争消费同一个输入队列，
不反向控制算法，也不阻塞采集和计算。

### DexPilot 复用

当前骨骼手已接入 `processors/hands/dex_retargeting`，附带来源许可证；
运行时不导入旧 `dexhand` 或 `nyt/hand_demo`。新项目只维护一份求解器核心。
采集适配层输出手腕局部坐标下的六点，顺序为 wrist/thumb/index/middle/ring/pinky，
单位为米，左右手按各自 RPHand 坐标约定。PICO 适配在 `sources/pico_hand.py`；
后续 PN 适配负责 FK、厘米转米、指尖补全和坐标变换，输出同一契约。
`RPHandRetargeter.solve()` 只接收六点并返回六关节弧度；`HandCountMapping` 独立转换
硬件 counts。每只手各持有求解历史，runtime 在代次变化、失效、超时和异常时重置。
具体契约、配置及设备测试见 [手部接口](HANDS.md)。

## 五、数据流、控制流与进程边界

数据流在计算前后都采用每通道最新帧语义：

```text
source → 每通道 latest input → processor → 每通道 latest candidate → runtime
```

身体、左手、右手各自维护有效性和新鲜度，慢通道不阻塞其他通道。
latest buffer 必须提供完整快照，避免消费者读取正在被修改的数据。

输入接收时间与计算完成时间分开记录，超时判断基于该通道输入的本机单调时间。
候选目标保留输入序号和连接/标定代次，以便识别重连或重新标定之前的旧结果。

控制流使用独立事件队列，需要定义按键边沿、去抖、去重、排序和溢出行为。
PICO trigger/grip 用于手势映射时属于数据输入，用于触发命令时属于控制输入。

当前第二阶段的五进程划分：

- 主进程：session、控制路由、运行策略、ROS 输出、录制协调和 Viser 观察。
- 采集进程：当前为唯一 PICO SDK owner，后续 PN 接入同样保持 SDK 单 owner。
- 身体进程：独立持有 GMR/MuJoCo，产生身体候选、aligned/scaled 人体点集和同 qpos 的 robot FK 点集。
- 左手进程、右手进程：当前为 controller，后续在各自进程内初始化 DexPilot。

阻塞的可视化、复制或服务操作应通过独立执行单元处理，不能占用主调度循环。
native 资源在所属进程内初始化，不在主进程初始化后再传给子进程。

## 六、实施路线

已确认按以下主线推进，每个阶段保留可运行入口，并沿用同一套目标契约和运行入口，
不先建立多个独立 demo 再重新拼接。

```text
完整机器人可视化
    → PICO 身体与手柄手势
    → PICO 骨骼手
    → PN 身体
    → PN 骨骼手
```

基础框架随功能逐步完善，不单独进行一轮大规模抽象：第一阶段建立目标契约、最小
session 和 observer；第二阶段已补齐采集、调度及左右手进程隔离；第三阶段在已有独立
手部进程中接入 DexPilot，不重新设计并发边界。

### 阶段一：带灵巧手的全身可视化

开发实现已落地到 `src/rp_teleop/`，使用项目自带的 28 自由度 RP1 URDF 和 rphand
左右手模型。正式入口是 `python -m rp_teleop --config configs/teleop/preview.yaml`，
安装后也可以使用 `rp-teleop --config ...`。
带姿态调节面板的开发入口位于 `scripts/preview.py`，精简测试位于 `tests/`。
启动方式、检查步骤及已知限制见 [第一阶段开发说明](DEVELOPMENT.md)。

当前实现采用不可变目标快照、独立观察线程和单槽 latest 显示缓冲，使用 yourdfpy
完成 FK、Viser 完成显示。开发姿态面板在脚本中生成快照，不进入 observer 算法路径。
手部安装参数尚未实机标定，后续继续调整；不代表后续采集、发布或录制阶段已实现。

先打通目标端，显示完整 RP1 身体和左右灵巧手，不要求一次完成所有人体输入显示。

- 确认身体和双手模型的装配关系，检查重复手模型、腕部偏移和比例问题。
- 定义身体、左手、右手目标结构，建立最小 `TeleopSession`。
- 实现 `ViserObserver`，通过运行状态和目标快照更新模型。
- 用测试夹具或开发验证脚本检查站立、张手、握手和逐关节姿态。
- 测试姿态不作为产品 mock source；Viser 不直接调用 GMR 或 DexPilot。

验收重点：完整模型显示正确，关节顺序、旋转方向和手部映射可逐项检查。
身体更新时双手随腕部移动，单独更新手指时不改变腕部位姿。

#### 手部资源来源与检查结果

项目内统一使用 `rphand` 命名；厂家型号 DH116S 仅用于来源追溯。
手部模型、手册和联动资料优先从以下本机目录查找：

```text
/home/wsy/data/cwl/code/DH116S灵巧手/DH116S手册整理/
```

资源索引为该目录下的 `10_灵巧驱控 URDF & MJCF 下载页.md`；型号说明和
被动角/驱动角资料入口为 `01_灵巧驱控 & DH116S系列灵巧手用户手册.md`。
目录同时包含 DH116、DH116 V2.0 等资源，应选择 DH116S，不能仅按附件日期选择新版。

已检查的 DH116S 模型目录如下，相对于上述手册目录：

```text
附件/DH116S_URDF_MJCF_Files_2026_4_9/DH116S_URDF_MJCF_Files_2026_4_9/
├── DH116S-L000-A1/
│   ├── urdf/DH116S-L000-A1.urdf
│   ├── mjcf/DH116S-L000-A1.xml
│   └── meshes/                 左手掌和各指节 STL
└── DH116S-R000-A1/
    ├── urdf/DH116S-R000-A1.urdf
    ├── mjcf/DH116S-R000-A1.xml
    └── meshes/                 右手掌和各指节 STL
```

2026-10-20 静态检查结果：

- 左右手各有 17 个 link、17 个 visual，所有 visual 引用的 STL 均存在。
- 每只手有 6 个主动关节、5 个 mimic 从动关节和 5 个固定关节。
- 六个主动关节为 `finger11`、`finger12`、`finger21`、`finger31`、
  `finger41`、`finger51`，与当前手部求解配置一致。
- 与旧仓库 `dexhand/assets/rp_hand/` 对应左右手 URDF 比较，同名关节的
  origin、axis、limit、mimic、parent 和 child 属性一致。
- 厂家 URDF 包含仓库当前运动学模型缺少的 visual 和 mesh；左右手 MJCF 也已提供。

结论：这些资源可满足第一阶段手部模型接入的基础需求，无需重新制作手部外观模型。
资源盘点时只做了 XML 与文件完整性检查；随后第一阶段开发已完成渲染和动态姿态
检查，以及基于初值的 RP1 虚拟装配，准确的实机安装变换仍待标定。

实现时还需完成以下核对与适配：

1. 解析项目 URDF 的 `package://rphand_left/...` 和
   `package://rphand_right/...` mesh 路径，避免依赖已安装的 ROS description 包。
2. 确定 RP1 左右腕部到手模型 `base_link` 的安装位置与旋转，写入资源配置。
   此次检查尚未确认 RP1 专用安装变换，不能假定零偏移或只按左右镜像安装。
3. 统一显示所用的从动关节规则：当前 URDF 使用线性 mimic，所检查的左手 MJCF
   使用二次多项式 equality 联动，二者不能直接视为数值等价。
   第一阶段可按现有 URDF mimic 验证运动链，后续结合被动与主动关系资料确认。
4. 核对手册角度范围与模型限位：手册列出的主动关节范围与当前 URDF 限位存在差异，
   可视化模型限位不能直接作为未经确认的硬件控制范围。
5. 验证六路命令到模型关节角度的映射、左右方向、缩放及张手/握拳等固定姿态。

后续接入时将选定模型和来源信息整理到项目 `assets/`，通过配置引用。
上述绝对路径是开发资源查找位置，不应写死为核心包的运行依赖。
第一阶段开发已将上述左右手 URDF 和 mesh 复制到 `assets/hands/rphand/`，
URDF 文件名、robot 名称和 mesh 包引用统一为 `rphand_left` / `rphand_right`，
并记录来源；冻结的 `dexhand/` 未修改。

### 阶段二：PICO 身体与手柄控制灵巧手

具体配置基线、已确认的掉线恢复规则，以及已实现的五进程与通信方案见
[第二阶段设计讨论](STAGE2.md)。本文下方未决语义以该文已确认事项为准。

本阶段的 PICO controller 模式指身体跟踪结合 trigger/grip 手势映射，
不涉及手部骨骼驱动 DexPilot。

```text
PICO 身体 → GMR → 身体目标
PICO trigger/grip → 预设映射 → 左右手目标
                         ↓
                   全身可视化
```

- 接入 PICO 采集、三路 latest buffer、处理器和目标选择。
- 接入键盘 `A/X/E/Esc` 的统一事件和状态语义。
- 尚未接入 ROS 输出时，`E` 仅显示发布许可状态，不影响预览。
- 接入 PICO 按键控制事件，与 trigger/grip 连续手势数据分开处理。
- 验证身体和双手输入的新鲜度及单路失效行为。

验收重点：形成持续运行、可切换模式、可观察全身动作的第一个完整闭环，
作为后续接入新输入路径的对照版本。

本阶段同时验证 ROS 消息兼容性，包括身体关节布局、手部六路输出和现有消息格式。
真实机器人联调可以后置，避免全部输入接完后才发现目标契约与现有驱动不兼容。

### 阶段三：PICO 手部骨骼

保留已跑通的身体路径，增加骨骼驱动手部的计算路径：

```text
PICO 手部骨骼 → 坐标适配 → DexPilot → 六路手部目标
```

- 沿用第二阶段左右手独立进程，分别初始化 DexPilot；一路变慢或跟踪丢失不能拖住另一只手和身体。
- 先通过启动配置选择 `controller` 或 `skeleton`，运行中切换和过渡后续细化。
- 用固定手势验证左右手方向、关节映射、限位和输出稳定性。
- 预览展示最终六路命令对应的姿态，避免只显示求解器内部更丰富的关节姿态，
  导致可视化结果与实际命令表达能力不一致。

验收重点：骨骼输入、求解、命令映射和可视化整条链路正确，且左右手计算相互隔离。

### 阶段四：PN 动捕身体（已实现）

替换输入源，复用身体计算和目标显示路径。

#### 动捕接入实现

目标：PICO 与动捕输入均可显示 `Human input` 和最终机器人身体、双手；
沿用采集、处理器、候选、运行策略、最终目标、显示的主链路，无需另建可视化。
PN source 使用独立 21 节点拓扑、原生轴/厘米转换和局部 FK；GMR 通过独立 PN 标定 JSON
注册 source，不复用 PICO 的 xrobot IK JSON。人体连线、根节点和父子关系由 `PreparedBody`
携带，实时显示不依赖 GMR 是否已经 ready。

- 输入共用序号、时间、有效性和跟踪代次；不同设备可保留明确区分的 payload。
  动捕若提供局部骨骼，先经人体 FK 得到节点位姿；若已提供全局位姿则无需重复 FK。
  验证单位、坐标轴、四元数顺序、中性姿态及骨骼局部轴，不能仅改节点名套用 PICO IK 参数。
- 人体显示契约提供节点位置、连接关系、根节点和坐标约定，移除渲染层固定的 PICO 拓扑。
  人体解析与高度校准现已集中到 HumanPreprocessor；动捕适配沿用这个边界。
  保留 GMR 未就绪时显示新鲜人体输入的能力，以及诊断数据与求解输入的帧关联。
- GMR 与手部适配仍输出 `BodyTarget` / `HandTarget`，复用 A/X/E、独立超时、
  恢复确认、空间对齐、过渡和机器人显示。输入源与处理器由启动配置选择。
- 身体接入阶段双手模型随腕部运动，手指保持复原姿态；手指跟随需另接手部数据和处理器。
  优先验收不依赖 GMR 的人体骨架显示，再验证重定向、最终目标及重连/标定后的代次隔离。

- 建立 PN SDK 唯一 owner，完成身体输入适配、N/F/C/R 串行命令、代次切换和重连失效。
- 接入 PN 自己的标准 T pose、根位移比例、绑定旋转、目标帧和 RP1 约束配置。
- PN source 同时保留身体和双手原始数据分流；`pnlink.yaml` 已启用双手路径。
- ROS 默认关闭，设备验收先观察人体和最终目标显示。

验收重点：动捕身体能稳定驱动可视化，标定与重连不会接受上一代次的旧目标；
后续接入 PN 手部无需重做 SDK 生命周期。

### 阶段五：PN 动捕灵巧手（已实现）

新增 PN 专属适配，复用已有手部计算与运行框架：

```text
PN 局部骨骼 → FK / 指尖提取 → 已有 DexPilot → 已有手部映射
```

- 复用第三阶段验证的求解器封装、左右手 worker、目标结构和可视化。
- PN 局部 20 关节由 owner 分流，按实际父子关系做 FK，优先使用末端关节，缺失时按配置
  指长补全，再按左右 RPHand basis 输出腕部局部六点。
- 用张手、握拳、捏合等固定手势对照 PICO 路径，检查坐标、FK 和模型参数差异。
- 不要求两种设备逐帧数值相同，但需要确认最终手势语义和映射一致。

验收重点：PN 身体和左右灵巧手共同运行，三路独立检查有效性和新鲜度，
一路异常不会拖停其他有效通道。

### 后续集成

真实机器人联调、RP1 录制、DJ-06 和更完整的状态面板在上述基础上继续接入。
前几个阶段不实现的功能仍属于整体需求，阶段性可视化完成不代表整个重构完成。

## 七、随阶段细化的运行语义

各阶段实现前先明确相关场景行为，再确定契约字段与约束，并通过
`tests/fakes` 验证需要的运行语义，不必在可视化之前一次实现所有运行能力。

重点场景包括启动无输入、A/X/E 切换、单路过期、PN 重新标定、worker 崩溃、
录制超时和录制中退出。session 生命周期需要覆盖 ready 确认、启动失败回收、
正常停止和异常退出；三路独立处理、事件顺序和目标过期行为应随接入逐步验证。

stand 不依赖跟踪在线、每路过期后候选先恢复而最终目标等待 A、A/X 空间对齐和时间过渡
已经明确，见需求第五节及本文目标选择章节。仍待设备联调确认的是停止发布后机器人端
对最后一条命令的处理，以及基于实际反馈的重接策略。
退出时应先禁止发布，再停止采集与计算，最后关闭输出资源；录制中的退出策略需单独明确。

本文只确定大体结构，不要求预先创建空框架，也不引入通用插件系统或通用调度框架。
