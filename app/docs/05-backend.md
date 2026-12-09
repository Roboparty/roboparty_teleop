# Part V | 后端功能与交付方案

[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)

- **目标**: 定义支撑 Part IV 的模块, 状态模型, 接口, 部署和测试方案.
- **输入**: Part II 的系统事实, Part III 的业务规则, Part IV 的前端能力需求.
- **输出**: 可分期实现和验证的后端设计.
- **关联**: 本 Part 是设计与交付视角; 现场操作仍以 Part I 为准, 业务语义以 Part III 为准.

## 5 后端功能

本节面向**后端和前端开发者, 以及产品设计者**, 说明第 4 节三个页面背后的后端: 它由哪些模块组成, 各模块**负责什么, 不负责什么**, 模块之间如何协作, 以及如何**复用 `rp_teleop` 现有实现而不改变其行为**. 前端只渲染状态, 发送意图; 规则, 判定, 顺序, 防错和状态推导都在后端.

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
| 机器人上电与急停 | 物理上电与急停只能在机器人旁完成, 网页按钮不等于急停(1.4, 2.6, 3.2) | 板端操作员现场执行; 网页端仅可经 B4 SSH 通道执行白名单操作: 启停板端服务(`start_rp1_teleop.sh` / `stop_rp1_teleop.sh`, 启动时临时透传一次性 sudo 密码且不落盘/不入日志)以及分步调用白名单 `std_srvs/Trigger` 服务(使能/双手回零, 复位关节, 推理启停, 失能), 且不把 screen 会话或服务回执当作实时健康状态, 准备清单与收尾仍需现场人工确认(见[采集页准备清单](../frontend/feature/capture/design.md#51-准备清单)与[结束批次向导](../frontend/feature/capture/design.md#结束批次向导-5-步)) |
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
| `scripts/run_pnlink.sh`, `scripts/run_pico_controller.sh` 及参数 `--publish --recording --dj06 --gamepad` | 作为子进程启动, 参数按所选设备由 B3 拼装(1.6) | B3 | 否 |
| 键盘控制: 标准输入为管道时, `keyboard_worker` 按字节读取, 与终端按键同义 | B3 向子进程写入单个字符 `A X E B S C N F R` | B3 | 否 |
| 终端结构化日志 `[control] [state] [recording] [pn] [dj06] [worker]` | B3 逐行解析为事实(见 5.5 日志契约) | B3 | 否 |
| `logs/performance/*.log`(每个进程每秒一行 JSON) | B3 读取输入频率, 发布频率和耗时, 生成遥测 | B3 | 否 |
| Viser 只读预览 `127.0.0.1:8083`(PN) / `:8082`(PICO) | 前端用 iframe 嵌入, 由 B1 反向代理, **端口对前端不可见** | B1 | 否 |
| `/recording/status` 话题, `/recording/start`, `/recording/stop` 服务 | B4 的**只读 ROS 探针**订阅状态; 开始 / 停止仍由遥操内的录制客户端发起 | B4 | 否 |
| `src/rp_teleop/recording/transfer.py`(仅标准库; 远端辅助代码经 SSH 传入) | 导入 `list_recordings`, `Remote.query`, `deletion_plan`, `delete_recording`, `transfer_lock`; 下载以子进程执行 `--session` | B4, B7, B9 | 否 |
| `scripts/replay_recording.sh <session> --output <dir> --save-only` | 子进程生成 `replay.rrd` 与 `report.json`, 不打开查看器 | B9 | 否 |
| `scripts/smooth_recording.py` | 子进程生成 `processed/<新目录>` | B9 | 否 |
| `configs/**/*.yaml`, `fastdds_robot_link.xml` | 作为**只读基线**; 需要变更时生成**覆盖层副本**(绝对路径引用), 不改仓库文件(见 5.13) | B10 | 否 |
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

采集页, 数据页的每个动作都由后端给出**是否可用, 为什么不可用, 是否需要确认**, 前端不做判断. 采集页"采集中, 正在执行任务"时的状态示例:

```json
{
  "rev": 18342,
  "capture": {
    "mode": "capturing",
    "step": 3,
    "step_label": "执行任务中",
    "primary": {
      "id": "stop_save", "label": "停止并保存", "key_hint": "DJ06 左滑",
      "enabled": true
    },
    "actions": [
      {"id": "record_start", "label": "开始录制", "enabled": false,
       "reason": "正在录制中"},
      {"id": "restore", "label": "复原", "enabled": true}
    ],
    "segment": {"id": "20261201_143015_a1b2c3d4", "elapsed_s": 42.3, "trial": true},
    "banners": [
      {"level": "warn", "object": "PN-Link 右手", "problem": "输入已中断 320 ms",
       "next_step": "检查手套连接, 恢复后点击「重新跟随」"}
    ]
  },
  "statusbar": {
    "connection": {"robot": "connected", "input": "connected", "aux": [{"name": "DJ06", "state": "connected"}]},
    "teleop": "following",
    "recording": {"state": "recording", "text": "录制中", "elapsed_s": 42.3},
    "telemetry": [{"channel": "body", "hz": 49.8, "age_ms": 12, "state": "live"}],
    "publish": {"enabled": true}
  }
}
```

说明: `mode` 对应[采集页页面模式](../frontend/feature/capture/design.md#3-页面模式), `step` 对应[单段采集流程](../frontend/feature/capture/design.md#53-单段采集流程)的步骤, `key_hint` 只显示**当前设备**的对应按键. 所有可见文案(含异常的"对象 + 问题 + 下一步")由后端按第 4 节词表给出.

### 5.5 遥操服务(B3)

B3 是后端与 `rp_teleop` 之间**唯一**的接口. 它负责让遥操进程"按所选设备启动, 能被控制, 状态可观察", 不关心这些状态在业务上意味着什么.

#### 进程生命周期

```mermaid
stateDiagram-v2
    [*] --> stopped
    stopped --> starting: start(设备)
    starting --> running: 五个进程均 ready
    starting --> failed: 启动超时 60 秒 / 进程异常退出
    running --> stopping: stop / restart
    stopping --> stopped: 进程退出
    running --> failed: 进程异常退出 / 控制队列溢出
    failed --> stopped: 清理
```

- **启动成功的判定**: 日志依次出现 `[worker] name=... ready`(source, body, left, right), 与遥操自身的 `startup_timeout_s` 一致. 之后 B3 向 B2 发布 `teleop.running`.
- **进程异常退出**: 遥操的控制队列溢出会使其停止运行(2.5). B3 发布 `failed` 和原因, 由 B6 决定页面表现, **B3 不自动重启**, 以免在录制中重复拉起遥操.
- **退出的硬限制**: 录制中, 保存中, 或状态未知且此前在录制时, B3 拒绝 `stop`, 返回 `RECORDING_ACTIVE`. 因为**退出遥操不会停止板端录制**(2.8). 仅崩溃恢复路径可强制清理.

#### 启动参数与环境装配

这些内容对前端完全不可见(4.8). B3 根据"所选输入设备 + 当前事实"拼装:

| 项 | 取值规则 | 对应 |
| --- | --- | --- |
| 入口脚本 | PN-Link → `run_pnlink.sh`; PICO → `run_pico_controller.sh` | 1.6 ② |
| `--recording` | **始终带上**, 否则无法远端控制录制 | 1.6 ② |
| `--publish` | **仅当** B5 中"机器人已就绪"的人工确认有效时才带上; 否则不带(发布许可关闭), 确认后再由 B6 发布 `publish.set(on)` | 1.6 ②, [采集页准备清单](../frontend/feature/capture/design.md#51-准备清单)的“机器人已就绪” |
| `--dj06` | 启动时探测到 `DJ-06` 设备可读才带上 | 1.5.1 ③ |
| `--gamepad` | 启动时探测到 Xbox 手柄才带上 | 2.5 |
| `ROS_DOMAIN_ID`, `ROS_LOCALHOST_ONLY`, `RMW_IMPLEMENTATION` | 取设置(默认 `0 / 0 / rmw_fastrtps_cpp`) | 1.6 ② |
| `FASTRTPS_DEFAULT_PROFILES_FILE` | 默认指向仓库的 `fastdds_robot_link.xml`; 经诊断修复后指向**覆盖层**副本 | 1.6 ①, 5.7 |
| `CAPTURE_SETUP` | 取设置或自动发现(本机编译的 Humble 接口), 不使用板端 ARM64 的 install | 1.6 ② |
| `NO_COLOR=1` | 让日志没有颜色转义, 便于解析 | - |
| 环境 | 以**干净环境**启动, 不继承 conda / uv 的激活环境, 作用等同 1.6 的 `ros_humble` | 1.6 ② |
| 配置文件 | 仓库基线; 任务名变更时使用**覆盖层**(5.13) | 3.4.2 |

> **启动顺序保护**: `--publish` 会在遥操启动时**立即向机器人发送站姿目标**(1.6). 所以"启动遥操并发布"必须晚于"机器人已就绪"的人工确认, 这条规则由 B3 在启动前强制检查, 而不是靠前端控制按钮顺序.

#### 重启策略

对应 3.4.3 的"复用规则". 前端只看到"处理中", 是否重启, 何时重启由后端决定:

| 触发 | 是否重启遥操 | 前置守卫 |
| --- | :-: | --- |
| 切换输入设备 | 是 | 待录制, 无进行中的录制 |
| 修改任务名(随批次提交) | 是 | 同上. 在"开始本批次"时自动完成 |
| PICO 重新校准 / 更换穿戴者 | 是 | 同上 |
| DJ06 蓝牙重连 | 是(重连后才能被识别) | **无进行中的录制**; 有则先走停止流程 |
| 应用网口 / 连接类配置 | 是 | 录制中, 保存中**不允许应用**(4.6) |
| PN-Link 重新标定 | 否 | 作为 `C` 命令执行 |
| 输入中断后恢复 | 否 | 候选自动恢复, 由 B6 提示"重新跟随" |

重启流程: 优雅停止(发 `Esc` 字符, 等待 `shutdown_timeout_s`, 超时发 SIGTERM)→ 清理 → 按新参数启动 → 等待 ready.

#### 命令目录

B3 对外暴露**语义命令**, 内部映射为按键. 其他模块只使用左列.

| 命令 | 注入(档位 A) | 确认信号 | 失败信号 |
| --- | --- | --- | --- |
| `follow` | `A` | `[control]` 行 `action=A`, `mode=follow`, 且至少一路为 `armed` | 无有效输入时所有通路均非 `armed` → 回执带 `NO_FRESH_INPUT`(2.6: 无输入时 A 不预约恢复) |
| `restore` | `X` | `action=X`, `mode=stand` | `ignored` / `rejected` |
| `publish.set(on/off)` | `E`(仅当当前状态与目标不同时发送, **按状态而不是按切换**) | `E=on/off` 与目标一致 | 超时未变化 |
| `record.start` | `B` | `result=recording request queued`; 最终以 B4 的 `recording` 为准 | `recording request ignored: ...`, `recording disabled` |
| `record.stop` | `S` | `recording request queued`; 最终以 B4 的 `saving → idle + result` 为准 | 同上 |
| `pn.calibrate` | 若非站姿先 `X`, 待 `mode=stand` 后 `C` | `[pn] calibration starts in Ns` → 进度 → `calibration complete` | `calibration failed: <原因>`, `rejected: calibration requires stand mode` |
| `pn.capture.start / stop` | `N` / `F` | `[pn] command=n/f result=...` | 对应 `code != 0` |
| `pn.hand_reset` | `R` | `[pn] command=r result=...` | 同上 |
| `exit` | `Esc`(或 SIGINT) | 进程退出 | 超时后 SIGTERM, 仍存活 SIGKILL |

**回执三态**(对应 4.1 "以系统确认为准"):

| 回执 | 含义 | 判定 |
| --- | --- | --- |
| `accepted` | 后端已受理并送达遥操 | 已写入 stdin, 并看到对应 `[control-received] source=keyboard seq=N` |
| `confirmed` | 系统确认生效 | 对应 `[control] source=keyboard seq=N` 的 `result` 为应用成功, 且运行状态符合预期; **录制类命令还需 B4 的状态变化** |
| `failed` | 失败, 或超时未确认 | `ignored / rejected`, 超时(录制类 45 秒, 与录制客户端一致, 其余 3 秒) |

**发布许可状态**: 初始值取自启动参数(`--publish`), 之后以 `[control]` 行中的 `E=on/off` 为准(档位 B 由快照直接给出). `publish.set` 因此是按目标状态幂等的, 不会因重复点击而来回切换.

**命令串行**: 同一遥操的命令逐条发送, 每两条之间至少间隔两个控制周期(`tick_hz` 50 → 40 ms), 避免落入同一个控制批次: 同批次内 `RECORD_STOP` 会优先于 `RECORD_START`, 事件按来源与序号去重排序(2.5). 后端是 `keyboard` 源的**唯一写入者**, 因此事件序号 `seq` 与后端发出的有效按键数一一对应, 用于匹配回执.

#### 日志契约(档位 A)

B3 把遥操输出逐行解析为事实. 这是隐式契约, 由契约测试覆盖(见 5.17):

| 日志前缀 | 示例 | 提取的事实 |
| --- | --- | --- |
| `[worker]` | `name=body ready: ...` | 各进程是否就绪 |
| `[control-received]` | `source=dj06 ... action=RECORD_START` | 设备按键已被接收(**含来源**) |
| `[control]` | `source=keyboard seq=7 action=A result=applied mode=stand E=on -> mode=follow E=on; body=armed left=armed right=armed` | 控制结果, 运行状态, 发布许可, 每路通道的资格 |
| `[state]` | `body: live; publication permitted` | 通道新鲜度与原因 |
| `[recording]` | `recording: saving; pending=- ... \| recording session: ... \| recording path: ...` | 录制客户端视角的状态(交叉验证) |
| `[pn]` | `calibration starts in 7s`, `V-Pose: 35%`, `calibration complete; press A to follow`, `calibration failed: ... (code=...)`, `capture stream detected` | 标定阶段, 进度, 结果; 动捕数据流 |
| `[dj06]`, `[gamepad]` | `connected name=...`, `device disconnected` | 辅助设备在线状态 |
| `[pico]`, `[pico-button]` | 数据模式, 按键边沿 | PICO 输入与按键 |
| `[control] action=STOP result=publication-revoked` | - | 遥操正在退出 |

#### 遥测与设备事实

- **遥测**: 读取 `logs/performance/{source,body,left,right,runtime}.log` 的最新一行(每秒一行 JSON), 得到三路输入频率, 输入距今, 发布频率和本机发布延迟. 超过 2 秒(默认, 可配置)没有更新 → `数据过期`; 文件缺失或遥操未运行 → `数据不可用`(前端显示 `—`). 配置频率只是设定值, **以实测为准**(2.11).
- **输入设备事实**: PN-Link 来自 `[pn] capture stream detected`, `avatar stream resumed` 和三路通道的 `[state]`; PICO 来自三路通道的 `[state]`. 头显客户端是否显示 `WORKING`, 后端**看不到**, 只能是人工确认项(见[采集页准备清单](../frontend/feature/capture/design.md#51-准备清单)的输入设备与标定).
- **辅助设备**: `[dj06] connected`, `[dj06] device disconnected`, `[gamepad] ...`. DJ06 断连后重连需要重启遥操才能识别, B3 发布 `aux.dj06 = reconnected_needs_restart`, 由 B6 按重启策略处理.

### 5.6 机器人链路(B4)

B4 负责与机器人板端的所有通信, 并**把它们隐藏成与具体协议无关的接口**: `recording_status()`, `check_board_services()`, `start_board_services(ego, password)`, `stop_board_services()`, `execute_control(action)`, `list_recordings()`, `disk_usage()`, `read_session(id)`, `takeover_stop(id)`.

```mermaid
flowchart LR
    B4["<b>B4 机器人链路</b>"]
    subgraph ROS["ROS 探针 (独立小进程)"]
        P["Humble + CAPTURE_SETUP<br/>订阅 /recording/status<br/>RELIABLE · TRANSIENT_LOCAL · depth 1"]
    end
    subgraph SSH["SSH 通道 (BatchMode, 仅密钥 / agent)"]
        S["可达性 · 磁盘 df<br/>录制清单 · session.json<br/>(经 B9: 下载 · 删除)"]
    end
    R1["板端 capture_recorder<br/>(DDS)"]
    R2["板端 recordings/raw<br/>(SSH + rsync)"]
    B4 --> P --> R1
    B4 --> S --> R2
```

#### ROS 探针

| 项 | 内容 |
| --- | --- |
| 进程 | 独立进程, 加载 Humble 与 `CAPTURE_SETUP`. **不依赖遥操是否运行**, 所以准备阶段(遥操还没启动)就能读到录制状态, 支撑[采集页准备清单](../frontend/feature/capture/design.md#51-准备清单)的“机器人链路与录制服务” |
| 订阅 | `/recording/status`, QoS 与遥操内的录制客户端一致 |
| 输出 | `state, result, error, elapsed_seconds, session_id, path, request_id, missing_topics, counts_final`, 以及消息时间戳 |
| 过期 | 3 秒无消息 → `unknown`(与 `status_timeout_s` 一致) |
| 写能力 | **默认只读**. 唯一的写操作是 `takeover_stop`(见下) |
| 不可用 | 接口导入失败 / DDS 不通 → `probe.unavailable(原因)`, 进入诊断项"录制接口已加载", 采集页对应准备项失败 |

**为什么探针独立, 而不是复用遥操里的录制客户端**: 遥操里的录制客户端保留了请求关联, 只停自己的录制, 超时语义, 这些**都不改**. 探针只补充三件它做不到的事: 遥操未运行时读状态; 遥操崩溃或后端重启后发现孤立录制; 完整读取 `counts_final`, `missing_topics`, `request_id` 等字段.

#### SSH 通道

| 能力 | 实现 | 说明 |
| --- | --- | --- |
| 可达性 | `ssh` + `BatchMode=yes` + `ConnectTimeout` | 后端没有交互终端, **必须使用密钥 / agent**. 未配置时进入诊断"回传通道可用" |
| 板端清单 | `Remote.query("list")` | 每项: 编号, `session.json` 状态, 开始时间, 时长, 字节数, 是否可读; 不做哈希 |
| 读取元数据 | 读 `session.json` | 任务名, 话题, 各话题消息数, `ego_enabled`, `queue_dropped`, 错误 |
| 磁盘 | 板端 `df` | 供批次前检查和诊断 |
| 板端服务启停 | `screen -ls` + `start_rp1_teleop.sh` / `stop_rp1_teleop.sh` | 启动前新鲜复核 `screen -ls`, 有任意目标会话即拒绝重复启动; 仅在透传一次性 `sudo` 密码时使用 `ssh -tt`, 交互终端输出只用于识别 sudo 提示, 文件日志仅记录退出状态或超时; 停止前重新检查 screen 与录制状态, 确认本机遥操已退出。录制状态未知时, 仅标准会话配置下确认 `capture_session` 已退出才允许清理剩余会话; 超时不自动重试, 回执为 `unknown` 并给出日志路径; `screen` 会话只作重复启动保护, 不代表组件健康 |
| 机器人使能控制 | 远端 `rclpy` + 白名单 `std_srvs/Trigger` | 正常组单锁串行, 停止推理/失能独立通道并递增 epoch 跳过剩余子步骤; 回执仅代表已受理 |
| 下载, 删除 | 经 B9 | 见 5.10 |

`Remote.query` 等同步 SSH 调用在线程池或子进程中执行, 让主事件循环继续推送状态和处理命令. SSH 结果**缓存并限频**(清单默认 15 秒内复用, 保存完成, 任务结束时主动失效); 连接失败时 B4 返回最近一次缓存和 `offline` 标记, 本机相关功能不受影响.

#### 接管孤立录制

对应[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)中的“页面或后端重启时已有录制”以及 3.6.3 #7.

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant RL as B4 机器人链路
    participant RB as 板端 capture_recorder
    Note over RL,RB: 探针看到 state=recording, 其 request_id 不属于当前遥操
    RL->>WF: 事实 orphan_recording(session_id)
    WF-->>FE: 最近操作写入 "发现一段进行中的录制 编号"
    FE->>WF: 命令 record_start
    WF-->>FE: ORPHAN_RECORDING, 弹窗给出处理命令
    FE->>WF: 命令 takeover_stop (弹窗中确认)
    WF->>RL: takeover_stop(session_id)
    RL->>RB: /recording/stop (新 request_id, session_id)
    RB-->>RL: /recording/status = saving → idle + result
    RL->>WF: recording_finished
    WF-->>FE: 最近操作写入 "该录制已保存, 请在数据页补记" (不进入段验收)
```

- 判定孤立: 状态为 `starting / recording / saving`, 且其 `request_id` 不是当前遥操的录制客户端所发起(遥操未运行, 或遥操重启过).
- 守卫: 只允许操作端发起; 需用户确认; 同一时刻只处理一个; 超时视为结果未知, **不重试开始**, 先刷新状态. 确认仍在录制后, 只有 B3 仍持有该请求时才经 B3 停止; 请求已孤立时才经 B4 尝试接管停止. 接管未经验证或失败时, 停止入口置灰并提示在板端处理.
- 处置入口: `record_start` 通过本页录制状态、就绪与批次检查后, 若有孤立录制则返回弹窗内容和处理命令. 草稿期间选择输入设备, 或 `batch_start` 需要应用新任务名或更换穿戴者时, 同样返回处置信息.
- 记录: 段事件中写入 `takeover`. 这段录制不进入本页的段验收, 由操作员在数据页补记(3.6.3 #7). 处理后由操作员重试原操作.
- **待现场验证**: 板端 `/recording/stop` 是否接受非发起方以 `session_id` 发起的停止, 目前依据是 3.6.3 #7 的人工做法. 若板端拒绝, 接管按钮置灰并给出"在板端处理"的指引(见[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)).

#### 能知道与不能知道

| 后端**能**确认 | 后端**不能**确认, 只能由人确认或如实标注 |
| --- | --- |
| 录制状态, 时长, 编号, 保存结果 | 实机是否已使能, 是否在推理, 实际站姿是否正常 → **人工确认项**(见[采集页准备清单](../frontend/feature/capture/design.md#51-准备清单)的“机器人已就绪”) |
| 板端录制文件, 磁盘空间, 链路是否可达 | 机器人是否收到并**执行**了目标 → 预览常驻标注"显示的是目标"(见[实时预览](../frontend/feature/capture/design.md#61-实时预览)) |
| 遥操的运行状态, 三路输入, 发布许可 | 头显客户端是否 `WORKING`, 追踪器是否校准 → 人工确认项 |
| 本机数据, 回放缓存 | 数据是否适合训练 → 由人质检 |

### 5.7 就绪与诊断(B5)

B5 把 1.8 的就绪检查和 1.9 的常见问题, 变成**可注册, 可评估, 可修复**的检查项. 就绪是**结论**, 不是步骤列表(4.1).

#### 检查项模型

每个检查项是一个注册项, 自带判定逻辑:

| 字段 | 含义 |
| --- | --- |
| `id`, `scope` | 标识, 适用的设备(`pnlink` / `pico` / `both`) |
| `mode` | `auto`(后端判定) / `manual`(人工确认) |
| `depends_on` | 依赖的检查项, 依赖未通过时本项显示"等待" |
| `evaluate()` | 返回 `pass / fail / unknown / pending`, 以及 **对象, 问题, 下一步** |
| `invalidate_on` | 使人工确认**失效**的事件(见下) |
| `fixes[]` | 可执行的修复动作(诊断用) |

新增检查项只需注册, 前端按列表渲染.

#### 就绪检查的组成

```mermaid
flowchart LR
    C1["<b>C1 机器人链路</b><br/>auto · 读到录制状态 idle"] --> C2["<b>C2 机器人已就绪</b><br/>manual · 板端口令确认"]
    C2 --> C3["<b>C3 输入设备</b><br/>auto · 已选且三路数据有效"]
    C3 --> C4["<b>C4 标定</b><br/>PN: 引导 · PICO: manual"]
    C4 --> C5["<b>C5 预览核对</b><br/>manual"]
    C3 --> C6["<b>C6 发布许可与站姿</b><br/>auto"]
    C5 & C6 --> R(["ready"])
```

| 检查项 | 类型 | 判定依据 | 人工确认的失效条件 |
| --- | --- | --- | --- |
| C1 机器人链路与录制服务 | auto | B4 探针 3 秒内读到 `idle` | - |
| C2 机器人已就绪 | **manual** | 勾选"已使能, 推理中, 站姿正常, 周围无人". 是对板端口令"机器人就绪"的电子确认(3.2) | **链路重连**, 遥操重启, 长时间无活动(默认 30 分钟, 可配置) |
| C3 输入设备 | auto + 选择 | B3 中三路通道均 `live`; DJ06, Xbox 自动识别并显示为辅助设备 | 更换设备时重置 |
| C4 标定 | PN: 引导(B3 的 `[pn]` 进度); PICO: manual | PN 出现 `calibration complete`; PICO 勾选"已在头显内校准" | 更换穿戴者, 更换设备, 重新标定, 遥操重启(PICO) |
| C5 预览核对 | **manual** | 勾选"预览正常" | 更换设备或穿戴者, 重新标定 |
| C6 发布许可与站姿 | auto | 发布许可为开且运行状态为站姿(只在开始跟随前检查) | - |

#### 评估规则

- `ready` = C1 - C6 全部通过. 全部通过自动发布 `readiness: ready`, 不需要"完成"按钮.
- **开始跟随前快检**(3.4.3): 每段开始跟随前只复核 C1, C3, C6, 不要求重做人工项.
- **采集中不退回未就绪**(见[采集页页面模式](../frontend/feature/capture/design.md#3-页面模式)): 一段已开始跟随后某项失效时, B5 发布 `degraded` 和失效项, **不撤销 `ready`**; 页面如何表现由 B6 决定. 这样 B5 不需要知道页面有哪些模式.
- 评估由事实变化触发, 不轮询; 人工确认记录入库, 后端重启后保留有效期内的确认.

#### 一键自检与修复(设置页)

对应 4.6. 每项自检都同样走检查项模型, 并附修复动作:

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

B6 是采集页的"大脑": 它把 B3(怎么按键), B4(录制状态), B5(是否就绪)组合成**批次 → 段 → 流程步骤**的业务流程, 并持有全部**顺序规则和防错规则**. 前端不需要知道"先跟随再开录"这类规则, 只渲染 B6 给出的 `mode`, `step`, `primary`, `actions`.

#### 实体

| 实体 | 关键字段 | 说明 |
| --- | --- | --- |
| **批次** | `id`, 名称, `task_id`(绑定的下发任务, 体验批次为空), 任务名, `trial`(是否体验批次), 输入设备, 计划段数, 状态(`draft / open / ending / closed`), 开始 / 结束时间 | 对应 3.4 的"一次启动 + 多段采集"; 用户不手动创建(见[采集页批次条](../frontend/feature/capture/design.md#42-批次条)). `task_id` 在 `draft` 期间可改, 置为 `open` 时锁定 |
| **任务(引用)** | `task_id`, 任务名, 目标段数, 累计有效段数(按 `task_id` 汇总各批次 `accepted + deferred` 的段) | 任务由云端下发, 归任务模块管理; B6 只读取任务名与目标段数, 并提供累计段数. 哪些段最终算数(如是否要求质检合格)由任务模块或云端判定 |
| **段** | `session_id`(录制编号, 绑定后才有), `request_id`, 批次, 序号, 是否试采, 来源(`page / device:<源> / external / takeover`), 状态, 所属运行 `run_id` | 一次开始到停止并保存, 与板端 session 目录一一对应 |
| **验收** | 任务完成情况, 穿戴者, 备注, 修订历史 | 对应记录单的人工项(3.3.2) |
| **标记** | 标签, 备注, 墙钟时间, 录制内秒数 | 对应[标记异常](../frontend/feature/capture/design.md#标记异常) |

段的状态: `pending_accept`(待验收), `accepted`, `deferred`(稍后补记), `redo`(标记需重采). 待补记 = `deferred` 的段, 待重采 = `redo` 的段, 供批次条使用.

#### 段状态机

```mermaid
stateDiagram-v2
    [*] --> Ready: 就绪 且 上一段已处理
    Ready --> Starting: record.start
    Starting --> Recording: B4 状态 recording, 绑定 session_id
    Starting --> Unknown: 45 秒无结果
    Unknown --> Recording: 刷新后确认已开始
    Unknown --> Ready: 刷新后确认未开始
    Unknown --> Saving: B3 仍持有请求时由 B3 停止
    Unknown --> Saving: 确认请求孤立后由 B4 takeover_stop
    Recording --> Saving: record.stop
    Saving --> Review: idle 且给出最终结果
    Review --> Ready: 确认 / 稍后补记
    Review --> Ready: 标记需重采
```

录制进行中不会因为输入中断或状态变为未知而退出, 只增加告警(见[采集页页面模式](../frontend/feature/capture/design.md#3-页面模式)); 状态流过期时, 段仍保持 `Recording`, 按步骤推导表保留停止入口. 段状态机中的 `Unknown` **仅表示开录请求超时, 是否生效尚不确定**; 此时禁止重试开录, 只允许刷新状态. 刷新确认已开始后, 若 B3 仍持有发起请求则通过 B3 停止; 若遥操 / 后端重启导致请求不再归当前客户端所有, 则按 5.6 的孤立录制流程经确认后由 B4 尝试接管停止. B4 接管能力未验证或不可用时, 停止入口置灰并引导在板端处理(见[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)).

#### 流程步骤推导

"步骤"由 B6 根据**录制状态 × 遥操运行状态 × 段内标志**推导, 前端只读 `step` 和 `primary`. 一段从"开始跟随"起算, 开录前的跟随状态也属于本段进行中:

| 录制状态 | 遥操状态 | 段内标志 | 步骤 | 主动作 |
| --- | --- | --- | :-: | --- |
| `idle` | 站姿 | - | 1 | **开始跟随** |
| `idle` | 跟随, 过渡未结束 | - | 1(处理中) | "过渡中", 置灰 |
| `idle` | 跟随, 过渡已结束 | - | 2 | **开始录制**; 次要按钮"直接复原"(放弃本段) |
| `idle` | 保持(输入中断后恢复) | - | 1 | **重新跟随**; 次要按钮"直接复原" |
| `idle` | 复原中 | - | 1(处理中) | "复原中…", 置灰 |
| `starting` | 跟随 | 已跟随 | 2(处理中) | 无; 开录结果未知时并排保留"直接复原" |
| `recording` | 跟随, 过渡已结束 | 已跟随 | 3 | **停止并保存**(第 2 步完成后到此为"执行任务") |
| `recording` | 跟随, 过渡未结束 | - | 1(处理中) | "过渡中", 置灰(重新跟随后的过渡) |
| `recording` | 保持 | - | 1 | **重新跟随**; 次要按钮"停止并保存" |
| `recording` | 站姿 | 未跟随过(违序开录) | 1 | **开始跟随**, 次要按钮"停止并保存", 提示"尚未跟随, 当前录到的是站姿静止数据" |
| `recording` | 站姿(设备已复原) | 已跟随 | 3 | **停止并保存**, 提示"目标已回站姿, 仍在录制" |
| `saving` | 跟随 | - | 4 | **复原**(保存同时进行, 不等保存结果) |
| `saving` | 复原中 | - | 4(处理中) | "复原中…", 置灰 |
| `saving` | 站姿 | - | 3(处理中) | "保存中…", 置灰 |
| `idle` + 最终结果 | 站姿 | - | 验收 | **进入验收** → **确认, 准备下一段** |
| `idle` + 最终结果 | 跟随 / 复原中 | - | 4 / 验收 | **复原**(建议) \| 进入验收; 验收卡顶部提示"机器人仍在跟随", 提供"复原", 确认, 补记, 重采不置灰 |
| `unknown` 且此前在录制 | 请求仍由 B3 持有 | - | 保持当前步骤, 变灰 | B3 停止入口可用, 标注"板端可能仍在录制" |
| `unknown` 且录制请求已孤立 | 请求不再由 B3 持有 | - | 保持当前步骤, 变灰 | 经确认后由 B4 尝试接管停止; 未验证 / 不可用时置灰并提示在板端处理 |

- **过渡窗口**: 遥操没有"过渡结束"信号, B6 以命令确认时刻加配置的 `transition_ms`(身体 2000 ms, 双手 300 ms)再加一个小余量计算. 该值来自生效的配置, 不写死. **开录要等跟随过渡结束**, 过渡窗口内 `record_start` 被硬限制.
- **设备按键同样推进步骤**: 穿戴者用 DJ06 按 A, B3 解析出 `source=dj06 action=A` 并确认 `mode=follow`, B6 同样推进步骤并把 `followed` 置位. 页面与设备**同一套状态**, 页面不假设自己是唯一的控制者(见[设备按键与操作来源](../frontend/feature/capture/design.md#设备按键与操作来源)).

#### 守卫: 软限制与硬限制

所有"能不能做"的判断都在 B6. 命令被拒或需要确认时返回**结构化结果**, 前端只展示, 不需要知道规则:

| 守卫码 | 触发 | 级别 | 后端返回 |
| --- | --- | --- | --- |
| `NOT_READY` | 未就绪时开始跟随(一段从跟随起算) | 硬 | 未通过的检查项, 各自的对象 / 问题 / 下一步 |
| `RECORD_UNKNOWN` | 录制状态未知时开始跟随或开录 | 硬 | "无法读取录制状态, 请检查机器人连接" |
| `PENDING_ACCEPT` | 上一段未确认也未选稍后补记 | 硬 | "请先确认上一段" |
| `RESULT_UNKNOWN` | 开录请求超时(45 秒)结果未知 | 硬 | 仅允许刷新状态, **不允许重试开录** |
| `NO_FRESH_INPUT` | 输入无效时跟随 | 硬 | 具体哪一路无数据(2.6) |
| `RECORDING_ACTIVE` | 跟随 / 录制 / 保存中切换设备, 应用配置, 退出遥操, 回传, 清理 | 硬 | "录制期间不可执行" |
| `RECORD_BEFORE_FOLLOW` | 尚未跟随就点开始录制 | **软** | "尚未跟随, 开录后到开始跟随之间录到的是站姿静止数据. 仍要开始录制?" |
| `RECORD_IN_TRANSITION` | 跟随过渡未结束就点开始录制 | 硬 | "跟随过渡中, 请保持站稳, 过渡结束后再开始录制" |
| `PUBLISH_OFF` | 发布许可关闭时跟随 | 软 | "发布许可已关闭, 目标不会发给机器人" |
| `ORPHAN_RECORDING` | 板端有孤立录制时开录、切换设备、更换穿戴者、应用任务名, 或在 `batch_start` 中提交不同的任务名或穿戴者 | 硬(开录、草稿期间选择输入设备及开批次时可附处理命令) | 弹窗说明录制编号, 能接管时给出 `takeover_stop`, 否则提示在板端处理后刷新状态. 处理后由操作员重试原操作 |

**软限制的确认流程**: 命令返回 `409 confirm_required {code, text, token}`; 前端展示一次确认后, 带 `confirm_token` 重发同一命令. 令牌**单次有效**(60 秒), 并绑定命令与状态版本 `rev`, 状态变化后失效, 防止过期确认. 前端不持有任何规则.

#### 一键收尾

"一键收尾"是 B6 的**组合命令**: 停止并保存, 紧接着复原(不等保存结果). 两步分别调用 B4 / B3, 各有回执, 一步失败不影响另一步, 并分别报告.

```mermaid
flowchart LR
    S(["一键收尾"]) --> ST["record.stop<br/>(S)"]
    S --> G{"机器人仍在跟随?"}
    G -->|是| R["restore<br/>(X)"] --> W["等待过渡结束<br/>transition_ms + 余量"]
    ST --> F{"B4 最终状态"}
    F -->|"idle + saved / incomplete"| V(["进入验收<br/>(手动进入, 建议先复原)"])
    F -->|"45 秒无结果"| U["结果未知<br/>只允许刷新<br/>按请求所有权选择停止路径"]
```

页面在[一键收尾](../frontend/feature/capture/design.md#更多菜单与一键收尾)旁标注"不等于停机": 一键收尾只是软件动作, 不是急停.

#### 录制与段的绑定, 标记异常

- **页面开录**: B6 先创建待绑定的段并记录 `request_id`; B4 的状态里 `request_id` 匹配后, 绑定 `session_id`.
- **设备按键开录**: B3 的控制事件(`source=dj06 action=RECORD_START`)触发 B6 创建 `origin=device:dj06` 的待绑定段, 同样以录制状态绑定.
- **无来源的录制**(其他客户端, 其他机器, 后端未观察到开始): 创建 `origin=external` 的段并标记"待补记", 不丢弃.
- **标记异常**: `mark(tag, note)` 记录墙钟时间和**录制内秒数**(取 B4 最近状态的 `elapsed_seconds` 加本机单调时钟推算). 该时刻**近似到秒级, 用于定位**, 不等同于 MCAP 时间戳; 回放里以录制开头为零点, 与回放零点可能相差数百毫秒到秒(2.9: 时间轴以接收时间为准).

#### 段验收卡

保存结束后, B6 生成验收卡数据(见[采集页段验收](../frontend/feature/capture/design.md#54-段验收)): **机器能算的自动带出, 人只补两三项**.

| 区域 | 来源 | 模块 |
| --- | --- | --- |
| 录制编号, 路径, 结果, `counts_final`, 缺失话题 | `recording_finished` 事件 | B4 |
| 时长, 任务名, 各话题消息数, `ego_enabled`, `queue_dropped` | 板端 `session.json` | B4 读取 |
| 批次, 输入设备, 是否试采 | 批次与运行记录 | B6 / B10 |
| 任务完成情况, 穿戴者, 备注 | 用户输入; 穿戴者默认上一次; 备注自动列出本段"标记异常" | 前端提交, B6 写入 |

- **异常形态**: `incomplete`, 缺失话题非空或保存出错时, B6 将卡片标为错误形态, 附原因和建议, 并允许"标记需重采". 规则与 3.6.4 一致.
- **补记**: "稍后补记"的段进入 `deferred`; 之后在数据页详情补填, 修订**追加历史**不覆盖(5.12).
- **首段试采**: 每个批次第一段默认 `trial=true`, 验收卡附"去质检"入口, 不强制(3.4.1).

#### 批次

- **自动创建草稿**: 没有当前 `draft / open / ending` 批次时(采集页进入时, 上一批次结束后)立即创建 `draft` 批次, 任务为空, 名称为 `日期-上午 / 下午 / 晚上`(按本地时间 12 点, 18 点分段), 可改名. 这一步不启动录制, 也不表示批次已经开始.
- **绑定任务**: `draft` 批次通过 `PATCH /batches/{id}`(`task_id`)绑定下发任务, 可改选; 可选任务只含未采完的(累计有效段数 < 目标段数). 准备清单第 1 项"任务"在绑定任务或选择体验后通过. 批次置为 `open` 后拒绝修改 `task_id`(硬限制, 原因"本批次已绑定任务, 不可更换").
- **体验批次**: `trial=true`, 不绑定任务, 任务名由后端生成 `trial_HHMMSS`, 计划段数为 1. 不经过批次前检查, "开始体验"即置为 `open`(同样按任务名决定是否重启遥操). 已有一段后, 开始跟随与开录为硬限制 `TRIAL_DONE`("体验批次只含一段, 请结束体验"); 该段验收后打开结束批次向导. 体验数据照常进入待回传, 标注由数据模块处理.
- **磁盘空间检查**: 进入就绪、提交开批次和每段保存后检查, 提交时按填写的计划段数计算. 约可再录段数 < 3 或 < 本批次剩余计划段数时, 在最近操作写一条警告(所有批次, 含体验).
- **批次前检查**(3.4.2)由 B6 聚合: 板端与本机磁盘(B4, B10), 按历史平均体积估算"约可再录 N 段"; 上一批次未回传段数(B7); 绑定的任务与累计进度; 计划段数(默认为任务剩余段数). 用户提交"开始本批次"后, B6 锁定任务并应用任务名, 期间拒绝打开结束向导; 若任务名与遥操当前生效值不同, 先请求 B3 重启遥操并确认配置生效, 成功后才将批次从 `draft` 置为 `open` 并允许开录(5.5). 重启失败时批次保持 `draft`, 不开始采集.
- **结束批次向导**(3.4.4)的顺序由后端强制, 前一步未完成时后一步锁定:

| 步骤 | 内容 | 方式 | 后端执行 |
| :-: | --- | --- | --- |
| 1 | 核对没有进行中或待完成的录制 | 自动 | B6 读取 B4; 仍在录制时引导走一键收尾 |
| 2 | 机器人已支撑, 板端已停止推理并失能 | 人工确认 | 写入确认记录 |
| 3 | 退出遥操 | 自动 | B3 `exit`, 前置守卫 `RECORDING_ACTIVE` |
| 4 | 板端已关闭遥操并退出采集服务 | 人工确认 | 写入确认记录 |
| 5 | 批次摘要, 跳转数据页并筛选本批次 | 自动 | B7 生成本批次编号清单; 本批次有效段数计入任务累计 |

向导进度持久化, 刷新页面或后端重启后从当前步骤继续.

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

遥操用 `_resource(owner, value)` 以**配置文件所在目录**解析相对路径, 绝对路径原样生效. 因此覆盖层**不需要修改仓库文件**:

1. 读取基线配置(如 `configs/teleop/pnlink.yaml`).
2. 把顶层的相对引用(`robot, hands, body, controller, dexpilot, dj06, gamepad, recording`, 以及 `pn.provider.path` 等)改写为仓库内的**绝对路径**.
3. 应用覆盖: 录制任务名(生成独立的 `recording.yaml`), PN 地址与端口, 预览端口, 性能日志目录.
4. 写入 `data/overlays/<哈希>/`, 同时记录基线版本和差异清单; 覆盖层**不可变**, 内容变化则生成新目录, 过期目录定期回收.
5. B3 以 `--config <覆盖层>` 启动遥操, 并把哈希写入 `RUN`(5.12).

DDS 网口白名单同理: 生成覆盖层 `fastdds_robot_link.xml`, 并让 `FASTRTPS_DEFAULT_PROFILES_FILE` 指向它.

> 凭据: 后端**不保存任何密码**. SSH 使用密钥或 agent; 设置页只存主机, 端口和路径.

### 5.14 对外接口(B1)

B1 只做协议适配和通用能力, **不含业务判断**: 每个接口把请求转交给对应模块, 并把结果统一成同一种形态.

#### 约定

| 项 | 约定 |
| --- | --- |
| 形态 | REST(`/api/v1/...`)用于查询和命令, WebSocket(`/api/v1/stream`)用于推送(5.4) |
| 命令 | `POST /api/v1/commands/{name}`, 带 `command_id`(幂等键). 回执 `accepted / confirmed / failed / unknown`, 状态变化经推送送达; 同时支持同步等待 `?wait=accepted` |
| 软限制确认 | `409 {code: "confirm_required", confirm: {code, text, token}}`, 带 `confirm_token` 重发(5.8) |
| 错误 | `{code, object, problem, next_step}`, 与 4.3 的"对象 + 问题 + 下一步"一致, 前端直接展示 |
| 操作端令牌 | 同一时刻只有**一个操作端**可发送网页命令, 其余自动为只读观看, 可"接管"(4.3). 令牌与浏览器会话绑定. 未持有令牌的网页命令返回 `NOT_OPERATOR`. 采集设备按键触发的遥操和录制状态变化推送给所有页面 |
| 预览 | `/preview/` 反向代理到遥操的只读 Viser 页面; 前端不知道端口 |
| 版本 | 路径带版本号; 状态快照带 `rev` |

#### 命令回执流程

```mermaid
sequenceDiagram
    participant FE as 前端
    participant GW as B1 网关
    participant WF as B6 采集编排
    participant TS as B3 遥操服务
    participant TP as 遥操进程
    FE->>GW: POST commands/follow (command_id)
    GW->>GW: 校验操作端令牌, 幂等检查
    GW->>WF: follow
    WF->>WF: 守卫检查 (硬 / 软限制)
    WF->>TS: follow
    TS->>TP: 写入按键 A
    GW-->>FE: 回执 accepted
    TP-->>TS: 日志 control-received 与 control (mode=follow)
    TS-->>GW: 确认, 经状态中枢
    GW-->>FE: 推送 回执 confirmed + 状态 delta
```

#### 接口一览

下表按前端页面列出, 并标注责任模块:

| 页面 | 方法与路径 | 模块 | 说明 |
| --- | --- | --- | --- |
| 全局 | `WS /stream`, `GET /state` | B2 | 快照与增量推送 |
| 全局 | `POST /operator/claim`, `/operator/release` | B1 | 获取 / 释放操作端 |
| 全局 | `GET /preview/*` | B1 | 预览反向代理 |
| 采集 | `GET /readiness`, `POST /readiness/acks/{item}` | B5 | 准备清单, 人工确认 |
| 采集 | `POST /commands/{select_robot_mode, robot_control}` | B6 → B4 | 选择使能方式 (网页 / 板端), 分步调用白名单板端 Trigger 服务 (使能并回零双手, 复位关节, 开始推理, 独立通道停止推理 / 失能) |
| 采集 | `POST /commands/select_device` | B6 → B3 | 选择输入设备(必要时重启遥操) |
| 采集 | `POST /commands/calibrate_start` | B6 → B3 | PN-Link 标定, 进度经推送 |
| 采集 | `POST /commands/{follow, record_start, restore, stop_save, one_click_finish, publish_set}` | B6 → B3 / B4 | 流程步骤与发布许可 |
| 采集 | `POST /commands/{takeover_stop, teleop_exit}` | B6 → B4 / B3 | 孤立录制接管, 退出遥操 |
| 采集 | `POST /commands/mark_anomaly` | B6 | 标记异常 |
| 采集 | `GET /batches/current`, `PATCH /batches/{id}`, `POST /commands/{batch_start, batch_end_step}` | B6 | 批次, 批次前检查, 结束向导 |
| 采集 | `GET /segments/{id}/acceptance`, `PUT ...`, `POST /commands/{segment_accept, segment_defer, segment_redo}` | B6 | 段验收 |
| 数据 | `GET /recordings?tab=&batch=&q=`, `GET /recordings/{id}` | B7 | 统一列表, 详情与时间线 |
| 数据 | `POST /jobs`, `GET /jobs`, `POST /jobs/{id}/{cancel, resume}` | B9 | 回传, 回放生成, 平滑等 |
| 数据 | `POST /cleanup/plans`, `POST /cleanup/plans/{pid}/execute` | B9 | 清理计划与执行 |
| 数据 | `GET /recordings/{id}/qc`, `PUT .../qc`, `POST .../qc/checks/{item}` | B8 | 质检清单与结论 |
| 数据 | `POST /recordings/{id}/replay/open` | B8 | 打开回放视图 |
| 数据 | `POST /recordings/{id}/{archive, redo}` | B10 / B6 | 标记已归档, 安排重采 |
| 数据 | `GET /exports/sheet.csv?batch=` | B10 | 记录单导出 |
| 设置 | `GET /diagnostics`, `POST /diagnostics/{id}/fix` | B5 | 一键自检与修复 |
| 设置 | `GET /settings`, `PUT /settings`, `POST /settings/apply` | B10 | 设置与应用 |

### 5.15 关键场景时序

#### 场景 1: 从选择设备到就绪

重点是**启动顺序保护**: 机器人已就绪的人工确认**早于**遥操启动, 因为 `--publish` 会立即发送站姿目标(1.6).

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant RD as B5 就绪
    participant TS as B3 遥操服务
    participant RL as B4 机器人链路
    participant TP as 遥操进程
    RL-->>RD: 录制状态 idle (C1 通过)
    FE->>WF: 选择输入设备 PN-Link
    FE->>RD: 勾选 "机器人已就绪" (C2)
    RD-->>WF: C2 有效, 允许启动并发布
    WF->>TS: start(pnlink)
    TS->>TP: 启动脚本, 参数 --publish --recording (--dj06)
    TP-->>TS: worker ready (source, body, left, right)
    TS-->>RD: 三路通道 live (C3)
    FE->>WF: 开始标定
    WF->>TS: pn.calibrate
    TS->>TP: X, 等待站姿, 再 C
    TP-->>TS: 倒计时, 进度, calibration complete
    TS-->>RD: C4 通过
    FE->>RD: 勾选 "预览正常" (C5)
    RD-->>WF: ready (C1 - C6 全部通过)
    WF->>WF: 自动创建批次
    WF-->>FE: 页面进入 "就绪"
```

#### 场景 2: 单段采集流程(页面与设备共同驱动)

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 采集编排
    participant TS as B3 遥操服务
    participant RL as B4 机器人链路
    participant TP as 遥操进程
    participant RB as 板端 capture_recorder
    Note over FE,WF: 穿戴者用 DJ06 按 A
    TP-->>TS: control-received source=dj06 action=A
    TS-->>WF: 控制事件 (来源 dj06), 确认 mode=follow
    WF-->>FE: 步骤进入 2, 最近操作 "穿戴者(DJ06) 开始跟随"
    Note over WF: 等待过渡结束 (transition_ms + 余量), 之后才允许开录
    FE->>WF: 开始录制
    WF->>TS: record.start
    TS->>TP: B
    TP->>RB: /recording/start (request_id)
    RB-->>RL: /recording/status = recording
    RL-->>WF: 事实 recording + session_id, 绑定到段
    WF-->>FE: 步骤进入 3, 执行任务
    FE->>WF: 复原
    WF->>TS: restore
    Note over WF: 等待过渡结束 (transition_ms + 余量)
    FE->>WF: 停止并保存
    WF->>TS: record.stop
    TS->>TP: S
    TP->>RB: /recording/stop
    RB-->>RL: saving, 然后 idle + saved
    RL-->>WF: recording_finished
    WF-->>FE: 段验收卡 (自动带出编号, 时长, 完整性)
```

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

故障按模块隔离. 每一行都给出**影响域, 降级行为, 前端表现**, 与 3.6.3 和[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)的处置一致:

| 故障 | 影响域 | 降级行为 | 前端表现 | 对应 |
| --- | --- | --- | --- | --- |
| 遥操进程崩溃, 控制队列溢出 | B3 → `failed` | **不自动重启**. 若 B4 显示录制仍在进行 → 按"孤立录制"处理, 用户确认后接管停止 | 状态栏"遥操已停止"; "发现一段进行中的录制"(见[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)) | 3.6.3 #7 |
| 后端进程重启 | 全部模块重建派生状态 | 从 B10 恢复批次, 任务, 确认; B4 重新读取录制状态. 档位 A 下遥操子进程**无法重新接管**: 标为残留, 若正在录制先接管停止, 再回收并重启遥操 | 采集页进入"恢复中"; 发现进行中的录制时同上 | [采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现) |
| ROS 探针不可用 | B4 录制状态 → `unknown` | 开录被硬限制; B3 的 `[recording]` 行仍可展示但**不作权威**; 数据页不受影响 | 准备项 1 失败, 附"查看诊断" | 3.6.3 #3 |
| SSH 不可用 / 板端离线 | B4 板端清单, B9 回传, 板端清理 | 返回最近缓存并标 `offline`; 本机回放, 质检, 本机清理照常 | 板端列"未连接", 回传按钮置灰并附"查看诊断" | 3.5.2, 3.6.3 #13 |
| 录制中状态变为未知 | B4 | 保留 `last_known` 与停止入口; 不提示"录制已停止"; 不允许退出遥操 | 计时变灰, "板端可能仍在录制" | 3.6.3 #4 |
| 输入中断 | B3 通道状态 | B6 发布告警, 不退出采集模式, **不自动停录** | 状态栏"输入中断, 保持", 告警条写明哪一路 | 3.6.3 #1 |
| 日志格式变化(档位 A) | B3 解析 | 发布 `facts.degraded`; **未解析的状态不用于推进 B6**; 回执按超时判 `failed`; 契约测试在发布前拦截 | 诊断项报"遥操状态解析异常" | - |
| 业务库不可写 | B10 | 不阻止录制; 写入进入缓冲与补写队列 | "记录单暂不可保存" | - |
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

#### 建议目录

```text
app/backend/
  gateway/     B1  REST, WebSocket, 操作端令牌, 预览反向代理
  hub/         B2  状态中枢
  teleop/      B3  supervisor, bridge (档位 A / B), 日志解析, 遥测
  robotlink/   B4  ssh 通道, probe/ (ROS 探针, 独立进程)
  readiness/   B5  检查项注册, 诊断与修复
  workflow/    B6  批次, 段, 守卫, 一键收尾
  library/     B7  合并, 阶段, 动作可用性
  qc/          B8  清单, 结论, 回放视图服务
  jobs/        B9  队列, 锁, 执行体 (transfer / replay / cleanup / smooth)
  store/       B10 SQLite, 设置, 覆盖层生成
  data/        运行数据 (app.db, overlays/, jobs/, logs/), 不入版本库
  tests/       契约测试, 假遥操, 假机器人
```

#### 测试策略

| 测试 | 方法 | 保护的风险 |
| --- | --- | --- |
| **日志契约测试** | 用真实遥操日志样本(含 `[control]`, `[recording]`, `[pn]`, `[dj06]`)校验解析结果 | 遥操日志格式变化(档位 A 的主要风险) |
| **假遥操** | 一个小脚本: 读 stdin 按键, 输出与真实遥操相同格式的日志 | 不接硬件即可测 B3, B6 的全部命令, 回执, 守卫 |
| **假机器人** | 本机目录模拟板端 `recordings/raw`, 模拟录制状态消息 | 测 B4, B7, B9 的回传, 删除, 续传(repository 的传输测试也用合成文件) |
| **状态机测试** | 对"拍的推导", 段状态机, 阶段规则做穷举 / 属性测试 | 规则回归 |
| **任务引擎测试** | 假执行体, 注入中断, 锁冲突, 后端重启 | 并发与恢复 |
| **现场验收** | 5.18 的待验证事项不能用模拟替代 | 与 STATUS.md "待现场验收" 同类 |

### 5.18 能力对照与交付

#### 对照第 4.8 节的 8 项能力

| # | 前端依赖的能力(4.8) | 责任模块 | 接口 | 降级 |
| :-: | --- | --- | --- | --- |
| 1 | **状态推送** | B2(汇聚), 各模块(发布事实) | `WS /stream`, `GET /state` | 断线重连带 `since`, 缺口重发全量 |
| 2 | **控制命令**, 含回执 | B6(编排与守卫), B3 / B4(执行) | `POST /commands/{name}` | 回执 `accepted / confirmed / failed / unknown`; 超时 = 结果未知 |
| 3 | **批次与记录单存储**(新增能力) | B6(业务), B10(存储) | 批次, 验收, 标记, 质检, 归档接口; CSV 导出 | 库不可写时缓冲补写, 不阻止录制 |
| 4 | **统一录制库** | B7 | `GET /recordings` | 板端离线返回缓存并标记 |
| 5 | **长任务** | B9 | `POST /jobs`, `GET /jobs`, 取消 / 继续 | 重启后转 `interrupted`, 可续传 |
| 6 | **诊断与修复** | B5, B10(覆盖层), B3(重启) | `GET /diagnostics`, `POST .../fix` | 修复失败时保留原配置 |
| 7 | **任务名随批次生效** | B6(提交), B10(覆盖层), B3(重启) | `PATCH /batches/{id}` | 前端不出现"重启"概念 |
| 8 | **回放视图** | B8 | `POST /recordings/{id}/replay/open` | 回退为标记列表加手动定位 |

#### 交付顺序

模块的解耦使得后端可以**分期交付**, 每期都能独立使用:

| 期 | 内容 | 依赖 | 价值 |
| :-: | --- | --- | --- |
| P1 | **数据页后端**: B1, B2, B4(SSH 部分), B7, B8, B9, B10 | **不需要遥操和 ROS** | 先取代 `./record` 菜单, 回放工具和记录单的质检部分 |
| P2 | **设置与诊断**: B5(诊断), 配置覆盖层 | P1 的存储 | 取代 YAML, 环境变量和 `ip` 命令排查 |
| P3 | **采集页后端**: B3(档位 A), B4(ROS 探针), B5(就绪), B6 | P1, P2 | 取代启动命令, 键盘控制和记录单的采集部分 |
| P4 | **增强**: 档位 B 控制接口, 孤立录制接管强化, 抽检提醒, 回放按时刻跳转 | P3 | 提高稳定性, 补足体验 |

#### 待验证事项

以下假设依据现有文档和代码推出, 需要在真机或现场环境验证, 验证结果回填本节:

| # | 待验证 | 依据 | 若不成立 |
| :-: | --- | --- | --- |
| 1 | 板端 `/recording/stop` 接受非发起方以 `session_id` 发起的停止 | 3.6.3 #7 的人工做法 | 接管按钮置灰, 给出"在板端处理"指引(见[采集异常处理](../frontend/feature/capture/design.md#72-异常的页面表现)) |
| 2 | Rerun 查看器可通过 URL 参数跳转到指定时刻, 并可被 iframe 嵌入 | `replay.py --mode web` 已提供 `--serve-web` | 回退为标记列表加手动定位 |
| 3 | 覆盖层配置中的绝对路径对遥操内所有资源引用生效(含 `pn.provider.path`, 性能日志目录) | `_resource` 以配置所在目录拼接, 绝对路径原样生效 | 覆盖层与基线放在同一目录结构下, 用符号链接引用 |
| 4 | `logs/performance/*.log` 每行 JSON 的字段足以得出输入 / 发布频率, 数据年龄和发布延迟 | 2.11 的性能日志描述 | 档位 B 的快照导出补足 |
| 5 | 后端进程用户可读取 DJ06 / Xbox 的 `/dev/input/event*`, 并能按名称探测 | 1.5.1 ③ | 诊断项提示授权 |
| 6 | 板端具备 `python3`, `rsync`, `flock`, 且已配置免密 SSH | 回传文档的要求 | 诊断项"回传通道可用"失败并给出指引 |
| 7 | 删除 `processed/` 派生目录作为新增能力与团队现有的手工管理约定不冲突 | 3.5.5 | 保持手工管理, 不提供该清理类型 |


[← 返回总览](../README.md)

[← 上一 Part: 前端交互与产品边界](./04-frontend.md) \| [下一 Part: 工程结构与技术栈 →](./06-engineering.md)
