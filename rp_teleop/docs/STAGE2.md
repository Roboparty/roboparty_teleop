# 第二阶段实现与运行

更新日期：2026-10-21。五进程方案已落地，左右手分别使用独立进程。
软件验证已完成；真实 PICO 连续动作、手柄失联判定与机器人动作仍需设备验收。

第四、第五阶段的 PN-Link 入口已在同一运行时落地，详见 `README.md`、`HANDOFF.md` 和
`HANDS.md`。PN 使用 `configs/teleop/pnlink.yaml`，ROS 默认关闭；不要把下文的 PICO
设备限制或历史数量当作 PN 已验收结论。

## 按键问题与修复状态（2026-10-21）

用户设备反馈：PICO 左 X、右 A 按下后看起来没有反应。作为已知问题跟踪，
已完成以下软件修正，但现场根因尚未由设备日志确认，真实手柄验收仍待完成。
此前 fake 事件测试与终端键盘验证不能代替真实手柄验收。
排查需区分 SDK 是否收到按键变化、是否提取到边沿并入队、runtime 是否消费事件、
模式是否改变，以及目标是否因无有效输入或恢复锁存而不能跟随。不能直接归因于
输入过期，也不能仅凭画面不动判断事件没有收到。

按键现在优先通过 SDK 的 `get_A_button` / `get_X_button` 等接口独立读取，
不依赖身体 callback 到达。缺少某个 getter 时，该键才由 callback 提取；同一个键
只保留一个边沿来源，防止旧 callback 快照与新 getter 状态交错导致 E 重复切换。
按键接受布尔及数值 0/1，callback 在校验身体/模拟输入前先处理离散控制，
身体缺失或格式错误不会阻断同一快照中的按键。这里的“独立读取”是在采集进程循环中
执行，不是新增按键进程。SDK 调用若阻塞，仍会影响这一循环。

SDK 初始化后先读取按键基线。首次观察已经按住的键不触发动作，终端提示
`held at startup; release then press`；请松开后重新按下。两次读取之间完成的短按
仍取决于 SDK 是否保留状态，当前不能保证捕获全部短脉冲。

终端事件日志已实现：默认打印离散控制事件的来源、动作、序号、处理结果、
模式/E 前后状态，以及各通道解锁结果或阻断原因；被去重/拒绝的事件应说明原因。
设置 `logging.control_debug: true` 可增加采集端按下/松开日志。
只在事件或健康状态变化时打印，避免每帧刷屏。日志示例：

```text
[control-received] source=pico seq=1 key=right_primary action=A
[control] source=pico seq=1 action=A result=applied mode=stand E=False -> mode=follow E=False; body=no-fresh-target left=armed right=armed
[state] left: live; E off
```

`control-received` 表示边沿已入队，`control` 表示主进程已处理；`applied` 不代表真机
已经执行。无接收日志时检查 getter 状态、初始按住提示和 SDK；有接收无处理时检查
主调度/退出；已处理但不动时结合模式、新鲜度、过渡、E、ROS 开关和恢复限制判断。
STOP 会立即置共享停止标志，可以跳过普通事件消费；接收日志与
`action=STOP result=publication-revoked` 记录这一退出路径。

并发结构重新讨论：用户提出现在就将左右手统一为独立进程，而不等 DexPilot 阶段。
已采用主进程、唯一采集进程、身体进程、左手进程、右手进程，共五个应用进程；
controller 与后续 DexPilot 仅替换手部 processor，保持 worker 生命周期和输入/候选邮箱一致。
这会增加少量进程启动和通信开销，但省去第三阶段再迁移线程通信和故障回收的工作。
四个子进程启动/就绪及 PID 会打印在终端；单手进程失败不会阻塞另一只手。
第三阶段已沿用这组进程边界接入 DexPilot：`hand_mode: controller` 保留原有
trigger/grip 映射，`hand_mode: skeleton` 在采集层将 PICO 每侧 26 个 `xyz+xyzw` 姿态
转换为统一的手腕与五指尖六点，再交给对应手进程，输出同一组六路 counts。
可直接使用 `configs/teleop/pico_skeleton.yaml`；需要
`uv sync --locked --extra gmr --extra dexpilot`。两侧 solver 在各自进程内初始化，一侧
求解失败只会锁存该侧，身体和另一侧继续运行。

## 配置管理

参数管理现状：启动组合、按键映射、输入超时、过渡时长、显示和 ROS 配置在
`configs/teleop/pico.yaml`；身体资源、站姿、双手安装在 `configs/robots/rp1.yaml`；
GMR 参数在 `configs/processors/gmr.yaml`，IK 映射/权重在其引用的 `assets/gmr/*.json`；
手模型与显示映射在 `configs/hands/rphand.yaml`；controller 预设、deadzone 和 scale
在 `configs/hands/controller.yaml`。左右手继承公共值，并支持 `left` / `right` 单独覆盖：

```yaml
# 保留文件顶部公共 open/grasp/pinch/deadzone/scale，仅覆盖有差异的字段。
left:
  scale: 0.8
  deadzone: 0.06
right:
  scale: 1.0
```

这些是配置写法示例，不是实机标定结果；当前默认仍为双方 scale=1、deadzone=0.05。
六路 counts 的 0~10000 范围、RP1 28 关节 ROS 顺序、SDK 坐标变换在代码中作为协议约定。
主要运行参数已配置化，配置在启动时加载，修改后需重启：

| `configs/teleop/pico.yaml` 参数 | 默认值 | 作用 |
| --- | --- | --- |
| source.rate_hz / control_hz | 50 / 100 | polling 数据频率 / 按键循环频率；实际循环取两者较大值，受 SDK 耗时影响 |
| runtime.tick_hz | 50 | 主调度频率 |
| runtime.output_lease_ms | 100 | 输出决策租约，必须大于一个主调度周期，最大 1000 ms |
| runtime.event_queue_capacity | 256 | 各控制事件队列容量，溢出时停止并报错 |
| runtime.worker_poll_ms | 2 | 计算进程等待新输入的检查间隔 |
| runtime.startup_timeout_s | 60 | worker 启动期限 |
| runtime.shutdown_timeout_s / terminate_timeout_s | 2 / 1 | 各 worker 优雅关闭 / 强制回收等待期限 |
| logging.control_debug | false | 是否打印按键基线及按下/松开变化 |
| runtime.stand_preserve_xy_yaw | true | X 在最后选定身体目标的 XY/yaw 处站立 |
| runtime.follow_align_xy_yaw | true | 进入 A 或身体恢复 A 时，对齐候选到保持目标的 XY/yaw |
| visualization.layers | human: true, scaled: false, robot_fk: true | 人体骨架、可选 GMR 缩放点和同 qpos 机器人 FK 点 |
| visualization.display_mode | centered | centered 原地并排 / world 实际坐标；独立 preview 默认 world |
| visualization.comparison_spacing_m | 1.3 | centered 下机器人在原点、人体放在 +Y；0 表示叠加；world 不加间距 |

身体和左右手各自的 timeout_ms、transition_ms，ROS 的启用/频率/topic，显示配置仍由
同一启动 YAML 引用管理。GMR 参数没有移回代码，仍参考旧 run_local.sh 使用的部署配置。

## 启动与验证

在新项目根目录执行：

```bash
uv sync --locked --extra gmr
# directory 内需包含与当前 Python ABI 匹配的 xrobotoolkit_sdk*.so 和 lib*.so。
uv run --locked --extra gmr python -I scripts/install_xrobot.py /path/to/sdk/directory
uv run --locked --extra gmr python -I -m rp_teleop --config configs/teleop/pico.yaml
uv run --locked --extra gmr python -I -m pytest -q
```

本机已从 `/home/wsy/anaconda3/envs/gmr/lib/python3.10/site-packages/xrobotoolkit_sdk-1.0.2-py3.10-linux-x86_64.egg`
安装二进制到新项目虚拟环境；不是运行时路径依赖，也没有向 sys.path 注入旧环境。
迁出后需为新环境重新安装匹配平台的 SDK。依赖上游提供的 PC Service 和 PICO 连接配置。

默认端口 8082，ROS 关闭。终端 A/X/E/Esc；PICO 右 A 跟随、左 X 复原，
其他离散映射可在 source.buttons 配置。默认 callback，缺少 callback API 时明确报错；
旧 SDK 可显式配置 polling，轮询间隔内的短按无法保证被 SDK 观察到。
更新代码后必须停止旧 session 并重新启动，已运行的 Python 进程不会自动加载修正。
前台运行可以直接观察终端事件日志；避免同时启动多个 PICO session 争用设备采集。

ROS 启用需要先准备系统环境，并在配置中设 `ros.enabled: true`：

```bash
source /opt/ros/humble/setup.bash
# ROS 入口不能使用 -I，否则系统 rclpy 路径会被隔离。
uv run --locked --extra gmr rp-teleop --config configs/teleop/pico.yaml
# 只验证消息格式与停止发布，脚本强制 localhost、domain 167 和随机测试 topic：
.venv/bin/python scripts/check_ros.py
```

正式 ROS 连接的 domain、RMW 和 DDS 配置由部署环境提供。E 只控制运行时许可，
不能在 ros.enabled=false 时凭空启用输出。无 TTY 时键盘输入可能不可用，仍可通过
PICO 按键或 SIGTERM 退出。默认只显示一个最终机器人、人体骨架和机器人 FK 点；GMR 缩放点可选且默认关闭。
Live layers 可切换人体/缩放点/FK 点、Coordinates 和 Spacing (m)；Body/Left hand/Right hand
仍控制唯一机器人显示。诊断输入过期即隐藏，机器人保持，不用旧骨架冒充实时输入。

当前关键验证：25 项 pytest（含统一人体预处理、显示坐标隔离、固定地面与恢复测试），覆盖独立 getter 的 A/X、E 防重、
异常身体数据下的按键、左右独立配置、五进程隔离和日志检查；真实 GMR 模型加载和数值求解、
隔离 ROS 身体/双手消息接收和租约过期停发；真实 SDK/GMR 无输入启动与 SIGTERM 退出。
本轮五进程真实 SDK/GMR 启动、终端 A/X/E 接收和处理日志、Esc 退出回收已通过，
预览 HTTP 返回 200；没有真实 PICO 跟踪输入，未验证手柄物理按键。
桌面 1440x1000、手机 390x844 已检查非空画布、无水平溢出和无页面 JS 错误。
单机器人显示使用测试快照检查骨架、可选缩放点、图层开关、坐标切换及最终目标保持；
最终版本 Playwright 检查得到桌面 4951、手机 2907 种画布颜色，连续截图分别有
42660、3539 个像素变化，无页面 JS 错误或水平溢出；截图已人工检查两对象完整可见。
该验收不代表真实 PICO 骨架、跟踪断连重连或真机运动已经现场验收。
ROS 隔离检查额外提供不同位置的诊断点集，确认接收值仍来自最终目标。
无真实跟踪输入时只验证等待输入和控制状态，不能据此宣称实机遥操已经验收。
此前项目迁出旧仓库后独立安装并通过当时的 11 项测试；移除 GMR extra 且无 SDK 的环境下，
第一阶段 3 项测试仍通过。源码包和 wheel 构建通过，源码包包含新增 MJCF/IK 资源。

## SDK 新鲜度限制

当前 XRobot 绑定的 callback 是全缓存快照，不包含左右 controller 独立的接收时间或
connected 状态。共享 timestamp 可能被头显更新，不能用来为单手续期。
适配器优先采用每侧 timestamp_ns（polling 对应可选 get_left/right_controller_timestamp_ns）；
缺少时使用该侧 pose、trigger/grip、离散按钮的变化作为保守更新证据，显示
`legacy SDK: payload evidence only`。身体优先使用 body/IMU 时间戳。

因此完全静止且数值不变的手柄可能被判过期；该策略也不能证明 SDK 缓存变化一定对应
仍在线的设备。要验收可靠的单手在线判定，需在 SDK 提供每侧接收序号/时间戳及有效性，
或通过设备实验确认其更新语义。当前实现不会借其他通道时钟掩盖这一限制。
源时间倒退、失效恢复或超过超时间隔后有新数据时增加代次；未暴露的重新标定事件无法
自动识别，需重新启动 session。worker 崩溃后该路锁存失败，当前不自动重启 worker。

## 已确认事项

- 第二阶段接入 PICO 身体 GMR 和左右手 controller 映射，形成实时全身预览。
- 某路跟踪掉线后恢复，人体自动显示、内部候选恢复计算，唯一机器人该路保持；新的 A 才恢复最终
  目标与外部跟随发布，接入时重新对齐并过渡。
  身体、左手、右手分别记录恢复限制，其他健康通道继续运行。E 不能清除此限制。
- GMR 配置参考旧项目运行 `scripts/rp1_deploy/run_local.sh` 时使用的配置。
- 新项目独立安装和运行，不运行时导入旧项目；第一阶段独立预览继续可用。

## GMR 配置基线

以下路径相对于外层旧仓库，仅用于迁移参考：

- 启动脚本：`scripts/rp1_deploy/run_local.sh`。
- 默认配置：`configs/rp1_deploy/teleop_ros2_28dof.yaml`。
- MJCF：`assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml`。
- IK：`assets/gmr/xrobot_to_rp1_28dof.json`。
- 原显示配置：`configs/robots/rp1_28dof.yaml`。

脚本允许 `RP1_DEPLOY_CONFIG`、`TELEOP_ASSETS`、`RP1_28DOF_ROBOT_XML`、
`RP1_28DOF_GMR_IK_CONFIG` 等环境变量覆盖。这里只核对了仓库默认值，尚未确认
用户先前启动终端中是否存在覆盖；设备验证时应记录实际解析后的配置和资源路径。

默认 GMR 参数：

| 参数 | 值 |
| --- | --- |
| target_robot / joint_count | rp1_3_28dof / 28 |
| actual_human_height | 1.75 m |
| build_fk_reference | true |
| align_pelvis_xy_yaw | true |
| min_link_height_m | 0 |
| height_strategy / height_bootstrap_frames | bootstrap / 30 |

旧脚本默认 SDK 模式为 polling，采集频率 50 Hz；新项目默认 callback，保留 polling。
普通 `configs/teleop_ros2_28dof.yaml`
不是本次基线，其高度参数和输出 QoS 与部署配置不同。

部署配置还包括站立根高度 0.78 m、28 关节站姿、100 步切换、1000 ms 部署超时；
supervision 的 stale 阈值另为 200 ms。不能将两个超时未经分析直接合并。
根高度、根 pitch 和关节发布偏置当前均为注释，不能当成已启用参数迁移。
这些部署选择属于目标选择/发布层，不属于 GMR 算法。站姿已与新项目配置对照。
当前身体过渡 2000 ms（旧 100 步在 50 Hz 下的时长）、双手过渡 300 ms；身体过期
200 ms、双手 250 ms，均可配置。旧 deploy 的 1000 ms 自动回站逻辑不迁入。
robot_fk 不进入 35 项命令；它由身体进程使用同一次 GMR qpos 和 MuJoCo FK 生成，Viser
的 URDF 只负责 mesh 显示。手部安装和手部局部显示仍由 yourdfpy 计算。

身体 ROS 基线为 `/tracking/current_reference`、`Float32MultiArray`、
35 项（xyz + wxyz + 28 关节）、50 Hz、RELIABLE KEEP_LAST(21)。
双手沿用各自 `/dexhand_left/cmd`、`/dexhand_right/cmd` 的六项 `Int32MultiArray`。
消息转换验证与真实机器人联调分开验收；ROS 队列中已发送的历史消息不能由 E 撤回。

迁移需包含 MJCF 引用资源、IK 参数、依赖版本和来源记录；不能使用指向旧资源的符号链接。

## 并发实现

第二阶段采用五个应用进程，不含 Python resource tracker 和 SDK、Viser、DDS 内部线程：

1. 主进程：主线程统一预处理新人体帧，运行 RuntimePolicy、目标选择和生命周期调度；另设键盘线程、
   Viser observer 线程。启用 ROS 时有独立输出线程，不让 DDS 发布阻塞主调度。
2. PICO 采集进程：唯一 SDK owner，采集身体和左右手柄，提取按键边沿。
   SDK 在该进程内创建和关闭；SDK close 卡住时可在停止发布后超时回收进程。
3. 身体计算进程：唯一 GMR/MuJoCo owner，读取主进程提供的最新 PreparedBody，产出候选目标。
4. 左手计算进程：读取左手输入，以左侧配置执行 controller 映射，写左手候选邮箱。
5. 右手计算进程：读取右手输入，以右侧配置执行 controller 映射，写右手候选邮箱。

使用 multiprocessing 的 spawn 创建进程，不继承主进程已初始化的 native 对象。
左右 controller 虽然很轻，仍统一使用进程；接入 DexPilot 时在各自 worker 内初始化
求解器，不再迁移线程到进程。处理器算法与进程生命周期分开，SDK 仍只有一个 owner。

采集进程退出时三路输入都失效；GMR 或某手进程失败仅使对应通道失效。主进程失败时外部
发布停止，但机器人如何处理最后收到的命令依赖机器人端，不由 Python 生命周期保证。

### 当前通信

| 路径 | 机制 | 语义 |
| --- | --- | --- |
| 采集到主进程/双手处理器、采集侧预处理人体到 GMR、三路候选到主进程 | 每路独立的跨进程 latest mailbox | 有界、完整快照、允许覆盖未消费的中间数据 |
| 主线程到 Viser | 进程内单槽缓冲 + Lock/Condition | 不可变快照、慢消费者不积压 |
| PICO 按键到主进程 | 独立 multiprocessing.Queue | 离散事件、有序交付，不使用 latest 覆盖 |
| 键盘到主线程 | queue.Queue | 归一化后由主线程串行处理 |
| 主进程到 ROS 输出 worker | 最新发布状态/目标邮箱 | 禁止积压旧目标；发送前重新检查许可和期限 |
| 停止、ready、错误 | 单向共享停止标志和独立状态邮箱 | 不依赖身体数据是否到达 |

跨进程 latest mailbox 使用 multiprocessing 共享定长字节数组、长度和短临界区锁；
只序列化本应用产生的不可变帧和候选，不接受外部 pickle 输入。锁只保护复制，不包围
算法；锁等待上限 2 ms，冲突时可丢当前帧，原候选继续按输入时间过期。
仅传快照，不共享 SDK、MuJoCo 或 ROS 对象。
本阶段数据量小，暂不引入复杂零拷贝框架、Manager 服务、ZMQ 或内部 ROS topic。

实际异常退出测试发现，强制终止等待 multiprocessing.Event 的进程可能使其他进程
共享的同步锁不可用，因此停止使用只从 0 写为 1 的共享字节标志，按短间隔检查。
ready/error 同样使用有超时锁的 mailbox。关闭时先撤销输出，再停止线程和子进程；
native 进程不退出时按超时 terminate/kill 并回收。

不能直接把普通 Queue(maxsize=1) 当作已经实现的 latest mailbox：覆盖、并发竞争、
退出唤醒和 feeder thread 的行为都要明确验证。

事件包含来源、来源内序号、单调时间和语义动作；主线程将本轮已到达事件按本机单调
时间排序后串行处理，同时间按来源名称和序号确定顺序，不等待尚未抵达的生产者。
不声称不同生产者天然拥有严格时间全序。按键在数据覆盖之前提取边沿、去重。
离散事件通道不静默丢弃；队列溢出会撤销发布并暴露错误，停止请求另有共享字节标志。
队列可靠性仅覆盖已采集到的按键边沿，polling 两次读取之间的短按是否可见取决于 SDK。

## RuntimePolicy 与目标选择

RuntimePolicy 是运行状态的唯一写入者，串行处理 A/X/E/Esc，维护全局目标模式、
全局 E、三路健康和恢复锁存状态，以及生命周期。它不执行 GMR 或手柄映射。

selection 根据模式选择 stand/复原目标或新鲜候选，完成过渡，产出显示与输出共同使用
的最终目标。Viser 额外接收人体与可选缩放点，不再接收第二套机器人目标。失效时必须保留最后选定姿态并携带失效状态，
不能伪装成有效发布目标；恢复输入不能直接推动主机器人。
校准偏置等改变实际命令的变换应先于共同目标生成，避免画面与发送数值分叉。

已实现的恢复细节：

- 某路失效即锁存 requires_rearm；健康恢复只恢复人体显示与内部候选计算，最终目标继续保持。
- 再按 A 只为当时有新鲜有效候选的通道清除锁存；掉线期间按 A 不预约日后自动恢复。
- A 不改变 E；E 不清除 requires_rearm；重新按 A 不打断其他已正常跟随的通道。
- X 默认取最后选定身体目标的 XY/yaw，恢复站姿关节、配置站立高度及直立姿态，双手 open。
  它不依赖跟踪在线，也不返回世界原点；此行为与跟随恢复锁存分开判断。
- X 后再次进入 A 仍检查当时各路有效性。重连/重新标定更换代次并丢弃旧结果。

worker 明确失败时该路输出停止，包括站立目标；普通跟踪缺失时仍可显式 X 复原。

### 空间基准与旧部署的区别

从 X 进入 A 或身体恢复后重新 A，主进程记录候选起点和最后选定目标，计算固定的
yaw 差和 XY 映射。候选的后续水平位移经该 yaw 旋转后加到目标起点；根高度直接跟随
候选，完整四元数左乘该 yaw 旋转，保留 roll/pitch 和后续转身。身体默认 2000 ms、
双手 300 ms 从最后选定目标过渡。正常跟随中 A 不重建基准；左右手独立恢复不改变身体基准。

跟踪代次改变时，人体预处理重建输入基准，GMR 重置求解状态。最终目标继续保持，
恢复 A 才把新坐标系对齐到保持目标，避免把输入原点重置传到最终机器人。
人体诊断图层按代次建立展示用 XY/yaw 基准；有新鲜身体候选时直接复用候选到最终目标的
BodyAnchor，避免原始 Pelvis 四元数和 GMR 根的中性朝向约定分叉。身体有效 A 重新接入时，
使用被接受候选的 BodyAnchor 同步对齐人体，目标是当时保持的机器人 XY/yaw。此后实时转身保留，
不逐帧把人体朝向锁到机器人。人体不受 X/E 或恢复锁存冻结，正常重复 A 不重新对齐。
缩放点与 GMR 候选使用同一对齐变换。人体和缩放点属于不同处理阶段，尺寸与关节目标
也可能不同，不应假定它们逐点重合。关闭 follow_align_xy_yaw 时不执行 A 的同步对齐。

这补回旧 run_local.sh 部署策略的原地 X 和进入 A 时的位置/朝向对齐，但保留新版规则：
数据过期后停发该路跟随目标，不自动回站；恢复只更新诊断层；不预约恢复；E 独立门控。
默认配置遵循这些语义。仅在明确需要固定世界站姿/不做跟随对齐时，才分别关闭上述
两个 XY/yaw 配置项；这不改变每路恢复锁存。

“最后选定目标”不是机器人反馈；目前不具备真机姿态闭环重接。E 关闭时最终预览仍可
跟随，E 再开启只恢复许可，不按真机实际位置重新规划。不能把软件目标连续解释为实机无跳变保证。

### 诊断契约

TargetSnapshot.body/left_hand/right_hand 是唯一机器人使用的最终目标；preview: PreviewLayers
只携带可选 human/scaled/robot_fk 点集，已移除 body/left/right 字段。内部候选仍保留在三路
TargetCandidate 最新邮箱及 RuntimePolicy 中；取消候选显示不取消候选计算或五进程结构。
采集进程的 HumanPreprocessor 将每个新有效人体输入转换成 PreparedBody，供显示与 GMR 共用。
人体显示始终读取最新预处理帧，GMR 未就绪、迟到或失败时仍可更新；候选保留源帧及该次
求解使用的 human 点集，实时人体可能领先于候选。GMR 只对私有数组副本求解，不再校准输入。
scaled 和 robot_fk 来自同次求解。robot_fk 使用该 qpos 在身体进程内的 MuJoCo FK 结果，
通过原有有界候选邮箱传递，不增加算法进程、内部 ROS topic 或共享求解器。
ROS 只读取最终目标字段；显示坐标模式、间距和图层开关不能进入发布数据。

### 单机器人显示与地面定义

唯一机器人显示 A/X 选定、空间对齐和插值后的目标，位于 E 门控之前。A + E 关闭即可
检查完整重定向；X 显示站姿复原过程。该机器人不是求解器原始输出，也不是真机反馈。
人体作为实时动作参照，在 X、E 关闭、等待 A 恢复时仍可更新；两者暂时姿态不同是预期行为。

centered 仅在渲染层减去各自当前 pelvis/root XY：机器人和 robot_fk 固定在 (0, 0)，人体固定在
(0, spacing)，可选缩放点按自身 pelvis 居中覆盖机器人一侧。Z 与完整姿态保持不变。
world 取消全部原地化和并排偏移，显示 runtime 对齐后的坐标，并非未转换的 SDK 原始坐标。
GUI 只重新渲染最后快照，不改变 policy、输入、最终目标或发布内容；切换不需要新跟踪帧。
原地化可避免画面越走越远，但不修复传感器漂移，也不限制 ROS 目标的实际水平运动。
旧配置的 visualization.layers.candidate 会明确报错，迁移时删除它。

旧 run_local.sh 默认 height_strategy=bootstrap、height_bootstrap_frames=30、min_link_height_m=0，
不是全程每帧最低点贴地。当前由 HumanPreprocessor 唯一维护校准状态，按采集进程实际
观察到的新有效身体帧计数，不重复计算同一帧，不依赖求解器。前 30 帧逐次更新最低点偏移，
随后保留最后一次偏移，并非均值/中位数。显示与 GMR 共用处理后的位姿，求解频率不再影响
地面校准。A/X/E 不重新校准地面；跟踪 generation 改变时重建校准器。

固定地面后，双脚同时离地的 Z 上升仍会保留；GMR 缩放与 IK 会影响机器人高度，不保证
人体和机器人升高量一比一，也不代表下游机器人可安全跳跃。启动/重连校准期间应保持
正常站立，空中重连可能把空中最低点误当新地面。稳健统计、接触判定、跨代次地面保持
留待明确标定协议后实现，当前没有隐含的自动去漂移。显式选择 per_frame 会持续贴地并
消除整体腾空高度，不能用于检查跳高；none 则保留来源高度。

## Viser、ROS 与真机的关系

```text
候选目标 -> 目标选择/过渡 -> 最终目标 + 三路状态
                              |                |
                              v                v
                        Viser observer    发布资格检查
                                             |
                                             v
                                         ROS sink
                                             |
                                      ROS 2 / DDS topic
                                             |
                                  RP1 推理控制程序 / 手部驱动
                                             |
                                           硬件
```

Viser 通过 Python observer 获取快照，再经自身浏览器连接更新显示，不订阅机器人
命令 topic，也不决定发布许可。E 关闭时最终预览仍可跟随；掉线恢复等待 A 时仅
人体显示与内部候选更新，唯一机器人对应通道保持。后续阶段必须保留这一区别。

ROS sink 是外部命令出口，不存在 ROS 发布之后由本项目另一个开关控制的“真机发布”。
若真机控制程序/驱动订阅了命令 topic，发送 topic 就已经进入真机命令路径。
身体 topic 是给下游控制程序的参考目标，并不是直接的电机指令。
离线兼容验证需要使用隔离的 ROS domain 或测试 topic，不能仅凭没有点击某个真机按钮
就假定正式命令 topic 不会被机器人使用。

跟随发布资格为：E 开启、输出已启用且就绪、当前代次候选有效且未过期、该路
不需要重新 A、系统未退出。输出 worker 在实际发送前检查最新许可和有效期，撤销后
不消费旧的待发送目标。已交给 DDS 的消息无法撤回；机器人反馈与实际到位另属反馈链路。

主调度默认以约 50 Hz 更新决策，输出再检查默认 100 ms 决策租约和输入有效期，二者可配置；主调度卡住后
租约过期即停止继续发送。E/退出撤销后的在途 publish 和 DDS 缓冲无法撤回，不能将其
等同于硬件急停。输出线程与主调度之间不持有覆盖 DDS publish 调用的锁。

显示状态应区分：正在预览、等待 A 恢复、E 关闭、输出未接入、已调用 ROS 发布。
“已调用发布”不等于真机收到、接受或执行，更不等于机器人实际姿态与画面一致。
