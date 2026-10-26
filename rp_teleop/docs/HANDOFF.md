# 阶段交接与当前实现

更新日期：2026-10-26。第一至第五阶段的软件路径已落地；真实穿戴动作、方向、传感器
状态和机器人联调仍待用户验收。
本文路径除明确说明外，均相对于新项目 `rp_teleop/`。

## PN-Link 阶段更新（2026-10-26）

第四、第五阶段已在新项目内完成，旧 `roboparty_pnlink` 仅作为协议和算法参考，未被运行时导入：

- `sources/pnlink.py` 是唯一 PN SDK/source owner，统一轮询身体与左右手；N/F/C/R 命令在该 owner
  内串行执行。命令开始、重连和外部 generation 变化会使三路历史失效，恢复后仍需新的 A。
- PN 身体保持 21 节点和自己的父子拓扑，在采集侧完成原生轴/厘米转换、人体预处理和显示；
  `processors/pn_body.py` 使用项目内 PN 标准 T pose、根位移比例、绑定旋转、目标帧和约束配置，
  再由 PN 专属 GMR source 计算 RP1 目标。
- PN 双手保留实际局部关节，不伪装成 PICO 26 点；FK/指尖提取输出 wrist、thumb、index、
  middle、ring、pinky 六点，复用现有 DexPilot 和 counts 映射，左右通道独立。
- `configs/teleop/pnlink.yaml` 和 `scripts/run_pnlink.sh` 是新项目自己的启动入口；ROS 默认关闭。
  `configs/teleop/pn_demo.yaml` 用于无设备端到端验证。

已完成的本机验证：`52 passed, 2 skipped`；PN SDK 原生库加载、UDP 8002 预检、N/F 采集、
PN 21 身体帧、左右各 20 局部手关节、六点 FK、三路 live、GMR 候选和安全退出均已验证。
没有执行 C 标定。用户穿戴后仍需检查服装尺寸、标准姿态标定、手势方向、传感器灯和机器人端行为。

## 第二阶段更新（2026-10-21）

本轮进一步确认并实现的重要架构定义，优先于下方历史交接：

- 画面只有一个机器人、人体骨架和来自同一 qpos 的 robot FK 点，不再有第二个半透明候选机器人。
  A + E 关闭时即可观察最终重定向目标，E 只控制外部发布。缩放点为可选诊断层，默认关闭。
- 掉线恢复时人体自动显示、内部候选恢复计算，唯一机器人对应目标保持，必须新的 A 才平滑继续。
- X 原地恢复站姿，保留最终目标 XY/yaw；进入 A 或受影响身体重新 A 时重新对齐，
  正常跟随中重复 A 不重置锚点，健康通道不受其他通道恢复影响。
- TargetSnapshot 的主字段只承载最终目标；preview 仅有 human/scaled/robot_fk 点集，已移除
  body/left/right。robot_fk 在身体进程内由同一次 GMR qpos 做 MuJoCo FK；ROS 禁止发送 preview。
  三路内部 TargetCandidate 邮箱和五进程架构不变。
- pico 默认 centered：机器人与人体各自减去当前 root/pelvis XY 后原地并排，保留 Z 与
  yaw/roll/pitch。world 可检查实际目标位移；显示模式/间距不得写回目标或 ROS。
- 启动时有新鲜 GMR 候选则人体复用同一条候选到最终目标的 XY/yaw 基准；身体有效 A
  重新接入时，以对应候选源帧同步建立基准，不逐帧锁朝向。没有候选时才使用人体自身参考。
  X/E 不冻结人体。高度沿用 bootstrap 后固定地面，显示和 GMR 共用预处理校准结果，显示不等待 GMR。
  新代次会重新校准，空中重连/启动仍可能误定地面；原地显示不等于修复跟踪漂移。
- 公共语义见 REQUIREMENTS.md 第五节，实现职责见 ARCHITECTURE.md 的“处理器、目标选择与输出”。
  后续 DexPilot/PN 开发不得把状态机移进算法，或恢复成“数据一恢复主机器人自动跟随”。

用户反馈 PICO 左 X/右 A 看起来没有响应。本轮已增加独立 SDK getter 按键读取、
数值 0/1 支持和身体异常数据隔离；同一按键只有一个边沿来源，避免 E 重复切换。
接收/处理/状态变化日志已默认启用，按下/松开诊断由 logging.control_debug 控制。
首次观察已按住的键仍需松开再按。现场根因与实机修复效果尚待设备日志确认。
左右手现已统一为独立进程，支持公共 controller 参数及 left/right 覆盖；调度频率、
租约、队列容量、轮询与关闭期限已配置化。详情与排查步骤见 [STAGE2.md](STAGE2.md)。

下方第一阶段清单保留为历史交接。第二阶段现已实现：

- 主进程、XRobot 单采集进程、独立 GMR 进程、左/右手独立进程，共五个应用进程。
- 三路输入/候选最新邮箱、独立按键事件通道、单写者 RuntimePolicy 与时间过渡。
- A/X/E/Esc；失效通道恢复后，必须重新 A 才能恢复最终目标与外部跟随发布。
- 默认 callback 采集；迁入 run_local.sh 默认的 GMR MJCF/IK 配置和旧 controller 预设。
- Viser 目标/状态显示、可选 ROS 35 项身体和双手六项输出；默认 ROS 关闭。
- 原 preview.yaml 仍可在不安装 SDK/GMR/ROS 时独立启动。

人体解析、空间对齐和地面校准已集中到主进程 HumanPreprocessor；显示和 GMR 共用
PreparedBody，实时人体不等待求解，RuntimePolicy 不再维护备用人体校准器。

实现、安装、检查结果与限制详见 [STAGE2.md](STAGE2.md)。当前 25 项测试通过，
包含真实 GMR 数值求解、跨进程慢通道与异常退出；ROS 隔离消息检查通过，真实 SDK
无输入启动与退出通过，桌面/手机浏览器检查通过。尚无真实 PICO 动作与真机联调验收。
当前 SDK 缺少每侧 controller 更新元数据，完全静止输入可能被保守判过期；不得把
本次软件验证表述为设备新鲜度已经可靠标定。新 SDK 的每侧时间戳入口已预留。

## 先读这些文件

1. 本文：当前落地状态、限制及下一步。
2. [DEVELOPMENT.md](DEVELOPMENT.md)：安装、预览、模型装配与检查。
3. [ARCHITECTURE.md](ARCHITECTURE.md)：架构边界、五阶段路线；大量目录仍是规划。
4. [REQUIREMENTS.md](REQUIREMENTS.md)：完整控制、发布、失效和录制语义。

## 项目边界与约定

- 完整新项目在旧仓库的 `rp_teleop/` 内，可整体迁出。运行时代码采用 `src/rp_teleop/`。
- Python 当前使用 **3.10.16**，`.python-version` 选择 `3.10`；不是 3.12 环境。
- 独立 `pyproject.toml`、`uv.lock`、`.venv`；`[tool.uv]` 阻止继承外层旧项目的依赖配置。
- 外层和新项目各保留一份 `.gitignore`，开发期间由外层 Git 管理，无嵌套 `.git/`。
- 新项目中的代码、配置、资源、脚本、测试和文档均留在此目录内。
- 不导入父仓库 `unified_teleop` 或 `dexhand`，不使用 `sys.path` 补丁或资源符号链接。
- 旧 `unified_teleop/`、`dexhand/` 暂时冻结；可阅读其协议、算法及配置实现作为参考。
- 手部项目名称统一为 `rphand`。DH116S 仅在厂家资料路径、来源记录及 CSV 零件编号中保留。
- 用户希望测试精简且关注关键行为，不要求为每个小函数单独增加测试文件。

## 第一阶段历史交接

以下清单与待实现项描述第一阶段结束时的状态；当前实现以上方第二阶段更新为准。

```text
src/rp_teleop/
  __main__.py                 正式只读预览 CLI
  config.py                   YAML 校验、相对资源路径解析
  contracts/targets.py        不可变身体、左右手及完整目标快照
  runtime/session.py          TeleopSession 创建、运行、停止和资源回收
  visualization/model.py      URDF mesh 映射、手部局部 FK、腕部挂接
  visualization/observer.py   单槽最新快照、独立观察线程、错误传播
  visualization/viser.py      Viser 场景和相机、模型/坐标轴可见性
scripts/preview.py            开发姿态生成与检查面板
tests/test_preview.py         3 项关键行为测试
configs/teleop/preview.yaml   预览配置
configs/robots/rp1.yaml       28 自由度身体、站立姿态、双手挂接
configs/hands/rphand.yaml     六路顺序、显示范围、open/grasp/pinch
assets/robots/                自带 RP1 URDF 和 mesh、来源记录
assets/hands/rphand/          自带左右手 URDF 和 mesh、来源记录
```

当前能显示 RP1 身体与双手，支持逐关节调节、双手六路调节、预设、动画、根位姿和近景。
开发脚本产生完整目标快照，observer 只消费目标；开发面板不作为产品控制或 mock source。
正式 API 为 `TeleopSession.from_config(...).run()`，不在 session 中实现算法。

尚未实现：设备采集、SourceFrame/ControlEvent/TargetCandidate 完整契约、RuntimePolicy、
三路输入缓冲、计算 worker、GMR/DexPilot、ROS 发布、PN SDK、RP1 录制。
现有 latest buffer 仅用于可视化，不能视作采集与三路处理框架已经完成。

## 已确认的双手装配修正

用户提供两张实机照片，确认原显示的手部装配方向存在问题。已核对：

- 模型左右身份及 wrist parent 对应正确，无需互换左右 URDF。
- 原先两只手绕纵轴反转了 180 度，出现拇指朝后、掌心朝外。
- 修正后站立时拇指朝前、掌心向内、四指向下，与照片一致。
- 两侧 RPY 均为 `[pi, -pi/2, 0]`，等价于 `Ry(pi/2) @ Rz(pi)`。
- 左侧 xyz 为 `[0.073, -0.02786, 0]` 米，右侧为 `[0.073, 0.02786, 0]` 米。
  平移对齐腕部 mesh 的末端安装面中心，纠正此前约 4.86 mm 横向中心偏差。
- 测试已覆盖手指方向、向内弯曲、安装面居中、腕部跟随及单手更新隔离。

这些是照片方向和模型几何对齐结果，尚不是实机尺寸标定。不要将旧初值覆盖回来。
显示 counts 到 URDF 限位采用线性映射和 URDF mimic；并未标定真实硬件角度范围。
厂家 MJCF 的二次联动与 URDF 线性 mimic 差异留待后续核对。
第二阶段 controller 映射应读取已有控制实现，不能把当前可视化预设直接当成标定参数。

## 启动与验证

在新项目根目录执行：

```bash
uv sync --locked
uv run --locked python -I -m pytest -q
uv run --locked python scripts/preview.py --host 0.0.0.0 --port 8081
# 正式只读入口：
uv run --locked rp-teleop --config configs/teleop/preview.yaml
```

测试使用 `python -I`，因为本机终端的 `PYTHONPATH` 会注入 ROS pytest 插件，导致普通
pytest 在独立环境报缺少 lark 等错误。不要为此引入无关依赖或修改业务代码中的路径。
第二阶段接入 ROS 后应单独明确 ROS 环境准备，不可机械地对 ROS 入口使用 `-I`。

已验证：

- 当前 3 项测试通过，含修正后的手部装配回归检查。
- 桌面 1440x1000、手机 390x844 预览非空；手部近景、握拳和动画正常，无页面 JS 错误。
- 真实浏览器已对照实机照片检查左右手装配方向与连接处。
- 项目复制到旧仓库外后，`uv sync --locked` 和 3 项测试通过；脚本与 CLI
  从其他工作目录启动、HTTP 响应及 SIGTERM 退出均通过。
- 已验证源码包和 wheel 构建。wheel 只包含 Python 包；源码包包含配置、资源及脚本。
  全部运行资源应随项目一起部署，不依赖本机厂家资源目录。

当前原工作目录的预览地址为 http://127.0.0.1:8081/，日志位于
`/tmp/rp-teleop-preview.log`。这是当前机器上的临时运行状态，不是项目配置约定。
新任务请用其他空闲端口，避免关闭已有预览；如果要重启，先核实进程命令行和工作目录。
临时浏览器检查脚本及截图位于 `/tmp`，不是项目运行或测试依赖。

## 第二阶段目标

2026-10-20 的“掉线恢复后预览自动恢复”已于 2026-10-21 明确为：人体先显示、内部候选
继续计算；唯一机器人的最终目标保持，重新 A 后继续。第二个候选机器人已移除。
GMR 配置以旧 `scripts/rp1_deploy/run_local.sh` 使用的
部署配置为参考。当前默认参数、已实现五进程与输出边界见 [STAGE2.md](STAGE2.md)。

接入 **PICO 身体 + 手柄控制灵巧手**，形成实时全身预览闭环：

```text
PICO 身体 -> GMR -> 身体候选目标
PICO trigger/grip -> controller 映射 -> 左/右手候选目标
                                  -> runtime 选择 -> Viser 目标快照
键盘/PICO 按键 -> ControlEvent -> RuntimePolicy
```

PN 身体、PN 手部属于第四、第五阶段；第三阶段的 PICO 骨骼手实现状态见本文上方更新。
ROS 消息兼容性在第二阶段核对，实机指令联调可后置。RP1 录制和 DJ-06 后续接入。

建议实施顺序：

1. 阅读旧 PICO 接收、GMR、手柄映射、ROS 消息布局及其配置，记录实际消息类型、
   关节顺序、坐标系、单位、时间戳和断连行为。查证依赖可用性，避免凭文档猜协议。
2. 定义最小 SourceFrame、ControlEvent、TargetCandidate 和 RuntimePolicy；
   将有效性、单调时间戳、新鲜度、序号/代次与三路独立状态明确下来。
3. 接入 PICO source 与独立控制事件通道，再接入身体 GMR、左右手 controller processor。
   不在算法类中写死进程模型；慢算法不能阻塞设备采集或控制事件消费。
4. runtime 实现 A/X/E/Esc、目标选择和退出，Viser 继续观察最终目标；
   保持第一阶段独立预览可以启动，不因设备或 ROS 缺失失去模型检查能力。
5. 检查现有 ROS 消息兼容性，并以必要的测试及设备验证收口；准确说明未实测环节。

阅读线索（位于外层旧仓库，只供参考）：

- `unified_teleop/runtime/pico_publisher.py`
- `unified_teleop/processors/pico_motion.py`
- `unified_teleop/processors/gmr.py`
- `unified_teleop/pico_topics_names.py`
- `unified_teleop/sinks/ros2.py`
- 旧 `dexhand/` 中的 controller 模式与六路映射。

第三阶段已完成 PICO 骨骼手软件路径：PICO 原始 26 点先调整掌心/手腕顺序并转换坐标，
在采集层生成腕部局部坐标下的六点（米），进入项目内唯一的 DexPilot 核心。
左右手各自初始化 solver，求解关节角后通过独立硬件映射输出六路 counts。
指尖坐标系与 `nyt/hand_demo` 对齐，代次变化、失效、过期和异常会重置求解历史。
后续 Noitom FK 直接输出同一六点契约，复用求解器与映射；详见 [手部接口](HANDS.md)。使用
`configs/teleop/pico_skeleton.yaml` 和 `dexpilot` extra；controller 模式仍由
`configs/teleop/pico.yaml` 提供。固定手势与真实设备方向、安装变换和硬件限位仍待现场
验收，不能把合成姿态测试当作实机标定。

第三方算法接入需在新项目内声明独立依赖，或显式整理带来源/许可证的依赖源码；
不能直接运行时导入旧项目。GMR 的模型与标定文件也必须位于新项目资源中。

## 第二阶段运行约束与验收

- 默认 X/stand、E 关闭；A/X 选择跟随/复原，E 只影响外部发布许可，不停止采集与预览。
- source 只组装统一输入；processor 只算候选目标；RuntimePolicy 唯一修改运行状态。
- 三路数据使用各自有界 latest-frame buffer，允许覆盖中间帧；控制使用独立事件队列，
  不得因数据拥堵丢失 A/X/E/Esc 等命令，连续 trigger/grip 数据不能混入离散事件队列。
- 身体、左右手分别判断有效性与过期，禁止继续发布过期跟随目标。
- 单路掉线、变慢或失败不阻塞其他有效通道；退出先禁止发布，再停止采集与计算。
- 未接入 ROS 输出时，E 只是发布许可状态。不能把 UI 上 E 开启称作已经发出机器人指令。
- 不增加 ZMQ、产品 mock、本地录制、replay；测试 fake 可以用于验证运行语义。
- 必须覆盖启动无输入、模式切换、单路过期、控制事件不丢及异常退出等关键行为。
- stand 独立于跟踪在线、每路恢复锁存及 A/X 空间对齐已明确，按需求文档第五节和
  STAGE2.md 实现，不再沿用第一阶段留下的未定语义。

交接提交应只包含 `rp_teleop/`，旧项目运行代码保持冻结。后续提交以实际验证结果为准。
