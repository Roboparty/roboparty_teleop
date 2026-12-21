# 数据模块 (Data) 后端开发文档

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [数据页前端设计](../../frontend/docs/data/design.md) \| [采集模块后端设计](./capture.md) \| [Part II 数据链路](../../docs/02-data-flow.md) \| [Part III 业务流程](../../docs/03-workflow.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

- **定位**: 数据模块后端的权威设计与开发文档, 由 [Part V 后端功能与交付方案](../../docs/05-backend.md) 拆分并引用, 与 [数据页前端设计](../../frontend/docs/data/design.md) 一一对应.
- **当前状态**: **M1–M4 已编码, 待现场验收**. 代码位于 `app/backend/src/rp_app/` 的 `library/` (B7 与适配器), `jobs/` (B9 与两阶段清理), `qc/` (B8 与查看器托管), `store/records.py` (Migration v5) 与 `gateway/data_routes.py`; 前端位于 `app/frontend/web/src/features/data/`. `--mock` 模式在 `<data_dir>/mock_robot_raw` 与 `<data_dir>/mock_recordings` 生成 §9.2 全部典型状态, 回传使用 `transfer.pull_one` 本身; 回放生成与平滑在模拟模式下写出同结构的文件, 查看器为页面内示意. [§9.4](#94-现场待验证清单) 现场项 (Rerun 嵌入与反代, 板端 SSH, 离线回放环境, 真实样本) 尚未验证.
- **边界**: 本文覆盖数据模块所需的全部后端能力: **B4 数据侧 SSH 通道**, **录制数据适配器**, **B7 统一录制库**, **B8 质检与回放视图服务**, **B9 长任务引擎与两阶段清理**, **B10 数据域持久化 (Migration v5) 与记录单导出**, 以及在已有 **B1 / B2** 基础上的路由与推送扩展. 已落地的采集模块后端见 [capture.md](./capture.md).
- **核心约束**: **机器数据以文件为准, 业务数据以库为准**; **复用 `rp_teleop` 已验证实现而不改写其规则**; **前端零业务逻辑**, 阶段, 动作可用性, 清理风险与质检建议均由后端输出.
- **数据依据**: 录制字段按板端 WBC `capture_recorder` (schema v6) 源码与本仓库 `rp_teleop` 离线工具核对。尚无真实录制样本，字段依据与限制见 [§10](#10-录制数据来源与限制)，现场验证项见 [§9.4](#94-现场待验证清单)。正文规则以对应模块章节为准.

---

## 1. 架构、职责与代码落点

### 1.1 运行时装配与跨模块协作

数据模块装配在现有单进程 `asyncio` 运行时 `AppRuntime` (`gateway/app.py`) 内, 复用既有 B1 网关, B2 状态中枢, B4 机器人链路与 B10 SQLite 存储底座, 新增 `library/` (B7 + 适配器), `qc/` (B8), `jobs/` (B9) 三个独立子包.

```mermaid
flowchart TB
    FE["前端 SPA (数据页 / 质检工作区)<br/>总览列表 · 详情抽屉 · 清理确认 · 离线回放"]

    subgraph ACC["接入与中枢 (复用已有 B1 / B2)"]
        B1["B1 接入网关 · gateway/<br/>/api/v1/recordings · /jobs · /cleanup · /exports<br/>/replay/{viewer_id}/* 同源反代与 .rrd 流"]
        B2["B2 状态中枢 · hub/<br/>data / jobs 增量推送 · statusbar.todo 联动"]
    end

    subgraph DOM["领域层 (数据模块核心规则)"]
        B7["B7 统一录制库 · library/<br/>四源合并 · 阶段与进度四格<br/>下一步动作与守卫 · 待办计数 · 时间线"]
        B8["B8 质检服务 · qc/<br/>L1–L4 清单 · 建议结论与强校验<br/>Rerun 查看器进程托管"]
    end

    subgraph PLAT["平台层"]
        B9["B9 任务引擎 · jobs/<br/>队列 · 资源锁 · 录制闸门<br/>进度解析 · 重启恢复 · 两阶段清理"]
        B10["B10 元数据存储 · store/<br/>SQLite WAL (Migration v5)<br/>质检/归档/派生/任务表 · CSV 导出"]
    end

    subgraph ADP["适配层"]
        B4["B4 机器人链路 (数据侧) · robotlink/<br/>SSH BatchMode 清单缓存 · session.json 读取"]
        LAD["录制数据适配器 · library/adapter.py<br/>扫描本机 recordings/{raw,.incoming,transfers,replay,processed}"]
    end

    EXT_REC[("本机 recordings/<br/>raw · .incoming · transfers<br/>replay · processed · .transfer.lock")]
    EXT_TOOLS["rp_teleop 离线工具 (只复用, 不改写)<br/>transfer.py · replay_recording.sh · smooth_recording.py · rerun"]
    EXT_ROBOT["机器人板端 (SSH + rsync + flock)<br/>/home/robo/rp1_deploy_wbc/recordings/raw"]
    B6["B6 采集编排 (已有)<br/>录制状态 · 批次待重采联动"]

    FE <-->|"REST / WS / /replay/*"| B1
    B1 --> B7 & B8 & B9 & B10
    B2 -.->|"delta / event"| B1
    B7 --> B4 & LAD & B10
    B7 -.->|"读取运行中任务"| B9
    B7 -.->|"待办计数 / data 刷新"| B2
    B8 --> LAD & B9 & B10
    B8 -->|"安排重采 redo"| B6
    B9 --> B4 & B7 & B10 & EXT_TOOLS
    B9 -.->|"状态变化通知"| B7
    B6 -.->|"录制状态变化 / 录制闸门"| B7 & B9
    LAD --> EXT_REC
    EXT_TOOLS --> EXT_REC
    B4 <-->|"SSH"| EXT_ROBOT
    EXT_TOOLS <-->|"SSH + rsync"| EXT_ROBOT
```

### 1.2 代码落点

数据模块实现分布于 `app/backend/src/rp_app/`:

| 职责 | 主要落点 |
| --- | --- |
| 配置与运行时 | `config.py`, `gateway/app.py`, `gateway/runtime.py` |
| API 与契约 | `gateway/data_routes.py`, `gateway/proxy.py`, `contracts/data.py` |
| 板端通道与本机适配 | `robotlink/recordings_ssh.py`, `library/adapter.py`, `library/tools.py` |
| 录制库与规则 | `library/service.py`, `library/views.py`, `library/rules.py` |
| 质检与回放 | `qc/service.py`, `qc/viewer.py` |
| 长任务与清理 | `jobs/engine.py`, `jobs/runners.py`, `jobs/cleanup.py` |
| 持久化与导出 | `store/records.py`, `store/schema.py`, `library/export.py` |

### 1.3 路径与运行参数 (`config.py`)

本机录制目录优先使用 `RP_LOCAL_RECORDINGS_DIR`，否则读取 `recording_transfer.json` 的 `local_root`；相对路径以 `teleop_dir` 为基准。`--mock` 模式默认隔离至 `<data_dir>/mock_recordings/`。这保证数据模块与 `rp_teleop` 使用同一目录及 `.transfer.lock`。

采集流程中，“稍后补记”保留全部现场异常标记；“验收”与“重采”仅保留已选标签对应的标记。

数据模块新增默认参数 (`config.py`):

| 参数 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `local_recordings_dir` | `RP_LOCAL_RECORDINGS_DIR` | `<teleop_dir>/<local_root>` (`rp_teleop/recordings`) | 本机录制根目录 |
| `remote_list_cache_ttl_s` | `RP_DATA_REMOTE_CACHE_TTL_S` | `15.0` | B4 板端录制清单 SSH 缓存 TTL |
| `cleanup_plan_ttl_s` | `RP_DATA_CLEANUP_PLAN_TTL_S` | `600.0` (10 分钟) | 两阶段清理计划有效期 |
| `replay_viewer_idle_timeout_s` | `RP_REPLAY_VIEWER_IDLE_S` | `900.0` (15 分钟) | Rerun Web 查看器无活动自动回收超时 |
| `allow_transfer_during_recording` | B10 setting `allow_transfer_during_recording` | `False` | 录制闸门默认关闭 (录制/保存期间禁止回传与清理), 预留设置页放开开关 |

---

## 2. 接入契约、REST/WS 端点与视图模型 (B1 / B2 扩展)

### 2.1 访问控制、幂等与错误处理

访问控制沿用 [auth.md](./auth.md) 的应用会话与账号占用规则，以及 [capture.md §2.1](./capture.md#21-访问控制与操作端租约) 的本机隔离与操作端租约。

- **会话门禁** 数据路由与回放反代要求有效应用会话，表中的“只读”表示无需操作端租约。
- **业务修改** 补记、告警确认、人工检查、质检保存、归档、重采、创建与取消/恢复任务、创建与执行清理计划、通知重试均要求会话占用账号并持有操作端租约。未占用账号返回 `403 ACCOUNT_WATCH_ONLY`，未持有租约返回 `403 NOT_OPERATOR`。
- **查询与查看器维护** 清理范围查询、通知隐藏、回放打开/心跳/关闭允许已登录的只读端调用。已有有效缓存可以浏览，需要新建或重建缓存时只读端收到 `permission_required`，接管后才可触发构建，详见 §6.3。
- **重复提交保护** 安排重采按来源段去重。数据写接口尚未统一接入 `X-RP-Command-Id` / `command_id` 幂等键，客户端重试仍需谨慎。统一幂等保护是待补齐项，采集命令入口的保证见 [capture.md §2.3](./capture.md#23-命令幂等在途屏蔽与确认令牌协议)。
- **统一错误体** 使用 `ErrorDetail(code, object, problem, next_step)`，前端直接呈现，领域校验的附加字段以响应模型为准。

### 2.2 REST 端点全量清单

业务 REST 接口使用 `/api/v1` 前缀，回放反代位于同源 `/replay` 路径。

| 分组 | 方法与路径 | 模块 | 权限 | 说明 |
| --- | --- | :-: | :-: | --- |
| **总览列表 (总)** | `GET /api/v1/recordings` | B7 | 只读 | 查询参数: `tab=pending\|all\|abnormal`, `subfilter=transfer\|qc\|deferred\|cleanup`, `location=all\|local\|remote`, `batch=`, `q=`, `refresh=0\|1`. 返回 `RecordingListView` (轻量摘要列表 + `counts` + `storage` + `batches[]` + `robot_online` + `recording_gate`) |
| **详情回溯 (分)** | `GET /api/v1/recordings/{session_id}` | B7 | 只读 | 返回 `RecordingDetailView` (完整元数据, 5 阶段时间线, 话题消息数明细, 传输摘要, 回放摘要, 完整记录单与修订历史, 异常取证指引, 派生列表, 物理路径) |
| **补记/修订** | `POST /api/v1/recordings/{session_id}/acceptance` | B7 / B10 | 操作端 | 对 `deferred` 或无记录单历史录制补填/修订采集结论, 穿戴者, 备注; 按 `revision + 1` 只追加不覆盖, 同步写 `segment_events` 并刷新待办计数 |
| **质检工作区** | `GET /api/v1/recordings/{session_id}/qc` | B8 | 只读 | 返回 `QcWorkspaceView` (L1 完整性与告警, L2 信号质量数值表, L3 目检项与当前勾选态, L4 采集结果与异常标记, 后端建议结论, 历史质检记录, 当前回放状态与查看器状态) |
| **质检告警确认** | `POST /api/v1/recordings/{session_id}/qc/warnings/{key}` | B8 | 操作端 | 请求体 `{acked: boolean}`，更新 L1 告警确认草稿，返回 `DataCommandResult` |
| **人工目检** | `POST /api/v1/recordings/{session_id}/qc/checks` | B8 | 操作端 | 请求体 `{key?, checked?, all?: string[]}`，更新单项或批量 L3 草稿，返回 `DataCommandResult` |
| **保存质检结论** | `PUT /api/v1/recordings/{session_id}/qc` | B8 / B10 | 操作端 | 提交 `{conclusion, reason, ranges, operator}`，`ranges` 为时间范围字符串，`operator` 必须通过非空校验。服务端合并此前的 L1/L3 草稿，追加 `qc_records` 并返回 `DataCommandResult` |
| **打开回放视图** | `POST /api/v1/recordings/{session_id}/replay/open` | B8 / B9 | 只读，构建需操作端 | 返回 `ReplayView`。有效缓存复用查看器，已有构建返回进度，需要新建缓存且无租约时返回 `permission_required`，其他状态见 §6.3 |
| **回放心跳/关闭** | `POST /api/v1/recordings/{session_id}/replay/heartbeat`<br/>`DELETE /api/v1/recordings/{session_id}/replay` | B8 | 只读 | 维持查看器活跃计时或离开质检工作区时主动释放查看器进程与 `locked_by_viewer` 锁 |
| **回放反代** | `GET /replay/{viewer_id}/viewer`<br/>`GET /replay/{viewer_id}/viewer/{subpath:path}`<br/>`GET /replay/{viewer_id}/recording.rrd` | B1 / B8 | 只读 | 同源反代 Rerun Web 资源与返回已校验的 `.rrd` 文件，viewer 两种路径也接受 `HEAD`，`.rrd` 支持 `Range` 请求，隐藏内部端口 |
| **归档与重采** | `POST /api/v1/recordings/{session_id}/archive` | B10 / B7 | 操作端 | 请求体 `{confirmed: true, operator, location?}` (`operator` 必填归档人姓名). 仅记录已留存标记, 不拷贝文件 |
| | `POST /api/v1/recordings/{session_id}/redo` | B8 / B6 | 操作端 | 按 `session_id` 幂等登记 `redo_requests`，返回关联批次的重采计数及是否已登记，规则见 §6.2 |
| **长任务引擎** | `POST /api/v1/jobs` | B9 | 操作端 | 提交 `{kind: "transfer"\|"replay_build"\|"smooth", targets: string[], options?: {...}}`，返回 `DataCommandResult`，其中 `job_id` 关联任务，`accepted` 与 `skipped` 描述提交结果 |
| | `GET /api/v1/jobs`, `GET /api/v1/jobs/{job_id}` | B9 | 只读 | 查询进行中及最近任务状态, 进度与子任务汇总 |
| | `POST /api/v1/jobs/{job_id}/cancel` | B9 | 操作端 | 取消排队或运行中任务 (`transfer` 发 `SIGINT` 保留暂存; `cleanup` 仅在段间取消) |
| | `POST /api/v1/jobs/{job_id}/resume` | B9 | 操作端 | 续传/重试 `interrupted` 或 `failed` 任务 (仅针对未完成子任务重新入队) |
| **清理范围** | `POST /api/v1/cleanup/scopes` | B9 / B7 | 只读 | 请求体 `{targets: string[], derived?: string[]}`，返回可选范围 `CleanupScopeView[]` |
| **两阶段清理** | `POST /api/v1/cleanup/plans` | B9 / B7 | 操作端 | 请求体 `{scope: "robot"\|"cache"\|"local"\|"processed", targets: string[]}` (严禁空/通配符/预选). 返回冻结 `CleanupPlanView` (`plan_id`, `expires_at`, `items[]`, `blocked[]`, `risks[]`, `total_bytes`) |
| | `GET /api/v1/cleanup/plans/{plan_id}` | B9 | 只读 | 返回冻结计划 `CleanupPlanView` |
| | `POST /api/v1/cleanup/plans/{plan_id}/execute` | B9 | 操作端 | 请求体 `{ack_risks: string[], confirm_text: "删除"}`，复核后创建清理任务并返回含 `job_id` 的 `DataCommandResult` |
| **单段任务取消** | `POST /api/v1/recordings/{session_id}/job/cancel` | B9 | 操作端 | 取消该段当前任务，返回 `DataCommandResult` |
| **通知重试** | `POST /api/v1/notices/{notice_id}/retry` | B9 | 操作端 | 重试通知对应任务，返回 `DataCommandResult` |
| **通知隐藏** | `DELETE /api/v1/notices/{notice_id}` | B9 | 只读 | 隐藏通知，返回 `DataCommandResult` |
| **记录单导出** | `GET /api/v1/exports/sheet.csv?batch=&tab=` | B10 / B7 | 只读 | 导出符合 Part III 3.3.2 规范的 UTF-8 (带 BOM) CSV 记录单 |

### 2.3 WebSocket 增量推送与待办联动

数据模块通过现有 `WS /api/v1/stream` 发布轻量摘要。消息模型见 [contracts/stream.py](../src/rp_app/contracts/stream.py)，运行时装配见 [gateway/runtime.py](../src/rp_app/gateway/runtime.py)。完整录制列表、详情和任务进度通过 §2.2 的 REST 接口取得。

- **快照字段** `AppSnapshot.data` 为 `DataSummaryView`，字段为 `counts`、`robot_online`、`recording_gate_active`、`active_jobs` 和 `library_rev`。`active_jobs` 是活跃任务数量，存储详情与完整任务列表由各自 REST 响应提供。
- **增量主题** 生产消息使用 `{type: "delta", topic: "data", rev, data: DataSummaryView}`。前端观察 `snapshot.data.library_rev` 变化后刷新录制列表及关联视图。
- **推送合并** `DataModule` 按 `PUBLISH_INTERVAL_S = 0.3` 合并脏标记，最多每 300 ms 发布一次数据增量。
- **采集页待办联动** 数据变化发布 `data` 增量并将采集状态标记为待刷新，`capture.statusbar.todo` 由 B7 汇总待回传、待质检、待补记和可清理计数。
- **其他推送契约** 公共 `snapshot`、`delta` 与 `event` 的缓冲和合并见 [capture.md §2.4](./capture.md#24-状态推送与前端视图模型-statehub--contracts)，按会话发送的 `session` 见 [auth.md §7](./auth.md#7-实时推送)。

### 2.4 总-分视图模型契约 (`contracts/data.py`)

为严格支撑前端"总-分"架构, 列表与详情拆分为两层 Pydantic 模型:

| 模型 | 对应前端层次 | 核心字段 (关键设计) |
| --- | --- | --- |
| **`RecordingSummaryView`** | **总 · 首页列表行** | `session_id`, `batch_id`, `batch_name`, `task_name`, `trial: bool`, `has_sheet: bool`, `wearer`, `device`, `started_at`, `duration_s`, `total_bytes`, `ego_enabled: bool`, `mark_count: int`, `robot_state` (`saved\|incomplete\|unfinalized\|recording\|saving\|unreadable\|offline\|none`; `saving` 仅来自实时录制状态, `session.json` 不写该值; `unfinalized` 见 §4.1), `schema_version`, `legacy_schema: bool` (非 v6), `segment_status` (`pending_accept\|accepted\|deferred\|redo\|none`), `local_state` (`none\|partial\|present`), `local_verified: bool`, `location_label` (`"本机 · 下载时已校验"` 等), `replay_state`, `capture_outcome` (`成功\|失败\|中断\|待补记\|待验收\|无记录单`, 见 §4.3), `qc_conclusion`, `archived: bool`, `stage`, `progress_cells[4]`, `flags[]`, `next_action: DataActionView \| None`, `actions: list[DataActionView]`, `active_job: RowJobProgressView \| None`, `derived: list[DerivedSummaryView]`, `selectable_for_batch: bool`, `select_disabled_reason` |
| **`RecordingDetailView`** | **分 · 详情抽屉** | 继承摘要核心字段 + `timeline: list[TimelineStageView]` (5 阶段) + `machine_meta` (`schema_version`, `started_at_ns`, `closed_at_ns`, `duration_s` (= `closed_time_ns − start_time_ns`, 文件中无此字段), `counts_final` (派生: `closed_time_ns` 非空即为最终统计, 文件中无此字段), `queue_dropped`, `missing_topics[]`, `topic_counts: dict[str, int]`, `error`, `ego` 设备参数 (序列号/分辨率/帧率, 仅启用 EGO 时)) + `transfer_info` (`status`, `source_host`, `remote_root`, `completed_at`, `file_count`, `files_digest_preview[]`) + `replay_summary` (`status`, `warnings[]`, `topic_stats_brief[]`) + `sheet` (`run_id`, `config_hash`, `acceptances[]` 完整修订历史, `marks[]` 带 `elapsed_s`) + `forensic_guide: ForensicGuideView \| None` + `derived_details[]` (含 `smoothing_report` 指标) + `paths` (`robot_path`, `local_raw_path`, `local_replay_path`, `local_transfer_path`, 各目录字节数) |
| **`DataActionView`** | 行/抽屉动作契约 | `id` (`transfer\|resume_transfer\|qc\|view_warnings\|archive\|redo\|cleanup\|forensic\|smooth\|supplement`), `label`, `primary: bool`, `enabled: bool`, `disabled_reason: str \| None`, `diagnostic_target: str \| None` |

---

## 3. 板端数据通道与录制数据适配器 (B4 数据侧 / `library/adapter.py`)

### 3.1 板端 SSH 数据通道 (B4 扩展 · `robotlink/recordings_ssh.py`)

复用 `rp_teleop/src/rp_teleop/recording/transfer.py` 的 `Remote` 类与远端探测脚本, **不重新发明 SSH 协议**:

| 能力 | 底层复用 | 实现约束 |
| --- | --- | --- |
| 板端录制清单 | `Remote.query("list")` | 通过 `asyncio.to_thread` 在受限线程池执行, 不阻塞主事件循环; 强制 `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ConnectTimeout=5`; 只读 `session.json` 基础信息与目录大小, **不做哈希**. 现有 `list_recordings` 每行仅返回 `name, status, start_time_ns, duration_s, bytes, error?`, 不足以支撑仅板端行的任务名, EGO 标识与异常原因; 因此在 `transfer.py` `list_recordings` 行内**追加只读字段** `schema_version`, `task`, `ego_enabled`, `closed_time_ns`, `recorder_error` (`session.json.error`), `missing_topics`, `queue_dropped` (纯增量, 不改动 `status` 判定, 排序, 锁与删除规则, `./record` 列表输出不变), 禁止改为逐段 SSH 读取 |
| 读取单段 `session.json` | 复用 `Remote` 只读读取 `<remote_root>/<id>/session.json` | 仅在用户点击详情抽屉且本机无 `raw/<id>` 时按需调用, 避免列表扫描产生 N+1 SSH |
| 缓存与主动失效 | 内存缓存 (`ttl = 15 s`, 可配置) + 单飞锁 (`asyncio.Lock`) + 过期后台刷新 (stale-while-revalidate) | 并发请求复用同一飞行中 SSH 查询; 缓存**过期**时读请求立即返回上一份清单, 并在后台发起一次 SSH 查询, 完成后唤醒 B7 刷新循环, 有变化再推送新的 `library_rev` (板端接受 TCP 但 SSH 握手不应答时, 每次查询要等满 `ssh_connect_timeout_s`, 不能让页面加载承担); 只有首次查询与主动 `invalidate()` 后的读请求会等待新清单. 在录制状态变化、回传或板端清理任务结束时主动 `invalidate()`, 用户点"刷新" (`refresh=1`) 时强制同步查询 |
| 离线降级 | 捕获 SSH 超时 / 连接拒绝 / 认证失败 | 置 `robot_online = False`, 返回最近一次缓存清单并将每条记录的 `robot_state` 标记为 `offline` (保留上次观察到的 `last_known_robot_state` 供提示), 记录结构化错误供跳转设置诊断 |

### 3.2 本机录制数据适配器 (`library/adapter.py`)

领域层 (B7 / B8) 不直接拼接文件路径或手工解析 JSON, 全部经 `LocalRecordingAdapter` 取得规范化的只读事实快照 `LocalRecordingSnapshot`:

1. **单次请求快照一致性**: 扫描开始时在单次 `asyncio.to_thread` 调用中按顺序扫描 `raw/`, `.incoming/`, `transfers/`, `replay/`, `processed/`, 生成不可变字典快照, 避免合并过程中目录变更造成行状态自相矛盾.
2. **目录与文件解析规则**:
   - **`raw/<session_id>/`**: 读取 `session.json` v6 实际字段 (`schema_version`, `session_id`, `request_id`, `path`, `status`, `error`, `start_time_ns`, `closed_time_ns`, `task`, `topics`, `ego_enabled`, `ego`, `queue_dropped`, `message_counts`, `missing_topics`, `timezone`, `timestamp_source`), 字段清单与来源见 [§10.2](#102-sessionjson-v6-实际字段与派生规则). 文件中**没有** `duration_s` 与 `counts_final`: `duration_s` 按 `closed_time_ns − start_time_ns` 计算 (与 `transfer.list_recordings` 一致), `counts_final` 按 `closed_time_ns` 非空派生. `schema_version != 6` 时标 `legacy_schema = True` (见 §4.2). 若存在 `bag/metadata.yaml` 作为补充核对; 统计目录总字节数. JSON 损坏或不可读时**不抛异常中断整个列表**, 而是标记 `unreadable = True` 与 `parse_error`.
   - **`.incoming/<session_id>/`**: 存在即标 `partial_download = True` (`local_state = "partial"`, 可续传).
   - **`transfers/<session_id>.json`**: 严格沿用 `transfer.py` / `./record` 的 `backup_label` 判定逻辑 —— 仅当 `status == "complete"` 且记录中的 `host` 与 `remote_root` 与当前 `RobotConfig` 匹配时, 才置 `local_verified = True` (文案 `"本机 · 下载时已校验"`). 若仅存在 `raw/<id>` 而无匹配的完成传输记录, 置 `local_verified = False` (文案 `"本机存在 · 未经系统回传校验"`). 记录 `status` 取值为 `transferring` / `complete` / `failed` / `interrupted`; 若为 `transferring` 但当前无该段活跃 `transfer` 任务 (进程被强杀或断电残留), 按 `interrupted` 处理.
   - **`replay/<session_id>/`** 列表扫描仅检查 `report.status == "complete"`、`.rrd` 存在与 `rrd_bytes` 匹配，输出轻量候选状态。列表不全量哈希，候选状态不可直接用于 L1 ④ 或启动查看器。`replay/open`、L1 ④ 与 `.rrd` 反代前必须调用与 `replay.cache_signatures_match()` 一致的规则，核对 `signature.cache_version`、`signature.hashes`（`session.json`、所有 MCAP 及存在时的 `metadata.yaml`）、`preview_width`、`stale_ms`、`hand_stale_ms`，再核对 `.rrd` 实际字节数与 SHA256。兼容旧签名中的 `source` 路径字段，比较时忽略该字段。源目录移动且文件内容未变可以复用缓存。源文件、参数或版本变化均使缓存失效。
     - 完整校验结果可按文件清单、每个源文件及 `.rrd` 的 `(size, mtime_ns, ctime_ns, inode)`、报告身份和当前选项缓存。扫描发现新增或删除源文件、任一身份变化、选项或版本变化时失效，不能只缓存 `.rrd` 自身的校验结果。应用内写操作主动失效，重新构建前后均复核源指纹。校验与反代在同一资源锁内完成。
     - 失效缓存不得继续输出 L1 通过或旧告警确认。重建前获取 session/cache 写锁，确认无查看器占用，按受控本机路径清理失效或不完整输出目录，再调用原工具生成新缓存。原工具会拒绝已有失效输出，不能直接再次调用并假定会覆盖。失败保留 `raw/`，清除本次未完成输出并展示重试入口。缓存重建后使旧告警确认和目检草稿失效，已保存质检历史保留。
     - 若无 `raw/<id>` 仅有 `replay/<id>`，标 `cache_only = True`，无法核对源签名时不能作为当前有效回放。
   - **`processed/<derived_dir>/`**: 读取 `smoothing_report.json` 与 `session.json` 中的 `processing` 追溯字段, 提取 `sigma_ms`, `gap_ms`, `joints` 指标变化与字节数, 挂载到对应原录制的 `derived[]` 下. `smooth_recording.py` 只写 `processing.source` (源目录绝对路径) 而无 `source_session_id`, 故按 `Path(processing.source).name` 派生, 并以 B10 `derived_sessions.source_session_id` 为准; 派生目录内的 `session.json` 是原录制的副本 (`status=saved`, `session_id` 改为派生目录名), 不得作为独立录制并入列表.
3. **路径安全**: 所有 `session_id` 参数经 `transfer.session_name()` 校验 (拒绝 `..`, `/`, 隐藏路径与符号链接越界).

### 3.3 复用的 `rp_teleop` 原有实现与禁改红线

| `rp_teleop` 资产 | 调用方式 | 严禁改写或绕过的核心规则 |
| --- | --- | --- |
| `src/rp_teleop/recording/transfer.py` | 直接导入 `list_recordings`, `Remote`, `deletion_plan`, `delete_recording`, `transfer_lock`, `session_name`; 下载经子进程 `python -m rp_teleop.recording.transfer --session <id> ...` | 双次源端 SHA256 校验, `.incoming` 暂存与原子移入 `raw/`, 删除指纹复核与符号链接拒绝, `.transfer.lock` 互斥锁; `deletion_plan` 拒绝未收尾 (`closed_time_ns` 为空或 `status` 非 `saved/incomplete/failed`) 的录制. 唯一允许的改动是 §3.1 所述 `list_recordings` 只读字段追加 |
| `scripts/replay_recording.sh` / `replay.py` | 子进程 `--output <replay/id> --save-only` | 离线无 ROS 读取 MCAP, 缓存签名校验, 拒绝复用不完整输出目录; 仅支持 `schema_version == 6`, 拒绝未登记话题 |
| `scripts/smooth_recording.py` | 子进程 `raw/<id> processed/<id>_upper_gaussian<sigma>ms` | 仅平滑腰部与双臂 `/tracking/current_reference`, 不改动原 `raw/` |
| `.venv-replay` `rerun` | 子进程 `rerun --serve-web --bind 127.0.0.1 --web-viewer-port <p> <url>` | 同源 HTTP URL 加载模式, 不暴露 gRPC 端口给前端 |

---

## 4. 统一录制库 (B7 · `library/`)

B7 是**纯派生只读视图层**: 不维护独立持久化表, 任何时候均可由 `B4 (板端) + LocalRecordingAdapter (本机) + B10 (业务库) + B9 (进行中任务)` 实时重算.

### 4.1 四源合并与数据主权

```mermaid
flowchart LR
    R["B4 板端清单 (缓存 15s)<br/>status · duration · bytes · task · ego · error"] --> M["按 session_id 合并"]
    L["LocalRecordingAdapter<br/>raw · .incoming · transfers · replay · processed"] --> M
    S["B10 业务库<br/>batches · segments · acceptances · marks<br/>qc_records · archive_marks · derived"] --> M
    J["B9 活跃任务 + B4 实时录制状态<br/>transfer/replay/cleanup/smooth · 录制闸门"] --> M
    M --> O1["RecordingSummaryView[] (总 · 列表)"]
    M --> O2["RecordingDetailView (分 · 详情抽屉)"]
    M --> O3["DataSummaryView (待办计数 · 存储概览)"]
```

- **主键**: 以目录名 `session_id` 取四源并集. v6 录制器生成格式为 `北京时间YYYYMMDD_HHMMSS_` + 随机十六进制后缀 (如 `20261103_110858_931f78f7`, 后缀不补零, 长度不固定), 与 `session.json.session_id` 一致; 解析与展示不得假设后缀定长.
- **无记录单兼容**: 仅存在于板端或本机 (例如命令行 `./record` 采集或历史遗留), 在 B10 `segments` 中无记录的录制照常合并展示, 标 `has_sheet = False`, 前端显示 `"无记录单"`, 计入"待补记"并允许在详情抽屉补填记录单.
- **实时录制状态覆盖**: 若 B4 ROS 探针当前报告 `state in ("recording", "saving")` 且绑定了该 `session_id`, 强制将该条的 `robot_state` 置为实时态, 防止 15 s SSH 缓存滞后导致误操作. `saving` 只存在于实时状态 (`session.json` 从 `recording` 直接改写为 `saved` / `incomplete`).
- **未正常收尾判定 (`unfinalized`)**: v6 录制器在开始时即写入 `status: "recording", closed_time_ns: null`, 仅在停止收尾时重写; 强杀进程或断电时该文件永久停留在 `recording`. 因此当文件 (板端或本机) `status == "recording"` 且 `closed_time_ns` 为空时: 若 B4 探针在线且报告当前活跃段正是该 `session_id`, 视为真实录制中 (`recording`); 若探针在线但报告 `idle` / `error` 或活跃段为其他 `session_id`, 置 `robot_state = "unfinalized"` (未正常收尾); 若探针离线或状态 `unknown`, 置 `recording` 并附 `flags["status_unknown"]`, 按"录制状态未知"处理.

### 4.2 阶段、进度四格与下一步动作推导

进度四格固定为 **`[保存, 回传, 质检, 归档]`**, 每格状态为 `pending | active | done | error`, 另带一个短标 `label` (悬停与读屏文字).
色调 `tone` 只在"完成但需留意"时下发 `"warn"` (本机存在但未校验, 质检结论为有条件可用, 回传中断 / 未完成下载, 孤立缓存); 其余格不带 `tone`, 颜色只由状态决定 (前端图例: 已完成 / 进行中 / 完成但需留意 / 异常·不合格 / 未开始).
行阶段 `stage` 按下表**自上而下**取第一条命中规则:

| 优先级 | 命中条件 | `stage` | 进度四格示意 |
| :-: | --- | --- | --- |
| 1 | 板端 `recording` / `saving`, 或录制状态 `unknown` 且此前正在录制该段 | `in_progress` (进行中, 不可操作) | `[active, pending, pending, pending]` |
| 2 | `unreadable == True` (本机或板端 `session.json` 损坏) | `corrupted` (异常: 元数据损坏) | `[error, ...]` |
| 3 | 板端 `incomplete` / `unfinalized`, 或 `legacy_schema` (非 v6), 或本机 `cache_only`, 或 `partial_download` 且无活跃回传任务 | `abnormal` (异常) | 对应格 `error` (`legacy_schema` 为 `[done, done/pending, pending, pending]` 并带"旧格式"短标) |
| 4 | 该段存在 `queued` / `waiting` / `running` 的 `transfer` 任务 | `transferring` (回传中) | `[done, active, pending, pending]` |
| 5 | 板端 `saved` 且本机 `local_state != "present"` | `pending_transfer` (待回传) | `[done, pending, pending, pending]` |
| 6 | 本机 `local_state == "present"` 且无最新质检记录 | `pending_qc` (待质检) | `[done, done, pending, pending]` |
| 7 | 已有质检记录且未标记归档 | `pending_archive` (待归档 / 待重采) | `[done, done, done/error, pending]` |
| 8 | 已标记归档 | `archived` (待清理 / 已归档) | `[done, done, done, done]` |

**下一步动作 (`next_action`) 与可用性守卫**:
`next_action(row)` 与 [数据页前端设计 §3.4](../../frontend/docs/data/design.md#34-行主按钮与状态驱动规则) 完全一一对应; 在生成动作对象后, 统一过一遍守卫链, 不通过时置 `enabled = False` 并填充 `disabled_reason`:

| 守卫条件 | 受影响动作 | `disabled_reason` |
| --- | --- | --- |
| 录制闸门开启 (正在 `recording` / `saving`, 或录制中转 `unknown`) 且未在设置中放开 | `transfer`, `resume_transfer`, 全部 `cleanup` | `"录制期间不回传, 避免占用链路和磁盘"` (清理为 `"录制期间暂不可清理, 避免占用链路和磁盘"`) |
| 板端离线 (`robot_online == False`) | `transfer`, `resume_transfer`, 板端清理 | `"未连接到机器人"` (附 `diagnostic_target="robot_ssh"`) |
| 该段被活跃 B9 任务锁定 (`locked_by_job`) | `transfer`, `cleanup`, `replay_build`, `smooth` | `"该段正在执行任务, 请稍后再试"` (回传中为 `"该段正在回传, 请稍后再试"`) |
| 该段被打开的 Rerun 查看器占用 (`locked_by_viewer`) | `cleanup_cache`, 本机清理 | `"该段正在回放质检中, 请先关闭质检工作区"` |
| 板端 `incomplete` / `unfinalized` | `transfer` | `"仅已保存的录制可回传, 请先查看原因与取证指引"` |
| 录制未明确结束或 `unreadable` | 全部 `cleanup` | 与 `transfer.deletion_plan` 规则一致 |
| `unfinalized` (未正常收尾) | 全部 `cleanup` | `"录制未正常收尾, 系统不删除未收尾数据, 请按取证指引人工处理"` (主按钮为 `forensic`) |
| `legacy_schema` (非 v6 旧格式) | `qc`, `replay_build`, `smooth` | `"旧版录制格式 (schema vN), 不支持离线回放质检与平滑"` |
| 无质检结论 (`legacy_schema` 除外) | `archive` | `"请先完成回放质检"` |
| 段 `segment_status == "redo"` (采集现场已判需重采) | `redo` | `"采集现场已标记需重采, 已计入批次待重采"` |

### 4.3 标签页、筛选、排序与待办计数

所有筛选, 排序与计数均在后端 `library/service.py` 完成, 默认按 `started_at DESC` 排序:

| 概念 | 精确判定条件 (B7 实时计算) |
| --- | --- |
| **待回传** (`pending_transfer`) | `robot_state == "saved"` 且 `local_state != "present"` |
| **待质检** (`pending_qc`) | `local_state == "present"` 且无 `qc_records` 且非 `legacy_schema` |
| **待补记** (`pending_deferred`) | B10 段 `status == "deferred"`, 或录制在 B10 中无 `acceptances` 记录 (`has_sheet == False` 且非进行中/损坏). `status == "pending_accept"` (采集页验收进行中) **不计入** |
| **采集结论 `capture_outcome`** | 取最新 `acceptances.outcome`: `成功` / `失败` / `中断` (采集页三选一); `status == "deferred"` 或 outcome 为空 → `待补记`; `status == "pending_accept"` → `待验收`; 无 `segments` 行 → `无记录单`. `status == "redo"` 另加 `flags["field_redo"]` ("现场判重采") |
| **可清理** (`pending_cleanup`) | (已归档 且 仍有板端或本机副本) 或 (最新质检结论为 `rejected` 且已填原因 且 仍有副本) |
| **待处理标签页** (`tab=pending`) | 命中上述 4 类待办之一, 或正在回传中的行 |
| **异常标签页** (`tab=abnormal`) | `robot_state in ("incomplete", "unfinalized", "unreadable")` 或 `legacy_schema` 或 `partial_download` 或 `cache_only` 或录制状态 `unknown` |
| **状态栏待办总数** (`statusbar.todo`) | `pending_transfer + pending_qc + pending_deferred + pending_cleanup` (按行去重或分项明确口径: 概览条显示 4 个分项数, 状态栏总数为去重待办段数或 4 项之和, 两者在 `DataSummaryView` 中同时返回并保持文档与前端一致; 推荐采用**分项计数 + 总待办项之和**, 与 [Part IV 4.3](../../docs/04-frontend.md#待办计数) 保持一致) |

### 4.4 详情组装与追溯时间线

`GET /api/v1/recordings/{session_id}` 按录制编号组装 `RecordingDetailView`, 每个阶段**只从权威来源读取**:

| 时间线阶段 | 权威数据源 |
| --- | --- |
| **1. 采集** | B10 (`segments`, `batches`, `runs`, `acceptances` 全部修订, `marks`) + `session.json` (任务名, 精确起止时间). 本阶段"人"展示**穿戴者**；质检与归档记录保存提交时填写的姓名 |
| **2. 回传** | 本机 `transfers/<id>.json` (来源主机/路径, 完成时间, 文件列表与 SHA256) |
| **3. 质检** | B10 (`qc_records` 全部修订) + `replay/<id>/report.json` (摘要与告警) |
| **4. 后处理** | 本机 `processed/<dir>/smoothing_report.json` + B10 (`derived_sessions`) |
| **5. 归档与清理** | B10 (`archive_marks`, `segment_events` 中的归档/清理记录) |
| **完整性与异常原因** | 本机或板端 `session.json` (`missing_topics`, `message_counts`, `queue_dropped`, `error`; `counts_final` 按 `closed_time_ns` 派生); `incomplete` / `unfinalized` 时附标准取证指引 (`unfinalized` 额外说明: 文件停留在录制中, MCAP 可能缺少文件尾, 系统不提供删除, 需在板端人工取证后手动处理) |

---

## 5. 任务引擎与两阶段清理 (B9 · `jobs/`)

B9 统一负责 `transfer`、`replay_build`、`cleanup`、`smooth` 等长任务的排队, 资源锁, 进度上报, 取消与重启恢复. 业务准入规则由发起方 (B7 / B8) 校验, B9 不内置业务判断.

### 5.1 任务状态机与持久化恢复

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> waiting: 资源锁被占用 / 录制闸门关闭
    waiting --> queued: 条件满足
    queued --> running
    running --> succeeded
    running --> failed
    running --> interrupted: 取消 / 后端重启 / 网络中断
    interrupted --> queued: 继续 (续传未完成子任务)
    queued --> cancelled: 取消
    failed --> queued: 重试失败子任务
    succeeded --> [*]
    cancelled --> [*]
```

- **批量父子模型**: 一次提交多个 `targets` 时创建一个父任务 (`jobs`) 与 N 个子任务 (`job_items`). **逐段执行, 互不影响**: 某子任务失败后继续执行后续子任务, 父任务最终汇总 `succeeded_count` / `failed_count` 与每项错误.
- **后端重启恢复**: `AppRuntime.start()` 启动 B9 时扫描 B10 `jobs` / `job_items`, 将上次进程残留的 `running` / `queued` / `waiting` 状态一律置为 `interrupted` (子进程随 `PR_SET_PDEATHSIG(SIGTERM)` 退出, 不产生孤儿进程), 用户点击"继续"即可安全续传.

### 5.2 注册式任务类型清单

生产执行体在 [library/module.py](../src/rp_app/library/module.py) 的 `DataModule` 中注册，任务入口及请求模型见 §2.2。清理动作标识 `cleanup_cache`、`cleanup_processed` 用于界面动作，执行时统一创建 `cleanup` 任务，具体范围由清理计划确定。

| `kind` | 入口 | 执行职责与边界 |
| --- | --- | --- |
| `transfer` | `POST /api/v1/jobs` | 复用录制传输工具，按录制准入、SSH 与资源锁执行回传，保留未完成传输以支持续传 |
| `replay_build` | `POST /api/v1/jobs` 或回放打开时触发 | 本机原始数据与回放环境就绪后构建缓存，缓存校验与查看器协作见 §6.3 |
| `smooth` | `POST /api/v1/jobs` | 校验平滑参数后生成派生数据并登记 `derived_sessions`，保持原始数据独立 |
| `cleanup` | `POST /api/v1/cleanup/plans/{plan_id}/execute` | 使用已确认计划处理 `robot`、`local`、`cache` 或 `processed` 范围，逐项删除且已删除内容不可回滚 |

清理任务由两阶段计划入口创建。回放环境由部署过程准备，环境缺失时回放打开返回 `env_missing`，处理边界见 §6.3。

### 5.3 资源锁与录制闸门 (`jobs/engine.py`)

B9 在内存调度层预判冲突, 避免执行体与外部工具直接撞锁; 执行体内部仍保留 `rp_teleop` 文件锁作为最后一道防线:

| 资源键 | 模式 | 占用者 | 行为约定 |
| --- | --- | --- | --- |
| `local-root` | 独占 | `transfer`, `replay_build`, `cleanup_*` | 对应 `.transfer.lock`; 若被外部 `./record` 进程持有 (`flock` 非阻塞失败), B9 将任务置为 `waiting` 并每 3 s 退避重试, 向前端提示 `"该段正在回传, 请稍后再试"` |
| `robot-ssh` | 并发上限 1 | `transfer`, 板端清理 | 对应板端 `flock -n` 与 `.transfer.lock`, 避免压垮机器人链路 |
| `session:<id>` | 读 / 写锁 | `smooth` / `replay_build` 持读锁; `cleanup_*` 持写锁 | 防止回放生成或平滑处理中途被删除 |
| `viewer:<id>` | 读锁 (B8 维护) | 打开的 Rerun Web 查看器 | 存在时拒绝 `cleanup_cache` / 本机清理 (`locked_by_viewer`) |
| **录制闸门** | 条件闸门 | 监听 B4 实时录制状态 | 处于 `recording` / `saving` / 录制中 `unknown` 且默认策略开启时, 拒绝新提交的 `transfer` / `cleanup`, 已排队项暂停在 `waiting` 状态待录制回归 `idle` 后恢复 |

### 5.4 回传管线时序

```mermaid
sequenceDiagram
    participant FE as 前端 (数据页)
    participant B9 as B9 任务引擎
    participant TR as transfer.py 子进程
    participant RB as 板端 (SSH + rsync)
    participant B7 as B7 录制库 / B2
    FE->>B9: POST /api/v1/jobs {kind: "transfer", targets: [...]}
    B9-->>FE: DataCommandResult (job_id, accepted, skipped)
    loop 逐段执行 (一段失败继续下一段)
        B9->>TR: 取得 local-root + robot-ssh 后启动
        TR->>RB: 读取源端 SHA256 (第一次)
        TR->>RB: rsync --partial 到 .incoming/<id>
        B9->>B7: 标记任务进度变化
        B7-->>FE: WS delta data (library_rev 更新)
        FE->>B9: GET /api/v1/jobs/{job_id}
        B9-->>FE: JobView (阶段与进度)
        TR->>RB: 逐文件校验 + 再读源端 SHA256
        TR->>TR: 原子移入 raw/<id>, 写 transfers/<id>.json
        B9->>B7: 触发刷新, 写入 segment_events
        B7-->>FE: WS delta data (library_rev 更新)
        FE->>B7: GET /api/v1/recordings
        B7-->>FE: RecordingListView (主按钮更新为 "回放质检")
    end
    B9->>B7: 标记任务终态与通知变化
    B7-->>FE: WS delta data (library_rev 更新)
    FE->>B7: GET /api/v1/recordings (刷新列表与通知)
```

### 5.5 两阶段清理协议: 计划 → 确认 → 执行 (`jobs/cleanup.py`)

清理是不可逆破坏性操作, 后端强制两阶段且**在服务端重复校验所有安全条件**:

```mermaid
sequenceDiagram
    participant FE as 前端 (清理确认页)
    participant B9 as B9 清理服务
    participant B7 as B7 录制库
    participant RT as transfer.py (deletion_plan / delete_recording)
    FE->>B9: POST /api/v1/cleanup/plans {scope, targets}
    B9->>B7: 逐项资格与状态校验 (已结束? 有任务/查看器占用?)
    B9->>RT: 生成 deletion_plan (规范路径, 字节数, 文件指纹)
    B9-->>FE: CleanupPlanView (plan_id, 路径, 释放空间, risks[], blocked[])
    Note over FE: 展示确认页, 用户核对路径, 勾选风险并输入 "删除"
    FE->>B9: POST /api/v1/cleanup/plans/{plan_id}/execute {ack_risks, confirm_text}
    B9->>B9: 校验 plan 未过期(10min), 必选 risks 全勾选, confirm_text == "删除"
    B9->>B7: 执行准入及每项删除前刷新动态守卫，排除自身任务锁
    B9->>RT: 持锁执行 delete_recording (先复核指纹, 变化则返回 DATA_CHANGED)
    B9-->>FE: 逐项结果 (succeeded[], failed[]), 写 segment_events, 不回滚
```

执行准入与逐项实际删除前均读取当前状态，复核录制/保存/未知/未收尾/损坏、录制闸门、冲突任务及目标仍存在。板端范围还需在线且当前主机和远端根目录与计划匹配。本机 raw/cache 范围受查看器锁保护，processed 范围允许源录制查看器继续读取 raw/cache，但仍检查源段的冲突任务。任务索引将派生目标映射到来源段，复核时只排除正在执行的清理任务自身。所有本机锁在最终复核与删除期间保持持有，板端最终校验继续由原工具持锁完成。指纹未变化不能替代动态守卫。状态受阻的项返回 `CLEANUP_BLOCKED` 并保留数据，其他成功项不回滚。

- **强制规则**:
  1. `targets` 必须为非空显式 `session_id` 列表, 拒绝通配符或空选择.
  2. 被拒项 (`recording`, `saving`, `unknown`, `unfinalized`, `unreadable`, `locked_by_job`, `locked_by_viewer`, 录制闸门关闭) 不进入可执行 `items[]`, 归入 `blocked[]` 并附中文原因.
  3. 后端计算并返回 `risks[]`, 每项包含 `{code, level, message, requires_ack}`:
     - `NO_LOCAL_COPY` (`requires_ack=True`): 删除板端副本但本机无 `present` 副本.
     - `NOT_ARCHIVED` (`requires_ack=True`): 删除原始数据前尚未标记已归档.
     - `NOT_INSPECTED` (`requires_ack=True`): 删除原始数据前尚未完成质检.
     - `INCOMPLETE_NOT_FORENSIC` (`requires_ack=True`): 删除 `incomplete` 录制, 须勾选"已取证或确认废弃".
     - `PERMANENT_DELETE` (`requires_ack=False`): 固定提示 `"下载时已校验不是备份. 删除永久, 没有回收站"`.
  4. 执行时校验: `plan_id` 存在且未过 10 分钟 TTL, 所有 `requires_ack=True` 的风险码均在 `ack_risks` 中, `confirm_text == "删除"`.
  5. **同一工作单元内加锁 + 指纹复核 + 删除**: 若计划生成后目录文件发生变化, `delete_recording` 拒绝该项并返回 `DATA_CHANGED`, 提示 `"数据已变化, 请刷新列表核对"`.

---

## 6. 质检与离线回放服务 (B8 · `qc/`)

### 6.1 L1–L4 质检产出与规则 (`qc/service.py`)

| 层级 (Part III 3.5.3) | 后端计算产出 | 数据来源 | 判定方式 |
| --- | --- | --- | --- |
| **L1 完整性** | 4 项自动核对: ① 下载校验通过 (`local_verified`); ② 板端结果 `saved`; ③ 预期话题齐全且消息数 > 0 (`missing_topics == []`); ④ `report.json` 状态 `complete` 且通过 §3.2 的完整源签名与 `.rrd` 校验。另逐条提取 `report.json` 的 `warnings[]` | `transfers/<id>.json`, `session.json`, `report.json` | 4 项自动产出 `pass / fail`. `report.json.warnings` 是**无编号, 无时刻**的英文字符串数组, 后端为每条生成 `key = "<序号>-<sha256(文本)[:8]>"` 并绑定当前报告签名与 `rrd_sha256`（源签名失效或缓存重建后旧确认自动失效）, 同时附中文释义; 需管理员逐条标记 `"已确认无影响"` |
| **L2 信号质量** | 每路预期话题: `hz` ← `rate_hz`; `max_gap_ms` ← `max_interval_ms`; `stale_count` ← `gaps_over_threshold` (超过新鲜度阈值 100 ms, 双手 250 ms 的间隔次数); `seq_gaps` ← `sequence_missing` (**仅 EGO 4 路带设备序号**, 机器人 6 路无序号, 返回 `null` 显示 `—`); `invalid_values` ← `nonfinite_values` 各字段求和; `count` ← `count`. 启用 EGO 时追加左右双目 `frame_count` ← `videos[topic].frames`, `duration_s` ← `(topics[topic].last_time_ns − first_time_ns) / 1e9`. **不提供 "质量为 0 时长"**: `report.json` 无此汇总 (可用性曲线只写入 `.rrd`), 管理员在回放 Quality 页签目检 | `report.json` 的 `topics`, `videos` | **仅展示数值与报告告警, 严禁后端给出合格/不合格阈值判定** (阈值由数据使用方定) |
| **L3 内容目检** | 固定检查项模板: 曲线连续; `reference` 与 `actual` 基本跟随无发散; 段头已跟随且段尾回站姿; *(启用 EGO 时)* 双目视频连续清晰 | 管理员目检勾选 | 管理员勾选或一键提交 `"全部正常"` |
| **L4 任务结果** | 只读返回采集验收结论, 穿戴者, 备注, 现场异常标记 (含 `elapsed_s` 秒数) | B10 (`acceptances`, `marks`) | 只读引用; 若采集结论为失败, 附提示 `"任务失败, 通常不合格"` |

- **EGO 条件显隐**: 依据 `session.json` 的 `ego_enabled` 与 `topics` 判定; 未启用 EGO 时, 返回 `ego_applicable = False`, L2/L3 不包含 EGO 4 路话题与视频项.
- **时钟边界**: 明确不在接口中产出机器人与 EGO 跨设备时钟同步精度判定.

### 6.2 结论建议、强校验与联动

- **建议值 (`suggested_conclusion`)**:
  - L1 ①–③ 任一自动项 `fail` → `rejected` (不合格);
  - ①–③ 通过但回放报告未生成或已失效 → 不给建议 (`null`);
  - L1 全部 `pass` 且存在至少一条 `warning` → `conditional` (有条件可用);
  - 否则 → `passed` (合格).
- **提交强校验 (`PUT /api/v1/recordings/{id}/qc`)**:
  - 管理员可改写建议值, 但必须通过下列服务端校验 (失败返回 `400 ErrorDetail`):
    1. `conclusion == "passed"` 时, L1 4 项必须全部 `pass` (含回放报告 `complete`), 且 `report.json` 的所有 `warnings` 必须全部在 `acked_warnings` 中确认无影响;
    2. `conclusion != "passed"` 时, `reason` 不能为空白;
    3. `conclusion == "conditional"` 时, `ranges` (时间段数组, 至少 1 项且含文字/起止描述) 不能为空.
- **不可覆盖追加**: 每次保存向 `qc_records` 插入新记录 (`revision = max + 1`), 并向 `segment_events` 写 `qc_saved`.
- **不合格重采联动** `POST /api/v1/recordings/{id}/redo` 由 B8 调用 B10 的历史录制重采登记服务。该入口按 `session_id` 查找原批次及最新不合格质检，禁止调用依赖当前 `rec.review` 的采集 `cmd_redo()`。
  - Migration v5 新增 `redo_requests(session_id PRIMARY KEY, batch_id REFERENCES batches(id), qc_revision, reason, created_at)`。一个来源段最多一条登记。事务内复核最新质检、排除现场 `segments.status == "redo"`，插入请求和 `segment_events(kind="redo_requested")`，提交后才响应成功。成功响应含 `{ok, already, batch, redo, batch_closed}`。重复请求返回已有结果，重启后查询同一结果，不能因网络重试或质检修订再次加一。数据库不可写时返回写失败，不以仅内存缓冲视为登记成功。
  - B6 的 `SnapshotBuilder`、批次详情与历史批次摘要使用同一查询，将现场 `status="redo"` 的段与 `redo_requests` 按 `session_id` 取并集计数。禁止修改原段 `status`、验收修订或 `batch_done_count()` 的 accepted/deferred 统计。登记提交后推送批次及 `data` 更新。当前采集批次相同才更新该批次条，其他批次在其历史摘要显示。
  - 已关闭批次允许登记，保持关闭，返回 `batch_closed=true`，界面提示新建批次补采。导入占位批次、缺失原批次的录制拒绝并明确说明。此计数沿用现场重采的来源段计数语义，新增录制或后续改判不会自动扣减，当前版本不推断替代关系或自动完成重采需求。
  - 原型以 `state.redoRequests` 模拟该表。生产实现已持久化请求并通过 B6 查询与 WS 推送联动，断电重启后的结果由后端测试覆盖。

### 6.3 托管 Rerun 回放查看器与同源反代 (`qc/viewer.py` + `gateway/data_routes.py`)

```mermaid
flowchart LR
    A["POST /recordings/{id}/replay/open"] --> B{"本机 replay/{id}<br/>已校验 complete?"}
    B -->|否| C["B9 触发/复用 replay_build<br/>返回 state=building + job_id"]
    B -->|是| D["B8 分配 viewer_id 与本机空闲端口<br/>启动 .venv-replay rerun --serve-web"]
    D --> E["锁定 viewer:{id}<br/>返回同源 iframe_url 与 rrd_url"]
    E --> F["B1 反代 /replay/{viewer_id}/viewer/*<br/>流式返回 /replay/{viewer_id}/recording.rrd"]
    D -.->|"心跳超时 (15min) 或 DELETE 关闭"| G["终止查看器进程, 释放 viewer:{id} 锁"]
```

- **启动参数 (严格遵循 [Part VI §6.3](../../docs/06-engineering.md#63-后端技术栈))**:
  - 使用 `rp_teleop/.venv-replay/bin/rerun --serve-web --bind 127.0.0.1 --web-viewer-port <port> <same_origin_rrd_url>`.
  - `<same_origin_rrd_url>` 根据当前请求 `Origin` / `Host` 动态拼装为 `<scheme>://<browser_host>/replay/<viewer_id>/recording.rrd`, 确保局域网大屏与 Vite 开发代理均通过同一浏览器入口拉取 `.rrd` (不直接暴露内部随机端口).
  - 返回的 `iframe_url` 为 `/replay/<viewer_id>/viewer/?url=<encoded_rrd_url>`.
- 只读窗口遇到缺失或失效缓存时输出稳定的 `permission_required` 状态并显示接管入口，自动打开请求不循环重试。接管后重新查询并允许一次构建。其他打开错误保存在当前工作区，提供显式重试，离开工作区后的旧请求回调不得修改新工作区。已有有效缓存仍可只读浏览。
- **进程复用与回收**:
  - 同一 `session_id` 复用同一个活跃 `viewer_id` 进程, 不重复拉起多个 Rerun 实例; 设置同时最多活跃查看器上限 (默认 2, 超出按 LRU 回收最久未活跃的实例).
  - 查看器存活期间持有 `viewer:<session_id>` 读锁, 阻止缓存或本机数据被清理 (`locked_by_viewer`); 后端优雅停机时回收全部子进程.
- **按时刻跳转回退**: 待真机验证 Rerun 0.33.1 Web Viewer URL 参数能力 (见 §9.4); 未验证通过前由前端展示录制内秒数并提示在时间轴手动定位. 可定位对象**仅限 L4 现场异常标记** (`marks.elapsed_s`); L1/L2 报告告警不含时刻, 不提供定位.

---

## 7. 数据域元数据存储与导出 (B10 扩展 · `store/`)

### 7.1 SQLite (WAL) Migration v5 表结构 (`store/schema.py` / `store/database.py`)

在既有基础表、索引和登录认证迁移上，Migration v5 增量创建数据模块的 **6 张表** (严禁复制 `session.json` / `report.json` 的机器指标进库, 全部以 `session_id` 关联):

```mermaid
erDiagram
    SEGMENTS ||--o{ QC_RECORDS : "judged by (append-only)"
    SEGMENTS ||--o| ARCHIVE_MARKS : "kept as"
    SEGMENTS ||--o{ DERIVED_SESSIONS : "processed into"
    JOBS ||--o{ JOB_ITEMS : contains
    SEGMENTS ||--o| REDO_REQUESTS : "requested once"
    REDO_REQUESTS {
        text session_id PK
        text batch_id FK
        int qc_revision
        text reason
        text created_at
    }

    QC_RECORDS {
        int id PK
        text session_id
        int revision
        text conclusion
        text reason
        text ranges_json
        text l3_checks_json
        text acked_warnings_json
        text operator
        text created_at
    }
    ARCHIVE_MARKS {
        text session_id PK
        text location
        text operator
        text archived_at
        text updated_at
    }
    DERIVED_SESSIONS {
        text derived_id PK
        text source_session_id
        text kind
        text rel_path
        text params_json
        text created_at
    }
    JOBS {
        text id PK
        text kind
        text state
        text options_json
        int total_items
        int succeeded_items
        int failed_items
        text error_json
        text created_at
        text updated_at
        text finished_at
    }
    JOB_ITEMS {
        int id PK
        text job_id FK
        text session_id
        text state
        text stage
        real progress
        int resumable
        text error_json
        text updated_at
    }
```

- **外键兼容无记录单数据**: `qc_records.session_id`, `archive_marks.session_id`, `derived_sessions.source_session_id` **不设硬外键指向 `segments`**, 以允许对命令行或历史数据 (尚未在 `segments` 建行) 直接做质检, 归档, 补记和平滑处理. 补记 (`POST /api/v1/recordings/{id}/acceptance`) 时若 `segments` 不存在, 先按 `origin="imported", status="accepted"` 自动补建锚点行再追加 `acceptances` 修订.
- **导入占位批次**: 现有 `segments.batch_id` 为 `NOT NULL` 且外键指向 `batches`, `acceptances` / `marks` 又外键指向 `segments`, 锚点行必须挂在某个批次下. Migration v5 以 `INSERT OR IGNORE` 写入固定占位批次 `batches(id="imported", name="无记录单 (导入)", task_name=NULL, trial=0, state="closed", started_at=<迁移时间>)`, 锚点行取 `batch_id="imported", seq=0, run_id=NULL, result=<session.json.status>, counts_final/missing_topics/duration_s 取自 session.json`. 该批次不出现在采集页批次选择中, 数据页批次筛选中显示为"无记录单 (历史/命令行数据)", 对其 `redo` 返回 "该录制无采集批次, 无法安排重采"; 锚点行任务名以 `session.json.task` 为准.
- **索引**:
  - `idx_qc_records_session_rev ON qc_records(session_id, revision DESC)`
  - `idx_derived_source ON derived_sessions(source_session_id)`
  - `idx_redo_requests_batch ON redo_requests(batch_id)`，`session_id` 主键保证来源段唯一
  - `idx_job_items_job ON job_items(job_id)` 与 `idx_job_items_session ON job_items(session_id)`
  - `idx_jobs_state ON jobs(state, updated_at DESC)`
- **写失败降级**: 沿用 `AppStore` 既有 512 条写失败内存缓冲策略 (`write_degraded=True`), 数据库不可写时不影响只读浏览, 回放与下载.

### 7.2 补记修订与记录单 CSV 导出 (`library/export.py`)

- **补记 / 修订 (`POST /api/v1/recordings/{id}/acceptance`)**:
  - 每次提交写入 `acceptances` 新行 (`revision = prev_max + 1`), 保留全部历史版本;
  - 若原段 `status == "deferred"`, 更新为 `accepted`; `pending_accept` 段 (采集页验收进行中) 拒绝补记, 返回 `"该段正在采集页验收, 请在采集页完成"`;
  - 追加 `segment_events(kind="acceptance_revised")`, 触发 B7 刷新并扣减"待补记"计数.
- **CSV 导出 (`GET /api/v1/exports/sheet.csv?batch=&tab=`)**:
  - 响应头 `Content-Type: text/csv; charset=utf-8`, 首字节加 UTF-8 BOM (`﻿`) 兼容 Excel 直接打开;
  - 严格对齐 Part III 3.3.2 记录单列:

| CSV 列 | 权威来源 |
| --- | --- |
| 批次名, 任务名 | B10 `batches` (无记录单时回退 `session.json.task`) |
| 录制编号 | `session_id` |
| 穿戴者, 输入设备 | B10 `acceptances` 最新修订, `batches` / `runs` |
| 开始时间, 结束时间, 时长(s) | `session.json` |
| 录制结果, 完整性核对 (是否已收尾 / `missing_topics` / `queue_dropped`) | `session.json` (`status`, `closed_time_ns`, `missing_topics`, `queue_dropped`) |
| 采集结论, 现场备注, 异常标记 | B10 `acceptances` 最新修订, `marks` |
| 质检结论, 质检原因/时间段, 质检人 | B10 `qc_records` 最新修订 (`operator` 为提交时填写的姓名) |
| 归档状态, 留存位置, 归档人 | B10 `archive_marks` |

---

## 8. 关键时序与异常降级

### 8.1 关键场景时序: 保存后 → 回传 → 质检 → 归档/重采

```mermaid
sequenceDiagram
    participant FE as 前端
    participant B6 as B6 采集编排
    participant B7 as B7 录制库
    participant B9 as B9 任务引擎
    participant B8 as B8 质检
    participant B10 as B10 存储
    FE->>B6: 段验收确认 (或结束批次)
    B6->>B10: 写入 segments / acceptances
    B6-->>B7: 广播 recording_finished, 失效板端清单缓存
    B7-->>FE: WS delta data (待办计数 +1: 待回传)
    FE->>B9: POST /api/v1/jobs {kind: "transfer", targets: [id]}
    B9-->>FE: 行内进度: 排队 → 传输中 xx% → 校验中 → 完成
    B7-->>FE: 行主按钮变为 "回放质检"
    FE->>B8: POST /api/v1/recordings/{id}/replay/open
    opt 本机回放缓存不存在
        B8->>B9: 触发 replay_build (replay_recording.sh --save-only)
        B9-->>FE: 进度 → 完成 (生成 replay.rrd + report.json)
    end
    B8-->>FE: 启动 Rerun 查看器, 返回同源 iframe_url + L1–L4 清单
    FE->>B8: PUT /api/v1/recordings/{id}/qc (保存质检结论)
    B8->>B10: 追加 qc_records
    B7-->>FE: 合格 → 主按钮变 "标记已归档"; 不合格 → 主按钮变 "安排重采"
```

### 8.2 异常与降级矩阵

| 故障场景 | 影响域 | 后端降级与保护行为 | 前端表现 |
| --- | --- | --- | --- |
| SSH 不可用 / 板端离线 | B4 数据侧, B9 回传与板端清理 | 返回最近缓存并标 `robot_online=False` / `robot_state="offline"`; 本机扫描, 详情, 回放质检, 归档, 本机清理照常 | 板端列"未连接", 回传与板端清理置灰并附"查看诊断" |
| 回传网络中断 / 用户取消 | B9 `transfer` | 发送 `SIGINT`, 保留 `.incoming` 暂存与板端原文件, 任务转 `interrupted` | 行主按钮变为"继续" (续传) |
| 本机磁盘空间不足 | B9 `transfer` / `replay_build` / `smooth` | 返回 `NO_SPACE` 错误码, 保留已有完整数据不破坏 `raw/` | 提示先清理缓存或旧数据, 附清理入口 |
| 清理计划过期或文件变化 | B9 `cleanup` | 执行前校验 TTL 与文件指纹, 变化则返回 `DATA_CHANGED` 拒绝删除 | 提示"数据已变化, 请刷新列表核对" |
| 外部 `./record` 持锁冲突 | B9 队列 | `.transfer.lock` 非阻塞加锁失败转 `waiting` 并退避重试, 不强抢锁 | 提示"该段正在回传, 请稍后再试" |
| `session.json` / `report.json` 损坏 | `LocalRecordingAdapter` | 隔离单条错误标 `unreadable=True`, **不拖垮整个列表接口** | 归入"异常"标签, 禁止清理与回传, 详情展示损坏说明 |
| 离线首次缺 `.venv-replay` | B9 `replay_build` / B8 | 明确返回 `REPLAY_ENV_MISSING` 及准备指引 | 提示跳转设置页执行"准备回放环境" |
| Rerun 查看器异常退出 | B8 `viewer.py` | 清理失效会话并释放 `viewer:<id>` 锁, 再次打开自动重建 | 质检区提示回放进程已退出, 提供"重新加载回放" |
| 后端进程重启 | B9 / B7 / B8 | B9 将未完成任务转 `interrupted`; B7 从文件+库即时重建全量视图; B8 子进程由 `PR_SET_PDEATHSIG` 自动退出 | 已中断任务显示"继续", 列表自动恢复 |
| SQLite 写失败 | B10 | 写操作进 512 条内存缓冲并置 `write_degraded=True`, 不阻塞只读与回传 | 提示"记录单暂不可保存" |

---

## 9. 模拟模式与测试验证

### 9.1 交付状态

M1–M4 功能已编码，尚待现场验收。当前代码与模拟模式说明见 [§1.2](#12-代码落点) 与 [§9.2](#92-模拟模式---mock-与假机器人方案)；待验证事项集中列于 [§9.4](#94-现场待验证清单)。本节不再维护已完成阶段的实施计划。

### 9.2 模拟模式 (`--mock`) 与假机器人方案

沿用 `capture.md` 的硬件解耦设计: `--mock` 模式下 `AppRuntime` 使用 `data/mock/mock_recordings/` 作为隔离根目录, 另建 `data/mock/mock_robot_raw/` 模拟机器人板端目录, 启动时自动生成覆盖全部典型状态的合成录制 fixture (板端待回传 `saved`, 本机已回传待质检, 已质检合格/有条件可用/不合格, 已归档, 板端 `incomplete`, 本机未完成下载 `.incoming`, 孤立缓存, 含平滑派生子条目, 无记录单历史录制, 板端未正常收尾 (`status=recording` 且 `closed_time_ns=null`), 非 v6 旧格式, 采集页待验收 `pending_accept`, 现场判重采 `redo`), 全部 fixture 按 [§10.2](#102-sessionjson-v6-实际字段与派生规则) 的 v6 实际字段生成 (不写 `duration_s` / `counts_final`), 实现零硬件联调与 Playwright E2E 回归.

### 9.3 自动化测试

数据模块相关测试位于 `app/backend/tests/data/`、`app/backend/tests/store/`、`app/backend/tests/workflow/` 与 `app/frontend/web/tests/features/data/`。覆盖录制库规则与适配、REST/API、清理与任务回归、持久化迁移、采集标记保留及前端交互。测试文件以仓库当前目录为准。

### 9.4 现场待验证清单

以下真机事项须在 M3 / M4 现场验证并回填结论 (同步对应 [Part V §5.18](../../docs/05-backend.md#待验证事项)):

1. **Rerun Web 查看器嵌入与按时刻跳转**: 验证 Rerun 0.33.1 `--serve-web` 在同源反代 `/replay/<viewer_id>/viewer/?url=...` 下同时支持本机与局域网浏览器加载, 以及 URL 参数跳转时刻的能力 (不支持则启用手动定位回退).
2. **板端免密 SSH 与工具依赖**: 验证板端具备 `python3`, `rsync`, `flock` 且已配置无口令密钥与 `known_hosts`.
3. **离线首次回放环境**: 断开外网, 以 `UV_OFFLINE=1` 验证预装 `.venv-replay` 对未生成缓存的本机录制首次生成回放并加载成功.
4. **`processed/` 派生清理边界**: 确认仅清理 B10 登记的 `processed/` 目录与团队现有手工管理约定无冲突.
5. **板端录制器版本与输出目录**: 确认板端 `/home/robo/rp1_deploy_wbc` 实际部署的是含 v6 `capture_recorder` 的 `dexhand` 分支 (`main` 分支不含录制器), 且 `start_rp1_teleop.sh` 未使用 `--capture-output` 改写输出目录, 使录制落在 `remote_root` (`<工作区>/recordings/raw`) 下. 现场以 `/recording/status.path` 与 `remote_root` 比对一次.
6. **v6 真实样本核对**: 取一段 `saved` 与一段 `incomplete` 真实录制, 核对 `session.json` 字段与 §10.2 一致, `bag/metadata.yaml` 存在 (`transfer.snapshot` 强制要求) 且被 `replay.py` 正常解析 (板端为 Jazzy 时 metadata 版本较新, 解析失败只产生告警而不阻断).

### 9.5 数据规则回归要求

原型用于独立交互演示，其测试见 `app/frontend/docs/data/prototype/tests/`。生产规则回归由后端与正式前端测试覆盖；真实文件锁和现场部署仍须按 §9.4 验证。

- 清理计划生成后新增查看器、开始录制、出现冲突任务或板端离线时，执行准入及逐项删除均拒绝。自身清理任务锁允许正常执行，派生目标按源段互斥。
- 源内容、回放选项、缓存版本或 `.rrd` 内容变化使缓存失效，旧 `source` 路径兼容。重建后旧告警确认失效，列表轻量检查不替代完整校验。
- 重采登记重复调用和数据库重启后只计一次，现场重采不重复登记，历史关闭批次保持关闭，导入数据拒绝，原验收和完成段数保持不变。
- 同主机不同 `remote_root` 不显示下载已校验，L1 对应项失败。新回传记录写入当前完整来源配置。
- 平滑详情使用实际字段及 rad 单位，覆盖全部 16 个上半身关节。
- 只读窗口无缓存保持稳定权限提示，接管后可恢复。打开错误显式重试，切换工作区忽略过期回调。
- 在 1280、1440 与较窄视口检查抽屉、列表主按钮和更多菜单可用性，并与采集页视觉变量保持一致。

---

## 10. 录制数据来源与限制

字段核对依据为 2026-12-14 可读取的板端录制器与 `rp_teleop` 源码。尚未取得真实录制样本，具体现场验证项见 §9.4。字段规则以 §3–§7 对应章节为准。

### 10.1 核对依据

| 数据 | 生产者 | 代码位置 |
| --- | --- | --- |
| 板端 `recordings/raw/<id>/session.json`, `bag/bag_0.mcap`, `bag/metadata.yaml` | 板端 WBC `capture_recorder` (schema v6, C++) | **不在本仓库**: `rp1_deploy_wbc` 仓库 `dexhand` 分支 `src/capture_recorder/src/session_writer.cpp`, `src/capture_node.cpp`, `config/capture.yaml`, `tools/start_capture.sh`, `docs/capture_cn.md` (`main` 分支不含录制器; `roboparty_capture` 仓库中的 Python 录制器为 schema v5, 不适用) |
| `/recording/status` 实时状态 | 同上 | `rp1_deploy_wbc` `dexhand` 分支 `src/capture_recorder/msg/RecordingStatus.msg` |
| 本机 `transfers/<id>.json`, `.incoming/`, `raw/` | `rp_teleop` 回传 | `rp_teleop/src/rp_teleop/recording/transfer.py` (`pull_one`, `list_recordings`, `deletion_plan`) |
| 本机 `replay/<id>/report.json`, `replay.rrd` | `rp_teleop` 离线回放 | `rp_teleop/src/rp_teleop/recording/replay.py` (`build_replay`, `topic_report`) |
| 本机 `processed/<dir>/` | `rp_teleop` 平滑 | `rp_teleop/scripts/smooth_recording.py` (`process`) |
| 业务记录 (批次, 段, 验收, 标记, 运行配置) | 采集模块 B6 / B10 | `app/backend/src/rp_app/store/schema.py`, `workflow/capture.py`, `workflow/batch.py` |

本次未取得真实录制样本, 字段结论来自源码; 真实样本核对列入 [§9.4](#94-现场待验证清单) #6.

### 10.2 `session.json` v6 实际字段与派生规则

| 字段 | 写入时机 | 说明与本文用法 |
| --- | --- | --- |
| `schema_version` | 开始 | 恒为 `6`; 非 6 标 `legacy_schema` |
| `session_id` / `path` | 开始 | 目录名 / 板端绝对路径 (`robot_path`) |
| `request_id` | 开始 | 与 B10 `segments.request_id` 对应 |
| `task` | 开始 | 采集页下发的任务名; 无记录单时作为任务名 |
| `topics` | 开始 | 机器人 6 路 (`/joint_states`, `/imu`, `/action`, `/tracking/current_reference`, `/dexhand_left/cmd`, `/dexhand_right/cmd`, 可由 `capture.yaml` 改); 启用 EGO 时前置 4 路 (`/ego/left/video`, `/ego/right/video`, `/ego/accel`, `/ego/gyro`), 共 10 路 |
| `ego_enabled`, `ego` | 开始 | `ego` 含 `serial`, `name`, `firmware`, `sdk_version`, `width`, `height`, `codec`, `fps`, `imu_rate`, 仅启用 EGO 时存在 |
| `status` | 开始写 `recording`; 收尾写 `saved` / `incomplete` | 文件中**不会**出现 `saving`, `failed`, `starting`; 停留在 `recording` 且 `closed_time_ns` 为空即未收尾 (`unfinalized`, §4.1) |
| `error` | 开始为空; 故障或收尾时写入 | 非空即 `incomplete` |
| `start_time_ns` / `closed_time_ns` | 开始 / 收尾 | 系统时钟纳秒; `closed_time_ns` 为空表示未收尾 |
| `queue_dropped` | 开始为 0, 收尾写入 | 写入队列溢出次数; > 0 时必为 `incomplete` |
| `message_counts` | 开始全为 0, **只在收尾时写入最终值** | 录制中的实时计数只在 `/recording/status` |
| `missing_topics` | 仅收尾写入 | 消息数为 0 的话题; EGO 任一路缺失直接判 `incomplete`, 机器人话题缺失仍可能为 `saved` |
| `timezone`, `timestamp_source` | 开始 | `Asia/Shanghai`; 时间戳为主机接收时间 |
| *(不存在)* `duration_s` | — | 按 `closed_time_ns − start_time_ns` 计算 (含收尾排空, 与 B10 `segments.duration_s` 取自实时 `elapsed_seconds` 可相差零点几秒; 列表与 CSV 以文件为准) |
| *(不存在)* `counts_final` | — | 文件中按 `closed_time_ns` 非空派生; 实时值仅在 `/recording/status.counts_final` |

其他事实: 板端目录名为北京时间 `YYYYMMDD_HHMMSS_` + 随机十六进制后缀; 每段单个 `bag/bag_0.mcap`, `bag/metadata.yaml` 由 rosbag2 关闭时生成; 默认输出目录为 `<板端工作区>/recordings/raw`, 与 `remote_root` 一致 (前提见 §9.4 #5).

### 10.3 设计边界

设计所需字段与当前可用事实的对应关系已并入 §2–§7。`session.json` 未提供的 `duration_s` 与 `counts_final` 按 §3.2 派生；列表阶段不对回放文件逐次计算 SHA256，完整性检查在打开回放和 L1 检查时执行。真实样本与现场环境仍按 §9.4 验证。

---

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [数据页前端设计](../../frontend/docs/data/design.md) \| [采集模块后端设计](./capture.md)
