# PN 算法迁移与参数

> 历史档案，2026-10-30 归档。下文按原记录保留，包含当时的计划、参数、测试结果与路径，
> 不作为当前操作手册或完成承诺。现行行为见[运行手册](../OPERATIONS.md)、
> [重定向](../RETARGETING.md)和[状态](../STATUS.md)。文中源码路径以项目根目录为基准；
> /tmp 和外部项目路径仅用于追溯，不保证新环境可用。

本次对齐两个已经调好的 demo：身体 roboparty_pnlink 的 pn_rp1_calibration.py /
pn_rp1_retarget.py，以及 nyt/hand_demo 的 geometry.py / retarget.py。
算法在本项目内运行，不导入旧项目。SDK 单 owner、身体/左右手独立进程和公共 A/X 策略不变。

## 身体

旧标定 JSON 和 MJCF 原样使用。原迁移仅使用 JSON 中 GMR 任务表，遗漏机器人根参考、
分段构造和约束求解，再叠加通用人体 bootstrap 和身高缩放，导致目标高度与旧版不同。
现在 PN 不走 PICO 对齐器，直接以规范世界坐标进入 PNBodyAdapter 和 PNRetargeter。
PNRetargeter 直接创建 MuJoCo/mink 模型和任务，保留原任务顺序、权重、lm_damping=1 和增益，
不再通过 GMR 注册表和构造器初始化。PN 启动只需 pn、dexpilot 两个 extra。
实时 YAML 使用 mode: live 和 body: ../processors/pn.yaml；算法 calibration 路径在后者中配置。

| 参数入口 | 当前值与作用 |
| --- | --- |
| pn.yaml: solve_hz | 50；两次开始求解至少间隔 20 ms，等待后读取最新帧 |
| pn.yaml: root_z_offset_m | 可调高度补偿；本机 -0.02 m，旧 demo -0.04 m；只作用于 IK 后的 live 候选 |
| PN JSON: root_position_scale | 0.78；机器人根参考 + 比例 × 人体相对标定根位移 |
| source_calibration.position_rules | 分段目标骨长、机械关节偏置和 CAD 残差，非整体均匀缩放 |
| torso_compensation | 可选腰部 pitch 补偿；当前标定 enabled=false，上限由 JSON 定义 |
| solver.damping / task_gain | 0.01 / 0.7；单步 QP 阻尼和任务增益 |
| solver.posture_cost / knee_posture_cost | 0.01 / 3；姿态正则与由人体几何计算的膝屈曲目标 |
| solver.floor_enabled / floor_clearance_m | true / 0.002 m；IK 内足底碰撞胶囊的地面约束 |
| contact.enabled | false；当前不启用接触锚定和接触前处理 |
| solver.collision_enabled | false；当前不启用自碰撞约束 |
| output_limits | 关节速度和根速度/加速度限幅；当前 joint_acceleration_enabled=false |

dt 首次为 0.02 s，之后使用实际求解开始间隔并限制在 [0.001, 0.1] s。
每帧只执行一次约束 QP，求解后检查速度、加速度和关节限位。generation 变化、输入断流恢复
或源时钟倒退会重置为旧版 IDLE，清除速度/接触历史；正常连续帧保留求解状态。

root_z_offset_m 是可调的求解后补偿，旧 bridge 使用 -0.04 m，本机穿戴调试使用 -0.02 m。
它可能随动捕身高、标定和穿戴状态调整，并非已标定的身高换算公式；修改后需重启。
补偿在 IK 后、公共 XY/yaw 对齐与过渡前应用，候选 FK 使用补偿后的同一 qpos。
它不反馈进 solver，也不修改站姿。IK 地面约束约束的是补偿前的碰撞几何，
所以不能据此保证补偿后 mesh 永远不穿地。穿戴后应核对最终脚底；不要再叠加 -0.1 m 人体贴地。

JSON 保留旧文件内容以便追溯；其中 reference_task_tracking 属于旧扩展工具元数据，
本单步求解路径不读取它，也未迁入旧 final-reference projector 的多面体分支。

## 双手

原迁移先把局部骨骼转到身体规范轴，又使用针对 PN 原生轴的 hand_demo basis，
指尖方向因此不符，容易使多个机器人手指饱和。显示蓝色手骨架能动不代表六点求解输入正确。

现在共享的手部 FK 在 PN 原生腕部局部系中完成，厘米转米；有唯一 SDK 末端叶节点时使用它，
否则沿原生末节的左 +X / 右 -X 估算指尖。六点再乘对应 basis 和 scale，送入 DexPilot。
25 点显示骨架单独转换到身体规范坐标，不应用机器人 basis/scale。
身体和双手 worker 各自产出预览，主进程按时效、各路代次和公共采集批次校验后，
把手局部骨架附着到当前人体手腕；不保证身体与双手来自同一个采样时刻。

pnlink.yaml 的 pn.hands 保持旧 basis、scale=1，以及指尖长度
[0.025, 0.022, 0.025, 0.023, 0.020] m。
pn_hand_dexpilot.yaml 使用 scaling_factor=1、low_pass_alpha=0.35、max_solve_time_s=0.015。
六路顺序和 0..10000 输出契约不变；主动限位和从动联动已切换到共享查表模型，
不再要求角度/counts 与旧线性 URDF 模型等价。PICO 仍使用自己的滤波配置，alpha=0.10。

## 回归与验收

tests/fixtures/pn_legacy_reference.json 保存由旧 demo 生成的输入与输出，以及旧源码、
模型和标定 SHA256。正常测试不需要旧项目；参考数据只在主动更新算法基线时重新生成。

生成脚本为 tests/fixtures/generate_pn_reference.py，需要显式传入 --body-demo 和 --hand-demo
两个旧项目路径。它调用旧 demo 生成参考，不能用迁移后的实现覆盖基线后再宣称等价。

- 身体 48 次连续输出覆盖标准姿态、平移、转身、躯干 pitch、屈膝和恢复；
  逐帧比较补偿前 35 项 qpos（绝对误差阈值 1e-7）、目标帧和按当前偏移构造的最终 FK。
  高度补偿另用多个参数值验证只改变输出与 FK、不改变 solver 历史。
- 手部仅用旧参考的输入与六点验证 PN 几何（阈值 1e-12 m），不再启动旧线性模型。
  原始角度/counts 留在参考文件中供历史追溯，不作为当前模型的验收标准。
- 当前共享模型分别用 PN/PICO 滤波配置运行左右手各 120 次连续求解，检查六路响应、
  有限值与限位、counts/预览一致性和重置；另检查非线性雅可比与滤波后的从动关系。
- 另检查重置、dt 边界、最新帧调度、超时及公共运行策略。

```bash
uv sync --locked --extra pn --extra dexpilot
uv run --locked --no-sync python -I -m pytest -q tests/test_pn_migration.py tests/test_pnlink.py tests/test_hand_model.py
```

独立进程合成输入已连续运行 100 秒，三路无求解错误、双手各六路均有响应，并完成退出回收。
没有向机器人发布，也没有执行设备标定。穿戴后仍需核对 C 标定、真实手势、脚底高度及重连恢复。

## 实时链路复测（2026-10-26）

以下为当时版本的历史测试记录；当前调度以 [ARCHITECTURE.md](../ARCHITECTURE.md) 为准。

本轮使用已连接但未穿戴的 PN-Link、DJ06 和真实 ROS 话题，未触发标定或机器人录制。
PN 独立环境未安装 GMR，37 项 PN 测试通过；完整环境 142 项通过，1 项 ROS 录制测试按条件跳过。
现有旧 demo 数值基线未重新生成。真实 ROS 接收验证身体 35 项、双手各 6 项、有限值和范围，
E 停发、F 停采后停止跟随发布、N 恢复后等待新 A 均符合预期。
DJ06 A/X 通过已被 worker 独占的真实 evdev 端点注入事件验证；实体按压和滑动仍需穿戴验收。
期间出现一次蓝牙断开，重连后重新启动已可读取；当前 worker 不支持运行中自动重新打开设备。

PN 采集原先在工作完成后再等待 20 ms，真实新结果约 38 Hz。改成固定截止时间后，
双手约 50 Hz、身体约 48 Hz，ROS 输出约 50 Hz。采集工作计入周期，错过时隙直接跳过。

30 秒临时探针测量保持消息格式和主循环不变，起点为 PNAdapter 接收本地快照的时间，
终点为调用 ROS publish；不含 SDK 内部采样/传输、机器人执行、滤波造成的动作响应滞后。

| 通道 | 输入到发布中位数 | P95 |
| --- | --- | --- |
| 身体 | 38.7 ms | 58.1 ms |
| 左手 | 36.9 ms | 38.9 ms |
| 右手 | 37.0 ms | 39.0 ms |

本次身体 IK 平均约 3 ms；候选完成到主控决策中位数约 10.8 ms，决策到发布约 18.8 ms。
这些分布的中位数不能直接相加。固定相位、操作系统调度和测试负载会影响结果，不能将一次
运行作为硬实时保证。后续优先讨论新目标唤醒发布线程，以及 PN 输入与求解双重限频的相位等待；
本轮没有改变主控/ROS 调度边界，也没有调整已标定的滤波和算法参数。
