# Part V | 后端功能与交付方案

[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)

- **目标**: 定义支撑 Part IV 的模块, 状态模型, 接口, 部署和测试方案.
- **输入**: Part II 的系统事实, Part III 的业务规则, Part IV 的前端能力需求.
- **输出**: 可分期实现和验证的后端设计.
- **关联**: 本 Part 是设计与交付视角; 现场操作仍以 Part I 为准, 业务语义以 Part III 为准.

## 5 后端功能

本节面向**后端和前端开发者, 以及产品设计者**, 作为后端**总架构与交付概览**, 说明第 4 节三个页面背后的后端: 它由哪些模块组成, 各模块**负责什么, 不负责什么**, 模块之间如何协作, 以及如何**复用 `rp_teleop` 现有实现而不改变其行为**. 前端只渲染状态, 发送意图; 规则, 判定, 顺序, 防错和状态推导都在后端.

已落地的模块详细设计按 `app/backend/docs/` 拆分并严格以生产代码为准, 本节保留总体架构, 跨模块协作, 尚未拆分的模块设计 (数据页 B7/B8/B9, 设置页诊断与配置) 以及部署交付方案:

- **采集模块后端 (已实现, 以 `app/backend/src/rp_app/` 生产代码为准)**: [capture.md](../backend/docs/capture.md)

> **本节起点**: 第 4.8 节"前端依赖后端提供的能力"中的 8 项清单.
> **本节终点**: 每项能力都有明确的责任模块, 数据来源, 接口形态和降级方式. 前端不需要知道环境变量, ROS, SSH, 目录结构和命令行参数.

### 5.1 设计目标与原则

后端要同时满足三件事: **把第 1 - 3 节的人工流程变成可靠的自动流程**, **让第 4 节的前端几乎不含业务逻辑**, **不破坏 `rp_teleop` 已经验证过的实现**.

| 原则 | 做法 | 带来的效果 |
| --- | --- | --- |
| **权责单一** | 每个模块只有一个变化原因. **一个事实只有一个写入者**, 与 `rp_teleop` 的单写者风格一致(2.4, 2.6) | 出问题时知道该看哪个模块, 修改不会波及其他模块 |
| **复用而不重写** | 对 `rp_teleop` 的入口做适配(启动脚本, `transfer.py`, `replay.py`, `smooth_recording.py`), 不复制它们的规则: 删除规则, 哈希校验, 录制请求关联, 回放缓存签名 | 规则只有一份, 不会出现"页面和 `./record` 行为不一致" |
| **前端无逻辑** | 后端直接给出**当前主动作, 每个动作是否可用及原因, 是否需要确认, 异常文案(对象 + 问题 + 下一步)** | 前端不拼状态, 不判顺序, 不维护状态机 |
| **事实与派生分离** | 适配层只发布自己观察到的**事实**; 就绪, 流程步骤, 阶段, 待办计数等**派生状态**由持有规则的领域模块计算 | 换一种采集设备或数据来源时, 规则不用改 |
| **机器数据以文件为准, 业务数据以库为准** | 不把 `session.json`, `report.json` 的内容复制进库, 只存业务信息和引用, 以录制编号关联 | 没有"两份数据不一致"的问题; 库损坏不影响数据 |
| **注册式扩展** | 输入设备, 检查项, 长任务类型, 质检项, 清理范围都是注册项 | 新增能力不修改已有模块, 前端按列表渲染 |
| **如实表达边界** | 后端不提供也不伪装急停; 无法确认的事实标为"未知"(如机器人是否执行了目标); 不替使用方给出数据质量阈值 | 与 2.6, 2.12, 3.6.1 一致, 不制造安全错觉 |
| **故障隔离与降级** | 模块独立失败, 只影响自己的域, 并向前端说明 | 板端离线时本机回放, 质检, 清理照常可用(4.5.1) |

**后端不做的事**:

| 不做 | 原因 | 谁来做 |
| --- | --- | --- |
| 机器人上电与急停 | 物理上电与急停只能在机器人旁完成, 网页按钮不等于急停(1.4, 2.6, 3.2) | 板端操作员现场执行; 网页端仅可经 B4 SSH 通道执行白名单操作: 启停板端服务(`start_rp1_teleop.sh` / `stop_rp1_teleop.sh`, 启动时临时透传一次性 sudo 密码且不落盘/不入日志)以及分步调用白名单 `std_srvs/Trigger` 服务(使能/双手回零, 复位关节, 推理启停, 失能), 且不把 screen 会话或服务回执当作实时健康状态, 准备清单与收尾仍需现场人工确认(见[采集页准备清单](../frontend/docs/capture/design.md#51-准备清单), [结束批次向导](../frontend/docs/capture/design.md#结束批次向导-5-步)与[采集模块后端设计 §4](../backend/docs/capture.md#4-机器人链路板端服务与分步使能-b4)) |
| 急停, 停止机器人 | 当前没有软件急停, 软件开关也不等于停机(2.6) | 板端手柄 / 急停 |
| 备份, 上传到团队存储 | 当前系统不提供(3.5.6) | 数据管理员, 后端只记录"已留存"标记 |
| 质检阈值判定, 训练数据转换 | 阈值由数据使用方决定(3.5.3) | 数据使用方 |
| 多用户账号, 远程多机部署 | 现场是单机单操作端(4.3) | 通过"操作端令牌"保证同一时刻一个操作端 |

### 5.2 总体架构

#### 分层与模块

后端分为**接入层, 领域层, 平台层, 适配层**. 依赖只能**自上而下**: 适配层不知道页面存在; 领域层不直接操作 ROS, SSH 或解析 repository 文件格式, 通过适配层取得规范化事实. 本机录制文件也经录制数据适配器读取, 不由 B7 / B8 直接解析目录和 JSON.

```mermaid
flowchart TB
    FE["<b>前端</b> 采集 / 数据 / 设置<br/>只渲染状态, 发送意图"]

    subgraph ACC["接入层"]
        B1["<b>B1 接入网关</b><br/>REST + WebSocket<br/>操作端令牌 · 命令回执 · 预览反代"]
    end

    subgraph DOM["领域层 (业务规则在这里)"]
        B5["<b>B5 就绪与诊断</b><br/>检查项 · 人工确认 · 一键自检"]
        B6["<b>B6 采集编排</b><br/>批次 · 段 · 流程步骤 · 守卫 · 验收"]
        B7["<b>B7 录制库</b><br/>合并板端与本机 · 阶段 · 下一步动作"]
        B8["<b>B8 质检</b><br/>L1 - L4 · 结论 · 回放视图"]
    end

    subgraph PLAT["平台层 (无业务规则)"]
        B2["<b>B2 状态中枢</b><br/>事实汇聚 · 增量推送"]
        B9["<b>B9 任务引擎</b><br/>队列 · 锁 · 进度 · 续传"]
        B10["<b>B10 存储与配置</b><br/>记录单库 · 设置 · 覆盖层"]
    end

    subgraph ADP["适配层 (对接 repository 与机器人)"]
        B3["<b>B3 遥操服务</b><br/>进程 · 命令 · 设备 · 遥测"]
        B4["<b>B4 机器人链路</b><br/>ROS 探针 · SSH 通道"]
        ADP_DATA["<b>录制数据适配器</b><br/>目录 / JSON / repository 工具<br/>→ 规范化录制事实"]
    end

    EXT1["rp_teleop 遥操进程<br/>(五个进程, 键盘 / 日志)"]
    EXT2["机器人板端<br/>capture_recorder · 磁盘"]
    EXT3[("recordings/<br/>raw · replay · transfers")]
    EXT3 --> ADP_DATA
    ADP_DATA --> B7 & B8
    EXT4["离线工具<br/>transfer · replay · smooth · rerun"]

    FE <-->|"REST / WebSocket"| B1
    B1 --> B5 & B6 & B7 & B8 & B9 & B10
    B2 -.->|"推送"| B1
    B3 & B4 -.->|"事实"| B2
    B5 & B6 & B7 & B8 -.->|"派生状态"| B2
    B6 -->|"命令"| B3
    B6 --> B10
    B5 --> B3 & B4
    B7 --> B4 & B10
    B8 --> B10
    B9 --> B4 & EXT4
    EXT4 --> EXT3
    B3 <--> EXT1
    B4 <-->|"DDS · SSH"| EXT2
```

图中实线是**调用**, 虚线是**事实 / 事件发布**或**只读访问**. 模块只通过两种方式协作: **接口调用**(命令)和**状态中枢**(事实). **不共享存储, 不直接读取对方的文件**.

#### 模块职责与数据主权

"数据主权"指该数据**只有这个模块能写**, 其他模块只能读或订阅.

| ID | 模块 | 负责 | **不**负责 | 数据主权(唯一写入者) | 服务的前端位置 |
| :-: | --- | --- | --- | --- | --- |
| B1 | 接入网关 | 协议适配, 操作端令牌, 命令回执, 统一错误, 预览反向代理 | 任何业务判断 | 操作端令牌, 命令回执表 | 全部 |
| B2 | 状态中枢 | 汇聚各模块发布的事实和派生状态, 生成全量快照与增量推送 | 产生或改写状态 | 内存快照, 版本号 | 状态栏, 全部页面的实时更新 |
| B3 | 遥操服务 | 遥操进程的启停与参数, 向遥操注入控制命令, 解析遥操输出为事实, 设备与遥测 | 业务顺序, 录制状态权威, 就绪判定 | 遥操进程, 设备事实, 运行状态, 遥测 | 状态栏, 采集页 |
| B4 | 机器人链路 | 读取机器人录制状态, 板端文件与磁盘, 接管孤立录制 | 录制的发起(由遥操内的录制客户端完成, 见 5.3) | 录制状态镜像, 板端清单缓存 | 状态栏, 采集页, 数据页 |
| B5 | 就绪与诊断 | 检查项注册与评估, 人工确认的有效期, 一键自检与修复 | 页面模式切换(由 B6 决定) | 检查结果, 人工确认记录 | 准备清单, 设置页 |
| B6 | 采集编排 | 批次, 段, 流程步骤推导, 组合命令(一键收尾), 软 / 硬限制, 段验收 | 如何按键(B3), 如何读录制状态(B4) | 批次, 段, 验收, 标记 | 采集页 |
| B7 | 录制库 | 合并板端与本机, 阶段推导, 下一步动作与可用性, 待办计数, 追溯时间线 | 执行回传, 清理(B9) | 无(纯派生, 只读视图) | 数据页, 详情抽屉 |
| B8 | 质检 | L1 - L4 清单, 结论建议与校验, 回放视图服务 | 数据传输, 缓存生成(B9) | 质检结论(经 B10 持久化) | 质检工作区 |
| B9 | 任务引擎 | 长任务的排队, 资源锁, 进度, 取消, 续传, 重启恢复; 清理的"计划 - 确认 - 执行" | 任务的业务含义 | 任务记录 | 数据页, 质检工作区 |
| B10 | 存储与配置 | 记录单库, 设置, 配置覆盖层, 导出 | 业务规则 | 全部业务元数据, 设置 | 设置页, 各页面的持久化 |

#### 协作规则

1. **事实走状态中枢, 命令走显式接口.** B6 要开始录制, 调 `B3.command("record.start")`, 不知道对应哪个按键; B7 要知道板端有哪些录制, 调 `B4.list_recordings()`, 不知道用了 SSH.
2. **所有写操作带 `command_id`**, 重复提交返回同一回执, 不重复执行(对应 4.3 "同一动作不会重复提交").
3. **派生状态只由规则持有者计算, 且可重算.** 重启后端后, 由事实(状态中枢)加库(B10)重建全部派生状态, 不依赖进程内缓存.
4. **适配层可替换.** B3 和 B4 各自定义接口, 实现可以更换(见 5.3 的两档实现), 上层不改.

### 5.3 与 rp_teleop 的集成方式

**后端是 `rp_teleop` 的使用者, 不是它的改写者.** `rp_teleop` 的五进程结构, 单写者的 `RuntimePolicy`, 录制客户端和离线工具都已验证过, 后端在它们之外封装一层.

#### 复用清单

| 现有资产 | 后端如何使用 | 使用方 | 是否需要改动 repository |
| --- | --- | --- | :-: |
| `rp_teleop` 入口 (`python -m rp_teleop`) 及 `scripts/ros_environment.sh` | 加载 ROS 环境后由 B3 以 `uv run --locked --inexact` + 覆盖层配置启动, 按所选设备与硬件探测装配 `--recording --hardware-gate [--publish] [--dj06] [--gamepad]` (详见 [capture.md §3.1](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3)) | B3 | 否 |
| `configs/teleop/preview.yaml` | 后端启动时由 B3 拉起待机只读 Viser 3D 预览子进程; 实时遥操就绪后由 B1 无缝切换至实时预览 (详见 [capture.md §3.4](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3)) | B3, B1 | 否 |
| 键盘控制与硬件门禁: 标准输入为管道时按字节读取 | B3 向子进程 stdin 写入单字节 `a x e b s c n f r { }` 与 `Esc` (含 `--hardware-gate` 门禁锁/解锁) | B3 | 否 |
| 终端结构化日志 `[control] [state] [recording] [pn] [dj06] [gamepad] [worker] [pico]` | B3 逐行解析为事实 (契约见 [capture.md §3.3](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3)) | B3 | 否 |
| `logs/performance/*.log`(每秒一行 JSON, 覆盖层重定向至 `data/logs/performance/`) | B3 读取三路 `body/left/right.log` 实测频率与数据年龄, 生成遥测 | B3 | 否 |
| Viser 只读预览 (`127.0.0.1:8083` PN / `:8082` PICO / `:8080` 待机) | 前端用 iframe 嵌入 `/preview/`, 由 B1 HTTP/WS 反向代理, **端口对前端不可见** | B1 | 否 |
| `/recording/status` 话题, `/recording/start`, `/recording/stop` 服务 | B4 独立 ROS 2 Humble 探针订阅状态并在 `RP_APP_TAKEOVER_STOP=1` 时承接 `takeover_stop`; 日常开始/停止仍由遥操内录制客户端发起 | B4 | 否 |
| `src/rp_teleop/recording/transfer.py`(仅标准库; 远端辅助代码经 SSH 传入) | 导入 `list_recordings`, `Remote.query`, `deletion_plan`, `delete_recording`, `transfer_lock`; 下载以子进程执行 `--session` | B4, B7, B9 | 否 |
| `scripts/replay_recording.sh <session> --output <dir> --save-only` | 子进程生成 `replay.rrd` 与 `report.json`, 不打开查看器 | B9 | 否 |
| `scripts/smooth_recording.py` | 子进程生成 `processed/<新目录>` | B9 | 否 |
| `configs/**/*.yaml`, `fastdds_robot_link.xml` | 作为**只读基线**; 需要变更时由 B10 生成**不可变覆盖层副本**(绝对路径引用), 不改仓库文件(见 5.13 与 [capture.md §7.2](../backend/docs/capture.md#72-不可变运行覆盖层-storeoverlayspy)) | B10 | 否 |
| `recordings/{raw,replay,.incoming,transfers}` 目录布局, `session.json`, `report.json`, `transfers/<编号>.json` | 事实来源. 录制数据适配器调用 repository 工具或解析文件, 向 B7 / B8 提供规范化事实; 布局, 命名, 文件锁仍由 repository 工具维护 | 录制数据适配器 → B7 / B8 | 否 |

#### 不改变的实现

后端**不重新实现, 不绕过**下列规则, 只调用并把结果翻译给前端:

- 遥操的五进程结构, `RuntimePolicy` 的 A / X / E 语义, 输入超时后需重新 A(2.6).
- 录制客户端的请求关联: 每次开始生成新的 `request_id`, **只能停止自己发起的录制**, 45 秒请求超时表示结果未知, 3 秒状态过期显示 `unknown`(2.8).
- 传输: 先读源端 SHA256, 暂存到 `.incoming`, 逐文件校验后才进入 `raw/`, 全程持有本地传输锁(2.10).
- 删除: 只删明确结束的录制, 删除计划带文件指纹, 确认后复核, 路径越界和符号链接拒绝(3.5.6).
- 回放: 离线, 不加载 ROS, 缓存以输入哈希和参数签名为准(2.10).

#### 遥操桥的两档实现

B3 向外只暴露一个接口: **发送命令并得到回执, 订阅遥操事实**. 内部有两种实现, 可以切换, **其余模块感知不到差别**:

```mermaid
flowchart LR
    subgraph IF["B3 对外接口 (不变)"]
        C["command(name, args)<br/>→ 回执 accepted / confirmed / failed / unknown"]
        F["facts()<br/>→ 运行状态, 设备, 遥测, 控制事件"]
    end
    subgraph A["档位 A · 进程管道 (默认, 零改动)"]
        A1["向子进程 stdin<br/>写单字节按键"]
        A2["解析 stdout 日志<br/>+ 读性能日志"]
    end
    subgraph B["档位 B · 控制接口 (可选增量)"]
        B1["本机 Unix socket<br/>结构化命令"]
        B2["每个 tick 导出<br/>状态快照"]
    end
    C --> A1 & B1
    A2 & B2 --> F
    A1 --> K["键盘源<br/>(已有 control 源)"]
    B1 --> N["api 源<br/>(新增 control 源,<br/>与 keyboard / dj06 / gamepad 同级)"]
    K & N --> Q["同一个控制事件队列<br/>→ RuntimePolicy"]
```

| 对比 | 档位 A: 进程管道(默认) | 档位 B: 控制接口(可选) |
| --- | --- | --- |
| 命令入口 | 写 stdin. 遥操以 `source=keyboard` 接收 | 新增 `api` 控制源, 带 `command_id`. 与 DJ06, Xbox 同样进入控制事件队列 |
| 回执依据 | 匹配 `[control-received]` 与 `[control]` 行的 `source + seq` | 命令回执直接携带处理结果 |
| 状态来源 | 解析日志和性能日志 | 遥操每个 tick 导出快照: 运行状态, 三路输入, 链路指标, 录制诊断, 最近控制事件 |
| 后端重启 | **无法重新接管**子进程 stdin, 需要重启遥操(见 5.16) | 可重新连接, 不中断遥操 |
| 对 repository 的改动 | **无** | 新增一个控制源和一个快照导出. 均为增量, **不改 `RuntimePolicy`, 不改既有控制源** |
| 主要风险 | 日志格式是隐式契约, 用**契约测试**(真实日志样本)锁定 | 需随 repository 发版 |

档位 A 使后端**今天就能落地**; 档位 B 是稳定性升级, 不是前置条件.

### 5.4 状态模型与推送

#### 状态域

B2 汇聚下表各域的事实或派生状态, 与 4.3 全局状态栏的维度一一对应:

| 状态域 | 发布者 | 内容 | 状态栏维度(4.3) |
| --- | --- | --- | --- |
| 连接 | B3, B4 | 机器人(ROS, SSH), 输入设备, 辅助设备(DJ06, Xbox), 遥操进程 | 连接 |
| 遥操作控制 | B3 | 站姿 / 过渡接入 / 跟随 / 复原过渡 / 该路保持; 三路通道状态; 发布许可 | 遥操作控制, 发布许可 |
| 录制 | B4 | `unknown / idle / starting / recording / saving / error`, 结果, 时长, 编号, 缺失话题 | 录制 |
| 遥测 | B3 | 三路输入 Hz, 距今 ms, 发布 Hz, 本机发布延迟 | 遥测 |
| 就绪 | B5 | 每个检查项结果, 总体是否就绪, 阻塞项 | 就绪标识 |
| 采集流程 | B6 | 页面模式, 当前步骤, 批次, 当前段, 待补记 / 待重采 | 批次条, 单段采集流程进度轨 |
| 任务 | B9 | 各长任务的状态与进度 | 数据页, 质检工作区 |
| 库待办计数 | B7 | 待回传 / 待质检 / 待补记 / 可清理 | 状态栏待办计数 |

#### 录制状态的权威规则

录制状态是全系统最关键的事实, 来源和冲突处理固定如下:

1. **以 B4 的 ROS 探针为准**(镜像 `/recording/status`), B3 从遥操日志解析的 `[recording]` 行只作交叉验证. 两者冲突时以 B4 为准.
2. **3 秒无更新 → `unknown`**(与 `status_timeout_s` 一致). 若此前是 `starting / recording / saving`, 同时标记 `last_known`, 前端据此显示"板端可能仍在录制", **不提示"录制已停止"**(3.6.2).
3. `result`, `counts_final`, `missing_topics` 只在状态回到 `idle` 或 `error` 后才构成**最终结果**; 一次录制只发布**一次** `recording_finished` 事件, 供 B6, B7 驱动验收和待办计数.
4. 状态与遥操的跟随状态**相互独立**(2.2 "采集 ≠ 录制"), B2 不合并, 只并列发布.

#### 推送协议

`GET /api/v1/stream`(WebSocket). 连接后先发**全量快照**, 之后只发**增量**; 前端始终只是渲染.

| 消息 | 内容 |
| --- | --- |
| `snapshot` | 全量状态, 带版本号 `rev` |
| `delta` | `{topic, rev, data}`, 只含变化的状态域 |
| `event` | 一次性事件: `control_event`(含来源, 如"穿戴者(DJ06) 开始跟随"), `recording_finished`, `job_update`, `notice`(提示音, 完成提示) |

B2 从实际用于序列化的 Pydantic 消息模型导出 WebSocket JSON Schema, 供前端生成类型. REST 契约由 FastAPI OpenAPI 导出, 见 [Part VI §6.2](./06-engineering.md#62-前端技术栈).

断线重连携带 `since=rev`; 缺口过大时后端重发全量. 多个浏览器同时连接, 后端只对**操作端**接受命令, 其余为只读(见 5.14).

#### 视图模型: 前端只渲染

采集页, 数据页的每个动作都由后端直接给出**是否可用, 为什么不可用, 是否需要确认**, 前端不做业务判断. 采集页的完整生产视图模型 (`AppSnapshot` / `CaptureStateView`, 包含 7 项准备清单, `beats`, `statusbar`, `telemetry`, `preview`, `log`, `more`, `board_services`, `calib`, `wizard`) 与 WebSocket 增量回放 / 100 ms 合并推送细节已拆分至 **[采集模块后端设计 §2.4](../backend/docs/capture.md#24-状态推送与前端视图模型-statehub--contractspy)** (前端渲染见[采集页设计](../frontend/docs/capture/design.md#3-页面模式)).

### 5.5 遥操服务(B3)

B3 是后端与 `rp_teleop` 之间**唯一**的接口, 同时负责**待机 3D 预览**与 **PICO PC Service (`RoboticsServiceProcess`)** 守护管理. 它只负责按所选设备启动/控制子进程并将日志与性能数据归一化为事实, 不关心业务流程语义.

核心生产实现要点:
- **进程与环境隔离**: 以干净环境加载 `ros_environment.sh` 并通过 `uv run --locked --inexact python -m rp_teleop --config <overlay>` 启动, 自动装配 `--recording --hardware-gate [--publish] [--dj06] [--gamepad]` (`--publish` 严格受 B5 `robotReady` 确认门控), `PR_SET_PDEATHSIG(SIGTERM)` 防止孤儿进程; 启动超时 60 s, 异常退出**不自动重启**, 录制中拒绝 `stop` (`RECORDING_ACTIVE`).
- **档位 A 命令与硬件门禁**: 经 `stdin` 串行注入单字节 (`a x e b s c n f r { }` 与 `Esc`), 间隔 45 ms 并按 `source=keyboard seq=N` 匹配回执; 配合 `--hardware-gate` 由 B6 动态锁定/解锁采集手柄按键.
- **日志契约、遥测与辅助服务**: 解析 `[worker] [control-received] [control] [state] [pn] [recording] [dj06] [gamepad] [pico]` 与 `RP1 preview:` (兼容旧版 PICO 手柄静止待机 `idle`), 从 `data/logs/performance/{body,left,right}.log` 读取实测频率与数据年龄 (2 s 过期); 启动时拉起 `configs/teleop/preview.yaml` 待机 3D 预览; 选择 PICO 时自动检测/启动 PC Service 并按 5 s 周期监控.

完整的进程状态机, 启动参数, 命令表, 日志契约, 遥测, 待机预览与 PICO PC Service 详见 **[采集模块后端设计 §3](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3)**.

### 5.6 机器人链路(B4)

B4 负责与机器人板端的所有通信, 并**把它们隐藏成与具体协议无关的接口**: 采集侧涵盖独立 ROS 2 Humble 探针 (`recording_status`, `takeover_stop`), 板端 SSH 服务启停 (`check_board_services`, `start_board_services`, `stop_board_services`), 白名单 `std_srvs/Trigger` 分步控制 (`execute_control`) 与磁盘检查 (`refresh_disk`); 数据页侧涵盖板端录制清单 (`list_recordings`), 元数据读取 (`read_session`) 与配合 B9 的下载/删除.

#### 采集侧通信 (ROS 探针、板端启停、分步使能与孤立录制接管)

采集侧 B4 生产实现 (`robotlink/service.py`, `probe_worker.py`, `board_services.py`, `control.py`) 已全部落地, 要点如下:
- **独立 ROS 2 Humble 探针**: 使用系统 `/usr/bin/python3` 运行独立子进程, 经 JSON Lines IPC 向主后端上报 `/recording/status` (QoS `depth=1, RELIABLE, TRANSIENT_LOCAL`, 3 s 无更新判 `unknown`), 并内置网卡 `carrier_changes` / FastDDS 白名单 IP / 8 s 静默自愈重启机制.
- **孤立录制接管**: 经 `RP_APP_TAKEOVER_STOP=1` 开关启用, 在主服务与探针内双重校验 `(session_id, request_id)` 后调用 `/recording/stop`, 超时不重试; 未启用或失败时引导操作员在板端处理并刷新状态.
- **板端服务 SSH 启停与白名单 Trigger 控制**: 全部为固定白名单 SSH 操作 (`BatchMode=yes`, `StrictHostKeyChecking=yes`). 启动前新鲜复核 4 个 `screen` 会话拒绝重复启动, 仅在透传一次性 sudo 密码时使用 `ssh -tt` 且不落盘 PTY 输出; 停止前同步校验遥操已退出与录制空闲; 分步使能控制按 `normal` / `stop` / `disable` 三组锁与 `_epoch` 抢占执行, 超时一律判 `unknown` 永不自动重试.

完整协议, 探针自愈逻辑, 孤立录制接管时序, 5 个白名单 Trigger 动作表与能力边界详见 **[采集模块后端设计 §4](../backend/docs/capture.md#4-机器人链路板端服务与分步使能-b4)**.

#### 数据页侧 SSH 通道 (待拆分 / 待实现)

数据页所需的板端文件查询与传输复用 `rp_teleop/src/rp_teleop/recording/transfer.py`:

| 能力 | 实现 | 说明 |
| --- | --- | --- |
| 可达性 | `ssh` + `BatchMode=yes` + `ConnectTimeout` | 后端没有交互终端, **必须使用密钥 / agent**. 未配置时进入诊断"回传通道可用" |
| 板端清单 | `Remote.query("list")` | 每项: 编号, `session.json` 状态, 开始时间, 时长, 字节数, 是否可读; 不做哈希 |
| 读取元数据 | 读 `session.json` | 任务名, 话题, 各话题消息数, `ego_enabled`, `queue_dropped`, 错误 |
| 下载, 删除 | 经 B9 | 见 5.10 |

`Remote.query` 等同步 SSH 调用在线程池或子进程中执行, 让主事件循环继续推送状态和处理命令. SSH 结果**缓存并限频**(清单默认 15 秒内复用, 保存完成, 任务结束时主动失效); 连接失败时 B4 返回最近一次缓存和 `offline` 标记, 本机相关功能不受影响.

### 5.7 就绪与诊断(B5)

B5 分为两部分: **采集页就绪评估 (已实现)** 与 **设置页一键自检与修复 (规划中)**.

#### 采集就绪评估 (已拆分)

采集页的 7 项准备清单 (`task` 任务, `link` 机器人链路与录制服务, `robot` 机器人使能, `device` 输入设备, `calib` 标定, `preview` 预览核对, `publish` 发布许可与站姿), 人工确认持久化 (`acks` 表, `robotReady` 30 分钟 TTL 自动续期), 失效条件以及"采集中不退回未就绪"规则已在 `readiness/` (`acks.py` 人工确认, `checklist.py` 清单评估, `service.py` 门面) 实现, 详见 **[采集模块后端设计 §5](../backend/docs/capture.md#5-采集就绪评估-b5-采集侧)** (前端呈现见[采集页准备清单](../frontend/docs/capture/design.md#51-准备清单)).

#### 一键自检与修复(设置页)

对应 4.6 (尚未拆分/实现). 每项自检走统一检查项模型 (`id`, `scope`, `mode`, `depends_on`, `evaluate()`, `fixes[]`), 并附修复动作:

| 自检项 | 判定实现 | 修复动作 |
| --- | --- | --- |
| 机器人网口地址 | 用 `ip -4 route get <机器人地址>` 得到电脑连接机器人的网口 IP, 与当前生效的 DDS 白名单地址比较. 多网卡下 ping 通不代表 DDS 通, 因此只做地址一致性判定(1.6 ①) | **使用建议地址并应用**: 生成覆盖层 DDS 配置(白名单为识别到的地址), 应用时重启遥操和探针 |
| 机器人可达与录制服务在线 | 探针 3 秒内有状态 | 无自动修复, 提示检查网线与板端 `capture_session` |
| 录制接口已加载 | 探针能导入 `capture_recorder` | 无自动修复, 附诊断信息(`CAPTURE_SETUP` 路径与错误), 提示联系管理员 |
| 回传通道可用 | SSH `BatchMode` 可连接, 且板端有 `python3`, `rsync`, `flock` | 提示检查网络, 配置免密登录 |
| 输入设备服务 | PN-Link: 本机动捕网口地址存在, 且主节点可 ping 通; PICO: PC Service 进程在运行 | 提示对应排查步骤(1.5) |
| 输入设备权限 | DJ06 / Xbox 对应 `/dev/input/event*` 当前用户可读(1.5.1 ③) | 提示授权方法 |
| 磁盘空间 | 板端 `df`, 本机 `local_root` 所在磁盘 | 链接到数据页的清理建议 |
| 回放环境 | 项目独立的回放环境是否就绪. 首次离线生成缓存要求已准备 `.venv-replay` 及启动脚本同步所需依赖, 见 [Part VI §6.4](./06-engineering.md#64-开发与部署形态) | **准备回放环境**: 作为长任务预热(B9) |

返回结果格式统一为 `{status, object, problem, next_step, fixes[]}`, 前端只负责显示和提供"应用 / 重试"按钮.

### 5.8 采集编排(B6)

B6 (`workflow/engine.py`) 是采集页的"大脑": 它把 B3 (遥操控制与硬件门禁), B4 (录制状态与板端控制), B5 (7 项就绪评估) 与 B10 (持久化) 组合成**批次 → 段 → 四步节拍流程 → 段验收 → 结束向导**的完整业务编排, 并持有全部**顺序规则, 软硬守卫与确认令牌**. 前端不维护状态机, 只渲染 B6 产出的 `CaptureStateView`.

核心生产实现要点:
- **页面模式与段状态机**: 推导 `not_ready | ready | capturing | saving | review`; 保存完成后留在单段流程由操作员手动 `open_review` 进入验收; 支持 45 s 开录超时 (`result_unknown`), 早到保存竞态对账 (`_early_finish`), `settings["active_segment"]` 重启恢复, 以及外部/孤立录制归档为 `origin="external", status="deferred"`.
- **四步节拍与多源协同**: 推导 `跟随 → 开录 → 保存 → 复原` 及过渡窗口 (`transition_ms + 300 ms`), 页面/键盘/采集设备按键 (DJ06 / Xbox / PICO) 共享同一套状态, 并经 `--hardware-gate` 在非采集期自动锁定硬件按键.
- **守卫与确认令牌**: 硬限制直接拒绝 (`409 ErrorDetail`); 软限制 (`RECORD_BEFORE_FOLLOW`, `PUBLISH_OFF`), 孤立录制处置 (`ORPHAN_RECORDING`), 停止板端服务与板端分步使能控制返回 `409 confirm_required`, 下发单次有效, 60 秒 TTL, 绑定领域状态指纹的确认令牌.
- **批次、体验与向导**: 自动创建 `draft` 批次, 支持任务绑定 / 体验一段 (`trial_HHMMSS`, 1 段, `TRIAL_DONE`), 三时机磁盘告警 (`< 3` 段或 `< 剩余计划段数`), 一键收尾 (`wrap_up`), 异常标记 (`mark`), PN-Link 5 阶段标定引导 (`calib_*`) 与持久化 5 步结束批次向导 (`wizard_*`).

完整状态机, 节拍推导表, 守卫码清单, 全部 40 条采集命令目录与确认协议详见 **[采集模块后端设计 §6](../backend/docs/capture.md#6-采集编排状态机与命令清单-b6)** (前端交互见[采集页设计](../frontend/docs/capture/design.md)).

### 5.9 录制库(B7)

B7 把 `./record` 的"机器人录制"和"本机录制"两个入口合并为**一个列表**(4.5). 它是**纯派生**的只读视图: 不保存自己的数据, 不执行任何写操作, 因此可以随时丢弃重建.

#### 数据来源与合并

```mermaid
flowchart LR
    R["板端<br/>B4.list_recordings()<br/>编号 · 状态 · 开始 · 时长 · 字节"]
    L["本机目录 (只读)<br/>raw/ · .incoming/ · replay/ · transfers/"]
    S["B10 业务库<br/>批次 · 验收 · 标记 · 质检 · 归档 · 派生"]
    J["B9 任务引擎<br/>进行中的任务"]
    R & L & S & J --> M["按录制编号合并"]
    M --> V["Recording 视图模型<br/>阶段 · 下一步动作 · 动作可用性"]
```

#### 视图模型

| 字段 | 来源 | 说明 |
| --- | --- | --- |
| `id` | 目录名 | 录制编号, 唯一主键 |
| `batch, task, wearer, outcome, notes, marks` | B10(验收, 标记) | 无记录的录制显示"无记录单", 计入待补记 |
| `robot.state` | 板端 `session.json` | `saved / incomplete / failed / recording / unreadable`; 板端离线时为 `offline` 并沿用最近缓存 |
| `local.state` | `raw/`, `.incoming/` | `none / partial(暂存, 可续传) / present` |
| `local.verified` | `transfers/<编号>.json` | 仅当记录 `status=complete` 且来源主机与路径匹配当前配置时为"下载时已校验", 逻辑与 `./record` 的 `backup_label` 一致. **文案不使用"完整""正常"** |
| `replay.state` | `replay/<编号>/report.json` | `none / building / complete / failed`; `complete` 还要求 `.rrd` 大小与哈希匹配 |
| `qc` | B10 | 无 / 合格 / 有条件可用 / 不合格(含原因, 时间, 人) |
| `archive` | B10 | 是否已标记留存, 存放位置 |
| `derived[]` | `processed/` 与 B10 | 平滑等派生版本, 作为**子条目** |
| `flags` | 合并结果 | `cache_only`(只有缓存), `partial_download`, `unreadable`, `locked_by_job` |
| `stage`, `progress_cells`, `next_action`, `actions[]` | **B7 推导** | 见下 |

#### 阶段与进度四格

进度四格(4.5.1): **已保存 → 已回传 → 已质检 → 已归档**. 阶段按下表**自上而下**取第一条匹配的规则:

| 顺序 | 条件 | 阶段 |
| :-: | --- | --- |
| 1 | 板端 `recording / saving` 或状态未知 | 进行中(不可操作) |
| 2 | 元数据不可读取 | 异常: 元数据损坏 |
| 3 | 板端 `incomplete / failed`, 或本机只有 `.incoming` / `replay` | 异常 |
| 4 | 有进行中的回传任务 | 回传中 |
| 5 | 板端 `saved`, 本机没有 | 待回传 |
| 6 | 本机 `present`, 无质检 | 待质检 |
| 7 | 已质检, 未归档 | 待归档 |
| 8 | 已归档 | 待清理 |

#### 下一步动作与可用性

主按钮和次要操作的规则**与 4.5.1 的表完全一致**, 由 B7 的 `next_action(row)` 实现. 在此之上, 后端统一附加**可用性守卫**, 不满足时返回 `enabled=false` 和 `reason`:

| 守卫 | 影响的动作 | `reason` |
| --- | --- | --- |
| 录制中, 保存中, 录制状态未知(此前在录制) | 回传, 所有清理 | "录制期间不回传, 避免占用链路和磁盘"(默认策略, 可在设置中放开) |
| 板端离线 | 回传, 清理板端 | "未连接到机器人", 附"查看诊断" |
| 该段有进行中的任务 | 回传, 清理, 回放生成 | "该段正在回传, 请稍后再试"(4.5.4 规则 8) |
| 板端 `incomplete` | 回传 | "仅已保存的录制可回传, 请先查看原因与取证指引"(3.6.4) |
| 录制未明确结束, 元数据损坏 | 清理 | 与 `deletion_plan` 的规则一致 |
| 未质检 | "标记已归档" | "请先质检" |

#### 标签页与待办计数

| 项 | 定义(由 B7 计算) |
| --- | --- |
| **待回传** | 板端 `saved` 且本机不是 `present` |
| **待质检** | 本机 `present` 且无质检结论 |
| **待补记** | 段为 `deferred`, 或录制无验收记录 |
| **可清理** | 已归档且仍有板端 / 本机副本; 或质检不合格且已记录原因 |
| **异常**(标签页) | 板端 `incomplete / failed / unreadable`, 未完成下载, 孤立缓存, 状态未知 |
| 状态栏待办计数 | 待回传 + 待质检 + 待补记 + 可清理(4.3) |

所有筛选, 排序, 计数都在后端完成: `GET /recordings?tab=pending&batch=...`.

#### 刷新策略

- 板端清单走 B4 的缓存(默认 15 秒); `recording_finished`, 任务结束, 用户点击刷新时**主动失效**.
- 本机目录扫描很轻, 每次请求都读. 同一请求内先拍一份快照再合并, 避免合并过程中数据变化造成行状态不一致.
- 板端离线时返回最近缓存并标 `robot: offline`, 数据页仍可用(4.5.1).

#### 追溯时间线

详情抽屉(4.5.5)的时间线由 B7 按录制编号组装, **每个阶段的数据只从它的权威来源读取**:

| 阶段 | 来源 |
| --- | --- |
| 采集: 谁, 何时, 任务, 批次, 结论, 备注, 异常标记, 所用运行与配置 | B10(段, 验收, 标记, 运行记录) |
| 回传: 时间, 来源, 文件哈希 | `transfers/<编号>.json` |
| 完整性: `counts_final`, 缺失话题, 各话题消息数 | 板端 / 本机 `session.json` |
| 回放报告摘要 | `replay/<编号>/report.json` |
| 质检: 结论, 原因, 时间, 人 | B10(质检记录) |
| 后处理: 派生版本, 参数 | `processed/<目录>/smoothing_report.json` |
| 归档, 清理: 留存位置, 清理记录 | B10(归档标记, 事件) |
| 不完整的原因 | 板端 `session.json` 的错误信息, 并指引查看板端日志(3.6.4) |

### 5.10 任务引擎(B9)

回传, 回放生成, 清理, 平滑这些**长任务**都由 B9 统一调度(前端不设任务中心, 状态与进度只在数据页和质检工作区显示, 见 4.3). B9 只关心"任务如何排队, 加锁, 执行, 报告进度, 恢复", **不关心任务的业务含义**; 业务规则(能不能传, 能不能删)由发起方模块给出前置条件.

#### 任务模型与状态

| 字段 | 说明 |
| --- | --- |
| `id`, `kind`, `targets[]`, `options` | 任务类型, 目标录制, 参数 |
| `state` | 见下图 |
| `progress` | 当前阶段, 百分比, 已完成 / 总数 |
| `children[]` | 批量任务为每个目标生成一个子任务, **一段失败继续其他段**, 父任务汇总"成功 4, 失败 1" |
| `resumable`, `error` | 是否可续传; 错误为 `{code, object, problem, next_step}` |

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> waiting: 资源锁被占用 / 录制闸门关闭
    waiting --> queued: 条件满足
    queued --> running
    running --> succeeded
    running --> failed
    running --> interrupted: 取消 / 后端重启 / 网络中断
    interrupted --> queued: 继续 (续传)
    queued --> cancelled: 取消
    failed --> queued: 重试
    succeeded --> [*]
    cancelled --> [*]
```

任务记录持久化到 B10. **后端重启后**: `running` 的任务一律转为 `interrupted`, 回收残留子进程; 可续传的任务由用户点"继续"重新入队. 页面刷新, 关闭都不影响任务(4.3).

#### 任务类型(注册式)

| 类型 | 执行体 | 前置条件(发起方给出) | 进度来源 | 取消与续传 |
| --- | --- | --- | --- | --- |
| `transfer` 回传 | `transfer.py --session <编号> --batch-mode` 子进程 | 板端 `saved`, 无进行中录制, SSH 可用 | 解析输出阶段 `Checking source hashes → Downloading → Verifying → Ready` 与 rsync `progress2` 百分比, 映射为"排队 → 传输中 → 校验中 → 完成" | **取消 = SIGINT**, 保留暂存; 再次提交同一段即**续传** |
| `replay_build` 回放生成 | `replay_recording.sh <raw/编号> --output <replay/编号> --save-only` | 本机 `raw/<编号>` 存在 | 解析 `Read N messages (t s)` | 取消 = 终止子进程. 失败后**先清理失败缓存再重来**(`replay.py` 拒绝复用不完整的输出目录) |
| `cleanup_robot / cleanup_local / cleanup_cache` 清理 | 导入 `deletion_plan`, `delete_recording`; 板端经 `Remote.query("delete", 计划)` | 见下"清理协议" | 逐段完成数 | 只能在段与段之间取消; **已删除的不回滚** |
| `smooth` 上半身平滑 | `smooth_recording.py raw/<编号> processed/<编号>_upper_gaussian60ms` | 本机 `raw/<编号>` 为 `saved` 且单个 MCAP | 脚本输出 | 取消 = 终止并删除未完成输出 |
| `prepare_replay_env` | 预热回放环境(首次需联网安装依赖) | 网络可用 | 阶段 | 可重试 |
| `cleanup_processed`(新增能力) | 同清理协议, 范围限于本系统生成的 `processed/` 目录 | 同清理协议 | 同上 | 同上 |

> 平滑输出目录目前**不在 `./record` 菜单管理范围内**(3.5.5). `cleanup_processed` 是后端新增的能力, 仅限 B10 登记过的派生目录, 不影响仍可手工管理的约定.

新增任务类型只需注册: `kind`, 执行体, 资源声明, 进度解析器. 数据页按行渲染任务状态.

#### 并发控制

B9 在**队列层**预判资源冲突, 避免执行体报"另一个传输正在使用". 执行体自身仍保留 repository 的文件锁, 作为最后一道保护:

| 资源 | 模式 | 持有者 | 与 repository 的对应 |
| --- | --- | --- | --- |
| `local-root`(`recordings/`) | 独占 | `transfer`, `replay_build`, `cleanup_*` | 同一把 `.transfer.lock`; 工具内 `flock` 为非阻塞, 冲突会直接报错, B9 将其映射为 `waiting` 并稍后重试 |
| `robot-ssh` | 同时最多 1 个重操作 | `transfer`, `cleanup_robot` | 板端 `flock -n` 与 `.transfer.lock` |
| `session:<编号>` | 读 / 写 | `smooth` 读 `raw`; `cleanup` 写 | 避免平滑中途被删除 |
| **录制闸门** | 闸门而非锁 | B4 的录制状态 | 录制 / 保存中, `transfer` 与 `cleanup` 进入 `waiting`(默认拒绝并说明), 对应 4.5.2 |

手工使用 `./record` 或手工拷贝同一目录**不受 B9 控制**, 与 3.5.6 规则 4 一致. B9 遇到外部持锁时给出"该段正在回传, 请稍后再试".

#### 回传管线

```mermaid
sequenceDiagram
    participant FE as 前端
    participant B9 as B9 任务引擎
    participant TR as transfer.py 子进程
    participant RB as 板端 (SSH + rsync)
    FE->>B9: POST jobs (transfer, 编号清单)
    B9-->>FE: 父任务 + 每段子任务 (queued)
    loop 逐段, 一段失败继续下一段
        B9->>TR: 启动 (取得 local-root 与 robot-ssh)
        TR->>RB: 读取源端 SHA256 (第一次)
        TR->>RB: rsync 到 .incoming/<编号>
        B9-->>FE: 进度 (传输中 xx%)
        TR->>RB: 逐文件校验 + 再读源端 SHA256
        TR->>TR: 移入 raw/<编号>, 写 transfers/<编号>.json
        B9-->>FE: 完成, 行主按钮变为 "回放质检"
    end
    B9-->>FE: 汇总 成功 N, 失败 M (原因, 重试)
```

#### 清理协议: 计划 → 确认 → 执行

清理是不可逆操作, 后端强制**两阶段**, 且**规则在后端, 前端不能绕过**:

```mermaid
sequenceDiagram
    participant FE as 前端 (确认页)
    participant B9 as B9 任务引擎
    participant B7 as B7 录制库
    participant RT as repository 工具
    FE->>B9: POST cleanup/plans (范围, 编号清单)
    B9->>B7: 逐项资格检查 (已明确结束? 有进行中的任务?)
    B9->>RT: deletion_plan (路径, 字节数, 文件指纹)
    B9-->>FE: plan (位置, 编号, 完整路径, 预计释放, 风险 risks, 被拒项 blocked)
    Note over FE: 展示确认页. 用户核对并输入 "删除"
    FE->>B9: POST plans/{plan_id}/execute (ack_risks, confirm_text)
    B9->>B9: 校验 plan 未过期, 风险已逐项确认, confirm_text 为 "删除"
    B9->>RT: delete_recording (复核指纹, 变化则拒绝)
    B9-->>FE: 逐项结果 (成功 / 失败项与编号), 不回滚
```

- **风险由后端计算**并随计划返回, 每项带 `requires_ack`: `NO_LOCAL_COPY`(删板端而本机没有副本), `NOT_ARCHIVED`, `NOT_INSPECTED`, `INCOMPLETE_NOT_FORENSIC`(`incomplete` 尚未取证, 需额外勾选), 以及固定文案"下载时已校验不是备份. 删除永久, 没有回收站".
- **执行条件**: `plan_id` 未过期(默认 10 分钟), 所有 `requires_ack` 风险都在 `ack_risks` 中, `confirm_text` 为"删除". 前端的"输入删除后才可点击"是体验层, **后端同样校验**.
- **指纹复核**: 计划里的文件指纹与执行时不一致(期间数据有变化)→ 拒绝并返回 `DATA_CHANGED`, 提示"请刷新列表核对", 与 `delete_recording` 行为一致.
- **被拒项**: 录制中, 保存中, 状态未知, 元数据损坏的行不会进入计划, 并写明原因(3.5.6 规则 1).
- **不预选**: 计划接口只接受显式编号, 没有"最新一段"这类快捷选项.

### 5.11 质检(B8)

B8 回答"**这一段能不能用**"(4.5.3). 它自动算出能算的, 把需要人判断的留给管理员, 并**校验结论的完整性**. 它不判定通过与否的阈值, 阈值由数据使用方决定(3.5.3).

#### L1 - L4 的后端产出

| 层级 | 后端产出 | 数据来源 | 判定方式 |
| --- | --- | --- | --- |
| **L1 完整性** | 下载校验(记录 `complete`, 来源匹配); 板端结果 `saved`; 预期话题齐全且消息数大于 0; `report.json` 状态 `complete`; **告警列表** | `transfers`, `session.json`, `report.json` | 自动 `pass / fail`; 每条告警需管理员**逐条标记"已确认无影响"** |
| **L2 信号质量** | 每路话题: 频率, 最大间隔, 序号缺口, 超阈值断流次数, 无效数值; 启用 EGO 时视频帧数与时长 | `report.json` 的 `topics`, `videos` | **只给数值和告警, 不判定通过与否** |
| **L3 内容目检** | 检查项: 曲线连续; `reference` 与 `actual` 基本跟随无发散; 段尾为站姿, 段头已处于跟随状态; 双目视频连续清晰(启用 EGO 时) | 回放 | 管理员勾选; 提供"全部正常"一次提交 |
| **L4 任务结果** | 采集结论, 备注, 现场异常标记(带录制内秒数) | B10(验收, 标记) | 只读, 来自采集页 |

- **预期话题**依据 `session.json` 的 `topics` 和 `ego_enabled` 确定; 未启用 EGO 时, EGO 四路与视频相关项整体标记"不适用", 不显示(3.5.3).
- **机器人时钟与 EGO 时钟没有自动跨设备同步**, B8 不据此给同步精度结论(2.9).

#### 结论建议与校验

| 项 | 规则 |
| --- | --- |
| 建议值 | L1 不通过 → **不合格**; L1 通过但存在告警 → **有条件可用**; 否则 **合格**. 采集结论为"失败"时附"任务失败, 通常不合格"提示 |
| 可改 | 管理员可改变建议值 |
| 必填校验 | 非"合格"必须写原因; "有条件可用"必须写**时间段和原因**; 告警未逐条确认时不能选"合格" |
| 留痕 | 每次保存追加一条**质检记录**(结论, 原因, 时间段, 时间, 操作人), 不覆盖历史 |
| 联动 | 选"不合格"时, B6 可接收"安排重采", 批次条"待重采"加一(4.2 关联 3) |

#### 回放视图服务

"可嵌入页面的回放视图"(4.8 #8)由 B8 提供:

```mermaid
flowchart LR
    A["前端: 打开回放质检"] --> B{"replay/&lt;编号&gt; 已 complete?"}
    B -->|否| C["B9: replay_build 任务"] --> D
    B -->|是| D["B8: 托管 Rerun 查看器<br/>(serve-web + 同源 .rrd URL)"]
    D --> E["返回同源 iframe 地址<br/>(B1 提供查看器与 .rrd 流)"]
    E --> F["前端 iframe 嵌入"]
    D -.->|"空闲超时 / 页面关闭"| G["B8 回收查看器进程"]
```

- 回放离线读取本机文件, **不加载 ROS, 不向机器人发送指令**(2.10); 页面据此固定提示.
- B1 反代查看器页面及资源, 并将查看器的 `url` 参数指向同源 `.rrd` 数据流. 地址和会话映射见 [Part VI §6.3](./06-engineering.md#63-后端技术栈).
- 查看器进程由 B8 管理, 空闲超时自动回收; **查看器打开期间, 该段的缓存清理被拒绝**(`locked_by_viewer`).
- **按时刻跳转**(点击异常标记跳到对应时刻)依赖查看器的 URL 参数能力, 待验证(见 5.18). 回退方案: 质检页展示带录制内秒数的标记列表, 并提示在回放时间轴上手动定位.

### 5.12 元数据存储(B10)

B10 保存**只有人才知道**的业务信息, 取代 3.3.2 的人工记录单. 原则: **录制编号是唯一关联键; 修订追加不覆盖; 机器数据不进库**.

> **已实现范围 (采集侧)**: `store/database.py` 已实现 Migration v1 的 **11 张表** (`schema_migrations`, `tasks`, `batches`, `runs`, `segments`, `acceptances`, `marks`, `acks`, `segment_events`, `settings`, `wizard_state`) 以及 512 条写失败内存缓冲队列, 详见 **[采集模块后端设计 §7.1](../backend/docs/capture.md#71-sqlite-wal-存储模型-storedatabasepy)**. 下图为覆盖数据页与质检归档的全域概念模型 (`QC_RECORD`, `ARCHIVE_MARK`, `DERIVED` 与 CSV 导出随数据页分期补齐).

```mermaid
erDiagram
    BATCH ||--o{ SEGMENT : contains
    RUN ||--o{ SEGMENT : "produced during"
    SEGMENT ||--o{ ACCEPTANCE : "revisions"
    SEGMENT ||--o{ MARK : flags
    SEGMENT ||--o{ QC_RECORD : "judged by"
    SEGMENT ||--o| ARCHIVE_MARK : "kept as"
    SEGMENT ||--o{ DERIVED : "smoothed into"
    SEGMENT ||--o{ SEGMENT_EVENT : timeline
    BATCH ||--o{ ACK : confirms
    BATCH {
        string id PK
        string name
        string task
        string device
        int target_count
        string state
        datetime started_at
        datetime ended_at
    }
    RUN {
        string run_id PK
        string device
        string config_hash
        string args
        datetime started_at
        datetime ended_at
    }
    SEGMENT {
        string session_id PK
        string request_id
        string batch_id FK
        string run_id FK
        int seq
        bool trial
        string origin
        string status
    }
    ACCEPTANCE {
        string session_id FK
        int revision
        string outcome
        string wearer
        string notes
        datetime at
    }
    MARK {
        string session_id FK
        string tag
        string note
        float elapsed_s
        datetime wall_time
    }
    QC_RECORD {
        string session_id FK
        string conclusion
        string reason
        string ranges
        string operator
        datetime at
    }
    ARCHIVE_MARK {
        string session_id FK
        string location
        string operator
        datetime at
    }
    DERIVED {
        string session_id FK
        string kind
        string path
        string params
    }
    ACK {
        string batch_id FK
        string item
        bool checked
        datetime valid_until
    }
    SEGMENT_EVENT {
        string session_id FK
        string kind
        string detail
        datetime at
    }
```

| 原则 | 说明 |
| --- | --- |
| **以录制编号关联** | 板端 / 本机 / 库中同一段始终是同一个编号. 库里没有的录制(其他来源, 历史数据)仍出现在录制库中, 显示"无记录单", 可补记 |
| **运行记录 `RUN`** | 每次启动遥操记录输入设备, 参数, 生效配置的哈希. 段通过 `run_id` 追溯到"当时用什么配置采的", 补上 3.5.4 中原本只能靠记录单回答的问题 |
| **只追加** | 验收, 质检, 事件都按修订追加, "补记"保留历史(4.5.5) |
| **不复制机器数据** | 时长, 话题, 消息数, 哈希, 告警永远从 `session.json`, `report.json`, `transfers` 读取, 库里只存引用 |
| **可重建的派生数据不入库** | 阶段, 待办计数, 动作可用性由 B7 实时推导 |
| **存储形态** | 本机单文件 SQLite(开启 WAL), 位于后端数据目录, 与 `recordings/` 分开. 版本化迁移, 定期自动备份到数据目录 |
| **写入失败** | 库不可写时不阻止录制(数据比记录单重要), 业务写入进入内存缓冲和补写队列, 页面提示"记录单暂不可保存"(见 5.16) |

**记录单导出**: 3.3.2 的记录单字段全部可由后端生成, 导出为 CSV 供团队存储或外部系统使用:

| 记录单字段 | 来源 |
| --- | --- |
| 批次, 任务 | `BATCH` |
| **录制编号** | `SEGMENT.session_id` |
| 穿戴者, 输入设备 | `ACCEPTANCE`, `BATCH` / `RUN` |
| 开始, 结束时间, 时长 | `session.json` |
| 录制结果, 完整性核对 | 录制最终结果(`counts_final`, 缺失话题) |
| 任务完成情况, 现场备注 | `ACCEPTANCE`, `MARK` |
| 质检结论 | `QC_RECORD` 最新一条 |

### 5.13 配置与覆盖层

配置分四层, **自下而上覆盖**, 仓库文件始终只读:

```mermaid
flowchart BT
    L1["<b>L1 仓库基线</b><br/>configs/**/*.yaml, fastdds_robot_link.xml<br/>(只读, 随 repository 发版)"]
    L2["<b>L2 后端设置</b><br/>B10 · 设置页 (输入设备默认值, 网口, 地址, 阈值...)"]
    L3["<b>L3 批次参数</b><br/>任务名, 目标段数 (随批次提交)"]
    L4["<b>L4 运行覆盖层</b><br/>由 L1 + L2 + L3 生成的配置副本, 供遥操进程使用"]
    L1 --> L2 --> L3 --> L4
```

#### 设置项如何生效

| 设置(4.6) | 落点 | 生效方式 | 守卫 |
| --- | --- | --- | --- |
| 默认输入设备, 键盘快捷键开关, 提示音, 抽检提醒间隔 | B10 设置 | 立即 | - |
| 默认任务名 | B10 设置 → 新批次 | 随批次提交, 必要时重启遥操 | 待录制 |
| 本机存储位置, 低空间提醒 | B10 设置 → B7 / B9 | 对新任务立即生效 | 无进行中的任务 |
| 机器人地址, SSH 端口, 板端录制目录(回传目标) | B10 设置 → B4 / B9(以 `--host --port --remote-root` 方式传给传输工具) | 立即 | 无进行中的传输 |
| 电脑连接机器人的网口 | 覆盖层 DDS 配置 | **重启遥操与探针** | 录制 / 保存中不可应用 |
| 输入设备地址(PN-Link 本机与主节点地址) | 覆盖层实时配置 | **重启遥操** | 同上 |
| `ROS_DOMAIN_ID`, `CAPTURE_SETUP`(高级) | B3 环境装配 | 重启遥操与探针 | 同上 |

所有修改统一用"应用"提交(4.6). 需要重启时, B3 按 5.5 的重启策略执行, 前端只展示"将中断当前输入, 约需数秒"的确认.

#### 覆盖层的生成

遥操用 `_resource(owner, value)` 以**配置文件所在目录**解析相对路径, 绝对路径原样生效. 因此覆盖层**不需要修改仓库文件**. 生产实现 `store/overlays.py` 已提供 `build_teleop_overlay()` 与 `build_dds_overlay()`, 生成不可变目录 `data/overlays/<16位哈希>/{recording.yaml, <device>.yaml, manifest.json}` 与 `data/overlays/dds_<12位哈希>/fastdds_robot_link.xml` 并由 B3 写入 `runs.config_hash`, 完整细节见 **[采集模块后端设计 §7.2](../backend/docs/capture.md#72-不可变运行覆盖层-storeoverlayspy)**.

> 凭据: 后端**不保存任何密码**. SSH 使用密钥或 agent; 设置页只存主机, 端口和路径.

### 5.14 对外接口(B1)

B1 只做协议适配和通用能力, **不含业务判断**: 每个接口把请求转交给对应模块, 并把结果统一成同一种形态.

#### 约定

| 项 | 约定 |
| --- | --- |
| 形态 | REST(`/api/v1/...`)用于查询和命令, WebSocket(`/api/v1/stream?client_id=&since=`)用于推送(5.4) |
| 命令 | `POST /api/v1/commands/{command_name}`, 携带 `X-RP-Client-Id` 与幂等键 `command_id` (按 `(client_id, command_id)` 去重并 `asyncio.shield` 保护在途任务). 返回 `CommandReceipt` (当前生产网关实际赋值为 `confirmed / failed / unknown`; `accepted` 仅保留在类型声明中, 机器人控制的“已受理”是子步骤状态), 状态变化同步推送 `delta` 与 `command_receipt` 事件 |
| 二次确认 | `409 {code: "confirm_required", confirm: {code, title, text, confirm_label, token, rev, resolve_cmd}}`, 令牌单次有效 60 秒并绑定领域状态指纹, 带 `confirm_token` 重发(见 [capture.md §2.3](../backend/docs/capture.md#23-命令幂等在途屏蔽与确认令牌协议)) |
| 错误 | `{code, object, problem, next_step}`, 与 4.3 的"对象 + 问题 + 下一步"一致, 前端直接展示 |
| 操作端令牌 | 同一时刻只有**一个操作端**可发送网页写请求, 其余自动为只读观看, 可"接管"(4.3); 断连后保留 3 秒租约宽限. 未持有令牌返回 `403 NOT_OPERATOR`. 采集设备按键触发的状态变化推送给所有页面 |
| 预览 | `/preview` 与 `/preview/*` (HTTP + WS) 反向代理到本机回环 Viser 页面(优先实时遥操, 未启动时回落待机 3D 预览); 前端不知道端口 |
| 版本 | 路径带版本号 `/api/v1`; 状态快照带单调 `rev`, 后端导出 `openapi.json` 与 `ws-stream.schema.json` |

#### 接口一览

下表按前端页面列出, 并标注责任模块与实现状态:

| 页面 | 方法与路径 | 模块 | 状态 | 说明 |
| --- | --- | :-: | :-: | --- |
| 全局 | `GET /api/v1/health`, `GET /api/v1/state`, `WS /api/v1/stream` | B1 / B2 | 已实现 | 健康检查, 全量 `AppSnapshot` 与增量/事件推送 |
| 全局 | `POST /api/v1/operator/claim`, `/api/v1/operator/release` | B1 / B2 | 已实现 | 认领 / 释放操作端租约 |
| 全局 | `ANY/WS /preview`, `/preview/*`, `GET /api/v1/pose-assets/{filename}`, `GET /*` | B1 | 已实现 | 预览反向代理, PN 标定姿态图与前端 `dist/` 静态托管 |
| 采集 | `GET /api/v1/tasks`, `POST /api/v1/tasks` | B10 | 已实现 | 查询任务与累计进度, 新增/更新任务 |
| 采集 | `POST /api/v1/commands/{command_name}` | B1 → B6 | 已实现 | 统一采集写命令入口 (共 40 条命令, 覆盖板端启停, 白名单 Trigger 使能, 人工确认, PICO PC Service, 设备选择, 跟随/开录/停录/复原/一键收尾/标定/批次/段验收/结束向导/孤立录制处理), 完整清单见 **[capture.md §6.5](../backend/docs/capture.md#65-采集命令全量清单-post-apiv1commandscommand_name)** |
| 数据 | `GET /api/v1/recordings?tab=&batch=&q=`, `GET /api/v1/recordings/{id}` | B7 | 规划中 | 统一列表, 详情与时间线 |
| 数据 | `POST /api/v1/jobs`, `GET /api/v1/jobs`, `POST /api/v1/jobs/{id}/{cancel, resume}` | B9 | 规划中 | 回传, 回放生成, 平滑等 |
| 数据 | `POST /api/v1/cleanup/plans`, `POST /api/v1/cleanup/plans/{pid}/execute` | B9 | 规划中 | 清理计划与执行 |
| 数据 | `GET /api/v1/recordings/{id}/qc`, `PUT .../qc`, `POST .../qc/checks/{item}` | B8 | 规划中 | 质检清单与结论 |
| 数据 | `POST /api/v1/recordings/{id}/replay/open` | B8 | 规划中 | 打开回放视图 |
| 数据 | `POST /api/v1/recordings/{id}/{archive, redo}` | B10 / B6 | 规划中 | 标记已归档, 安排重采 |
| 数据 | `GET /api/v1/exports/sheet.csv?batch=` | B10 | 规划中 | 记录单导出 |
| 设置 | `GET /api/v1/diagnostics`, `POST /api/v1/diagnostics/{id}/fix` | B5 | 规划中 | 一键自检与修复 |
| 设置 | `GET /api/v1/settings`, `PUT /api/v1/settings`, `POST /api/v1/settings/apply` | B10 | 规划中 | 设置与应用 |

### 5.15 关键场景时序

- **场景 1 (从准备清单到开始批次)** 与 **场景 2 (单段采集与设备按键协同)** 已随采集模块拆分并按生产代码更新, 见 **[采集模块后端设计 §8.1](../backend/docs/capture.md#81-关键场景时序)**.

#### 场景 3: 保存之后到质检完成

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant LB as B7 录制库
    participant JB as B9 任务引擎
    participant QC as B8 质检
    FE->>WF: 确认验收
    WF-->>LB: 段已验收 (经 B10)
    LB-->>FE: 状态栏待办计数 +1 (待回传)
    FE->>JB: 回传 (选中编号)
    JB-->>FE: 数据页该行: 排队, 传输中, 校验中, 完成
    LB-->>FE: 行主按钮变为 "回放质检"
    FE->>QC: 打开质检
    QC->>JB: replay_build (如缓存不存在)
    JB-->>QC: 缓存完成 (report.json)
    QC-->>FE: L1 - L4 清单 + 嵌入回放
    FE->>QC: 保存结论 (合格 / 有条件可用 / 不合格)
    QC-->>LB: 质检记录 (经 B10)
    LB-->>FE: 行主按钮变为 "标记已归档" 或 "安排重采"
```

### 5.16 异常与降级

故障按模块隔离. 采集模块已落地的详细异常降级表 (含遥操崩溃, 后端重启恢复 `active_segment`, 探针网卡自愈, 开录 45 s 超时, 输入中断, PICO PC Service 失败, 板端 SSH/Trigger 超时与 SQLite 写缓冲) 见 **[采集模块后端设计 §8.2](../backend/docs/capture.md#82-异常与降级策略)** 与 [采集异常处理](../frontend/docs/capture/design.md#72-异常的页面表现); 跨模块与数据/设置域降级约定如下:

| 故障 | 影响域 | 降级行为 | 前端表现 | 对应 |
| --- | --- | --- | --- | --- |
| 采集链路 / 遥操 / 探针 / 板端服务异常 | B3, B4, B5, B6 | 模块独立降级, 不自动重启遥操或重试超时控制; 探针支持网卡与静默自愈; 录制中状态未知保留停止入口 | 见 [capture.md §8.2](../backend/docs/capture.md#82-异常与降级策略) | 3.6.3 #1, #3, #4, #7 |
| SSH 不可用 / 板端离线 | B4 板端清单, B9 回传, 板端清理 | 返回最近缓存并标 `offline`; 本机回放, 质检, 本机清理照常 | 板端列"未连接", 回传按钮置灰并附"查看诊断" | 3.5.2, 3.6.3 #13 |
| 日志格式变化(档位 A) | B3 解析 | 未解析行不推进 B6; 命令回执按超时判 `failed`; 契约测试在发布前拦截 | 命令报错或状态滞后 | - |
| 业务库不可写 | B10 | 不阻止录制; 写入进入 512 条内存缓冲队列 (`write_degraded=True`) | "记录单暂不可保存" | - |
| 回传中断 | B9 | 任务转 `interrupted`, 保留暂存, 可续传; 板端文件不受影响 | 行显示"继续" | 3.6.3 #13 |
| 本机磁盘不足 | B9 | 回传失败 `NO_SPACE`, 保留已有数据 | 提示先清理, 附入口 | 3.6.3 #12 |
| 清理计划过期, 数据变化 | B9 | 拒绝执行, 要求重新选择 | "数据已变化, 请刷新列表核对" | 3.5.6 |
| 回放环境缺失(离线首次) | B9 `replay_build` | 失败并给出原因 | 诊断项"回放环境"提供"准备回放环境" | - |

### 5.17 部署与测试

#### 运行形态

后端**部署在采集电脑上**, 与遥操同机, 单实例. 进程与环境相互隔离, 失败互不牵连:

```mermaid
flowchart TB
    BR["浏览器<br/>操作端 / 只读观看"]
    subgraph PC["采集电脑 (Ubuntu 22.04)"]
        MAIN["<b>后端主进程</b><br/>B1 · B2 · B5 - B10 · B3 · B4(SSH)<br/>(Python 3.10+)"]
        PROBE["<b>ROS 探针</b><br/>系统 Python + ROS 2 Humble<br/>CAPTURE_SETUP"]
        TELEOP["<b>rp_teleop 遥操</b><br/>uv 环境 · 五个进程<br/>Viser 预览 127.0.0.1"]
        OFFLINE["<b>离线工具</b> (按需启动)<br/>transfer · replay (.venv-replay) · smooth · rerun"]
        DB[("data/<br/>app.db · overlays · jobs · logs")]
        REC[("recordings/")]
    end
    ROBOT["机器人板端 (ROS 2 Jazzy)"]
    BR <-->|"HTTP / WebSocket"| MAIN
    MAIN <-->|"stdin / stdout / 日志"| TELEOP
    MAIN <-->|"本机 IPC"| PROBE
    MAIN --> OFFLINE
    MAIN --> DB
    OFFLINE --> REC
    PROBE <-->|"DDS"| ROBOT
    TELEOP ==>|"目标话题"| ROBOT
    MAIN <-->|"SSH"| ROBOT
```

- 后端语言和框架不在本节约束, 具体工程目录与技术栈选型见 [Part VI 工程结构与技术栈](./06-engineering.md). 建议使用 **Python 3.10+(asyncio)**, 便于直接导入 `transfer.py` 等标准库工具; ROS 探针必须使用系统 Python 与 Humble; 离线工具保持各自的独立环境, **后端不改变遥操 `.venv` 和回放 `.venv-replay`**.
- 后端只监听 `127.0.0.1`. 需要给穿戴者或负责人看大屏时, 在受控局域网中显式开启, 仍只有一个操作端.

#### 目录结构 (`app/backend/`)

生产工程目录与模块实现状态如下 (采集模块详细落点见 [capture.md §1.2](../backend/docs/capture.md#12-生产代码目录与模块映射)):

```text
app/backend/
  docs/
    capture.md       采集模块后端详细设计 (以生产代码为准)
  src/rp_app/
    config.py        运行时路径、环境变量与阈值配置
    contracts.py     Pydantic v2 REST/WS 与视图模型契约
    export_schemas.py 导出 OpenAPI 与 WS JSON Schema
    main.py          CLI 入口 (rp-app)
    gateway/         B1  [已实现] REST, WebSocket, 操作端租约, /preview 反代, dist 托管
    hub/             B2  [已实现] StateHub 状态中枢
    teleop/          B3  [已实现] 档位 A 遥操桥, 日志解析, 遥测, 待机 3D 预览, PICO PC Service
    robotlink/       B4  [已实现采集侧] 独立 ROS 探针, SSH 板端启停, 白名单 Trigger, df (数据侧待补)
    readiness/       B5  [已实现采集侧] 7 项就绪评估与人工确认 (设置页诊断修复待补)
    workflow/        B6  [已实现] 批次, 段状态机, 节拍步骤, 守卫与确认令牌, 标定与结束向导
    store/           B10 [已实现采集侧] SQLite WAL (11 表) + 写缓冲, 不可变覆盖层 (QC/归档/导出待补)
    library/         B7  [规划中] 合并, 阶段, 动作可用性
    qc/              B8  [规划中] 清单, 结论, 回放视图服务
    jobs/            B9  [规划中] 队列, 锁, 执行体 (transfer / replay / cleanup / smooth)
  data/              运行数据 (production/ · mock/: app.db, overlays/, logs/), 不入版本库
  tests/             8 个已落地采集后端测试套件 (见 capture.md §8.3) + 后续数据/任务测试
```

#### 测试策略

采集模块已落地 8 套自动化测试 (`test_parser_contract.py`, `test_fake_teleop.py`, `test_robotlink_probe.py`, `test_board_services.py`, `test_robot_control.py`, `test_pico_service.py`, `test_overlays_and_store.py`, `test_api_workflow.py`, 详见 [capture.md §8.3](../backend/docs/capture.md#83-生产测试覆盖-appbackendtests)); 全系统测试分层如下:

| 测试 | 方法 | 保护的风险 |
| --- | --- | --- |
| **日志契约测试** | 用真实遥操日志样本(含 `[control]`, `[recording]`, `[pn]`, `[dj06]`)校验解析结果 (`test_parser_contract.py`) | 遥操日志格式变化(档位 A 的主要风险) |
| **假遥操与探针/SSH 模拟** | 假遥操脚本 + 探针恢复测试 + SSH 板端启停与 Trigger 抢占单测 (`test_fake_teleop.py`, `test_robotlink_probe.py`, `test_board_services.py`, `test_robot_control.py`, `test_pico_service.py`) | 不接硬件即可测 B3, B4, B6 的全部命令, 回执, 守卫与自愈 |
| **假机器人(数据页)** | 本机目录模拟板端 `recordings/raw`, 模拟录制状态消息 | 测 B4, B7, B9 的回传, 删除, 续传(repository 的传输测试也用合成文件) |
| **状态机与工作流测试** | 对节拍推导, 7 项就绪, 确认令牌指纹, 阶段规则做端到端测试 (`test_api_workflow.py`) | 规则回归 |
| **任务引擎测试** | 假执行体, 注入中断, 锁冲突, 后端重启 | 并发与恢复 |
| **现场验收** | 5.18 的待验证事项不能用模拟替代 | 与 STATUS.md "待现场验收" 同类 |

### 5.18 能力对照与交付

#### 对照第 4.8 节的 8 项能力

| # | 前端依赖的能力(4.8) | 责任模块 | 接口 | 降级 |
| :-: | --- | --- | --- | --- |
| 1 | **状态推送** | B2(汇聚), 各模块(发布事实) | `WS /api/v1/stream`, `GET /api/v1/state` | 断线重连带 `since`, 缺口重发全量 |
| 2 | **控制命令**, 含回执 | B6(编排与守卫), B3 / B4(执行) | `POST /api/v1/commands/{command_name}` | 回执 `accepted / confirmed / failed / unknown`; 超时 = 结果未知 |
| 3 | **批次与记录单存储**(新增能力) | B6(业务), B10(存储) | 采集命令 + `GET/POST /api/v1/tasks`; 后续补质检/归档/CSV 导出 | 库不可写时 512 条缓冲补写, 不阻止录制 |
| 4 | **统一录制库** | B7 | `GET /api/v1/recordings` (规划中) | 板端离线返回缓存并标记 |
| 5 | **长任务** | B9 | `POST /api/v1/jobs`, `GET /api/v1/jobs`, 取消 / 继续 (规划中) | 重启后转 `interrupted`, 可续传 |
| 6 | **诊断与修复** | B5, B10(覆盖层), B3(重启) | `GET /api/v1/diagnostics`, `POST .../fix` (规划中) | 修复失败时保留原配置 |
| 7 | **任务名随批次生效** | B6(提交), B10(覆盖层), B3(重启) | `POST /api/v1/commands/batch_start` | 前端不出现"重启"概念 |
| 8 | **回放视图** | B8 | `POST /api/v1/recordings/{id}/replay/open` (规划中) | 回退为标记列表加手动定位 |

#### 交付顺序与当前进度

模块的解耦使得后端可以**分期交付**, 每期都能独立使用 (当前已按 [Part VI §6.5](./06-engineering.md#65-工程实施顺序) 优先落地 **P0 底座 + P3 采集页后端**):

| 期 | 内容 | 状态 | 依赖 | 价值 |
| :-: | --- | :-: | --- | --- |
| P0 + P3 | **底座与采集页后端**: B1, B2, B3(档位 A + 待机预览 + PICO PC Service), B4(ROS 探针 + 板端 SSH 启停/Trigger), B5(7 项就绪), B6, B10(11 表 + 覆盖层) | **已实现** ([capture.md](../backend/docs/capture.md)) | 现场环境与 `rp_teleop` | 取代启动命令, 键盘控制, 板端启停/分步使能与记录单的采集部分 |
| P1 | **数据页后端**: B4(SSH 录制清单), B7, B8, B9, B10(质检/归档/导出) | 规划中 | **不需要遥操和 ROS** | 取代 `./record` 菜单, 回放工具和记录单的质检部分 |
| P2 | **设置与诊断**: B5(设置页自检与一键修复), 设置页配置应用 | 规划中 | B10 覆盖层与存储 | 取代 YAML, 环境变量和 `ip` 命令排查 |
| P4 | **增强**: 档位 B 控制接口, 孤立录制接管强化, 抽检提醒, 回放按时刻跳转 | 规划中 | P1–P3 | 提高稳定性, 补足体验 |

#### 待验证事项

以下假设依据现有文档和代码推出, 需要在真机或现场环境验证, 验证结果回填本节:

| # | 待验证 | 依据 | 若不成立 |
| :-: | --- | --- | --- |
| 1 | 板端 `/recording/stop` 接受非发起方以 `session_id` 发起的停止 (验证通过后可设置 `RP_APP_TAKEOVER_STOP=1` 启用真机接管) | 3.6.3 #7 的人工做法 | 保持默认关闭, 给出"在板端处理"指引(见[采集异常处理](../frontend/docs/capture/design.md#72-异常的页面表现)与 [capture.md §4.2](../backend/docs/capture.md#42-孤立录制接管停止-takeover_stop)) |
| 2 | Rerun 查看器可通过 URL 参数跳转到指定时刻, 并可被 iframe 嵌入 | `replay.py --mode web` 已提供 `--serve-web` | 回退为标记列表加手动定位 |
| 3 | 覆盖层配置中的绝对路径对遥操内所有资源引用生效(含 `pn.provider.path`, 性能日志目录) | `_resource` 以配置所在目录拼接, 绝对路径原样生效 | 覆盖层与基线放在同一目录结构下, 用符号链接引用 |
| 4 | `logs/performance/*.log` 每行 JSON 的字段足以得出输入 / 发布频率, 数据年龄和发布延迟 | 2.11 的性能日志描述 | 档位 B 的快照导出补足 |
| 5 | 后端进程用户可读取 DJ06 / Xbox 的 `/dev/input/event*`, 并能按名称探测 | 1.5.1 ③ | 诊断项提示授权 |
| 6 | 板端具备 `python3`, `rsync`, `flock`, 且已配置免密 SSH | 回传文档的要求 | 诊断项"回传通道可用"失败并给出指引 |
| 7 | 删除 `processed/` 派生目录作为新增能力与团队现有的手工管理约定不冲突 | 3.5.5 | 保持手工管理, 不提供该清理类型 |


[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)
