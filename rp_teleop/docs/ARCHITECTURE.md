# rp_teleop 架构

本文件描述当前代码，需求范围见 [REQUIREMENTS.md](REQUIREMENTS.md)，操作入口见
[README](../README.md)。项目可整体迁出，不运行时导入旧 unified_teleop、dexhand、
roboparty_pnlink 或 hand_demo。

## 进程与数据流

```text
PICO / PN 单一采集 owner
  ├─ body -> prepare_pn / PicoHumanPreprocessor -> latest PreparedBody -> 身体 worker
  ├─ left six points / trigger+grip -> latest input -> 左手 worker
  └─ right six points / trigger+grip -> latest input -> 右手 worker
                     三路 latest TargetCandidate
                               |
控制事件队列 -> 主进程 RuntimePolicy -> 最终 TargetSnapshot
                               ├─ ViserObserver -> 浏览器
                               └─ 发布资格与租约 -> ROS 输出线程
```

共五个应用进程：主进程、source、body、left、right。SDK、MuJoCo、DexPilot 等 native 资源
在各自所属进程初始化，不跨进程传递对象。PN 命令 N/F/C/R 也由唯一 source owner 串行执行。

数据使用有界单槽邮箱，覆盖中间帧。身体邮箱有新帧通知；PN 最多按 50 Hz 开始一次求解，
等待结束后才取最新帧，求解耗时超过周期时不补算历史。PICO 身体由新输入驱动。
左右手 worker 空闲时按 worker_poll_ms 检查输入。主循环和 ROS 分别按自己的截止时间调度。
PN 采集也按固定截止时间调度，采集和预处理耗时计入周期，超时跳过时隙而不追赶旧帧。

控制事件独立于数据，包含来源、序号、单调时间和动作。主线程对本轮已收到的事件排序、
去重并串行处理；队列溢出会停止运行。共享停止标志不依赖数据流，避免原生进程退出时
共享 Event 锁阻塞回收。邮箱锁只包围快照复制，不包围算法或 DDS publish。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| contracts/frames.py、targets.py | 输入、候选、事件与不可变最终目标契约 |
| config.py、live_config.py | 模型/预览资源和实时配置的加载、校验 |
| sources/pico.py、pico_hand.py | XRobot 输入、按键边沿、26 点到六点转换 |
| sources/pnlink.py | PN SDK owner、局部 FK、命令、代次和三路输入 |
| processors/human.py | 采集侧人体校验/预处理、手骨架附着 |
| processors/body.py | 启动时选择处理器，共用关节布局校验、候选封装和 FK |
| processors/pico_body.py | PICO GMR 初始化、求解和代次重置 |
| processors/pn_body.py、pn_solver.py | PN 分段标定目标、单步 mink IK 和输入连续性管理 |
| processors/controller.py、hands/ | trigger/grip 手势、DexPilot、六路 counts |
| control/ | 键盘、DJ06、终端彩色按键表 |
| runtime/live.py、workers.py | 进程启动、健康监督、输入/输出调度与退出 |
| runtime/policy.py、selection.py | 单写者状态机、每路恢复锁存、XY/yaw 对齐和过渡 |
| outputs/ros2.py | 最终身体 35 项和双手各 6 项 ROS 消息 |
| recording/ | 机器人开始/停止录制请求、状态核对、超时 |
| visualization/ | 只读场景、模型 FK、人体/手骨架及相机 |
| vendor/pnlink/ | 项目内 SDK wrapper 和平台原生库 |

所有 source entry 使用同一六参数契约：config、inputs、events、stop、status、commands。
没有为旧测试 fake 保留另一套入口。依赖、配置、模型及来源信息随项目携带；
部署单位是完整目录，wheel 只安装 Python 包和包内 SDK。

## 算法边界

实时配置统一使用 mode: live、body: ../processors/pico.yaml 或 ../processors/pn.yaml。
PN 算法标定文件由 processors/pn.yaml 的 calibration 引用；设备采集配置仍在 teleop 的 pn 下。
不兼容旧 mode: pico、gmr: 或 pn.calibration 入口，仓库配置与启动脚本已一起迁移。

PICO 使用 processors/pico.yaml 指定的通用 GMR。PicoHumanPreprocessor 在前 30 个新有效帧逐次更新最低点
偏移，随后固定最后一次值；并非取平均。新代次重建校准器，A/X/E 不重置地面。

PN 使用 processors/pn.yaml 和独立标定 JSON。prepare_pn 校验位姿并附着手部，不创建对齐器。
PNRetargeter 直接构造 MuJoCo 模型、mink.Configuration 和 FrameTask，不导入或初始化 GMR。
PNBodyProcessor 与 PicoBodyProcessor 各自维护历史，直接返回不可变 TargetCandidate；
worker 不再从处理器读取 scaled/robot_fk 临时属性。人体保留规范世界坐标，PN 算法负责机器人根参考、
0.78 根位移比例、分段长度、CAD 偏置和躯干补偿。每次输出只执行一个有约束 QP；
求解后的 -0.04 m 根高度偏移只作用于 live 候选。详情见 [PN_MIGRATION.md](PN_MIGRATION.md)。

两种骨骼手都输出 RPHand 手腕局部系下的六点。PN 先做原生轴 FK；PICO 从 26 点提取。
两侧各持有独立 DexPilot、捏合投影及滤波历史。PN alpha=0.35，PICO alpha=0.10。
代次变化、无效、超时和求解失败时清除相应手部历史。

算法只计算候选，不决定 A/X、发布许可或录制状态。旧算法的标定参数不能替代其前后处理，
也不能把显示坐标调整当成算法修复。

## 状态和输出

初始为 stand，E 发布许可默认关闭。显式 --publish 只相当于启动时按下 E；
手动 E 关闭后，再按 A 不会重新打开。--recording 与 --dj06 独立且默认关闭。
ros.enabled 开启时创建目标 publisher；实际发送仍由 E 状态控制。

- A 仅接入当时新鲜、有效、当前代次的候选；无输入时 A 不预约以后恢复。
- 某路失效后该路保持最终目标、停止跟随发布。输入恢复先恢复诊断和候选，需要新的 A。
- 正常跟随时重复 A 不重建锚点，也不打断其他健康通道。
- X 在最后选定目标的 XY/yaw 处恢复配置站姿和双手 open。普通跟踪丢失不阻止 X；
  明确失败的计算 worker 对应通道仍停止输出。
- 跟随接入以候选和保持目标建立固定 XY/yaw 变换，保留后续转身、roll/pitch 和高度。
  默认身体过渡 2000 ms，双手 300 ms。
- E 只门控外部目标发布，不停止采集、计算或画面更新，不清除恢复锁存。
- ROS 发送前复核最新许可、输入期限和决策租约；主循环停滞后租约过期即停发。
  已交给 DDS 的消息不能撤回，软件许可开关不等于硬件急停。

“最后目标”不是机器人反馈。当前没有根据真机实测姿态重新接入的闭环控制。

## 可视化和录制

Viser 只显示一个最终机器人。人体读取最新 PreparedBody，可以领先于求解；scaled 和
robot_fk 与候选源帧关联。PN scaled 为机器人目标帧，PICO scaled 为缩放人体点。
跟随过渡中 robot_fk 对应候选而非插值后的最终网格，暂时可能不重合。
人体双手每侧 25 点，六点求解和 25 点展示共用同一次手部 FK。

Overlay 只对齐展示位置；Front / back 在 +X 放置人体、机器人居中；World 保留运行时
坐标。显示选择不改写最终目标或 ROS。诊断层失效时隐藏，机器人目标按运行策略保持。

机器人录制客户端只有 --recording 时启动，开始/停止由 B/S、PICO B/Y 或 DJ06 左右滑触发。
请求和状态处理不阻塞主调度。超时表示状态未知，不推断机器人已经停止录制。
当前完成远端服务和状态展示，未实现自动复制录制文件、本地原始录制、轨迹或产品回放。

## 验证边界

测试覆盖输入坐标、同输入旧 demo 数值对照、恢复锁存、输出租约、进程隔离、超时回收、
模型装配和关键可视化行为。合成输入与独立 ROS topic 检查不能替代穿戴或真机验收。
