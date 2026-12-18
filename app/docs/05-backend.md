# Part V | 后端功能与交付方案

[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)

- **目标**: 定义支撑 Part IV 的模块, 状态模型, 接口, 部署和测试方案.
- **输入**: Part II 的系统事实, Part III 的业务规则, Part IV 的前端能力需求.
- **输出**: 可分期实现和验证的后端设计.
- **关联**: 本 Part 是设计与交付视角; 现场操作仍以 Part I 为准, 业务语义以 Part III 为准.

## 5 后端功能

本节面向**后端和前端开发者, 以及产品设计者**, 作为后端**总架构与交付概览**, 说明第 4 节四个页面背后的后端: 它由哪些模块组成, 各模块**负责什么, 不负责什么**, 模块之间如何协作, 以及如何**复用 `rp_teleop` 现有实现而不改变其行为**. 前端只渲染状态, 发送意图; 规则, 判定, 顺序, 防错和状态推导都在后端.

各模块详细设计与开发文档按 `app/backend/docs/` 拆分。本节维护总体架构、跨模块协作、尚未拆分的设置页诊断与配置设计，以及部署交付方案。接口全集、请求字段、状态机、精确超时和表结构由对应模块文档维护，本节保留职责、公共约束、实现状态与引用。

- **[认证与会话后端](../backend/docs/auth.md)** 已实现，承接 B1 应用登录、会话、账号占用与服务端踢出。
- **[采集模块后端](../backend/docs/capture.md)** 已实现，承接 B1/B2 采集契约、B3、采集侧 B4/B5、B6 与 B10 采集侧。
- **[数据模块后端](../backend/docs/data.md)** M1–M4 已编码，待现场验收，承接数据侧 B4、录制数据适配器、B7/B8/B9 与 B10 数据侧。
- **[任务模块后端](../backend/docs/tasks.md)** 已实现，真实 HTTP 平台待接入，承接 B11、任务平台适配器与 B6/B10 扩展。

“已实现”与“已编码”描述代码落地情况，现场验收与外部平台接入状态另行说明。数据模块的现场限制由 [data.md §9.4](../backend/docs/data.md#94-现场待验证清单) 维护。

> **本节起点**: 第 4.8 节"前端依赖后端提供的能力"中的 9 项清单.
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
| 平台账号注册、任务创建与分配 | 应用登录认证已实现 (见 [auth.md](../backend/docs/auth.md)); 平台任务由任务源提供 | B11 维护独立的任务平台身份, 缓存任务并回报进度; 真实 HTTP 平台待接入 (见 [tasks.md](../backend/docs/tasks.md)) |
| 多账号同时操作, 远程多机部署 | 现场是单机单操作端(4.3) | 通过"操作端令牌"保证同一时刻一个操作端 |

### 5.2 总体架构

#### 分层与模块

后端分为**接入层, 领域层, 平台层, 适配层**. 依赖只能**自上而下**: 适配层不知道页面存在; 领域层不直接操作 ROS, SSH 或解析 repository 文件格式, 通过适配层取得规范化事实. 本机录制文件也经录制数据适配器读取, 不由 B7 / B8 直接解析目录和 JSON.

```mermaid
flowchart TB
    FE["<b>前端</b> 任务 / 采集 / 数据 / 设置<br/>只渲染状态, 发送意图"]

    subgraph ACC["接入层"]
        B1["<b>B1 接入网关</b><br/>REST + WebSocket<br/>访问控制 · 命令回执 · 预览反代"]
        AUTH["<b>应用认证 · auth/</b><br/>登录会话 · 账号占用 · 踢出"]
    end

    subgraph DOM["领域层 (业务规则在这里)"]
        B5["<b>B5 就绪与诊断</b><br/>检查项 · 人工确认 · 一键自检"]
        B6["<b>B6 采集编排</b><br/>批次 · 段 · 流程步骤 · 守卫 · 验收"]
        B7["<b>B7 录制库</b><br/>合并板端与本机 · 阶段 · 下一步动作"]
        B8["<b>B8 质检</b><br/>L1 - L4 · 结论 · 回放视图"]
        B11["<b>B11 任务与身份</b><br/>任务平台身份 · 任务镜像 · 进度 · 上报队列"]
    end

    subgraph PLAT["平台层 (无业务规则)"]
        B2["<b>B2 状态中枢</b><br/>事实汇聚 · 操作端租约 · 增量推送"]
        B9["<b>B9 任务引擎</b><br/>队列 · 锁 · 进度 · 续传"]
        B10["<b>B10 存储与配置</b><br/>记录单库 · 设置 · 覆盖层"]
    end

    subgraph ADP["适配层 (对接 repository 与机器人)"]
        B3["<b>B3 遥操服务</b><br/>进程 · 命令 · 设备 · 遥测"]
        B4["<b>B4 机器人链路</b><br/>ROS 探针 · SSH 通道"]
        ADP_DATA["<b>录制数据适配器</b><br/>目录 / JSON / repository 工具<br/>→ 规范化录制事实"]
        ADP_PF["<b>任务平台适配器</b><br/>身份 · 任务 · 上报<br/>(默认本地任务源)"]
    end

    EXT1["rp_teleop 遥操进程<br/>(五个进程, 键盘 / 日志)"]
    EXT2["机器人板端<br/>capture_recorder · 磁盘"]
    EXT3[("recordings/<br/>raw · replay · transfers")]
    EXT3 --> ADP_DATA
    ADP_DATA --> B7 & B8
    EXT4["离线工具<br/>transfer · replay · smooth · rerun"]
    EXT5[("外部任务平台<br/>(真实 HTTP 待接入)")]

    FE <-->|"REST / WebSocket"| B1
    B1 --> AUTH
    AUTH --> B10
    AUTH -.->|"租约资格"| B2
    B1 --> B5 & B6 & B7 & B8 & B9 & B10 & B11
    B6 -->|"任务可选性 · 批次结束"| B11
    B11 --> B10 & ADP_PF
    ADP_PF <-->|"HTTP (待平台上线)"| EXT5
    B2 -.->|"推送"| B1
    B3 & B4 -.->|"事实"| B2
    B5 & B6 & B7 & B8 & B11 -.->|"派生状态"| B2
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
| B1 | 接入网关与认证 | 协议适配、应用登录、会话与账号占用、访问控制、命令回执、统一错误、预览反代 | 采集、数据与任务的业务判断 | `auth/` 持有会话与账号占用，网关持有命令回执 | 登录页、应用顶部栏、全部业务页面 |
| B2 | 状态中枢 | 汇聚各模块事实与派生状态、生成快照与增量推送、管理操作端租约 | 改写领域模块的事实与业务规则 | 内存快照、版本号、操作端租约 | 应用顶部栏、各页面实时更新 |
| B3 | 遥操服务 | 遥操进程的启停与参数, 向遥操注入控制命令, 解析遥操输出为事实, 设备与遥测 | 业务顺序, 录制状态权威, 就绪判定 | 遥操进程, 设备事实, 运行状态, 遥测 | 采集页状态栏与工作区 |
| B4 | 机器人链路 | 读取机器人录制状态, 板端文件与磁盘, 接管孤立录制 | 录制的发起(由遥操内的录制客户端完成, 见 5.3) | 录制状态镜像, 板端清单缓存 | 采集页状态栏与工作区、数据页 |
| B5 | 就绪与诊断 | 检查项注册与评估, 人工确认的有效期, 一键自检与修复 | 页面模式切换(由 B6 决定) | 检查结果, 人工确认记录 | 准备清单, 设置页 |
| B6 | 采集编排 | 批次, 段, 流程步骤推导, 组合命令(一键收尾), 软 / 硬限制, 段验收 | 如何按键(B3), 如何读录制状态(B4) | 批次, 段, 验收, 标记 | 采集页 |
| B7 | 录制库 | 合并板端与本机, 阶段推导, 下一步动作与可用性, 待办计数, 追溯时间线 | 执行回传, 清理(B9) | 无(纯派生, 只读视图) | 数据页, 详情抽屉 |
| B8 | 质检 | L1 - L4 清单, 结论建议与校验, 回放视图服务 | 数据传输, 缓存生成(B9) | 质检结论(经 B10 持久化) | 质检工作区 |
| B9 | 任务引擎 | 长任务的排队, 资源锁, 进度, 取消, 续传, 重启恢复; 清理的"计划 - 确认 - 执行" | 任务的业务含义 | 任务记录 | 数据页, 质检工作区 |
| B10 | 存储与配置 | 记录单库, 设置, 配置覆盖层, 导出 | 业务规则 | 全部业务元数据, 设置 | 设置页, 各页面的持久化 |
| B11 | 任务与身份 | 当前任务平台身份, 任务平台任务的本机镜像与同步, 进度拆分, 任务显示状态与 "去采集" 可用性, 批次结束后的进度上报队列 | 任务的创建与分配 (平台), 批次与段 (B6), 应用登录认证 (`auth/`) | 任务镜像, 上报记录, 同步状态 (经 B10 持久化) | 任务页, 采集页任务下拉 |

#### 协作规则

1. **事实走状态中枢, 命令走显式接口.** B6 要开始录制, 调 `B3.command("record.start")`, 不知道对应哪个按键; B7 要知道板端有哪些录制, 调 `B4.list_recordings()`, 不知道用了 SSH.
2. **重复提交保护按接口约定。** 统一采集命令入口按 `(client_id, command_id)` 去重，客户端重试需复用同一 `command_id`，细节见 [capture.md §2.3](../backend/docs/capture.md#23-命令幂等在途屏蔽与确认令牌协议)。数据写接口尚未统一接入幂等键，安排重采按来源段去重，其余重试边界见 [data.md §2.1](../backend/docs/data.md#21-访问控制幂等与错误处理)。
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

B2 汇聚公共业务状态与操作端租约。账号会话由 `auth/` 定向推送，应用顶部栏、采集页状态栏和数据页概览分别消费各自需要的状态。现行布局及跨页业务状态的规划边界见 [Part IV §4.3](./04-frontend.md#全局状态栏)。

| 状态域 | 发布者 | 内容 | 当前消费位置 |
| --- | --- | --- | --- |
| 应用会话与账号占用 | B1 `auth/` | 当前会话、账号占用、到期与释放原因，按会话定向发送 | 应用顶部栏、认证交互 |
| 操作端租约 | B2 | 操作端持有者与当前标签页资格 | 应用顶部栏、各业务动作的权限呈现 |
| 连接 | B3、B4 | 机器人、输入设备、辅助设备、遥操进程 | 采集页状态栏与准备清单 |
| 遥操作控制 | B3 | 站姿、跟随、过渡、各路保持与发布许可 | 采集页状态栏与工作区 |
| 录制 | B4 | 录制状态、结果、时长、编号与缺失话题 | 采集页状态栏与单段流程 |
| 遥测 | B3 | 三路输入频率、数据年龄、发布频率与延迟 | 采集页状态栏与遥测区域 |
| 就绪 | B5 | 检查结果、总体是否就绪与阻塞项 | 采集页准备清单 |
| 采集流程 | B6 | 页面模式、批次、当前段、待补记与待重采 | 采集页批次条、单段流程与结束向导 |
| 长任务 | B9 | 状态、进度、取消与恢复能力 | 数据页、质检工作区 |
| 库待办计数 | B7 | 待回传、待质检、待补记、可清理 | 采集页状态栏 `todo`、数据页概览 |
| 平台任务 | B11 | 任务同步、进度与上报摘要 | 任务页、采集页任务选择 |

#### 录制状态的权威规则

录制状态是全系统最关键的事实, 来源和冲突处理固定如下:

1. **以 B4 的 ROS 探针为准**(镜像 `/recording/status`), B3 从遥操日志解析的 `[recording]` 行只作交叉验证. 两者冲突时以 B4 为准.
2. **3 秒无更新 → `unknown`**(与 `status_timeout_s` 一致). 若此前是 `starting / recording / saving`, 同时标记 `last_known`, 前端据此显示"板端可能仍在录制", **不提示"录制已停止"**(3.6.2).
3. `result`, `counts_final`, `missing_topics` 只在状态回到 `idle` 或 `error` 后才构成**最终结果**; 一次录制只发布**一次** `recording_finished` 事件, 供 B6, B7 驱动验收和待办计数.
4. 状态与遥操的跟随状态**相互独立**(2.2 "采集 ≠ 录制"), B2 不合并, 只并列发布.

#### 推送协议

`WS /api/v1/stream?client_id=&since=` 要求有效应用会话。首次连接或历史缺口过大时发送 `snapshot`，可续传时补发历史消息，后续通过 `delta`、`event` 与定向 `session` 消息更新页面。

| 消息 | 公共约定 | 详细契约 |
| --- | --- | --- |
| `snapshot` | `{type, rev, data: AppSnapshot}`，包含公共业务状态 | [capture.md §2.4](../backend/docs/capture.md#24-状态推送与前端视图模型-statehub--contracts) |
| `delta` | `{type, topic, rev, data}`，生产主题为 `capture`、`operator`、`tasks`、`data` | 采集见 capture §2.4，任务见 [tasks.md §7](../backend/docs/tasks.md#7-接入契约)，数据见 [data.md §2.3](../backend/docs/data.md#23-websocket-增量推送与待办联动) |
| `event` | `{type, event, rev, data}`，类型声明包含 `control_event`、`recording_finished`、`command_receipt`、`notice`，实际发送位置由对应模块维护 | capture §2.4 |
| `session` | `{type, data: SessionView}`，按会话定向发送，独立于 `rev` 和历史回放 | [auth.md §7](../backend/docs/auth.md#7-实时推送) |

B2 从生产 Pydantic 消息模型导出 WebSocket JSON Schema，REST 契约由 FastAPI OpenAPI 导出。前端类型生成见 [Part VI §6.2](./06-engineering.md#62-前端技术栈)。历史缓冲、推送合并与慢消费者处理由 capture §2.4 维护，认证资格与租约关系见 [auth.md §6](../backend/docs/auth.md#6-与操作端租约的整合)。

#### 视图模型: 前端只渲染

采集页, 数据页的每个动作都由后端直接给出**是否可用, 为什么不可用, 是否需要确认**, 前端不做业务判断. 采集页的完整生产视图模型 (`AppSnapshot` / `CaptureStateView`, 包含 7 项准备清单, `beats`, `statusbar`, `telemetry`, `preview`, `log`, `more`, `board_services`, `calib`, `wizard`) 与 WebSocket 增量回放 / 100 ms 合并推送细节已拆分至 **[采集模块后端设计 §2.4](../backend/docs/capture.md#24-状态推送与前端视图模型-statehub--contracts)** (前端渲染见[采集页设计](../frontend/docs/capture/design.md#3-页面模式)).

### 5.5 遥操服务(B3)

B3 是后端与 `rp_teleop` 之间的接口，负责遥操进程启停、控制命令适配、日志与遥测事实，以及待机 3D 预览和 PICO PC Service 管理。运行环境与遥操独立，发布许可由 B5 门控，采集业务顺序由 B6 决定。

进程状态机、启动参数、命令字节、回执匹配、日志契约、精确超时和辅助服务策略统一由 [采集模块后端设计 §3](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3) 维护。档位 A 与规划中的档位 B 的跨模块边界见 §5.3。

### 5.6 机器人链路(B4)

B4 封装机器人通信，向领域模块提供录制事实、板端服务与控制能力、文件清单和磁盘信息。录制的正常发起仍通过 B3 对接遥操内的录制客户端，B4 负责事实确认与受限的孤立录制接管。

#### 采集侧通信 (ROS 探针、板端启停、分步使能与孤立录制接管)

采集侧已实现独立 ROS 探针、板端 SSH 服务启停、白名单 Trigger 分步控制和磁盘检查。板端控制回执、录制状态与现场人工确认各有独立依据，未知结果需要显式呈现。

探针协议与自愈、SSH 白名单、孤立录制接管开关、请求关联与超时处理由 [采集模块后端设计 §4](../backend/docs/capture.md#4-机器人链路板端服务与分步使能-b4) 维护。

#### 数据页侧 SSH 通道

数据侧清单与元数据读取已编码，真实 SSH 现场验收待完成。实现复用 `rp_teleop` 的录制传输工具，并向 B7/B9 提供缓存、离线回退和传输所需的板端事实。完整契约见 [数据模块后端开发文档 §3.1](../backend/docs/data.md#31-板端-ssh-数据通道-b4-扩展--robotlinkrecordings_sshpy)。

### 5.7 就绪与诊断(B5)

B5 分为两部分: **采集页就绪评估 (已实现)** 与 **设置页一键自检与修复 (规划中)**.

#### 采集就绪评估 (已拆分)

采集侧已实现任务、机器人链路、使能状态、输入设备、标定、预览和发布许可的就绪评估。B5 持有检查规则与人工确认，B6 消费结果并决定采集流程。检查项、确认有效期、失效条件及采集中保护规则由 [采集模块后端设计 §5](../backend/docs/capture.md#5-采集就绪评估-b5-采集侧) 维护，前端呈现见 [采集页准备清单](../frontend/docs/capture/design.md#51-准备清单)。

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

B6 组合 B3 遥操控制、B4 录制事实与板端控制、B5 就绪评估和 B10 持久化，编排批次、段、四步节拍、段验收、标定与结束向导。页面、键盘和采集设备按键共享业务状态与守卫，前端渲染后端下发的 `CaptureStateView`。

B6 持有操作顺序、软硬守卫与二次确认规则，并与 B11 协作完成任务选择、要求预填和批次结束上报。完整状态机、命令清单、恢复规则和确认协议见 [采集模块后端设计 §6](../backend/docs/capture.md#6-采集编排状态机与命令清单-b6)，任务协作见 [tasks.md §8](../backend/docs/tasks.md#8-与采集编排-b6-的协作)。

### 5.9 录制库(B7)

B7 按 `session_id` 合并 B4 板端清单、本机录制数据适配器、B10 业务元数据和 B9 活跃任务，推导录制阶段、动作可用性、待办与追溯视图。列表提供轻量摘要，详情按需加载机器事实与业务修订历史。板端离线时保留本机能力，损坏条目单独隔离。

待办分项用于数据页概览，汇总计数同步至采集页自己的状态栏 `todo`。跨页常驻待办入口仍属 [Part IV §4.3](./04-frontend.md#全局状态栏) 的规划能力。

合并与派生规则、阶段、守卫、列表与详情契约及本机适配器由 [数据模块后端开发文档 §3–§4](../backend/docs/data.md#4-统一录制库-b7--library) 维护，前端交互见 [数据页设计](../frontend/docs/data/design.md)。

### 5.10 任务引擎(B9)

B9 承接回传、回放生成、平滑和清理等长任务，负责排队、并发资源锁、进度、取消、恢复与批量失败隔离。业务模块决定任务是否可执行，B9 执行资源约束。不可逆清理采用计划、确认、执行的两阶段协议。

任务状态机、执行体、锁、回传管线、重启恢复和清理协议的精确字段与时限由 [数据模块后端开发文档 §5](../backend/docs/data.md#5-任务引擎与两阶段清理-b9--jobs) 维护。

### 5.11 质检(B8)

B8 汇集 L1 完整性与告警、L2 信号指标、L3 人工目检和 L4 采集结果，给出建议结论并校验人工提交。质检记录经 B10 追加保存，不合格段可联动 B6 安排重采。离线回放由 B8 托管查看器、B9 生成缓存、B1 提供同源反代，查看器资源锁参与清理守卫。

L1–L4 规则、请求字段、结论校验与查看器生命周期由 [数据模块后端开发文档 §6](../backend/docs/data.md#6-质检与离线回放服务-b8--qc) 维护，前端呈现见 [质检工作区设计](../frontend/docs/data/design.md#52-全屏质检工作区-datasessionidqc)。

### 5.12 元数据存储(B10)

B10 保存**只有人才知道**的业务信息, 取代 3.3.2 的人工记录单. 原则: **录制编号是唯一关联键; 修订追加不覆盖; 机器数据不进库**.

> **模块落点**
> - **采集侧已实现**，基础表、写失败缓冲与不可变覆盖层见 [capture.md §7](../backend/docs/capture.md#7-采集元数据持久化与不可变覆盖层-b10-采集侧)。
> - **认证侧已实现**，Migration v3 引入会话与账号占用，v4 扩展占用宽限，见 [auth.md §8](../backend/docs/auth.md#8-存储)。
> - **数据侧已编码，待现场验收**，Migration v5 新增数据域六表，补记修订与 CSV 导出见 [data.md §7](../backend/docs/data.md#7-数据域元数据存储与导出-b10-扩展--store)。
> - **任务侧已实现**，Migration v6 扩展任务镜像并新增上报队列，见 [tasks.md §9](../backend/docs/tasks.md#9-存储-migration-v6-storeschemapy)。
>
> v1 为基础表，v2 为索引，之后按认证、数据与任务依次增量迁移。下图表达业务实体与关联，物理表结构由上述模块文档及 `store/schema.py` 维护。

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

本小节维护设置页配置应用的规划设计，相关 REST 接口尚未实现。现有运行覆盖层已落地，详细实现由 [capture.md §7.2](../backend/docs/capture.md#72-不可变运行覆盖层-storeoverlayspy) 维护。

| 设置(4.6) | 落点 | 生效方式 | 守卫 |
| --- | --- | --- | --- |
| 默认输入设备, 键盘快捷键开关, 提示音, 抽检提醒间隔 | B10 设置 | 立即 | - |
| 默认任务名 | B10 设置 → 新批次 | 随批次提交, 必要时重启遥操 | 待录制 |
| 本机存储位置, 低空间提醒 | B10 设置 → B7 / B9 | 对新任务立即生效 | 无进行中的任务 |
| 机器人地址, SSH 端口, 板端录制目录(回传目标) | B10 设置 → B4 / B9(以 `--host --port --remote-root` 方式传给传输工具) | 立即 | 无进行中的传输 |
| 电脑连接机器人的网口 | 覆盖层 DDS 配置 | **重启遥操与探针** | 录制 / 保存中不可应用 |
| 输入设备地址(PN-Link 本机与主节点地址) | 覆盖层实时配置 | **重启遥操** | 同上 |
| `ROS_DOMAIN_ID`, `CAPTURE_SETUP`(高级) | B3 环境装配 | 重启遥操与探针 | 同上 |

规划中的设置修改统一通过“应用”提交，需要重启时先检查录制与保存守卫，再调用 B3 的进程生命周期接口。前端呈现中断影响与确认，B3 的现有启停规则见 [capture.md §3](../backend/docs/capture.md#3-遥操服务待机预览与-pico-pc-service-b3)。

#### 覆盖层的生成

遥操用 `_resource(owner, value)` 以**配置文件所在目录**解析相对路径, 绝对路径原样生效. 因此覆盖层**不需要修改仓库文件**. 生产实现 `store/overlays.py` 已提供 `build_teleop_overlay()` 与 `build_dds_overlay()`, 生成不可变目录 `data/overlays/<16位哈希>/{recording.yaml, <device>.yaml, manifest.json}` 与 `data/overlays/dds_<12位哈希>/fastdds_robot_link.xml` 并由 B3 写入 `runs.config_hash`, 完整细节见 **[采集模块后端设计 §7.2](../backend/docs/capture.md#72-不可变运行覆盖层-storeoverlayspy)**.

> 凭据: 后端**不保存任何密码**. SSH 使用密钥或 agent; 设置页只存主机, 端口和路径.

### 5.14 对外接口(B1)

B1 负责协议适配、应用认证与通用访问控制。采集、数据和任务的业务判断由对应领域模块持有，各接口的请求与响应模型由模块文档及导出的契约维护。

#### 约定

| 项 | 约定 |
| --- | --- |
| 形态 | REST 使用 `/api/v1/...`，WebSocket 使用 `/api/v1/stream?client_id=&since=`，公共消息见 §5.4 |
| 应用会话 | 业务 REST、WebSocket 与预览要求有效应用会话，白名单及本机管理通道例外见 [auth.md §4](../backend/docs/auth.md#4-接口契约) |
| 账号占用与操作端租约 | 采集命令与业务修改要求有效会话、该会话占用账号及标签页持有操作端租约。账号占用与租约的宽限、释放和恢复分别由 [auth.md §2](../backend/docs/auth.md#2-概念与状态模型) 与 [capture.md §2.1](../backend/docs/capture.md#21-访问控制与操作端租约) 维护 |
| 拒绝与接管 | 无有效会话按认证错误处理，未占用账号返回 `403 ACCOUNT_WATCH_ONLY`，已占用但未持有租约返回 `403 NOT_OPERATOR`。接管租约要求先取得账号占用，见 [auth.md §6](../backend/docs/auth.md#6-与操作端租约的整合) |
| 采集命令与确认 | `POST /api/v1/commands/{command_name}` 携带 `X-RP-Client-Id`，按 `(client_id, command_id)` 去重并返回 `CommandReceipt`。在途保护、回执与二次确认协议见 [capture.md §2.3](../backend/docs/capture.md#23-命令幂等在途屏蔽与确认令牌协议) |
| 其他请求 | 数据写接口尚未统一接入幂等键。同步、查看器维护等请求按各模块权限表执行，HTTP 方法本身不足以决定是否需要租约，见 [data.md §2.1](../backend/docs/data.md#21-访问控制幂等与错误处理) 与 [tasks.md §7](../backend/docs/tasks.md#7-接入契约) |
| 错误 | 公共错误使用 `{code, object, problem, next_step}`，业务校验附加字段按模块契约解释 |
| 预览 | `/preview` 与 `/preview/*` 将 HTTP/WS 请求代理到本机 Viser，实时遥操与待机预览的选择由 B3 提供，详见 [capture.md §2.5](../backend/docs/capture.md#25-预览反向代理-gatewayproxypy) |
| 版本 | REST 路径带 `/api/v1`，公共状态消息使用 `rev`，按会话定向的 `session` 独立于版本与回放。后端导出 OpenAPI 与 WebSocket JSON Schema |

#### 接口一览

下表按前端页面列出, 并标注责任模块与实现状态:

| 页面 | 方法与路径 | 模块 | 状态 | 说明 |
| --- | --- | :-: | :-: | --- |
| 全局 | `GET /api/v1/health`, `GET /api/v1/state`, `WS /api/v1/stream` | B1 / B2 | 已实现 | 健康检查、公共状态快照与增量/事件，以及按会话定向推送的认证状态 |
| 认证 | `POST /api/v1/auth/login`, `POST /api/v1/auth/logout` | B1 | 已实现 | 登录、退出与会话 Cookie，见 [auth.md §4.2](../backend/docs/auth.md#42-面向前端的端点) |
| 认证 | `GET /api/v1/auth/session`, `POST /api/v1/auth/occupy` | B1 | 已实现 | 当前会话与账号占用，资格和冲突规则见 auth.md |
| 本机管理 | `GET /api/v1/admin/auth/sessions`, `POST /api/v1/admin/auth/kick` | B1 | 已实现 | 仅回环来源加本机管理令牌，见 [auth.md §5.2](../backend/docs/auth.md#52-服务端踢出入口-仅本机管理通道--cli) |
| 全局 | `POST /api/v1/operator/claim`, `/api/v1/operator/release` | B1 / B2 | 已实现 | 认领 / 释放操作端租约 |
| 全局 | `ANY/WS /preview`, `/preview/*`, `GET /api/v1/pose-assets/{filename}`, `GET /*` | B1 | 已实现 | 预览反向代理, PN 标定姿态图与前端 `dist/` 静态托管 |
| 采集 | `GET /api/v1/tasks`, `POST /api/v1/tasks` | B11 / B10 | 已实现 | `GET` 兼容查询可选任务与进度; `POST` 仅显式 `RP_TASK_SOURCE=mock` 可新增/更新夹具任务 (见 [tasks.md](../backend/docs/tasks.md)) |
| 任务 | `GET /api/v1/me` | B11 | 已实现 | 当前任务平台身份与签入状态, 独立于应用登录 (见 [tasks.md](../backend/docs/tasks.md)) |
| 任务 | `GET /api/v1/tasks/mine`, `GET /api/v1/tasks/{task_id}` | B11 | 已实现 | 我的任务列表与详情 (含进度拆分, 采集记录与主按钮) |
| 任务 | `POST /api/v1/tasks/sync`, `POST /api/v1/tasks/reports/{report_id}/retry` | B11 | 已实现 | 手动同步, 重新上报被拒收的批次 ([tasks.md §7](../backend/docs/tasks.md#7-接入契约)) |
| 采集 | `POST /api/v1/commands/{command_name}` | B1 → B6 | 已实现 | 统一采集写命令入口，完整清单见 [capture.md §6.5](../backend/docs/capture.md#65-采集命令全量清单-post-apiv1commandscommand_name) |
| 数据 | `GET /api/v1/recordings?tab=&batch=&q=`, `GET /api/v1/recordings/{id}`, `POST .../acceptance` | B7 / B10 | 已编码，待现场验收 | 总-分列表, 详情时间线与补记修订 (完整清单见 **[data.md §2.2](../backend/docs/data.md#22-rest-端点全量清单)**) |
| 数据 | `POST /api/v1/jobs`, `GET /api/v1/jobs`, `POST /api/v1/jobs/{id}/{cancel, resume}` | B9 | 已编码，待现场验收 | 回传, 回放生成, 平滑等长任务 ([data.md §5](../backend/docs/data.md#5-任务引擎与两阶段清理-b9--jobs)) |
| 数据 | `POST /api/v1/cleanup/plans`, `POST /api/v1/cleanup/plans/{pid}/execute` | B9 | 已编码，待现场验收 | 两阶段清理计划与执行 ([data.md §5.5](../backend/docs/data.md#55-两阶段清理协议-计划--确认--执行-jobscleanuppy)) |
| 数据 | `GET /api/v1/recordings/{id}/qc`, `PUT .../qc`, `POST .../qc/warnings/{key}`, `POST .../qc/checks` | B8 | 已编码，待现场验收 | 质检清单, 告警确认与结论留痕 ([data.md §6](../backend/docs/data.md#6-质检与离线回放服务-b8--qc)) |
| 数据 | `POST /api/v1/recordings/{id}/replay/open`, `GET /replay/{vid}/*` | B8 / B1 | 已编码，待现场验收 | 打开托管 Rerun 查看器与同源反代 ([data.md §6.3](../backend/docs/data.md#63-托管-rerun-回放查看器与同源反代-qcviewerpy--gatewaydata_routespy)) |
| 数据 | `POST /api/v1/recordings/{id}/{archive, redo}` | B10 / B6 | 已编码，待现场验收 | 标记已归档, 安排重采 |
| 数据 | `GET /api/v1/exports/sheet.csv?batch=` | B10 | 已编码，待现场验收 | 记录单 CSV 导出 ([data.md §7.2](../backend/docs/data.md#72-补记修订与记录单-csv-导出-libraryexportpy)) |
| 设置 | `GET /api/v1/diagnostics`, `POST /api/v1/diagnostics/{id}/fix` | B5 | 规划中 | 一键自检与修复 |
| 设置 | `GET /api/v1/settings`, `PUT /api/v1/settings`, `POST /api/v1/settings/apply` | B10 | 规划中 | 设置与应用 |

### 5.15 关键场景时序

- **场景 1 (从准备清单到开始批次)** 与 **场景 2 (单段采集与设备按键协同)** 已随采集模块拆分并按生产代码更新, 见 **[采集模块后端设计 §8.1](../backend/docs/capture.md#81-关键场景时序)**.
- **场景 3 (保存之后 → 回传 → 质检 → 归档/重采)** 已随数据模块拆分, 见 **[数据模块后端开发文档 §8.1](../backend/docs/data.md#81-关键场景时序-保存后--回传--质检--归档重采)**.

### 5.16 异常与降级

故障按模块隔离. 采集模块详细降级表见 **[采集模块后端设计 §8.2](../backend/docs/capture.md#82-异常与降级策略)** 与 [采集异常处理](../frontend/docs/capture/design.md#72-异常的页面表现); 数据模块完整降级矩阵 (含 SSH 离线, 回传中断, 磁盘不足, 清理计划过期/指纹变化, 外部锁冲突, 损坏 JSON 隔离与查看器崩溃) 见 **[数据模块后端开发文档 §8.2](../backend/docs/data.md#82-异常与降级矩阵)**; 跨模块总览约定如下:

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
    auth.md          登录与会话后端设计 (以生产代码为准)
    capture.md       采集模块后端详细设计 (以生产代码为准)
    data.md          数据模块后端开发文档 (M1–M4 已编码，待现场验收)
    tasks.md         任务模块后端开发文档 (已实现, 真实 HTTP 平台待接入)
  src/rp_app/
    config.py        运行时路径、环境变量与阈值配置
    contracts/      Pydantic v2 REST/WS 与视图模型契约 (按视图树分模块, 包级统一导出)
    export_schemas.py 导出 OpenAPI 与 WS JSON Schema
    main.py          CLI 入口 (rp-app; `rp-app auth ...` 见 auth_cli.py)
    auth_cli.py      `rp-app auth sessions|kick`: 经本机管理通道查看 / 踢出登录会话
    auth/            B1  [已实现] 登录会话, 账号占用 (单处操作, 离线宽限), 到期与服务端踢出 (见 auth.md)
    gateway/         B1  REST、WebSocket、认证门禁、命令回执、预览与静态托管 (数据路由与回放反代已编码，待现场验收)
    hub/             B2  [已实现] StateHub、操作端租约与 capture/operator/tasks/data 增量主题
    teleop/          B3  [已实现] 档位 A 遥操桥, 日志解析, 遥测, 待机 3D 预览, PICO PC Service
    robotlink/       B4  [已实现采集侧] 独立 ROS 探针, SSH 板端启停, 白名单 Trigger, df (数据侧 SSH 清单见 data.md)
    readiness/       B5  [已实现采集侧] 7 项就绪评估与人工确认 (设置页诊断修复待补)
    workflow/        B6  [已实现] 批次, 段状态机, 节拍步骤, 守卫与确认令牌, 标定与结束向导
    store/           B10 SQLite WAL、写缓冲与不可变覆盖层。v1 基础表、v2 索引、v3/v4 认证、v5 数据域六表、v6 任务镜像与上报队列，细节见各模块文档
    library/         B7  [已编码，待现场验收，见 data.md] 录制数据适配器, 合并, 阶段, 动作可用性与时间线
    qc/              B8  [已编码，待现场验收，见 data.md] L1–L4 清单, 结论校验, Rerun 回放查看器托管
    jobs/            B9  [已编码，待现场验收，见 data.md] 队列, 资源锁, 执行体 (transfer / replay / cleanup / smooth)
    tasks/           B11 [已实现, 见 tasks.md] 任务平台身份, 任务镜像同步, 进度与视图推导, 上报队列
    platform/        适配 [已实现, 见 tasks.md] 本地任务源, 显式 mock 夹具, HTTP 客户端 (预留)
  data/              运行数据 (production/ · mock/: app.db, overlays/, logs/), 不入版本库
  tests/             认证、采集、数据与任务测试已落地，覆盖范围与运行入口由各模块文档维护
```

#### 测试策略

后端自动化测试位于 `app/backend/tests/`。认证入口见 [auth.md §13](../backend/docs/auth.md#13-测试)，采集覆盖见 [capture.md §8.3](../backend/docs/capture.md#83-生产测试覆盖-appbackendtests)，数据覆盖见 [data.md §9.3](../backend/docs/data.md#93-自动化测试)，任务覆盖见 [tasks.md §12.3](../backend/docs/tasks.md#123-测试矩阵-appbackendteststasks)。全系统测试分层如下。

| 测试 | 方法 | 保护的风险 |
| --- | --- | --- |
| **日志契约测试** | 用真实遥操日志样本(含 `[control]`, `[recording]`, `[pn]`, `[dj06]`)校验解析结果 (`teleop/test_parser.py`) | 遥操日志格式变化(档位 A 的主要风险) |
| **假遥操与探针/SSH 模拟** | 假遥操脚本 + 探针恢复测试 + SSH 板端启停与 Trigger 抢占单测 (`teleop/`, `robotlink/`) | 不接硬件即可测 B3, B4, B6 的全部命令, 回执, 守卫与自愈 |
| **假机器人(数据页)** | 本机目录模拟板端 `recordings/raw`, 模拟录制状态消息 | 测 B4, B7, B9 的回传, 删除, 续传(repository 的传输测试也用合成文件) |
| **状态机与工作流测试** | 对节拍推导, 7 项就绪, 确认令牌指纹, 阶段规则做端到端测试 (`workflow/`, `gateway/`) | 规则回归 |
| **任务引擎测试** | 假执行体, 注入中断, 锁冲突, 后端重启 | 并发与恢复 |
| **现场验收** | 5.18 的待验证事项不能用模拟替代 | 与 STATUS.md "待现场验收" 同类 |

### 5.18 能力对照与交付

#### 对照第 4.8 节的 9 项能力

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
| 9 | **任务同步与进度上报**(新增能力) | B11, 任务平台适配器 | `GET /api/v1/me`, `GET /api/v1/tasks/mine`, `POST /api/v1/tasks/sync` (已实现, 见 [tasks.md](../backend/docs/tasks.md)) | 平台不可达时使用本机缓存, 上报排队并退避重试, 不阻塞采集 |

#### 交付顺序与当前进度

模块的解耦使得后端可以**分期交付**, 每期都能独立使用 (当前已按 [Part VI §6.5](./06-engineering.md#65-工程实施顺序) 优先落地 **P0 底座 + P3 采集页后端**):

| 期 | 内容 | 状态 | 依赖 | 价值 |
| :-: | --- | :-: | --- | --- |
| P0 + P3 | **底座与采集页后端**: B1, B2, B3(档位 A + 待机预览 + PICO PC Service), B4(ROS 探针 + 板端 SSH 启停/Trigger), B5(7 项就绪), B6, B10(11 表 + 覆盖层) | **已实现** ([capture.md](../backend/docs/capture.md)) | 现场环境与 `rp_teleop` | 取代启动命令, 键盘控制, 板端启停/分步使能与记录单的采集部分 |
| P1 | **数据页后端** B4(SSH 录制清单)、B7、B8、B9、B10(质检/归档/导出) | 已编码，待现场验收 ([data.md](../backend/docs/data.md)) | **不需要遥操和 ROS** | 取代 `./record` 菜单, 回放工具和记录单的质检部分 |
| T | **任务模块**: B11, 本地与夹具任务源适配器, B6 守卫与预填, B10 Migration v6; 真实 HTTP 平台待接入 | 已实现 ([tasks.md](../backend/docs/tasks.md)) | P0 + P3 | 查看当前任务源提供的任务, 批次进度自动入队回报 |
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

### 5.19 任务与身份(B11)

> 任务模块为 5.18 之后新增的模块. 为保持既有章节编号与交叉引用不变, 编号排在最后.

B11 已实现任务平台身份、任务镜像与同步、任务页视图及批次进度上报队列. 任务平台身份独立于已实现的[应用登录认证](../backend/docs/auth.md); 真实 HTTP 平台待接入 (见 [tasks.md](../backend/docs/tasks.md)).

- **数据主权**: 平台是任务定义的权威, 本机是批次与段的权威. 进度按同版本平台累计与报告确认结果一起对账, 再叠加未确认报告, 防止响应丢失重复计数; 旧版本响应不覆盖新镜像.
- **适配器隔离**: 经 `TaskPlatform` 协议访问; 默认 `RP_TASK_SOURCE=local` 在真机与 `--mock` 下保持一致, 显式 `mock` 提供八任务夹具, HTTP 客户端预留待接入 (见 [tasks.md](../backend/docs/tasks.md)).
- **与 B6 协作**: `task_select` 与 `batch_start` 的任务守卫 (暂停, 取消, 已采完, 设备要求) 与任务页主按钮共用同一判定; `wizard_close` 通过一次 B10 事务关闭批次并插入报告; 草稿在同步后刷新, 开始前重新校验, 已开始批次保留快照.
- **降级**: 任务平台不可达时使用缓存, 上报排队退避重试; 任务身份失效时的限制见 [tasks.md](../backend/docs/tasks.md), 应用登录规则见 [auth.md](../backend/docs/auth.md).

完整的进度口径, 同步与合并规则, 上报状态机, 接口与视图模型, Migration v6 及验证入口见 **[任务模块后端开发文档](../backend/docs/tasks.md)** (前端交互见 [任务页设计](../frontend/docs/tasks/design.md)).


[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)
