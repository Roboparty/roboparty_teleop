# Unified Teleop 架构说明

## 1. 目标与边界

这个项目把 XR 数据采集、数据标准化、机器人算法和传输协议分开，第一版同时支持两条处理链：

```text
XRobot 24 点全身骨架 -> RP1 body retargeter（GMR 或 HHTools/SOMA）-> RP1 31 维浮动基座参考
XRobot 双腕目标       -> Roboparty 双臂 IK -> 10 维双臂关节参考
```

两条链共享同一个 XR 输入帧、时间戳、新鲜度检查和生命周期管理，但不会混用算法结果或输出协议。

## 2. 完整数据流

```text
XRoboToolkit PC Service
  -> xrobotoolkit_sdk
  -> YAML AcquisitionPlan：在 polling getter 前选择组件与字段
  -> Source: polling / callback / polling_callback
  -> SourceFrame: SDK 原始 xyz + xyzw
  -> XRobotFrameNormalizer
  -> TeleopFrame: 米、wxyz、统一右手坐标、独立组件时间戳
  -> FrameSelector: normalize 后的兼容/防御边界
  -> RP1BodyProcessor（backend: GMR 或 HHTools worker）-> MuJoCo FK -> 内存 raw RobotReference
       -> 异步 Visualization Observer
            -> normalized_body 24 点
            -> scaled_body backend 实际输出的稀疏 retarget 点
            -> robot_reference 31 qpos + 27 FK body
            -> Retarget stream 状态/age/rate
  -> ReferenceSupervisor（独立固定频率线程，负责 GMR 健康/viewer）
       -> 最终 ROS2 Float32MultiArray 或 sim2real ZMQ
       -> 若开启 deploy：DeployReferencePolicy（默认站姿 / start-stop / 100 帧过渡）
            -> 同一 ROS2 Float32MultiArray sink

独立双臂配置：
XRobot head/controllers -> RobopartyArmIKProcessor -> ROS2 JointState
```

RP1 路径中，body retarget producer 不再直接持有机器人输出 sink。它只把成功完成的
重定向结果发布到同进程内存接口；Supervisor worker 仍是最终 ROS2/ZMQ sink 的
owner。通用 profile 由 Supervisor `tick()` 决定发不发；`deploy` profile 改为一直
发布，内容由 `DeployReferencePolicy` 决定。可视化是 raw reference 的旁路，不会
阻塞 Supervisor 的定时检查。

## 3. 输入层

### 3.1 Polling

`XRobotPollingSource` 使用官方 Pybind getter。配置先编译成不可变的
`AcquisitionPlan`，source 在调用每个业务 getter 前检查这份计划；主循环再按
`rate_hz` 主动读取 SDK 当前缓存。因此 polling/polling-callback 模式的字段
`false` 表示该 getter 调用次数为零，而不只是稍后从 `TeleopFrame` 删除。

全身 body 读取前后会检查 body 时间戳；前后不一致时重试。Body 时间戳为 0 时，该检查无法证明 pose 和 IMU timestamp 来自同一帧，逐个读取的手柄按键也不具备组内一致性。UFO 因此要求原生 callback 快照，不使用这些 polling getter。其他 polling 配置中，关闭的字段不会调用对应 getter。

```yaml
input:
  components: [body, controllers, hands]
  head: {pose: false}
  controllers:
    pose: true
    trigger: true
    grip: true
    axis: true
    axis_click: true
    primary: true
    secondary: true
  hands: {pose: true, active: true}
  body:
    pose: true
    velocity: false
    acceleration: false
  motion_trackers:
    pose: false
    velocity: false
    acceleration: false
```

可配置业务字段为：Body 的 pose/velocity/acceleration；Controller 的
pose/trigger/grip/axis/axis_click/primary/secondary；Hand 的 pose/active；Head
的 pose；Motion Tracker 的 pose/velocity/acceleration。字段关闭后 raw key
省略，canonical 合同保留 `None`，不会把“未采集”伪装成真实零值或按钮松开。
结构元数据（availability/count、全局/Body/IMU/Tracker timestamp、Tracker
serial）不开放开关；它们只在相应组件启用时读取，用于一致性、新鲜度和配对。

当前 GMR、Viewer、ROS2 和 ZMQ 输出只消费 Body pose，因此随仓库发布的
profile 都关闭 Body velocity/acceleration。显式设为 `true` 后，如果 SDK 未提供
该导数字段、数组形状错误或含 NaN/Inf，source 会立即打印缺失/无效告警，此后
同一字段每 5 秒最多打印一次，并把该字段降级为 `None`；有效 pose 仍进入
canonical frame。配置加载期会校验 processor、viewer、topic 和安全门的字段依赖，
不允许运行到一半才发现必需 getter 被关闭。为了兼容旧自定义配置，完整省略某个
已选择组件的子表时保留该组件历史上的全 getter 行为；显式子表中未写字段采用保守
默认。随仓 profile 均显式写出每个字段。

当前 `pico_topics.enabled: true` 表示为每个已选 Pico 组件发布完整 topic bundle，
因此 Controller 必须提供 pose 和完整 Joy 字段，Hand 必须提供 active 和 pose；其他
场景下字段可独立关闭。若要只发布 Controller pose 或只发布 Hand active，需要后续再
给 `pico_topics` 增加逐 topic 的 stream mask，不能用缺失值伪造完整消息。

### 3.2 Native callback

`XRobotNativeCallbackSource` 要求 Pybind 提供：

```text
register_frame_callback
clear_frame_callback
has_frame_callback
```

SDK 回调给出 snapshot，adapter 将 snapshot 一次性送入单槽 latest-frame buffer。当前 Axellwppr 构建支持这一接口。Python adapter 会按同一份完整字段计划过滤 snapshot，未选择的数据不会进入 normalize/校验；但现有 native API 没有 field mask，所以关闭字段只能阻止 Python 访问和后续处理，不能阻止 C++ callback 在构造 snapshot 时复制该字段。真正把选择前移到 native getter/解析之前需要扩展 Pybind 的 callback 注册接口。

### 3.3 Polling callback adapter

`PollingCallbackAdapter` 不是厂商原生 callback。它在后台线程中调用 polling getter，比较除 host receipt time 外的完整 `SourceFrame` 内容，跳过完全相同的缓存后以 callback 形式交付。这样上层运行模型可以统一，但底层数据一致性仍然是 polling 语义。

如果 SDK poll 卡住，停止逻辑不会并发关闭 SDK，以避免 native use-after-close。工作线程异常会传播回 runner 主线程。

### 3.4 组件级变化路由

SDK 仍然给出一份 `SourceFrame` 快照，但 runner 不再把整帧更新等同于 Body 更新。
`SourceComponentTracker` 分别维护以下内容指纹：Body、左右 Hand、左右 Controller
pose、左右 Controller joy/button、Head 和 motion trackers。辅助组件指纹不使用
device-wide timestamp，因为 XRobot 会把同一个全局时间同时赋给 Head、Hand 和
Controller；若使用它，一个 Body tick 会被误判成所有组件都更新。

这里的“独立”是同一个 SDK snapshot 内的独立变化检测和调度，不是三条独立 SDK
连接或三个采集线程。Body 有独立 timestamp/IMU timestamp；当前 Hand、Controller
和 Head 没有可靠的独立 timestamp，所以使用内容指纹。完全相同的内容不会发送
heartbeat；在厂商提供独立组件序号或时间戳之前，系统无法只凭相同数值区分“设备
确实静止”和“SDK 缓存冻结”。

Hand 的未知/缺失状态不会伪造为 `active=false`：未知时不发布该侧更新，只有 SDK
明确报告 inactive 时才发布 `false` 和空 pose；active 但 pose 暂缺时保留 active
状态并清空 pose。Controller 缺失也不会补零，订阅端应按接收时间让旧状态过期。

变化路由如下：

- Body 变化：发布 Body topic，只运行声明依赖 Body 的 processor（GMR/SOMA）。
- 某侧 Hand 变化：只发布该侧 Hand active/poses；运行依赖 Hand 的 processor。
- 某侧 Controller joy/button 变化：只发布该侧 joy，不运行 controller-wrist IK。
- 某侧 Controller pose 变化：只发布该侧 pose，并运行依赖 controller pose 的 processor。
- Head 变化：仅触发明确依赖 Head 的 processor，例如启用 head recenter 的 arm IK。

Observer 位于机器人恢复门之前，所以 Body stale 或等待右 A 恢复时，原始 Hand 与
Controller topic 仍可更新。Processor 位于恢复门之后，并按 `update_components`
声明调度。当前没有独立的手指重定向 processor；`RobopartyArmIKProcessor` 在
`wrist_source: hand` 时属于 Hand 消费者。Body topic header 使用
`BodyState.timestamp_ns`，不会借 Controller/Head 推进的整帧全局时间。

右 A 的恢复边沿只解除恢复门，不会把缓存输入强制当成新数据重跑 processor；processor
会等待其依赖组件下一次真实变化。topic observer 仍只收到实际变化的组件集合，不会退回
全量发布并把 YAML 未选择的 Hand/Body 误发成 inactive/empty。Body 经历
`有效 B -> unavailable -> 同一个缓存 B` 时只把 unavailable 转换发布为清空状态；
重现的旧 B，以及设备时间戳倒退的历史 Body，都不会重新发布、运行 GMR 或刷新
Supervisor。非 Supervisor 模式也会在接纳结束断流的新帧之前先检查 host-side gap，
避免新帧提前刷新时钟而掩盖一次超过阈值的停顿。

组件级路由不改变安全时钟：Body freshness 仍只看 Body timestamp、24 个 IMU
timestamp 和 24 点 Body 内容。Hand/Controller 再活跃，也不会刷新 GMR reference
或 Supervisor age。Body 缺失时 source 仍可交付辅助组件，但 Body processor 会被跳过。

当前 `/pico/*` 使用 `BEST_EFFORT + VOLATILE` 且按变化发布，不发送周期 heartbeat。
因此晚加入的订阅者需要等相应组件下一次变化才能收到状态。Controller 的现有消息合同
也没有单独的 valid/active topic；Controller 消失时不会伪造零 pose，订阅端应使用接收
超时清除旧状态。若需要可靠的 late-join/失效语义，应另行增加带 sequence/valid 的状态
消息或定期状态 heartbeat，而不是把它混入 processor 的变化触发逻辑。

双腕 IK 会在任一侧腕部或所需 Head 变化时，用另一侧最近一次有效 pose 重新求解。这是
同步双腕 processor 的 latest-state 语义。由于厂商目前没有左右 Hand/Controller 各自的
可靠时间戳，无法只凭“不变化”区分某侧真的静止与某侧缓存冻结；强制按内容变化超时会把
正常保持不动误判为丢失。需要严格逐侧 freshness 时，必须先从 SDK 获得逐侧 timestamp/
sequence（或加入明确的 tracking-valid heartbeat），再给 processor 做逐依赖 deadline。

## 4. Canonical 数据合同

`SourceFrame` 保留厂商原始坐标与 `xyzw` 四元数；`TeleopFrame` 是处理器使用的统一合同。

核心约定：

- 长度单位固定为米。
- 四元数固定为 `wxyz`。
- SDK pose 输入为 `[x,y,z,qx,qy,qz,qw]`。
- XRobot/Unity 到统一右手坐标的位置转换为 `(x,-z,y)`。
- body 固定 24 个命名节点及顺序。
- active hand 固定 26 个关节点，第 0 点是 wrist。
- head、controller、hand、body 分别保留组件时间戳。
- 拒绝 NaN、Inf、零范数四元数、负时间戳和错误数组长度。

`wrist_source` 必须显式选择 `controller`、`hand` 或 `body`。这避免控制器缓存和手追踪缓存同时存在时静默切换控制源。

## 5. RP1 全身链路

`RP1BodyProcessor` 将 24 点 `BodyState` 对齐后交给可切换的 retarget backend，再拆成
31 维 RP1 合同。YAML 用 `retargeter: gmr | soma` 选择算法，路由名可用
`rp1_body`、`rp1_gmr`（默认）或别名 `rp1_soma`。`outputs.processor` 必须与 `processors` 里的名字一致。

UFO 配置复用 GMR、RP1 模型和 FK，启用 `robot_height_target` 做 IK 后高度修正，须关闭共享的 pelvis XY/yaw 对齐和高度修正。原 UFO 重定向参数及外部消费端要求见 [README](../README.md#连接外部-ufo-rp1-teleop)。

UFO 输出沿用前端计算的 27-body FK：qpos 按 encoder 的 float32 约定取值，FK 结果保留 float64。
预览使用这份结果，encoder 按模型的 25-body 顺序选取并计算速度，不重复调用 FK。
encoder 校验 body 名称、形状、有限值、四元数以及 FK 对应的 qpos；仅提供 qpos 的离线调用仍自行计算 FK。

默认 `gmr` 使用官方 [YanjieZe/GMR](https://github.com/YanjieZe/GMR)（`pyproject.toml`
的 `gmr` extra，pin `bb1bbe40774794fceb2a7c579a3464a28e68c844`）只作为求解器。
官方表只有 `xrobot → unitree_g1`，没有 RP1。不要用 EGalahad/GMR，也不要用官方
`xrobot_to_g1.json` 打 RP1。`create_rp1_gmr` 会把本仓库的 MJCF / IK JSON 注入
`ROBOT_XML_DICT` 与 `IK_CONFIG_DICT["xrobot"]`，再调用：

```text
GeneralMotionRetargeting(
  src_human="xrobot",
  tgt_robot="rp1_3_24dof"   # 注入后的登记名，不是官方内置机器人
)
```

构造时必须同时提供 `robot_xml` 和 `ik_config`。运行时用 `import_gmr_solver()`
只加载 `motion_retarget` 和 `params`，不执行官方包根（包根会导入 torch、
imageio 和 MuJoCo viewer）。官方 GMR 的 git 树很大；`uv sync --extra gmr`
如果中途断开，可重试，或对同一 SHA 做 `git clone --filter=blob:none` 再
`uv pip install --no-deps`。

`soma` 并不接入官方 77 关节 soma-retargeter。它把对齐后的 24 点映射到 HHTools
canonical 名字（Pelvis→hips，Spine3→chest，Left_Shoulder→left_shoulder），在独立的
Python 3.12 进程里跑 `NewtonBasicPipeline`，再按关节**名字**重排回本仓库的 31 维合同。
主进程禁止 `import hhtools`。live 默认 `apply_feet_stabilizer: false`，以及
`clip_floor_snap` / `foot_clamp_anti_float` / `foot_clamp_anti_penetration`
均为 false（在 teleop `soma:` YAML 里改，不改 HHTools `robot.yaml`）。
2 帧窗口上的 clip snap / anti-float 会把腾空脚贴回 `z=0`。
live 默认 `persist_ik_solver: true`：worker 复用同一次 `run()` 里建好的 Newton
solver，连续进数时不再 `solver.reset()`，只解当前帧；丢跟踪仍会清状态并
warmup。实现只在本仓库 worker 里包一层，不改 HHTools 源码。

两种 backend 都必须返回严格的 31 维 qpos：

```text
root position 3 + root quaternion wxyz 4 + RP1 joint position 24
```

进入 retargeter 前，`LiveBodyAligner` 会执行 pelvis XY/yaw 连续对齐，并按配置执行
`none`、`per_frame` 或 `bootstrap` 最低高度处理。当前两份 body-only 配置采用
`bootstrap`、30 帧和 0.01 m 最低点，行为与 sim2real 实时入口一致。

ROS2 wire contract 本身只需要这 31 个值。当前 ROS2 配置仍启用 FK，因为三层
浏览器可视化需要同一 qpos 对应的 27 个机器人 body 位姿。

sim2real ZMQ 输出需要机器人 link 位姿，因此启用 `build_fk_reference: true`。`MuJoCoFKReferenceBuilder` 会：

- 验证模型 `nq == 31`。
- 验证唯一 free joint 占据 qpos 0:7。
- 验证 24 个电机关节名称、顺序和 qpos 地址。
- 按 sim2real canonical 顺序解析 27 个机器人 body，排除 `world`。
- 每帧执行 `mj_forward`，生成 `body_pos_w[27,3]` 和 `body_quat_w[27,4]`。

RP1 ZMQ 默认绑定 `tcp://*:28701`，发送无 topic 前缀的单帧 JSON，字段为：

```text
seq
publish_t_ns
smplx_t_ns
pico_recv_time_ns
motion_first_frame
joint_names
body_names
joint_pos
body_pos_w
body_quat_w
```

该合同与 `sim2real-rp1` 的 `RealtimeMotionBuffer` 对齐。

## 6. Roboparty 双臂链路

`CalibratedArmTargetMapper` 从选定的左右 wrist pose 构造两个机器人腰部坐标系下的 4x4 末端目标。

标定参数包括：

- `robot_R_source`: XR canonical 坐标到机器人腰部坐标的 3x3 旋转。
- `waist_offset_m`: 腰部平移偏置。
- `recenter_head_translation`: 是否先减去头部位置。
- `left_local_rotation/right_local_rotation`: 可选末端局部轴修正。
- `wrist_source`: controller、hand 或 body。

旋转矩阵必须有限、正交且行列式接近 1。开启 head recenter 但没有 head pose 时会拒绝求解。

处理器懒加载 Roboparty 的 `RPOArmIK`，调用：

```text
solve_ik(left_target_4x4, right_target_4x4)
```

输出是 10 个双臂关节位置及可选 effort。为保持当前 Roboparty 行为，索引 4 和 9 的位置/effort 被强制锁为 0。

ROS2 输出为 `sensor_msgs/JointState`：

```text
topic: /joint_ref_states
name: left_motor0..4, right_motor0..4
position: 10
velocity: 可选
effort: 可选
```

ZMQ 双臂输出默认绑定 `tcp://*:28702`，使用通用 `RobotReference` JSON。当前 Roboparty deploy 没有对应的 ZMQ subscriber，因此这个接口适合新建下游，不能替代现有 `/joint_ref_states` consumer。

## 7. ROS2 模式

配置文件：`configs/teleop_ros2.yaml`。当前首测配置只启用
`body -> rp1_gmr`（默认 `retargeter: gmr`），并额外读取 controller 按键用于人工恢复门；controller 不进入
retargeter 或输出消息。该配置不读取 hand/head，也不初始化双臂 IK。把同一路由上的
`retargeter` 改成 `soma` 并填写 `soma.calibration` / `soma.python` 即可换 HHTools，
不必改 ROS2 话题或 31 维合同。

输出：

```text
/tracking/current_reference  std_msgs/Float32MultiArray  31 values
```

该 publisher 使用 `KEEP_LAST(1) + BEST_EFFORT + VOLATILE`，与当前部署侧 latest-reference 消费方式匹配。

启动：

```bash
./scripts/run_ros2.sh
```

## 7.1 RP1 deploy inference 配置

给 `rp1_deploy_new` 的 `motion_tracking_teleop` 推理用的是另一份 profile，不要和通用
`configs/teleop_ros2_28dof.yaml` 混用。

```text
配置：configs/rp1_deploy/teleop_ros2_28dof.yaml
启动：./scripts/rp1_deploy/run_local.sh
SOMA：configs/rp1_deploy/teleop_ros2_soma_28dof.yaml
启动：./scripts/rp1_deploy/run_local_soma.sh
话题：/tracking/current_reference  std_msgs/Float32MultiArray  35 values
QoS：KEEP_LAST(21) + RELIABLE + VOLATILE
频率：50 Hz，启动后一直发布（先发 idle stand）
服务：/start_teleop  /stop_teleop  (std_srvs/Trigger)
按键：右 primary 或键盘 A 上升沿开始，左 primary 或键盘 X 上升沿回到默认站姿
过渡：100 帧，yaw/XY 对齐，保留源 Z
超时：GMR/XR 超过 1000 ms 后过渡回默认站姿
```

Supervisor 仍然只看 GMR 健康，不负责最终推理话题。deploy 策略读
`latest_reference()`，即使 Supervisor 因 200 ms stale 停发，推理侧也会继续收到
idle 或正在过渡的参考。ZMQ 配置不会进这条推理合同。

本机不要同时再跑 `rp1_deploy_new/tools/start_rp1_motion_tracking_teleop_local.sh`，
否则会有两个 publisher 抢同一个话题。机器人上的
`start_rp1_motion_tracking_teleop.sh` 仍由 `rp1_deploy_new` 启动。
`ROS_DOMAIN_ID` 必须和机器人一致。脚本自动加载 Humble 或 Jazzy，并使用
`configs/rp1_deploy/fastdds_profile.xml`。在启动命令后加 `--check` 可检查配置、
依赖和 SDK，无需启动遥操作。

## 8. ZMQ 模式

配置文件：`configs/teleop_zmq.yaml`。当前首测配置只发布 RP1 的 sim2real motion payload，不再打开双臂 28702 socket。

启动：

```bash
./scripts/run_zmq.sh
```

可覆盖 endpoint：

```bash
export RP1_ZMQ_ENDPOINT='tcp://*:28701'
```

## 8.1 单独双臂 ROS2 配置

`configs/teleop_dual_arm_ros2.yaml` 只启用 `head + controllers -> roboparty_arm_ik`，并按照原 Roboparty 合同以 QoS depth 10 向 `/joint_ref_states` 发布 `sensor_msgs/JointState`。消息包含 10 个 position、10 个零 velocity 和 IK/RNEA 返回的 effort。它不读取 body、不运行 GMR，也不打开 ZMQ socket。

该配置初始 disarmed，右控制器 A 使能发送、B 停止发送。配置中的 identity rotation 和 zero waist offset 只是占位，必须完成 XRobot controller 到机器人腰部坐标系的实测标定后才能连接机器人。

## 8.2 三层浏览器可视化

ROS2 和 ZMQ 两份 RP1 配置都会启动同一套 `mujoco + mjviser + viser` 浏览器
viewer，默认地址为 `http://localhost:8080`。它是控制管线的旁路 observer，
不改变 `/tracking/current_reference` 或 28701 的 wire contract。

只显示以下三层，不读取或显示 SDK 原始坐标层：

- `normalized_body`：完成 Unity/XRobot 到统一右手坐标、米和 wxyz 转换后的 24 点；尚未做 pelvis 对齐和 retarget 缩放。
- `scaled_body`：完成 pelvis XY/yaw 对齐、最低高度处理和 backend 比例/IK offset 后，由 backend 实际输出的稀疏 retarget 点。Viewer 按 canonical PICO 顺序直接显示这些点，不再要求补齐 24 点，也不要求某个固定脊柱关节必须是直接目标。metadata 中的 `direct_ik_mask`（兼容旧 key `direct_gmr_mask`）与 `completion_method` 和稀疏点数组等长；当前点均标记为直接 retarget 数据。
- `robot_reference`：同一帧的 RP1 31 维 qpos，以及使用所选 MJCF 做 `mj_forward` 得到的 27 个 `body_pos_w/body_quat_w`。

机器人模型由 `configs/robots/rp1_24dof.yaml` 选择。该文件给出 MJCF、24 个
关节的严格顺序、27 个 FK body 的严格顺序和预留的相机目标；启动时会与
MJCF 逐项校验。为保持固定世界坐标，当前不启用 mjviser 的场景跟随。
可用 `RP1_VISUALIZATION_CONFIG` 指向另一份机器人配置，但该配置
必须与 body processor 的 `robot_xml` 指向同一个 MJCF，避免显示模型与控制模型不一致。

observer 使用单槽 latest-only 缓存：控制线程只替换最新 snapshot，MuJoCo 和
浏览器通信在独立线程中执行。浏览器慢或没有客户端不会积压控制帧；默认
`required: false` 时 viewer 线程故障以及 producer 侧 scaled/robot snapshot 打包
异常都只丢弃当前显示帧，不中断 ROS2/ZMQ 输出，也不丢弃已经生成的有效 reference。
`required: true` 则仍保留严格失败语义。sim2real wire contract 所需的 FK reference
不是可选显示数据；FK 失败仍会丢弃该 processor 的当前 reference，但下一帧继续尝试。

Viewer 还显示三个彼此独立的状态区：

- `Retarget stream`：raw retarget reference 是否持续产生、上一秒的 reference age 最大值、结果频率和 sequence。
- `Pipeline`：PICO Body 输入 / retarget producer 当前是否等待数据。
- `Supervisor`：最终机器人输出是 active、blocked 还是 held；该栏也按状态着色。

`Retarget stream` 的实时状态使用以下颜色：`STARTING` 灰色，age 小于
`delayed_after_ms` 时 `LIVE` 绿色，进入 delayed 阈值后为黄色，达到
`stale_after_ms` 后为红色。即使完全没有新 snapshot，viewer 线程也会按
`render_hz` 重新计算 age，因此状态会自行从绿变黄再变红。阈值直接继承顶层
`supervision` 配置，避免 UI 与最终输出采用两套判断。

`reference age max (1 s)` 每秒更新一次，显示上一完整、不重叠的一秒窗口中的最大
reference age；第一秒尚未结束或还没有结果时显示 waiting。age 使用本机 monotonic
时钟，表示距离最近一次新 snapshot 提交给 viewer 的时间，并非网络延迟、GMR 单帧耗时
或端到端延迟。新结果到来前也累计旧 age，因此不会漏掉两次 viewer 刷新之间的峰值；
长时间断流会按每秒边界继续累积。数值颜色根据该窗口最大值判断，实时 state/error
仍按 render_hz 更新，所以恢复后可能出现 state 已为绿色、上一秒 max 仍为红色。
这只影响显示统计，不改变安全阈值、处理/发布频率或恢复门。统计只驻留内存，不落盘，
下一窗口覆盖前一窗口；程序重启后重新统计。

同一面板还显示两项独立的、每秒更新一次的统计：

- `PICO input age max (1 s)`：当前本机 monotonic 时间减去最近一次观测到新
  Body 的本机 monotonic 时间，表示 PICO Body 输入多久没有更新。Body timestamp、
  IMU timestamp 或 Body pose 内容任一变化才刷新这个时刻；重复读取同一份缓存、
  仅 Hand/Controller 更新或全局 timestamp 变化都不会刷新它。设备 timestamp
  仅用于识别变化，不与本机时间作差，也不依赖设备与电脑时钟同步；没有设备
  timestamp 时仍可根据 Body 内容变化识别新观测，但无法区分完全静止与冻结缓存。
  在新 Body 到来前累计旧 age，并在一秒边界取峰值；Body 缺失或停止更新时 age
  继续增长，尚未观测到首个 Body 或首个完整窗口未结束时显示 N/A。
  接入点在 latest-frame 缓冲之前，因此消费线程跳帧不会丢掉已观测到的峰值。
  这里测量的是 Python source 的输入更新空档，不是传输延迟或 C++ 真正收包时间。
- `GMR solve time max (1 s)`：底层 GMR `retarget()` 调用开始到返回/抛异常的
  本机耗时，使用 `perf_counter_ns`。不包含初始化、前置 Body alignment、FK、
  scaled snapshot、viewer 或 ROS/ZMQ 发布。失败的求解尝试也计时；未调用 GMR
  的帧不采样。窗口归属以 processor 完成后上报时刻为准。

两项都显示上一完整、不重叠的一秒窗口的最大值。PICO input age 在首帧之后即使
没有新输入也会继续增长，与 reference age 的统计方式相同。GMR 仍按该秒上报的
有效求解耗时取最大值；后续 FK 或可视化跨过秒边界时，该次耗时会记入上报时
所在的后一秒，测得的数值不变。GMR 在该秒没有有效样本时显示
`N/A (no valid sample)`，不沿用更早的数值；求解挂住时应结合实时 STALE/ERROR
与 reference age 判断，不能把 N/A 当成 0 ms。两项不改变安全门控，也不自动写入
磁盘。非 GMR 后端不会被标为 GMR 耗时。

Viewer 的地面固定为世界坐标系 `z=0` 的 XY 平面，并在 `(0, 0, 0)` 显示
独立的世界坐标轴。mjviser 的 `camera_tracking_enabled` 默认关闭，因为该功能
会把整个 MuJoCo 场景平移到被跟踪 body，而不仅是移动相机；开启它会让机器人
root 看起来成为世界原点。机器人 mesh、normalized 24 点人体数据、稀疏 scaled 点和 27 个 FK 点均保持
`robot_reference` 的真实世界坐标，不施加仅用于显示的落地偏移。机器人显示
高度严格取 31 维 qpos 的 floating root `qpos[2]`；地面、脚部几何或包围盒
不会反向修改 root 高度。

## 9. 发送门控与断流处理

PICO 按键见 [pico_buttons_zh.md](pico_buttons_zh.md)。

普通 `teleop_ros2.yaml` / `teleop_zmq.yaml` 使用 `command_gate: always` 让 retarget producer 正常工作，
最终发送门由 `ReferenceSupervisor` 独立管理。输入同时读取 controllers，但控制器
不进入 retargeter 或输出协议，只用于断流后的人工恢复门。机器人侧的 policy enable、
LB 或急停仍必须保持可用。

在这两份普通配置中，按下左控制器主键 `X` 的上升沿会进入 `MANUAL_STOP`。此时 retarget、FK 和
三层 viewer 继续更新，但 Supervisor 的 `tick()` 始终返回空，因此不会再调用
ROS2/ZMQ `publish()`；即使配置为 `hold_last`，人工停止也不会继续发送旧帧。
左 X 与右 A 同帧时停止优先。恢复必须先松开左 X，并让右 A 在停止后经历
`release -> rising edge`；同时还必须存在新鲜 raw reference。控制器短暂缺失被视为
unknown，不会伪造一次 A release。

这一按键映射与 `rp1_deploy` 相同，但动作按本项目需求采用真正停止发布。
`rp1_deploy` 当前默认 `vr_stop_behavior: transition_to_default`，实际会过渡到默认姿态
并继续发布；只有其 `stop_publish` 行为才与这里的传输阻断一致。未来实现
`return_default` 时应作为另一种显式策略，不能与 `MANUAL_STOP` 混在一起。

`teleop_ufo.yaml` 使用 `supervision.controller_stop: false`，将 PICO 按键交给外部消费端。原生输入回调直接发布按键，随后更新 Supervisor 恢复门，不等待参考编码的输出锁；网页/终端门控仍通过输出锁串行化。退出与按键发送共用控制发布锁，保证停止通知是最后一条控制消息。按键区别见本节开头的说明，消息与时效约定见 README。

框架仍支持 `command_gate: controller`。以后启用双臂或 controller 组件时，可恢复右 A armed、右 B disarmed 的发送门控。

安全超时分为：

- `startup_timeout_ms`: 等待第一帧，当前 body-only 配置为 60000 ms。
- `freshness_timeout_ms`: 输入侧判断 Body 是否继续产生新帧，当前为 200 ms。
- `supervision.delayed_after_ms`: raw retarget reference 延迟告警阈值，当前为 100 ms。
- `supervision.stale_after_ms`: 最终输出过时阈值，当前为 200 ms。
- `supervision.output_rate_hz`: Supervisor 检查并输出最终 reference 的频率，当前为 50 Hz。
- `supervision.stale_action`: 当前为 `stop`，过时后停止最终 ROS2/ZMQ 发布；也支持显式 `hold_last`。

Body 新鲜度只使用 Body 自身时间戳、24 个 IMU 时间戳和 24 点内容，绝不使用仍可能由头显或控制器推进的设备级全局时间戳。pipeline 按处理器声明的依赖组件调度：body retargeter 只响应 body；双臂响应配置指定的 wrist source，并在启用 head recenter 时响应 Head。配置加载还会验证这些输入已被 YAML 选中。控制器或 Hand 仍更新但 Body 冻结时，对应原始 topic/processor 可以继续更新，GMR 与 Supervisor 仍会 fail closed。

输入 Body 过时后，retarget producer 暂停求解，并通知处理器重置连续状态；Supervisor
线程仍按固定频率独立运行。启用了 pelvis 连续对齐的配置在恢复时重新锚定；backend 的重置按各自实现处理。UFO 的 GMR 配置保留 IK 状态及高度标定值，重启前端才重新标定。当前 `stop` 策略会停止最终参考发送，但不会销毁 SDK、Viewer 或 ROS/ZMQ transport。新的 Body 数据返回后，retargeter 生成新的 raw reference 并更新 viewer；这不等于最终参考输出已经恢复。

Supervisor 在第一次发生 stale 后保持 `WAIT_REARM`。它必须观察到 PICO 右手 A
在断流后松开，再接受新的 A 上升沿；该请求可以在 Body 恢复之前或之后锁存。
只有“已有新鲜 raw reference”和“已有 A 恢复请求”同时成立，最终 ROS2/ZMQ 才恢复。
断流前缓存或持续按住的 A 不会解锁，右 B 会取消待处理请求。该机制只是应用层
人工恢复门，不能
重建被其他 SDK 客户端抢占的 `WatchServerFeedback`；此时必须先恢复 SDK feedback，
按键事件才能到达当前进程。

最终一次 route fan-out 与按键状态转换由同一把锁串行化。已经进入 ROS/DDS 或
ZMQ 中间件队列的消息无法撤回，但普通配置的左 X 处理返回后不会再开始新的参考 publish，多 sink
也不会出现同一周期只发送一部分的情况。

任意 sink 打开失败时，已打开的 sink 会逆序关闭。退出或异常时，即使某个 source/sink 关闭失败，也会继续清理其余资源。

## 10. 资产目录

机器人描述和 GMR IK 表放在仓库内的 `assets/`，启动时不再依赖
`active-adaptation` 或 `sim2real-rp1` 的外部路径。

```text
assets/robots/<name>/     机器人描述包（MJCF / URDF / meshes）
assets/gmr/               GMR IK 配置
```

当前 RP1 描述来自 `rp1_description`，位于
`assets/robots/rp1_description/`。GMR、MuJoCo FK 和浏览器 viewer 默认使用：

```text
assets/robots/rp1_description/mjcf/robot_24dof.teleop.xml
assets/gmr/xrobot_to_rp1_24dof.json
assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml
assets/gmr/xrobot_to_rp1_28dof.json
```

24-DoF 输出是 31 维（3+4+24）；28-DoF 在左右腕增加 yaw/pitch，输出是 35 维（3+4+28）。
GMR 28-DoF 重映射表把 PICO `Left_Wrist`/`Right_Wrist` 绑到 `left_wrist_yaw_link` /
`right_wrist_yaw_link`。SOMA 28-DoF 用 HHTools 的 SMPL 标定
（`configs/soma/rp1_28dof_retarget_calibration_smpl.yaml`），输出按 28 个关节名重排。
Live PICO 的 scaler rest 默认是 bind T-pose（从骨长重建侧平举），不用进场第一帧。

`robot_24dof.teleop.xml` 基于上游 `robot_24dof.xml`：保留官方 mesh 与 24 个
电机关节，补上 sim2real 的 `left_toe_link` / `right_toe_link`，并把
`wrist_joint` / `wrist_link` 改成 policy 合同中的 `wrist_roll` 名称。
上游原版 MJCF/URDF 仍保留在同一目录，可供对照或其它工具使用。

可用环境变量覆盖默认路径：`TELEOP_ASSETS`、`RP1_ROBOT_XML`、
`RP1_GMR_IK_CONFIG`、`RP1_VISUALIZATION_CONFIG`，以及 28-DoF 的
`RP1_28DOF_ROBOT_XML`、`RP1_28DOF_GMR_IK_CONFIG`、`RP1_28DOF_VISUALIZATION_CONFIG`。YAML 里未设置这些变量时，
会回退到上述仓库内路径。`retargeter: soma` 时还需要 `HHTOOLS_PYTHON`（能 `import hhtools` 的解释器）
和 `RP1_SOMA_CALIBRATION`（默认 `configs/soma/rp1_28dof_retarget_calibration_smpl.yaml`，
`reference: smpl`，从 HHTools `configs/robots/rp1/retarget_calibration_smpl.yaml` 同步）。

PICO 站立 / 动作 clip 用一条命令录制并转成 HHTools NPZ（主进程 3.10 环境，不 import hhtools）：

```bash
./scripts/record_pico_npz.sh --name calib_stand --duration 5   # 默认先倒计时 5s 再录；--delay 0 立刻开始
```

输出在 `data/pico/npz/<name>.npz`（HHTools 骨架，canonical 名 + xyzw）和
`data/pico/raw/<name>.npz`（本仓库 24 点、wxyz）。已有 raw 文件可
`--from-raw` 只做转换。HHTools Web 打开 NPZ 后，Reference pose 选 `smpl`。
流程见 `data/pico/README.md`。

增加其它机器人时，把描述包放到
`assets/robots/<name>/`，再增加一份 `configs/robots/*.yaml` 并指向对应 MJCF。

## 11. 运行前置条件

启动脚本会检查模型路径与 Python 模块，但不会代替外部服务：

- XRoboToolkit PC Service 必须已经运行。
- PICO 必须连接 PC Service。
- 全身模式需要 Pico Swift tracker 已连接、校准并启用 body tracking。
- Body-only Python 环境需要 XRobot binding；默认 GMR 路径还需要官方
  `general_motion_retargeting.motion_retarget`（`uv sync --extra gmr`）以及本仓库
  的 `robot_xml` / `ik_config`。`retargeter: soma` 时主进程仍是 3.10，HHTools 在
  `HHTOOLS_PYTHON` 子进程中加载。ZMQ FK 还需要 MuJoCo，ROS2 模式还需要 rclpy 和
  std_msgs。
- 启动脚本默认使用本仓库 `.venv`，不再回落到 `sim2real-rp1` 的 pico 环境。
- 只有启用 `roboparty_arm_ik` 时，才需要 Roboparty XR 仓库、CasADi、Pinocchio 和双臂坐标标定。

`uv sync --extra gmr --extra zmq --extra viewer` 加上系统里的 `xrobotoolkit_sdk`
即可启动当前 body-only GMR 配置。双臂模式仍缺少 CasADi、Pinocchio 和持久化
Roboparty 仓库。

## 12. 当前尚未实现

- native SDK getter 本身永久阻塞时仍无法由 Python watchdog 抢占；当前重连机制覆盖正常的 device unavailable / frame pause / device return。
- Supervisor 与 retarget producer 在同一进程但不同线程。可抛出的单帧 GMR/FK 异常会记录为 `worker_runtime_error`，丢弃该 processor 的当前 reference，并从下一帧继续；其他 processor 不受影响。短故障保留 retarget 连续性，连续失败超过 freshness 阈值后只重置一次 processor/aligner 连续性。没有新 reference 时 Supervisor 会自然进入 delayed/stale/idle/stop，恢复后仍遵守 re-arm。初始化、freshness、encoder 和 sink 错误仍是 fatal。native SDK 崩溃、进程崩溃、native hang 或长时间独占 GIL 无法由这个 Python 异常边界隔离；需要覆盖这些故障时应再拆独立进程。
- `worker_runtime_error` 通过 stderr 和 observer 诊断旁路报告，字段包含 `processor`、`stage`、`sequence_id`、`source_timestamp_ns` 与异常类型/文本；它不会混入 `RobotReference` 列表或发送给 Supervisor。
- Supervisor 的过时策略仍只有 `stop` 与 `hold_last`。给推理用的默认站姿和 100 帧回默认由 `deploy` profile 单独实现，不改 Supervisor 状态机。
- 双臂 ZMQ 的 Roboparty deploy consumer。
- 真机状态反馈到双臂 IK 的闭环 warm start。
- 碰撞、工作空间、加速度和 jerk 约束。
- 数据录制与严格多传感器同步。
- 多处理器并行执行和 deadline 统计。

因此当前版本是完整的统一数据、算法适配和传输框架，但在完成标定和上述真机安全项前，应只用于离线测试和仿真验证。
