# RoboParty Teleop 架构说明

## 1. 目标与边界

`roboparty_teleop` 将输入采集、数据标准化、多通道重定向算法、进程隔离执行、运行时监督/部署状态机、可视化观测与传输协议解耦，支持在统一配置框架下按通道自由组合：

```text
PICO (24 点全身 / 26 点手部 / 手柄 / 头显) 或 PN-Link (100 Hz 惯性全身 + 手套)
  ├─ channels.body        -> GMR | PN-Mink | FRAX | SOMA        -> RP1 24-DoF (31-D) / 28-DoF (35-D) [+ sparse5 (42-D)]
  │                       -> none                               -> 人体关节位姿（ros2_human_pose）
  ├─ channels.left_hand   -> controller | dexpilot | none       -> RP-Hand 左手 6 路整数指令 [0, 10000]
  └─ channels.right_hand  -> controller | dexpilot | none       -> RP-Hand 右手 6 路整数指令 [0, 10000]
```

各通道共享同一套 canonical 数据合同、组件级变化检测、新鲜度检查与生命周期管理，且彼此保持独立算法与输出契约；输出的启停由 `ReferenceSupervisor` 决定，身体和每只手各有一个；同时支持可选的 `deploy` 平滑站姿混合、`visualization` 三层 3D 预览、`pico_topics` 原始话题桥接以及 `recording` 远端录制控制。

---

## 2. 完整数据流

```text
Option B YAML (input / runtime / channels / deploy / visualization / pico_topics / recording)
  -> AcquisitionPlan（polling 模式下在调用 SDK getter 前过滤组件与字段）
  -> Source：
       ├─ PICO: XRobotPollingSource / XRobotNativeCallbackSource / PollingCallbackAdapter
       └─ PN-Link: PNLinkPollingSource（100 Hz UDP SDK 或离线 JSONL 回放）
  -> SourceFrame（厂商原生坐标与四元数）
  -> SourceComponentTracker（组件级变化检测：Body / 左手 / 右手 / 左手柄 / 右手柄 / Head / Trackers）
  -> Normalizer：XRobotFrameNormalizer / PNLinkFrameNormalizer
  -> TeleopFrame（米、wxyz、统一右手系、独立组件时间戳）
  -> FrameSelector（normalize 后的防御边界）
  -> 依赖路由分发（Observer 与 Processor 始终运行，不受启停影响）：
       ├─ [旁路] pico_topics（/pico/* 原始 ROS 2 话题）
       ├─ [旁路] recording（独立 ROS 2 Context 后台线程 RecordingController，监听 B/Y 边沿）
       ├─ channels.body -> RP1BodyProcessor（GMR / PN-Mink / FRAX / SOMA / none）
       │    ├─ Execution Lane：inproc | spawn | external_python（二进制管道 IPC）
       │    ├─ MuJoCo FK -> 内存 raw RobotReference（31-D / 35-D + 27/31 刚体位姿；none 只含人体关节位姿）
       │    └─ [旁路] 异步 Viser / MuJoCo Viewer（normalized / scaled / robot_reference + 健康/录制面板）
       └─ channels.left_hand / right_hand -> RPHandProcessor（controller / dexpilot / none）
            └─ Execution Lane：inproc | spawn | external_python -> 6 路整数计数 [0, 10000]
  -> ReferenceSupervisor（启停判断，身体和每只手各一个）-> SupervisedOutputWorker（独立输出线程）：
       ├─ 普通模式（fixed_rate 或 event_driven）：ROS 2 Float32MultiArray / ROS 2 人体关节位姿 /
       │    sim2real ZMQ / ROS 2 DexHand / UFO Latent
       └─ deploy 模式（身体固定频率 + reliable_history_21）：DeployReferencePolicy
            （空闲站姿 / 100 帧平滑过渡）-> ROS 2 /tracking/current_reference [+ sparse5]
```

只要配置了输出，Supervisor 就自动启用。主循环只有一个（`UnifiedTeleopRunner._run_input_loop`）：重定向 producer 不持有输出 sink，只将有效参考写入同进程内存接口；输出线程是最终 ROS 2 / ZMQ sink 的唯一 owner。Supervisor 决定实时参考能否放行；`deploy.enabled` 只决定机器人如何运动。普通模式下，未放行的输出直接不发送（支持 `fixed_rate` 定时发布或 `event_driven` 事件驱动立即发布）；`deploy` 模式下身体始终按 `output_rate_hz`（随仓配置为 50 Hz）持续发布，由 `DeployReferencePolicy` 生成空闲站姿、过渡插值或实时参考。可视化、录制与 `/pico/*` 原始话题均为旁路，不受 Supervisor 启停影响，也不阻塞控制与发布线程。

---

## 3. Option B 六段式（+ 可选录制）配置与 Schema 自省

仓库所有随附 YAML 均采用 **Option B 通道结构**（同时向后兼容旧版顶层 `processing:` / `outputs:` / `safety:` / `supervision:`、`input.components`、`input.pn` 与 `source: xrobot`）：

| 顶层段落 | 核心职责 |
| --- | --- |
| `input` | 输入源（`source: pico \| pnlink`）、采集驱动（`mode: polling \| callback \| polling_callback`）、`rate_hz`、`input.pnlink` 网络/回放参数，以及统一采集矩阵 `input.capture` |
| `runtime` | 统一旧版 `safety` + `supervision`：`publish_mode`（`fixed_rate \| event_driven`）、`output_rate_hz`、`startup_timeout_ms`、`freshness_timeout_ms`、`delayed_after_ms`、`stale_after_ms`、`stale_action`、`rate_window_s`、`controller_stop` |
| `channels` | 按物理通道组织重定向、执行隔离与输出：`body`、`left_hand`、`right_hand`；仅采集/自检模式可写 `channels: {}` |
| `deploy` | 真机平滑过渡与空闲站姿状态机：`enabled`、`idle_preset`（`rp1_28dof_stand \| rp1_28dof_default`）、单字段站姿覆盖、在线偏置、`transition_steps`、`/start_teleop` 与 `/stop_teleop` 服务 |
| `visualization` | Viser / MuJoCo 3D 可视化：`enabled`、`robot_config`、`port`、`render_hz`、`required`、`layers` |
| `pico_topics` | 同进程 `/pico/*` 原始 ROS 2 话题桥接与自定义话题名覆盖 |
| `recording`（可选） | 远端 ROS 2 录制客户端配置：`enabled`、`task`、`start_service`、`stop_service`、`status_topic`、`status_timeout_s`、`request_timeout_s` |

### 环境变量语法、JSON Schema 与 CLI 自省

- **环境变量展开**：支持 `${VAR}`（严格模式；`roboparty_teleop/paths.py` 中登记的仓库资产变量自动回退至仓库内路径）、`${VAR:-default}`（未定义或空串回退）与 `${VAR-default}`（仅未定义回退）。
- **全量参考模板**：[`configs/reference.full.yaml`](../configs/reference.full.yaml) 本身是一份可直接加载的权威 Option B 完整配置模板。
- **Draft-07 JSON Schema**：[`roboparty_teleop/config_schema.py`](../roboparty_teleop/config_schema.py) 生成 [`configs/schema/teleop_config.schema.json`](../configs/schema/teleop_config.schema.json)（单元测试保证代码与 Schema 零漂移），并通过 `.vscode/settings.json` 自动绑定至各 YAML 目录。
- **CLI 自省命令**：
  - `python -m roboparty_teleop --describe [PATH]`：按路径查询字段类型、枚举值与中文说明（如 `--describe input.capture`、`--describe channels.body`、`--describe recording`）。
  - `python -m roboparty_teleop --show-effective --config <yaml>`：展开变量与默认值，输出最终生效的完整 YAML。

---

## 4. 输入层

### 4.1 Polling（PICO / XRobot）

`XRobotPollingSource` 使用官方 Pybind getter。配置加载期先编译成不可变的 `AcquisitionPlan`，source 在调用每个业务 getter 前检查该计划，主循环按 `input.rate_hz` 主动读取 SDK 缓存。因此 `polling` / `polling_callback` 模式下，设为 `false` 的字段对应 getter 调用次数严格为零。

全身 body 读取前后会检查 body 时间戳，不一致时重试。Body 时间戳为 0 时无法证明 pose 和 IMU timestamp 来自同一帧，逐个读取的手柄按键也不具备组内原子一致性；因此 UFO 等强同步场景强制要求原生 `callback` 快照。

Option B 规范下，`input.capture` 支持三种写法（随仓配置文件统一使用写法 A 完整矩阵；写法 B 支持 `[pose]` / `true` / `false` 简写；省略 `capture` 时按启用通道与观测器自动推导最小必需集合）：

```yaml
input:
  source: pico
  mode: polling
  rate_hz: 50
  capture:
    body:            { pose: true,  velocity: false, acceleration: false }
    controllers:     { pose: true,  trigger: true,   grip: true,   axis: true,  axis_click: true,  primary: true,  secondary: true  }
    hands:           { pose: true,  active: true  }
    head:            { pose: false }
    motion_trackers: { pose: false, velocity: false, acceleration: false }
```

可配置业务字段涵盖 5 类组件共 16 个布尔开关：Body（`pose` / `velocity` / `acceleration`）、Controller（`pose` / `trigger` / `grip` / `axis` / `axis_click` / `primary` / `secondary`）、Hand（`pose` / `active`）、Head（`pose`）与 Motion Tracker（`pose` / `velocity` / `acceleration`）。关闭的字段在 raw 帧中省略，在 canonical 合同中保持 `None`，绝不伪装成真实零值或按键松开。结构元数据（availability/count、全局/Body/IMU/Tracker timestamp、Tracker serial）不开放业务开关，仅在对应组件启用时读取。

当前全身重定向、Viewer、ROS 2 与 ZMQ 仅消费 Body pose，因此随仓配置默认关闭 Body velocity/acceleration。显式开启导数字段时，若 SDK 未提供、形状异常或含 NaN/Inf，source 会限频告警（首次立即提示，随后同字段每 5 秒最多一次）并将其降级为 `None`，不影响有效 pose。配置加载期会严格校验各通道、viewer、`pico_topics`、Supervisor 与 `recording` 所需的输入字段（例如 PICO 源配置了输出时要求采集 `controllers.primary`，未启用 `deploy` 时还要求 `controllers.secondary`；启用 `recording.enabled: true` 且为 PICO 源时要求采集 `controllers.secondary`）。

### 4.2 Native Callback

`XRobotNativeCallbackSource` 要求 Pybind 暴露以下三个接口：

```text
register_frame_callback
clear_frame_callback
has_frame_callback
```

SDK 回调给出完整 snapshot，adapter 将其送入单槽 latest-frame buffer，并按 `AcquisitionPlan` 在 Python 侧过滤未选字段（注：现有 native Pybind API 尚无 C++ 侧 field mask，关闭字段阻止 Python 访问与下游处理，但 C++ 构造 snapshot 仍包含全量数据）。

### 4.3 Polling Callback Adapter

`PollingCallbackAdapter` 在后台线程中调用 polling getter，比较除 host receipt time 外的完整 `SourceFrame` 内容，跳过完全相同的缓存后以 callback 形式交付。底层数据一致性仍为 polling 语义；若 SDK poll 阻塞，停止逻辑不会并发关闭 SDK 以避免 native use-after-close，后台异常会传播回 runner 主线程。

### 4.4 组件级变化路由

`SourceComponentTracker` 在单份 SDK snapshot 内分别维护 Body、左右 Hand、左右 Controller pose、左右 Controller joy/button、Head 和 Motion Trackers 的内容指纹。辅助组件指纹不使用 device-wide 全局时间戳，避免 Body 推进误触发所有辅助组件。

- **Body 变化**：发布 Body topic，只触发依赖 Body 的处理器（GMR / PN-Mink / FRAX / SOMA）。
- **某侧 Hand 变化**：只发布该侧 Hand active/poses，并触发依赖该侧 Hand 的处理器（如 `RPHandProcessor` `dexpilot` 模式）。
- **某侧 Controller joy/button 变化**：发布该侧 joy，触发依赖按键/扳机的处理器（如 `RPHandProcessor` `controller` 模式）。Supervisor 与 `recording` 的按键由采集线程直接读取，不等待求解。
- **某侧 Controller pose 变化**：发布该侧 pose，并触发依赖 controller pose 的处理器。
- **Head 变化**：仅触发明确依赖 Head 的处理器。

Observer 与 Processor 都不受 Supervisor 启停影响。Body 新鲜度严格只看 Body 时间戳、24 个 IMU 时间戳和 24 点 Body 内容；Hand/Controller 活跃绝不会延长 Body 有效期或刷新 Supervisor age。

### 4.5 PN-Link 输入源（`input.source: pnlink`）

[`roboparty_teleop/sources/pnlink.py`](../roboparty_teleop/sources/pnlink.py) 接入诺亦腾 Perception Neuron Link（PN-Link / Axis Studio）100 Hz 惯性全身与数据手套动捕流：

- **随仓附带 SDK**：实时模式（`provider: sdk`）在运行时懒加载 `mocap_api.py`（及可选 `mocap_main_base.py`），查找顺序为 `input.pnlink.sdk_dir`、环境变量 `PN_RP1_SDK_DIR`、随仓 [`roboparty_teleop/vendor/pnlink/`](../roboparty_teleop/vendor/pnlink/ORIGIN.md)。随仓动态库支持 Linux x86_64 / arm64，来源与供应商条款见 `ORIGIN.md`。
- **无 SDK 离线回放**：配置 `provider: jsonl` 与 `replay_path`（可选 `loop_replay: true`）即可在无供应商 SDK 环境下重放录制流。
- **采集与标定按键**：键盘线程通过 `request_command` 登记 N/F/C/R，由采集线程的 `poll()` 发送命令并处理回执。启动时自动开始采集（`auto_start_capture`）；C 先触发站姿过渡，到位后倒计时 `calibration_delay_s` 秒再标定。F/C/R 执行期间丢弃姿态并忽略 A。
- **网络预检与坐标转换**：`validate_pn_network` / `preflight_pn_network` 校验单播 IPv4 端点、端口范围与本机 UDP 绑定可用性（配置文件中 `10.42.0.101` / `10.42.0.202` 仅为局域网示例默认值）；`PNLinkFrameNormalizer` 完成局部骨骼树到世界系的正运动学展开（21 个身体关节点 + 左右各 20 个手指关节点）及 PN 原生轴（`+X 左 / +Y 上 / +Z 前`）到统一右手系（`+X 前 / +Y 左 / +Z 上`）的旋转映射。
- **运行热键代际号（generation）**：支持 `c`/`0`/`o`/`z` 等校准/归零命令触发 generation 递增，通知下游重置连续求解器状态。

---

## 5. Canonical 数据合同

`SourceFrame` 保留厂商原始坐标；`TeleopFrame` 是全部处理器消费的统一合同：

- 长度单位固定为**米**，四元数固定为 **`wxyz`**，统一右手系。
- XRobot/Unity 位姿 `[x, y, z, qx, qy, qz, qw]` 经位置映射 `(x, -z, y)` 及对应基变换转入统一右手系。
- PICO Body 固定 24 个命名节点及顺序；active Hand 固定 26 个关节点（第 0 点为 wrist）。
- PN-Link Body 包含 21 个命名节点（`PN_BODY_JOINT_NAMES`），Hand 包含每侧 20 个命名手指节点。
- Head、Controller、Hand、Body 分别保留组件时间戳。
- 严格拒绝 NaN、Inf、零范数四元数、负时间戳和非法数组长度。

---

## 6. RP1 全身重定向链路与 Execution Lanes

`RP1BodyProcessor` 将 `BodyState` 经可选 `LiveBodyAligner`（pelvis XY/yaw 连续对齐 + `none` / `per_frame` / `bootstrap` 最低高度处理）后送入可插拔后端，输出严格的 **31 维（24-DoF：`3 + 4 + 24`）** 或 **35 维（28-DoF：`3 + 4 + 28`）** `qpos` 及 MuJoCo FK 刚体位姿参考。`retargeter: none` 不求解，只输出对齐后的人体关节位姿。

未放行期间，启用 `align_pelvis_xy_yaw: true` 的配置会保持骨盆 XY/yaw 不变，因此走动后按 A 不会使骨盆位置跳变；关节角仍可能跳变，只有 `deploy` 会平滑过渡。

### 6.1 全身后端矩阵（`channels.body.retargeter`）

| 后端 | 内部处理器名 | 典型执行模式 | 核心机制与资产 |
| --- | --- | --- | --- |
| `gmr` | `rp1_gmr`（UFO 为 `rp1_body`） | `inproc` | 锁定官方 [`YanjieZe/GMR`](https://github.com/YanjieZe/GMR)（`bb1bbe40774794fceb2a7c579a3464a28e68c844`），经 `import_gmr_solver()` 仅加载 `motion_retarget` / `params` 并动态注入仓库内 RP1 MJCF 与 `assets/gmr/xrobot_to_rp1_{24dof,28dof,ufo}.json` |
| `pn_mink` | `rp1_body` | `spawn` | 面向 PN-Link 的微分 QP IK（Mink + `daqp` / `quadprog` / `proxqp` / `osqp`），启动校验标定与资产 SHA-256（`assets/pn/pn_axis_to_rp1_28dof_*.json`），关闭额外 pelvis/高度对齐（由 PN 标定接管） |
| `frax` | `rp1_gmr` | `external_python`（`.venv-frax`） | 复用与 GMR 完全一致的 IK JSON 目标（`GMRTargetMapper`），替换求解器为单步微分 QP（ElastiQP），将关节限位、地面（`floor: auto` 或固定米数）与全身碰撞球自碰撞（`assets/frax/rp1_28dof_spheres.yml` + `assets/robots/rp1_description/urdf/rp1.urdf`）作为显式约束；丢跟踪首帧迭代至收敛 |
| `soma` | `rp1_gmr` | `external_python`（`HHTOOLS_PYTHON`） | 映射 24 点至 HHTools canonical 关节名并在独立 Python 3.12 进程运行 `NewtonBasicPipeline`，按关节名重排回 RP1 合同；默认 `persist_ik_solver: true`、`apply_feet_stabilizer: false`、`clip_floor_snap: false` |
| `none` | `rp1_body` | `inproc` | 不加载任何 IK 求解器，不输出机器人关节；只输出对齐后的人体关节，可接 `ros2_human_pose` 或通用 `zmq`，接机器人关节输出会在加载时报错 |

### 6.2 骨架统一（`channels.body.retarget.skeleton`）

不同操作员的 PICO 骨架大小不同。骨架统一在贴地对齐之前处理 24 个关节的位置，旋转不变，对所有后端和 `ros2_human_pose` 生效；`/pico/*` 原始话题和录制文件不受影响。只支持 `input.source: pico`。

| 方式 | 做法 | 适用 |
| --- | --- | --- |
| `none`（默认） | 使用 PICO 原始骨架 | 保持原有行为 |
| `uniform_scale` | 所有位置乘 `0.794 / 操作员腿长`，身材比例不变 | 驱动 RP1 |
| `standard_bones` | 骨盆位置乘同一比例，每根骨换成模板长度，方向不变；双手位置会移动，合掌等接触动作会变形 | 输出人体关节，或策略直接读人体姿态 |

腿长是 PICO 关节的髋到膝加膝到踝，左右平均，在第一帧可用数据上测定，之后不变。重新校准、重新穿戴或换人后须重启程序；腿长变化超过 2% 时会拒绝该帧，启用 `deploy` 时机器人回到站姿。

各后端的配套设置：

- **28-DoF 的 `gmr` / `frax`**：`actual_human_height` 必须为 `1.70`（否则加载时报错），并把 `min_link_height_m` 设为 `-0.015`；沿用 `-0.15` 时参考姿态会低约 11 cm。
- **`soma`**：本身已按操作员骨长归一，无需开启。
- **24-DoF**：没有标定过配套身高，不要套用 `1.70`。

模板 `assets/pico/standard_skeleton.json` 取自一名操作员的一段站立录制，左右取平均，不是人群平均，也不是 SMPL。需要改标准腿长或换模板时写成对象：

```yaml
skeleton: {method: standard_bones, leg_length_m: 0.794, template: "${TELEOP_ASSETS}/pico/standard_skeleton.json"}
```

新增方式：在 `processors/body_skeleton.py` 写一个带 `name` 和 `process(body)` 的类，加入 `SKELETON_METHODS`，再运行 `python -m roboparty_teleop.config_schema --write` 更新配置 Schema。

### 6.3 执行通道（Execution Lanes）与二进制 IPC

[`roboparty_teleop/runtime/lanes.py`](../roboparty_teleop/runtime/lanes.py) 与 [`binary_ipc.py`](../roboparty_teleop/runtime/binary_ipc.py) 为通道处理器提供三种统一隔离模型（通过 `channels.<name>.execution` 配置字符串简写或 `{ mode, python, timeout_ms, startup_timeout_ms }`）：

- **`InprocLane` (`inproc`)**：同进程直接调用，最低延迟，适合 GMR 与 `controller` 手部映射。
- **`SpawnLane` (`spawn`)**：使用当前 Python 解释器拉起独立 `spawn` 子进程，通过二进制管道传递 NumPy 数组与元数据（`MSG_FRAME` / `MSG_RESULT` / `MSG_ERROR` / `FLAG_RESET`），隔离 GIL 竞争与求解器崩溃，适合 `pn_mink` 与 `dexpilot`。
- **`ExternalPythonLane` (`external_python`)**：使用指定外部 Python 解释器拉起独立子进程，并自动清理宿主 `PYTHONPATH`（`hhtools_worker_env`），彻底隔离 Ubuntu 22.04 ROS 2 Humble 系统 Python 3.10 与 Python 3.12 求解器环境（如 FRAX / JAX、HHTools、独立 DexPilot 环境）。

### 6.4 MuJoCo FK、ZMQ、人体关节位姿与 UFO 编码接口

- **MuJoCo FK（`MuJoCoFKReferenceBuilder`）**：启动时校验模型 `nq`（24-DoF 为 31、28-DoF 为 35）、唯一 free joint 位于 `qpos[0:7]`、电机关节名称与地址严格一致，每帧 `mj_forward` 生成 27（24-DoF）或 31（28-DoF）个 `body_pos_w` / `body_quat_w`。
- **sim2real ZMQ（`sim2real_zmq`）**：默认绑定 `tcp://*:28701`，发送无 topic 前缀的单帧 JSON（`seq`, `publish_t_ns`, `smplx_t_ns`, `pico_recv_time_ns`, `motion_first_frame`, `joint_names`, `body_names`, `joint_pos`, `body_pos_w`, `body_quat_w`），要求 `build_fk_reference: true`。
- **人体关节位姿（`ros2_human_pose`）**：发布 `sensor_msgs/MultiDOFJointState`。`joint_names` 为关节名（PICO 24 个，PN-Link 21 个）；`transforms` 是各关节在 `header.frame_id` 坐标系中的位姿（米、`xyzw`），不是相对父关节的位姿；`header.stamp` 为本机接收时间。位姿未按机器人尺寸缩放。最小配置：

  ```yaml
  input: {source: pico, mode: polling}
  channels:
    body:
      retargeter: none
      output: {type: ros2_human_pose, topic: /human/body_reference, qos: reliable_latest}
  ```

  有重定向器的 `body` 通道也可以在机器人输出之外再加一个 `ros2_human_pose`，但不能与 `deploy.enabled: true` 同用。该输出同样等待 A，且没有站姿；接收端须自行实现超时与平滑。通用 `zmq` JSON 也可携带同一数据（字段 `human_pose`）。目前仓库没有机器人侧接收端。
- **UFO 隐向量输出（`ros2_ufo_latent`）**：复用 24-DoF GMR、float32 qpos 约定的 27-body float64 FK 与 ONNX Backward Encoder，输出 `/ufo/live_z` 与 `/ufo/pico_control`；完整参数、校验与外部部署契约详见 [`docs/ufo_teleop.md`](ufo_teleop.md)。

---

## 7. RP-Hand 灵巧手通道（`channels.left_hand` / `channels.right_hand`）

[`roboparty_teleop/processors/rphand.py`](../roboparty_teleop/processors/rphand.py)（`RPHandProcessor`，内部路由名 `rp_hand_left` / `rp_hand_right`）支持三种模式，均输出对应手侧的 **6 路 `[0, 10000]` 整数电机计数**（`finger11`, `finger12`, `finger21`, `finger31`, `finger41`, `finger51`）：

1. **`controller`**：同进程读取 `frame.controllers[side]` 的 trigger / grip，按 `configs/hands/controller.yaml` 映射为 6 路计数。
2. **`dexpilot`**：将 PICO 26 关节（`pico_hand.py`）或 PN-Link 20 关节（`pn_hand.py`）转为腕部局部 6 关键点 `(6, 3)`，经懒加载 Pinocchio/NLopt DexPilot 求解器（`dexpilot.py`，支持 `thumb_flexion_side_coupling` 拇指侧摆-弯曲耦合与可配 `max_solve_time_s` / `low_pass_alpha`）求解，再经 `HandCountMapping` 转为 6 路整数计数。支持 `inproc`、`spawn` 与 `external_python` 三种执行通道。
3. **`none`**：透传空操作，不加载任何手部求解器。

配套输出 `ros2_dexhand`（`Ros2DexHandSink`）以 `std_msgs/Int32MultiArray`（默认 QoS `reliable_latest`：`RELIABLE / KEEP_LAST(1) / VOLATILE`）发布至 `/dexhand_left/cmd` 与 `/dexhand_right/cmd`。每只手有自己的 `ReferenceSupervisor`：A / X 同时作用于身体和双手，断流则各自判断（`runtime.hand_stale_after_ms`，默认 PN-Link 300 ms、PICO 1000 ms）。启用 `deploy` 时，[`HandOutputPolicy`](../roboparty_teleop/deploy/hands.py) 让双手在启动后张开，A 后用 0.3 秒过渡到跟随，X 后用 0.3 秒张开（`deploy.hand_stop: hold` 改为不发送）。某只手的数据无效或断流时只停这只手并保持姿势，重新按 A 才恢复。未启用 `deploy` 时没有张开姿势和过渡，只在放行期间每条新指令发送一次。`spawn` 与 `external_python` 手部求解进程会去掉 ROS 的 Python 路径和 `LD_LIBRARY_PATH`，避免加载 ROS 自带的 Pinocchio。

---

## 8. 传输模式、Deploy 与三层浏览器可视化

### 8.1 通用 ROS 2 / ZMQ / 模块化组合模式

- **通用全身 ROS 2**（`configs/teleop_ros2.yaml`、`teleop_ros2_28dof.yaml`、`teleop_ros2_frax_28dof.yaml`）：向 `/tracking/current_reference` 发布 `std_msgs/Float32MultiArray`（24-DoF 31 维 / 28-DoF 35 维），默认 QoS `best_effort_latest`（`BEST_EFFORT / KEEP_LAST(1) / VOLATILE`）。
- **PN-Link 全身 ROS 2**（`configs/teleop_ros2_pnlink_28dof.yaml`）：启用 `deploy` 状态机，以 50 Hz、`reliable_history_21` 持续发布站姿或跟随参考，终端 `A` / `X` 触发 100 步平滑过渡；`A` 还要求已开始采集且没有命令在执行。
- **模块化全身 + 灵巧手**（`configs/teleop_modular_pico_body_hands.yaml`、`teleop_modular_pnlink_body_hands.yaml`）：同时运行 `body` + `left_hand` + `right_hand`。两个配置都启用 `deploy`：启动后先发布站姿，`A` 用 2 秒过渡到跟随，`X` 退回站姿；身体固定 50 Hz 发布，灵巧手启动后张开，A / X 各用 0.3 秒过渡到跟随或张开。PICO 配置另设 `runtime.publish_mode: event_driven`，手部指令算出后立即发送。
- **ZMQ 仿真输出**（`configs/teleop_zmq*.yaml`）：默认绑定 `tcp://*:28701`（可用 `RP1_ZMQ_ENDPOINT` 覆盖），输出 `sim2real` JSON。

### 8.2 RP1 Deploy 推理与 Sparse5 模式

`configs/rp1_deploy/teleop_ros2_28dof.yaml`（GMR，`./scripts/rp1_deploy/run_local.sh`）与 `teleop_ros2_soma_28dof.yaml`（SOMA，`run_local_soma.sh`）面向真机部署策略推理：

- **话题与 QoS**：`/tracking/current_reference`（`std_msgs/Float32MultiArray`，35 维，强制 `reliable_history_21`：`RELIABLE / KEEP_LAST(21) / VOLATILE`），启动后持续以 50 Hz 发布（初始为空闲站姿，由 `deploy.idle_preset: rp1_28dof_stand` 生成，支持单字段覆盖与仅作用于实时帧的在线偏置微调）。
- **状态过渡与服务**：右 A / 键盘 A / `ros2 service call /start_teleop std_srvs/srv/Trigger '{}'` 启动 100 帧（2 秒）平滑过渡至实时参考（XY/yaw 对齐，保留源 Z）；左 X / 键盘 X / `/stop_teleop` 或数据中断达到 `runtime.stale_after_ms`（200 ms）后，用 2 秒平滑退回空闲站姿。没有新鲜数据时按 A 会被忽略，服务返回失败及原因。右 B 在 deploy 配置中不影响启停。
- **Sparse5 扩展**：`./scripts/rp1_deploy/run_sparse5.sh`（或 `--sparse5 [--sparse5-view]`）在同一 ROS 节点同步发布 42 维 `/tracking/sparse5_reference`（按 PartyMimic 顺序打包 6 个刚体的 `x, y, z, qw, qx, qy, qz`：`base_link`, `waist_yaw_link`, `left_wrist_pitch_link`, `right_wrist_pitch_link`, `left_ankle_roll_link`, `right_ankle_roll_link`），并在独立端口（默认 `http://127.0.0.1:8081`）提供 5 点预览。该模式只发送身体；配置含手部通道时会打印手部输出已关闭。
- 脚本默认加载 `rmw_fastrtps_cpp` 与 `configs/rp1_deploy/fastdds_profile.xml`；追加 `--check` 可仅做环境与 SDK 预检。切勿在同机重复启动外部部署发布器争抢 `/tracking/current_reference`。

### 8.3 三层浏览器可视化（Viser + MuJoCo）

本地浏览器 viewer（默认 `http://localhost:8080`）作为单槽 latest-only 异步旁路 observer 运行，不阻塞控制线程也不改变 wire contract。默认 `visualization.required: false` 时，viewer 异常或展示数据打包失败仅降级丢弃显示帧，不中断主输出。

支持按 `visualization.layers` 独立开关 5 类图层（其中核心三层对齐同一帧）：

- `pico_body` / `normalized_body`：统一右手系、米、`wxyz` 标准化后的 24 点人体骨架；可选叠加 `pico_hands`（26 点双手）与 `pico_controllers`。
- `scaled_body`：经 pelvis 对齐、高度策略和缩放后的稀疏 retarget 目标点（不伪造非目标关节）。
- `robot_reference`：同一帧的机器人 `qpos` 及 MuJoCo FK 刚体位姿（保持世界坐标系真实高度，`z=0` 地面固定，禁用 `camera_tracking_enabled` 场景平移）。

侧边栏独立展示状态与每秒滑动窗口统计：

- **`Retarget stream`**：`STARTING`（灰）、`LIVE`（绿，`< delayed_after_ms`）、`DELAYED`（黄）、`STALE/ERROR`（红，`>= stale_after_ms`）；含 `reference age max (1 s)`、`PICO input age max (1 s)` 与 `GMR solve time max (1 s)`（使用本机 `monotonic` / `perf_counter_ns`，仅驻留内存，不改变安全门控）。
- **`Pipeline`**：输入/重定向生产端状态。
- **`Supervisor`**：显示状态、操作提示与最终输出（普通配置为 active / blocked / held，deploy 配置为 following / stand pose），独立着色；状态变化同时打印到终端。
- **`录制 / Recording`**（启用 `recording.enabled: true` 时自动挂载）：只读录制状态、时长计时器与异常告警。

---

## 9. 运行时监督、事件驱动发布与启停规则

按键映射总览见 [`docs/pico_buttons_zh.md`](pico_buttons_zh.md)。

只要配置了输出，Supervisor 就自动启用，并要求有且仅有一个启用中的 `body` 通道。Option B 在顶层 `runtime:` 下统一配置监督与安全阈值（兼容旧版 `safety:` / `supervision:`）：

- `runtime.publish_mode`：`fixed_rate`（按 `output_rate_hz` 固定频率 tick）或 `event_driven`（每次新参考到达即刻唤醒发布线程，降低多通道端到端延迟）。`deploy.enabled: true` 时身体始终固定频率发布，`event_driven` 只表示跟随中的手部指令算出后立即发送，张开与过渡仍按 `output_rate_hz`。
- `runtime.startup_timeout_ms`：等待首帧超时（随仓实时配置常用 60000 ms）。
- `runtime.freshness_timeout_ms`：输入新鲜度超时，超过后重置重定向连续状态（默认 200 ms，须 `>= stale_after_ms`）。
- `runtime.delayed_after_ms` / `runtime.stale_after_ms`：延迟告警（100 ms）与过时停发（200 ms）阈值，viewer、Supervisor 与 `deploy` 共享同一配置。
- `runtime.stale_action`：`stop`（过时即停发，推荐默认）或 `hold_last`；仅用于未启用 `deploy` 的配置，`deploy` 断流后总是退回站姿。
- `runtime.controller_stop`：是否允许 PICO 左 X 停止输出（PICO 默认 `true`；PN-Link 无手柄及 UFO 外部接管按键时设为 `false`）。终端与网页的 `X` 不受此项影响。

启停与断流语义：

- **启动 (`WAIT_START`)**：输出初始锁定，收到新鲜数据后提示按 A 开始。例外：唯一输出为 `ros2_ufo_latent` 的配置启动即放行。
- **A 的规则**：右 A 须先松开再按下，且按下时存在新鲜数据；否则本次按键被忽略并打印原因，不会留到数据恢复后生效。按住左 X 时 A 无效；跟随中再按 A 只恢复因断流停下的手，不影响仍在跟随的部分。未启用 `deploy` 且未启用录制的配置中，按住右 B 时 A 也无效。
- **直接请求**：终端 `A` / `X`、网页 Start / Stop 按钮与 `/start_teleop`、`/stop_teleop` 服务遵循同样的规则，手柄没有数据时也可用。PN-Link 还要求已开始采集且没有命令在执行。

- **手动停止 (`MANUAL_STOP`)**：左 X 上升沿立即停止实时参考（retarget 与 viewer 继续更新，即使配置 `hold_last` 也不重发旧帧；左 X 与右 A 同帧时停止优先）。普通配置停止发布，`deploy` 配置平滑退回站姿。恢复须松开左 X，再松开并重新按右 A。
- **过时等待恢复 (`STALE` -> `WAIT_REARM`)**：Body 过时后停止实时参考并重置重定向连续状态（UFO 保留 IK 状态与高度基线直至重启）；新 Body 返回后求解与 viewer 自动恢复，但最终输出仍保持阻断，直到再次按 A。没有输出的纯预览配置在数据恢复后自动继续，无需按 A。
- **单帧异常边界**：单帧重定向/FK 可抛出异常记录为结构化 `worker_runtime_error`（含 `processor`, `stage`, `sequence_id`, `source_timestamp_ns` 与异常详情），丢弃该帧并从下一帧恢复；短故障保持连续性，持续超过 freshness 阈值时重置一次连续状态。初始化、首帧超时、编码和 sink 错误仍为 fatal。
- **串行化与资源清理**：路由 fan-out 与按键状态切换共享同一把锁，保证多 sink 同周期一致，且 X 处理完成后不再发送实时参考；任一 sink 打开失败时逆序关闭已打开 sink，退出时尽力清理全部资源。

---

## 10. 可选远端录制模块（`recording:`）

[`roboparty_teleop/recording/`](../roboparty_teleop/recording/__init__.py) 提供与主控制循环完全解耦的远端 ROS 2 数据采集录制控制：

- **独立 ROS 2 线程与上下文**：`RecordingController`（[`client.py`](../roboparty_teleop/recording/client.py)）仅在专属后台守护线程中运行 `SingleThreadedExecutor`，使用独立的 `rclpy.context.Context` 并懒加载 `rclpy` 与外部 `capture_recorder` 消息/服务接口（`RecordingStatus` / `StartRecording` / `StopRecording`），未启用 `recording.enabled: true` 时零额外依赖。
- **请求关联状态机**：每次开始录制生成唯一 `request_id`（UUID），追踪 `unknown` / `idle` / `starting` / `recording` / `saving` / `error` 及 `stop-after-start` 挂起态；状态心跳超时（`status_timeout_s`，默认 3.0 s）时仅标记断联，绝不擅自假设远端已停止录制。
- **手柄触发与优先级**：PICO 模式下监听 `right.secondary`（右 **B**，开始录制）与 `left.secondary`（左 **Y**，停止并保存）上升沿（同帧按下时 **Y 优先于 B**）；启用录制后右 B 只用于开始录制，不影响 Supervisor 启停。
- **安全退出约定**：退出遥操作进程时，客户端仅关闭本地后台线程与 ROS 上下文，**绝不擅自向远端发送未授权的停止请求**，录制生命周期由操作员显式按下 Y 键掌控。
- **Viser 状态面板**：[`panel.py`](../roboparty_teleop/recording/panel.py)（`RecordingPanel`）在启用 `visualization` 时自动挂载只读「录制 / Recording」面板，实时显示连接态、录制状态、时长计时器与缺失话题警告。

---

## 11. 资产目录与离线评测工具

全部内置机器人与重定向资产集中于 `assets/` 与 `configs/`（环境变量未设置时由 `roboparty_teleop/paths.py` 自动回退仓库默认路径）：

```text
assets/
  robots/rp1_description/   RP1 24-DoF / 28-DoF MJCF、URDF 与网格
  gmr/                      GMR / FRAX 共用 IK 映射 JSON（24dof / 28dof / ufo）
  frax/                     FRAX 28-DoF 碰撞球配置（rp1_28dof_spheres.yml）
  pico/                     骨架统一的骨长模板（standard_skeleton.json）
  pn/                       PN-Link 操作员与中立姿态标定 JSON
  hands/rphand/             RP-Hand 纯运动学 URDF 与主动/被动耦合表
configs/
  reference.full.yaml       Option B 全量参数参考模板
  schema/                   Draft-07 JSON Schema（teleop_config.schema.json）
  robots/                   24-DoF / 28-DoF 关节与 FK 拓扑配置
  hands/                    RP-Hand controller 与 DexPilot 配置（PICO / PN-Link）
  soma/                     HHTools SMPL 标定 YAML
  rp1_deploy/               真机 deploy 配置与 Fast DDS XML
```

配套离线工具：

- `./scripts/record_pico_npz.sh --name <clip> --duration 5`：录制原始 24 点 NPZ（`data/pico/raw/`）并转换为 HHTools NPZ（`data/pico/npz/`），流程见 [`data/pico/README.md`](../data/pico/README.md)。
- `.venv/bin/python scripts/compare_body_retargeters.py`：离线回放同一 PICO 片段，量化比较多个配置/后端的跟踪误差、关节限位、脚底高度、自碰撞、平滑度与单帧耗时。
- `.venv/bin/python scripts/replay_retarget_viewer.py`：浏览器并排 3D 回放人体骨架与多后端重定向结果（默认 `http://localhost:8090`，结果缓存在 `output/retarget_replay/`）。
- `.venv/bin/python scripts/generate_rp1_frax_spheres.py`：修改 MJCF 胶囊体后重新生成 FRAX 碰撞球 YAML。

---

## 12. 运行前置条件与已知边界

### 运行前置条件

- **无硬件开发与单测**：仅需 `uv sync --locked --extra test`（加 `--extra gmr --extra viewer --extra zmq` 可运行 GMR、ZMQ 与离线回放预览），直接执行 `.venv/bin/python -m pytest -q`。
- **PICO 实时遥操作**：需运行 XRoboToolkit PC Service、连接头显并启用人体/手部跟踪，且已在 `.venv` 中编译固定版本 `xrobotoolkit_sdk`；ROS 2 模式需系统安装 Humble/Jazzy。
- **PN-Link 实时动捕**：默认使用随仓 SDK，需配置正确网段；换用其他 SDK 版本时导出 `PN_RP1_SDK_DIR`（离线 `jsonl` 回放不加载 SDK）。
- **可选后端**：FRAX 需运行 `./scripts/setup_frax_env.sh` 创建 `.venv-frax`；SOMA 需独立 `HHTOOLS_PYTHON` 环境；RP-Hand DexPilot 需 `--extra dexpilot`；远端录制需系统存在 `capture_recorder` ROS 2 接口包；UFO 需外部 ONNX 权重与配套部署端。

### 当前已知边界

- 原生 C++ SDK getter 若在底层永久阻塞，Python watchdog 无法强行抢占（常规 device unavailable / 暂停 / 重连由超时与重连逻辑覆盖）。
- 同进程 `inproc` 模式下，native 崩溃或长时间独占 GIL 无法被 Python 异常边界隔离；需要强隔离的求解器应配置 `execution: spawn` 或 `execution: external_python`。
- `runtime.stale_action` 本身仅提供 `stop` 与 `hold_last`；空闲站姿与平滑退回由独立的 `deploy` 状态机实现。
- 尚未包含：`ros2_human_pose` 的机器人侧接收端、在线加速度/jerk 显式轨迹约束，以及跨异构传感器硬件时钟同步。

在完成完整标定、仿真验证与独立机器人侧物理急停检查前，请勿直接将输出连接至真机。
