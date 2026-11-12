# rp_teleop 架构

本文件描述进程、数据契约及运行策略。设备操作见[运行手册](OPERATIONS.md)，
坐标与参数见[重定向](RETARGETING.md)，验证边界及待办见[当前状态](STATUS.md)。
项目可整体迁出，运行时不导入旧项目。

## 进程与数据流

```text
PICO / PN 单一采集 owner
  ├─ body latest raw -> 身体 worker: 预处理 -> PreparedBody -> IK
  ├─ left latest raw -> 左手 worker: FK/六点 -> PreparedHand -> DexPilot
  └─ right latest raw -> 右手 worker: FK/六点 -> PreparedHand -> DexPilot
                     三路 latest TargetCandidate
                               |
控制事件队列 -> 主进程 RuntimePolicy -> 同周期 ROS 发布
                               └─ 发布后整理 TargetSnapshot -> ViserObserver -> 浏览器
```

共五个应用进程：主进程、source、body、left、right。SDK、MuJoCo、DexPilot 等 native 资源
在各自所属进程初始化，不跨进程传递对象。PN 命令 N/F/C/R 也由唯一 source owner 串行执行。

数据使用有界单槽邮箱，覆盖中间帧。身体邮箱有新帧通知；PN 按 solve_hz 限制预处理与求解的启动频率，
等待结束后才取最新帧，求解耗时超过周期时不补算历史。PICO 身体由新输入驱动。
左右手 worker 空闲时按 worker_poll_ms 检查输入。主循环拥有唯一控制/发布节拍：
取最新候选、处理控制事件、决策并立即调用 ROS 发布，再整理预览与诊断。
ROS 不创建独立定时线程；控制与发布仅使用 runtime.tick_hz。
周期包含决策、发布和预览整理耗时，超期跳过时隙，不补发历史参考；渲染仍由观察线程异步执行。
PN 采集按 source.rate_hz 和固定截止时间调度，采集和原始记录复制耗时计入周期，
超时跳过时隙而不追赶旧帧。采集、身体求解和主循环频率分别配置，实际值见对应 YAML。
source 只保管 SDK、校验/复制原始关节记录、维护时戳/代次及分发，身体先于双手分发。
PN 的 source.kind 统一为 pnlink，provider 仅支持 sdk/jsonl。两者都产出
timestamp_ns、generation、body、hands；每个关节固定为 position、wxyz、parent。
SDK 使用原生局部厘米坐标；离线数据的坐标与单位由 pn.body/pn.hands 声明。
PNFrame 携带不可变 PNJoints，按名称、位置、四元数和父节点存放元组，不传 SDK 对象，
也不为每个关节创建跨进程对象。各 worker 从原始邮箱取最新帧后做坐标转换/FK，
先更新独立的 prepared 邮箱，再运行 IK/DexPilot；求解失败不会抹掉已成功准备的人体骨架。
PICO 继续在输入适配器完成 SDK 轴转换及手部六点提取，身体对齐移到身体 worker。

控制事件独立于数据，包含来源、序号、单调时间和动作。主线程对本轮已收到的事件排序、
去重并串行处理；队列溢出会停止运行。共享停止标志不依赖数据流，避免原生进程退出时
共享 Event 锁阻塞回收。邮箱锁只包围快照复制，不包围算法或 DDS publish。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| contracts/frames.py、targets.py | 输入、候选、事件与不可变最终目标契约 |
| config.py、live_config.py | 模型/预览资源和实时配置的加载、校验 |
| sources/pico.py、pico_hand.py | XRobot 输入、按键边沿、26 点到六点转换 |
| sources/pnlink.py | PN SDK owner、原始关节复制、命令、代次和三路分发 |
| processors/pn_geometry.py | PN 身体/手部坐标转换与局部 FK |
| processors/human.py | worker 侧人体预处理、手部六点准备、预览手腕附着 |
| processors/body.py | 启动时选择处理器，共用关节布局校验、候选封装和 FK |
| processors/pico_body.py | PICO GMR 初始化、求解和代次重置 |
| processors/pn_body.py、pn_solver.py | PN 分段标定目标、单步 mink IK 和输入连续性管理 |
| processors/controller.py、hands/ | trigger/grip 手势、DexPilot、六路 counts |
| control/ | 键盘、DJ06、evdev 游戏手柄、终端彩色按键表 |
| runtime/live.py、workers.py | 进程启动、健康监督、输入/输出调度与退出 |
| runtime/policy.py、selection.py | 单写者状态机、每路恢复锁存、XY/yaw 对齐和过渡 |
| outputs/ros2.py | 最终身体 35 项和双手各 6 项 ROS 消息 |
| recording/ | 机器人开始/停止录制请求、状态核对、超时 |
| visualization/ | 只读场景、模型 FK、人体/手骨架及相机 |
| vendor/pnlink/ | 项目内 SDK wrapper 和平台原生库 |

所有 source entry 使用同一六参数契约：config、inputs、events、stop、status、commands。
body worker 接收 config、source、prepared_output、results、stop、status；
hand worker 另外接收 side。raw、prepared、result 各自只有一个进程写入。
依赖、配置、模型及来源信息随项目携带；
部署单位是完整目录，wheel 只安装 Python 包和包内 SDK。

## 算法边界

实时配置使用 mode: live，由 body 引用 PICO 或 PN 的处理器配置，启动时选择算法。
PICO 使用 GMR；PN 使用独立标定和单步 MuJoCo/mink IK，不依赖 GMR。
PN 的设备采集参数位于启动配置的 pn 下，算法 calibration 由 processors/pn.yaml 引用。

两种骨骼手统一为 RPHand 手腕局部六点，左右手分别持有 DexPilot 和滤波历史。
求解器、counts 换算和预览共用 hand_model_profile。
controller 模式直接产生预设 counts；PN 只使用 skeleton 模式。
代次变化、无效、超时和求解失败时清除对应手部历史。

算法只产生候选，不决定 A/X、发布许可或录制状态。
人体预处理、PN 高度补偿、手部 FK 与非线性模型的完整规则见[重定向与参数](RETARGETING.md)。

## 状态和输出

初始为 stand，发布许可、录制和控制输入开关按[启动选项](OPERATIONS.md#启动选项)初始化。
ros.body/left/right.enabled 开启时创建目标 publisher；实际发送由 E 和各路资格共同决定。

- A 仅接入当时新鲜、有效、当前代次的候选；无输入时 A 不预约以后恢复。
- 某路失效后该路保持最终目标、停止跟随发布。输入恢复先恢复诊断和候选，需要新的 A。
- 正常跟随时重复 A 不重建锚点，也不打断其他健康通道。
- X 在最后选定目标的 XY/yaw 处恢复配置站姿和双手 open。普通跟踪丢失不阻止 X；
  明确失败的计算 worker 对应通道仍停止输出。
- 跟随接入以候选和保持目标建立固定 XY/yaw 变换，保留后续转身、roll/pitch 和高度。
  过渡时长读取 runtime.transition_ms。
- E 只门控外部目标发布，不停止采集、计算或画面更新，不清除恢复锁存。
- ROS 在构造消息前和调用 publish 前复核停止标志、输入期限和决策租约。状态机和发送由同一线程顺序执行，
  普通候选更新不会因为 decision 对象变更而跳过发送；主循环停止推进时不再重复发送旧决策。
  每次发送耗时记录在 runtime 性能日志的 publish 流中，DDS 异常向主循环传播并触发退出。
  已交给 DDS 的消息不能撤回，软件许可开关不等于硬件急停。

“最后目标”不是机器人反馈。当前没有根据真机实测姿态重新接入的闭环控制。

### ROS 消息契约

| 通道 | 默认话题 | 类型与内容 | QoS |
| --- | --- | --- | --- |
| 身体 | /tracking/current_reference | Float32MultiArray，xyz 米 + wxyz 四元数 + 28 关节弧度，共 35 项 | RELIABLE、VOLATILE、KEEP_LAST(21) |
| 左手 | /dexhand_left/cmd | Int32MultiArray，6 路 0..10000 counts | RELIABLE、VOLATILE、KEEP_LAST(1) |
| 右手 | /dexhand_right/cmd | 同左手 | 同左手 |

话题通过 ros.body/left/right.topic 配置。身体关节顺序由
[RP1_JOINT_NAMES](../src/rp_teleop/outputs/ros2.py) 定义，
手部固定为 finger11、finger12、finger21、finger31、finger41、finger51。
输入中的四元数顺序由适配器规范为 wxyz；显示点、scaled 和 robot_fk 不进入命令。
格式与发布期限的隔离检查见[开发指南](DEVELOPMENT.md#隔离-ros-检查)。

## 可视化和录制

Viser 只显示一个最终机器人。人体读取最新 PreparedBody，可以领先于求解；scaled 和
robot_fk 与候选源帧关联。PN scaled 为机器人目标帧，PICO scaled 为缩放人体点。
跟随过渡中 robot_fk 对应候选而非插值后的最终网格，暂时可能不重合。
PN 人体双手每侧 25 点，六点求解和 25 点展示共用同一次手部 FK。
身体和双手 prepared 独立更新，预览把当前有效的手局部骨架附着到身体手腕。
分别检查每路输入代次与时效，再检查公共 capture_epoch，避免重连/标定时混用旧批次。
这些帧不保证来自同一个采样时刻。身体 worker 阻塞时身体预览也会降频，过期后连同附着双手隐藏。

显示布局不改写最终目标或 ROS。诊断层失效时隐藏，机器人目标按运行策略保持。
布局、图层和指标含义见[实时可视化](OPERATIONS.md#实时可视化)。

机器人录制客户端独立于目标发布，请求和状态处理不阻塞主调度。
启用方式、请求关联与超时语义见[机器人录制](OPERATIONS.md#机器人录制)。

## 验证边界

测试覆盖范围与执行方法见[开发指南](DEVELOPMENT.md#自动测试)，现场验收清单见[当前状态](STATUS.md#待现场验收)。
合成输入与独立 ROS topic 检查不能替代穿戴或真机验收。
