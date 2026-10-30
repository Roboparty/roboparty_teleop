# 重定向与参数

本页定义算法坐标、配置职责和调节方法。启动与标定操作见[运行手册](OPERATIONS.md)，
调度与恢复策略见[架构](ARCHITECTURE.md)，回归依据见[开发指南](DEVELOPMENT.md#数值回归)。

## 配置入口

参数的实际值以所链接的 YAML/JSON 为准；本文说明单位、作用和调节边界。
路径相对于声明它的配置文件解析，修改后需重启。

| 配置 | 职责 |
| --- | --- |
| [pico.yaml](../configs/teleop/pico.yaml)、[pico_skeleton.yaml](../configs/teleop/pico_skeleton.yaml) | PICO 输入与手部模式、超时、过渡、ROS 和显示 |
| [pnlink.yaml](../configs/teleop/pnlink.yaml) | PN 设备网络、采集、标定命令、身体及手部输入转换 |
| [processors/pico.yaml](../configs/processors/pico.yaml) | PICO 人体预处理、GMR 模型与 IK 任务 |
| [processors/pn.yaml](../configs/processors/pn.yaml) | PN 模型、标定 JSON、求解频率及输出高度偏移 |
| [rp1.yaml](../configs/robots/rp1.yaml) | 身体关节顺序、站姿及双手安装变换 |
| [rphand.yaml](../configs/hands/rphand.yaml) | 求解与预览共用的手模型、主动限位、非线性联动和显示预设 |
| [rp_hand_dexpilot.yaml](../configs/hands/rp_hand_dexpilot.yaml)、[pn_hand_dexpilot.yaml](../configs/hands/pn_hand_dexpilot.yaml) | PICO / PN 双手求解参数及 counts 裁剪 |
| [controller.yaml](../configs/hands/controller.yaml) | trigger/grip 到 open、grasp、pinch 的映射，支持左右覆盖 |

运行配置中的 `runtime.timeout_ms` 按身体、左手、右手定义毫秒级新鲜度限制，
`transition_ms` 定义接入和复原的过渡时间。
`runtime.tick_hz` 是控制与 ROS 发布的共同节拍，`output_lease_ms` 是决策有效期限；
`worker_poll_ms` 只用于手部空闲轮询。输入超时、求解频率和显示频率各有职责，
不要用放宽新鲜度来掩盖断流，也不要把配置频率当作实测频率。

## PICO 身体

PICO 身体通过 GMR 求解。人体预处理在身体 worker 中进行，参数来自 processors/pico.yaml：

| 字段 | 单位与作用 |
| --- | --- |
| actual_human_height | 米；传入 GMR 的操作者身高 |
| align_pelvis_xy_yaw | 启动人体坐标对齐，与 A 接入时的最终目标对齐属于不同环节 |
| min_link_height_m | 米；IK 前人体最低骨骼点的目标高度，不等于机器人脚底约束 |
| height_strategy | bootstrap、per_frame 或 none |
| height_bootstrap_frames | bootstrap 使用的有效新帧数量 |
| robot_xml / ik_config | 身体模型和 GMR 任务配置 |

bootstrap 对身体 worker 消费的前若干新有效帧逐次更新最低点偏移，然后固定最后一次值，
不取平均。当前配置为 30 帧；慢求解覆盖中间帧时，完成估计的实际时间可能变长。
A/X/E 不重新估计地面，generation 变化会重建预处理器。
启动或重连时若双脚离地，可能将空中最低点作为地面。
per_frame 持续最低点贴地；none 保留来源高度。

调节身高和最低点之前，先确认输入坐标及双脚状态。改变人体 Z 会改变 IK 输入，
不保证机器人所有关节或根高度都改变同样距离。此预处理不用于 PN。

## PN 身体

PN 直接以规范世界坐标进入 PNBodyAdapter 和 PNRetargeter，
使用 MuJoCo/mink 构造机器人参考、分段标定目标与单步约束 IK，不依赖 GMR，
不经过 PICO 最低点 bootstrap 或额外整体身高缩放。
唯一标定入口是 processors/pn.yaml 的 calibration，当前指向
[pn_axis_to_rp1_28dof_current.json](../configs/processors/pn/pn_axis_to_rp1_28dof_current.json)。

| 参数入口 | 作用 |
| --- | --- |
| processors/pn.yaml: solve_hz | Hz；限制两轮预处理与求解的启动间隔，等待后取最新帧 |
| processors/pn.yaml: root_z_offset_m | 米；IK 后的 live 候选根高度补偿 |
| source_calibration.root_position_scale | 人体相对标定根位移的比例，再叠加机器人根参考 |
| source_calibration.position_rules | 分段目标骨长、机械关节偏置和 CAD 残差 |
| torso_compensation | 可选腰部 pitch 补偿 |
| solver.damping / task_gain | 单步 QP 阻尼和任务增益 |
| solver.posture_cost / knee_posture_cost | 姿态正则和人体几何导出的膝屈曲目标权重 |
| solver.floor_enabled / floor_clearance_m | IK 内足底碰撞胶囊的地面约束及米制间隙 |
| contact.enabled / solver.collision_enabled | 可选接触锚定与自碰撞约束；当前关闭不表示代码无效 |
| output_limits | 关节速度、根速度/加速度等输出限制 |

每帧执行一次约束 QP，并应用速度、加速度和关节限制。
dt 首次为 0.02 s，之后使用实际求解开始间隔，限制在 [0.001, 0.1] s。
generation 变化、断流恢复或源时钟倒退会重置历史；连续有效帧保留求解状态。
JSON 的 reference_task_tracking 是历史工具元数据，本单步路径不读取它。

### 高度调节

`root_z_offset_m` 是穿戴调试参数。原始 demo 为 **-0.04 m**，本机调试配置为 **-0.02 m**。
它可能需要随动捕身高、标定和穿戴状态调整，没有自动身高校正公式。

偏移在 IK 后、公共 XY/yaw 对齐和过渡前应用；候选 FK 使用同一份补偿后 qpos。
它不反馈进 solver，也不改变站姿。IK 地面约束作用于补偿前的碰撞几何，
不能保证补偿后的网格不穿地。

穿戴并完成 C 标定后，在世界位置或保留高度差的对照布局检查最终脚底。
确认基础标定后再小幅调整此项，重启并重复站立、屈膝、弯腰检查。
不要叠加 PICO 的人体最低点补偿，也不要通过显示 XYZ 对齐来判断高度已经正确。

## 骨骼手输入

```text
PICO 26 poses -> sources/pico.py + pico_hand.py -> six points
PN local joints -> sources/pnlink.py raw dispatch -> hand worker / processors/pn_geometry.py -> six points
six points -> RPHandRetargeter.solve -> six radians -> HandCountMapping -> HandTarget
```

统一输入是 `(6, 3)` 有限数值，按 wrist、thumb、index、middle、ring、pinky 排列，
单位为米，手腕位置为零。PICO 的进程间 `SourceFrame.values` 按行展平为 18 个数；
PN 使用 `PNFrame.joints` 传原始关节，手部 worker 转成 `PreparedHand.values` 的 18 个数。
controller 模式仍为 trigger/grip 两个数。原始设备骨骼不进入 DexPilot 求解器。

坐标采用左右 RPHand 各自的手腕局部系：伸指沿 +Z，拇指侧沿 +X，掌侧屈曲左手
为 +Y、右手为 -Y。PICO 原始 OpenXR 顺序是 palm、wrist，其余点保持 SDK 顺序；
先调整为 wrist、palm，并将 xyz/xyzw 转入规范坐标，再去除手腕平移与旋转。
五指尖原始索引为 5、10、15、20、25。左右局部基变换分别为
`diag(1,-1,-1)`、`diag(-1,1,-1)`，不包含 RP1 手腕安装变换。

PN-Link 对局部关节树进行 FK，厘米转米，优先使用 SDK 真实末端点，
缺失时用标定指长补齐，再转换到上述坐标。
FK 和指尖补全必须在 PN 原生手腕局部系中完成，随后应用 pn.hands.basis；
不能先转到身体规范轴，再应用针对原生轴配置的 basis。
显示骨架单独转到身体规范轴，保留采集骨长，不应用求解用的 basis/scale。
每手 25 点由腕部 1 点、掌骨 4 点、指节 15 点和指尖 5 点组成，不额外补造掌心点。
不要把 PN 填成 PICO 26 点。PN 的 20 个局部手关节由同一 SDK owner 分流，
每侧 worker 调用 `processors/pn_geometry.py` 做 FK 和指尖补全，先提交六点及局部预览骨架，
再运行 DexPilot；身体分发不等待这些计算。校准、重连或数据代次变化会清除历史。
全身动捕的身体重定向另走 body 链路。

`processors/hands/dexpilot.py` 只依赖六点和机器人配置，输出顺序为
`finger11, finger12, finger21, finger31, finger41, finger51` 的弧度角。
`mapping.py` 负责关节限位到 0~10000 的正向映射与逐电机裁剪。
求解器核心保留一份，附带原许可证，不依赖另一个项目的运行时目录。
URDF 指尖固定坐标的来源见[模型来源记录](../assets/hands/rphand/ORIGIN.md)。

每只手有独立 solver。generation 变化、输入无效、断流过期、求解失败时清除
上一帧解、捏合投影和滤波历史。求解前后均检查帧年龄；恢复后的跟随许可仍由
RuntimePolicy 控制，需要重新按 A。

## 共享 RPHand 模型

PN 和 PICO 的 DexPilot、counts 映射与预览共同使用 rphand.yaml。
两份 DexPilot 配置必须指定 `hand_model_profile`，skeleton 启动时检查它与预览 profile 一致。
求解器仅支持当前 RPHand DexPilot 路径。

六路主动范围由 `kinematics.active_limits_degrees` 定义；
`coupling_table` 指向[联动数据](../assets/hands/rphand/kinematics/rphand_coupling.json)。
优化边界、重置初值、输出裁剪及 counts 归一化均读取同一 profile。

五个从动关节按相邻表格点插值，拇指侧摆独立。每次优化先补全从动角，再计算 FK；
雅可比通过当前区间斜率执行链式法则。节点取右侧斜率，最后节点取左侧斜率；
数据域外保持端点、斜率为零。配置检查确保主动范围位于表格数据域内。
数据、斜率和索引在初始化时准备，逐帧求解不读取磁盘。

滤波只作用于六个主动角，随后重新查表补全从动角。
原始 URDF 是几何来源，运行时覆盖主动限位和线性 mimic，从动范围由有效主动区间推导。
预览使用相同查表关系，不受原始 URDF 冲突限位截断。

`counts = round((q - lower) / (upper - lower) * 10000)`，然后按配置裁剪。
10000 表示硬件满行程；主动角与 counts 的关系仍是线性映射，
查表解决的是主动角与从动角的联动。六路固定正向，没有逐电机 reverse。
controller 的预设 counts 也通过同一模型显示。

模型与局部实机姿态已有对照，但不代表每台实机的零位、行程线性和接触力都已测定。
原始数据来源见[联动表说明](../assets/hands/rphand/kinematics/README.md)，
实验依据见[RPHand 历史验证](archive/RPHAND_VALIDATION.md)。

## 手部调参

| 配置项 | 作用与调节边界 |
| --- | --- |
| pn.hands.position_scale | 原始位置单位转米的比例 |
| pn.hands.basis / scale | 原生局部 FK 后的求解坐标变换及缩放，不用于人体显示骨架 |
| pn.hands.tip_lengths | 米；SDK 缺少末端点时的五指长度估计 |
| left/right.scaling_factor | DexPilot 参考向量缩放，不能代替轴向和单位修正 |
| left/right.low_pass_alpha | 主动角滤波；PN 当前 0.35，PICO 当前 0.10，值越大响应越快，1 表示不平滑 |
| left/right.max_solve_time_s | 秒；NLopt 时间预算，不是硬实时截止保证 |
| left/right.hardware.counts_min / counts_max | 六路最终裁剪，不重新缩放行程 |

DexPilot 参数按左、右侧分别配置，准确层级见相应 YAML。
先确认手指对应、局部轴、单位和 profile，再调整缩放或滤波。
保持手势并旋转/平移手腕时，指关节目标不应随整体手腕位姿变化。
单侧失效及恢复时需核对历史清除和重新 A，验收清单见[当前状态](STATUS.md#待现场验收)。
