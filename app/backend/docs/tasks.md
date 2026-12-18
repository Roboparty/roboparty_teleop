# 任务模块 (Tasks) 后端开发文档

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [任务页前端设计](../../frontend/docs/tasks/design.md) \| [采集模块后端设计](./capture.md) \| [数据模块后端开发文档](./data.md) \| [Part III 业务流程](../../docs/03-workflow.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

- **定位**: 任务模块后端的权威设计与开发文档, 与 [任务页前端设计](../../frontend/docs/tasks/design.md) 一一对应.
- **当前状态**: **T1 / T2 已实现** (`rp_app/platform/`, `rp_app/tasks/`, Migration v6, `/api/v1/me` 与 `/api/v1/tasks/*`, B6 绑定与关闭入队), 测试见 `app/backend/tests/tasks/` 等 ([§12.3](#123-测试矩阵-appbackendteststasks)). T3 (接入真实任务平台, 并把任务平台账号与登录模块的账号对应) 待平台上线; 登录与会话已由登录模块实现 ([auth.md](./auth.md)), 任务路由与其他 `/api/v1` 路由一样要求有效会话, 写操作另需操作端租约. 当前任务平台账号仍来自模拟平台, 与登录账号独立. 前端交互原型见 `app/frontend/docs/tasks/prototype/`.
- **边界**: 本文覆盖 **B11 任务与身份** (领域层: 当前账号, 任务镜像, 进度推导, 视图模型, 进度上报队列), **任务平台适配器** (适配层: 上游账号与任务平台客户端, 本期为模拟实现), 以及在已有 **B1 / B2 / B6 / B10** 上的扩展 (路由, 快照, 采集编排守卫, Migration v6).
- **核心约束**:
  1. **平台是任务定义的权威, 本机是段数据的权威**. 本机只缓存任务 (只读镜像), 不改任务; 平台只接收本机上报的批次结果, 不改本机的段.
  2. **现场采集不依赖网络与登录**. 平台不可达, 登录过期时, 已缓存的任务照常可选可采, 上报排队.
  3. **前端零业务逻辑**. 显示状态, 标记, 排序键, 进度拆分, 主按钮与不可用原因, 同步文案全部由 B11 下发.
  4. **不重复计数**. 任务进度 = 平台已结算 + 同一平台版本下尚未确认的本机报告段数. 累计数与报告确认集合一起合并, 旧版本响应不覆盖新版本 (§2.2, §3.1).

---

## 1. 架构、职责与代码落点

### 1.1 运行时装配与跨模块协作

```mermaid
flowchart TB
    FE["前端 SPA<br/>任务页 /tasks · 采集页 /capture"]

    subgraph GW["B1 接入网关 · gateway/"]
        R["/api/v1/me · /api/v1/tasks/* (新增)<br/>/api/v1/commands/task_select (已有)"]
    end

    subgraph HUB["B2 状态中枢 · hub/"]
        H["AppSnapshot.tasks (新增)<br/>delta topic: tasks"]
    end

    subgraph DOM["领域层"]
        B11["<b>B11 任务与身份 · tasks/</b><br/>AccountSession · TaskSync · TaskViews<br/>ReportOutbox"]
        B6["B6 采集编排 · workflow/<br/>task_select / batch_start 守卫<br/>wizard_close → 结算并入队上报"]
    end

    subgraph STORE["B10 存储 · store/"]
        DB["tasks (扩展) · task_reports (新增)<br/>settings: tasks.sync / tasks.account"]
    end

    subgraph ADP["适配层"]
        PF["<b>任务平台适配器 · platform/</b><br/>TaskPlatform 协议<br/>MockTaskPlatform (本期) · HttpTaskPlatform (预留)"]
    end

    EXT[("账号与任务平台<br/>(尚未开发)")]
    FIX[("&lt;data_dir&gt;/platform/fixture.json<br/>模拟平台夹具")]

    FE <--> GW
    GW --> B11
    GW --> B6
    B6 -->|"可选性校验 / 任务要求 / 批次结束事件"| B11
    B11 --> DB
    B11 --> PF
    B11 -.->|"mark_dirty"| HUB
    HUB -.-> GW
    PF -.->|"本期"| FIX
    PF -.->|"平台就绪后"| EXT
```

| 协作 | 方式 | 说明 |
| --- | --- | --- |
| B11 → 平台适配器 | 接口调用 | `get_me`, `list_assignments`, `report_batch`. B11 不知道 HTTP, 令牌, 夹具文件 |
| B6 → B11 | 接口调用 | `task_select` 与 `batch_start` 取可选性和任务要求; `wizard_close` 先调用 `TaskService.prepare_batch_report(batch)` 构造报告, 再由 B10 一次事务关闭批次并入队 |
| B11 → B6 | 查询与内部协作 | 查询当前批次用于视图判定; 合并镜像后在采集编排锁内调用草稿刷新 / 解绑方法并写日志, 不调用浏览器命令入口 |
| B11 → B10 | 存储调用 | 任务镜像与同步状态由 B11 经 `AppStore` 写入, 上报确认由 B11 写入. 报告首次插入由 B11 构造后交给 B6 的原子关闭事务, 不存在独立入队写操作 |
| B11 → B2 | 发布 | 镜像, 上报, 同步状态变化时 `mark_dirty("tasks")`; 影响采集下拉时同时 `mark_dirty("capture")` |

启动与停止 (挂入 `AppRuntime.start` / `stop`):

1. **启动**: B10 迁移到 v6 (保留本地任务身份与历史累计, §9.3) → 构造平台适配器 (按 `RP_TASK_SOURCE`) → `AccountSession.restore()` 读取上次账号 → 发布初始 `tasks` 快照 (来自缓存, 不等网络) → 后台启动同步循环与上报循环. 适配器或网络失败只记告警日志, **不阻塞启动**.
2. **停止**: 取消同步循环与上报循环; 进行中的上报请求最多等待 3 s, 超时放弃 (状态留在 `sending`, 重启后按 `pending` 重发, 平台按幂等键去重).

### 1.2 生产代码目录与模块映射

| 模块 | 文件路径 (`app/backend/src/rp_app/`) | 核心职责 |
| :-: | --- | --- |
| 平台适配器 | `platform/__init__.py`, `base.py`, `dto.py`, `local.py`, `mock.py`, `http.py` | `TaskPlatform` 协议与错误分类; 上游 DTO (`PlatformAccount`, `PlatformTask`, `BatchReport`, `ReportAck`); 夹具驱动的 `MockTaskPlatform`; `HttpTaskPlatform` (平台就绪后实现, 本期仅保留桩并在构造时报错) |
| B11 身份 | `tasks/identity.py` | `AccountSession`: 当前账号, 登录状态 (`signed_in` / `signed_out` / `expired`), 采集电脑编号; 本期由适配器的 `get_me` 提供 |
| B11 同步 | `tasks/sync.py` | `TaskSync`: 定时 / 手动 / 上报后同步, 游标增量合并, 撤回处理, 同步状态与 24 h 过期判定 |
| B11 视图 | `tasks/views.py` | 纯函数: 进度拆分, 显示状态, 标记, 排序键, 主按钮判定, 列表 / 详情 / 摘要视图组装 |
| B11 上报 | `tasks/reports.py` | `ReportOutbox`: 批次结束入队, 发送, 指数退避重试, 确认回写, 拒收与手动重发 |
| B11 门面 | `tasks/service.py` | `TaskService`: 对 B1 / B6 暴露的统一接口, 持有上面四个组件 |
| 契约 | `contracts/tasks.py` | `AccountView`, `TaskCardView`, `TaskDetailView`, `TaskListView`, `TasksSummaryView`, `TaskPrimaryView`, `TaskBatchRowView` 等 Pydantic v2 模型; 导出进 `openapi.json` 与 `ws-stream.schema.json` |
| B1 路由 | `gateway/app.py` | 新增 `/api/v1/me`, `/api/v1/tasks/*` 路由 (见 §7.1) |
| B6 扩展 | `workflow/batch.py`, `workflow/snapshot.py`, `workflow/queries.py` | 守卫, 任务要求预填, 下拉过滤, 批次结束钩子 (见 §8) |
| B10 扩展 | `store/schema.py`, `store/database.py`, `store/sqlite.py` | Migration v6, 任务镜像与上报队列的存取方法, `close_batch_with_report` 原子写入 (见 §9) |

### 1.3 运行参数 (`config.py`)

| 环境变量 / 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `RP_TASK_SOURCE` | `local` | 默认使用本地 `admin` 体验任务。`mock` 显式启用八任务开发夹具，`platform` 预留 HTTP 平台接入。该设置独立于硬件模式 |
| `RP_PLATFORM_URL` | 空 | 平台根地址, `RP_TASK_SOURCE=platform` 时必填 |
| `RP_PLATFORM_FIXTURE` | `<data_dir>/platform/fixture.json` | 仅 `RP_TASK_SOURCE=mock` 使用的开发夹具。默认本地体验任务独立存放在 `<data_dir>/platform/local_admin.json` |
| `RP_PLATFORM_MOCK_OFFLINE` | `0` | `1` 时模拟平台始终不可达, 用于测试离线降级 |
| `RP_STATION_ID` | 主机名 | 采集电脑编号, 随上报发送, 平台据此区分来源 |
| `RP_APP_ACCOUNT_ID` / `RP_APP_ACCOUNT_NAME` | 夹具中的账号 | 覆盖模拟账号 (用于多账号测试) |
| `tasks_sync_interval_s` | `300` | 定时同步间隔 |
| `tasks_sync_min_gap_s` | `10` | 手动同步的最短间隔, 间隔内的请求合并为一次 |
| `tasks_stale_after_s` | `86400` | 距上次成功同步超过此值判为过期 (`stale`) |
| `tasks_due_soon_days` | `1` | 截止日期在今天或明天内判为 "今明截止" |
| `report_retry_backoff_s` | `30, 60, 120, 300, 900` | 上报失败的退避序列, 之后每 900 s 重试一次, 不设上限 |
| `platform_timeout_s` | `10` | 单次平台请求超时 |

---

## 2. 数据主权、进度口径与状态推导

### 2.1 数据主权

| 数据 | 权威 | 本机角色 | 存放 |
| --- | --- | --- | --- |
| 账号 (ID, 显示名) | 账号平台 | 只读缓存 | `settings["tasks.account"]` |
| 任务定义 (标题, 代号, 目标段数, 要求, 指令, 截止, 优先级, 状态, 分配) | 任务平台 | 只读镜像, 本机不改 | `tasks` 表 (扩展) |
| 平台已结算段数 (`platform_done`) | 任务平台 (汇总所有采集电脑的上报) | 只读镜像 | `tasks.platform_done` |
| 批次, 段, 验收 | 本机 (B6) | 唯一写入者 | `batches`, `segments`, `acceptances` (已有) |
| 上报记录 | 本机 (B11) | 唯一写入者 | `task_reports` (新增) |

### 2.2 进度口径

记任务 `t`, 本机已关闭的非体验批次集合 `C(t)`, 批次 `b` 的有效段数 `valid(b)` = `b` 中 `origin != 'external'` 且 `status IN ('accepted', 'deferred')` 的段数 (与采集模块现有口径相同):

| 量 | 公式 | 说明 |
| --- | --- | --- |
| `platform` | `tasks.platform_done` | 平台最近一次通过版本校验的 checkpoint 累计 |
| `pending` | `Σ report(b).valid_count, b ∈ C(t), report(b).state ∈ {pending, sending, failed}` | 关闭时报告快照, 平台尚未确认 |
| `rejected` | `Σ report(b).valid_count, b ∈ C(t), report(b).state = rejected` | 单列展示, **不计入进度** |
| `settled` | `platform + pending` | 任务的结算进度. 采集下拉的 "累计", 可选性判定用它 |
| `current` | 当前未关闭批次 (`draft` / `open` / `ending`) 绑定本任务时的 `valid(当前批次)`, 否则 0 | 仅展示 (进度条虚线段, 批次条实时进度) |
| `done` | `min(target, settled + current)` | 列表与详情显示的已完成数 |
| `remaining` | `max(0, target - done)` | |

- **平台进度与报告一起对账**. 每次同步或上报请求携带当前账号所有未确认报告的 ID (同步按平台任务分组, 单次上报携带该任务的 ID). 平台返回 `TaskCheckpoint {task, checked_report_ids, accepted_report_ids}`. 三个字段来自同一任务版本, `checked_report_ids` 完整回显本次查询范围, `accepted_report_ids` 是该范围内已接收且已计入 `task.platform_done` 的报告. B11 在同一事务中写入任务镜像与相应报告的 `acked` 状态. 报告内容和 `valid_count` 在批次关闭时固定, 后续补记不改变待上报的数值.
- **响应丢失仍能恢复**. 平台从 20 段接收 4 段, 响应丢失后本机暂时仍显示 `20 + 4 = 24`. 下一次同步返回 `platform_done=24` 和该报告的确认, 一次合并成为 `24 + 0 = 24`. 即使分配列表没有变化, 同步仍返回请求中各任务的 checkpoint, 包括已经撤回分配但有待确认报告的任务.
- **版本与并发**. `task.revision` 是平台对该任务定义、累计数和已接收报告集合共同维护的单调递增整数. B11 同步与上报共用 `platform_lock`, 锁覆盖读取未确认 ID、平台请求和本地合并, 网络等待期间不持有 B6 采集编排锁. 低于镜像 `remote_revision` 的 checkpoint 整体丢弃, 包括其中的报告确认, 对应报告保持原状态并重新对账. 同步响应中存在旧版本时不提交本次同步的镜像或游标, 重新查询以免漏掉变化. 同版本的任务内容必须一致, 否则按协议错误拒绝整个响应. 不用 `max(platform_done)` 代替版本校验, 平台可能合法下调累计数.
- **校验范围**. B11 校验查询 ID 完整回显、确认集合为查询集合的子集、报告归属一致及响应版本. 缺少 checkpoint 或缺少查询结果时不覆盖该次同步镜像和游标, 不把未返回的报告解释为未接收. 原子合并后才唤醒后续上报并发布视图.
- **本地任务 (`source = 'local'`) 兼容**: Migration v6 把原 `base_done` 迁入 `platform_done`, 且本地任务没有上报记录; 此时 `pending` 定义改为 "全部已关闭批次的有效段" (即 `report(b)` 不存在也计入), 结果与现有 `list_tasks` 公式完全一致.
- **多台电脑**: 其他电脑的段只通过 `platform` 进入. 本机按 checkpoint 排除已被平台计入的报告后, 只叠加其余未确认报告. 两台电脑同时采集仍可能超出目标, 本机不做全局采集锁.

### 2.3 显示状态, 标记与排序

`tasks/views.py` 纯函数, 输入 (任务镜像行, 进度, 当前批次摘要, 当前时间), 输出前端照字面渲染的字段.

**显示状态** (`status.id`, 按顺序取第一个满足的):

| `status.id` | 文案 | 条件 |
| --- | --- | --- |
| `cancelled` | 已取消 | 平台状态 `cancelled`, 或任务已从本账号的分配中移除 (`assigned = 0`) |
| `completed` | 已采完 | 平台状态 `completed`, 或 `settled ≥ target` |
| `paused` | 已暂停 | 平台状态 `paused` |
| `in_progress` | 进行中 | `done > 0` |
| `not_started` | 待开始 | 其他 |

**标记** (`flags[]`, 按此优先级排序, 前端卡片取前 2 个):

| `id` | 文案 | 色调 (`tone`) | 条件 |
| --- | --- | --- | --- |
| `current` | 当前批次 | `brand` | 当前未关闭批次绑定本任务 (非体验) |
| `local` | 本地任务 | `neutral` | `source=local`, 保留升级前任务 |
| `paused` / `cancelled` | 已暂停 / 已取消 | `neutral` | 同显示状态 |
| `completed` | 已采完 | `ok` | 同显示状态 |
| `overdue` | 已逾期 | `warn` | 有截止日期, 今天 > 截止日期, 状态不是 `completed` / `cancelled` / `paused` (只有可采集的任务才标记) |
| `due_soon` | 今明截止 | `warn-soft` | 截止日期为今天或明天 (`tasks_due_soon_days`), 状态同上 |
| `high` | 高优先 | `priority` | 平台优先级 `high` |
| `report` | 待上报 / 平台拒收 | `neutral` / `warn` | 平台任务有 `pending` / `sending` / `failed` / `rejected` 上报; 有 `failed` 或 `rejected` 时为 `warn`, 有 `rejected` 时文案为 "平台拒收" |

日期比较以采集电脑本地时区的自然日为准; 截止日期是平台给出的日期 (不含时刻), 当天 23:59 前都不算逾期.

**标签页归属** (`tab`): `completed` → `done`; `cancelled` → 仅 `all`; 其余 → `todo`.

**排序键** (`sort_key`, 前端只按它排序):
- `todo` / `all`: `(not current, priority_rank(high=0, normal=1, low=2), due_date or +∞, assigned_at)`; `all` 中 `completed` 其次, `cancelled` 最后.
- `done`: 完成时间倒序 (`completed_at` = 平台完成时间, 或本机 `settled` 首次达到 `target` 的批次关闭时间).

**撤回的任务**: 同步时平台不再返回 (或在 `removed[]` 中列出) 的任务置 `assigned = 0`. 若本机有该任务的批次记录, 保留镜像行供 "全部" 与数据页追溯; 否则物理删除.

### 2.4 主按钮判定 (`primary`)

`views.primary_for(task, status, batch, operator, connected)`, 自上而下取第一条:

| # | 条件 | `label` | `action` | `enabled` | `reason` | `secondary` |
| :-: | --- | --- | --- | :-: | --- | --- |
| 1 | 当前批次绑定本任务 (非体验) | 回到采集 | `goto_capture` | ✓ | | |
| 2 | `completed` | 去采集 | `select` | ✗ | `settled ≥ target`: `该任务已采满 {target} 段.`; 平台标为完成但本机累计未满: `该任务已在任务平台标为完成, 不需要再采集.` | |
| 3 | `cancelled` | 去采集 | `select` | ✗ | `该任务已在任务平台取消, 不能再采集. 如有疑问请联系分配人.` | |
| 4 | `paused` | 去采集 | `select` | ✗ | `该任务已在任务平台暂停, 恢复后才能采集.` | |
| 5 | 当前批次 `open` / `ending` (绑定其他任务或体验) | 去采集 | `select` | ✗ | `当前批次 {批次名} 正在采集 {代号或"体验一段"}. 结束该批次后才能换任务.` | 回到采集 |
| 6 | 请求方不是操作端 | 去采集 | `select` | ✗ | `只读观看: 点顶部 "接管操作" 后可选择任务.` | 查看采集页 |
| 7 | 其他 (当前批次为草稿) | 去采集 | `select` | ✓ | | |

- `label` 始终是动作 (`去采集` / `回到采集`), 与采集页流程主按钮一致; 不可用时只置 `enabled = false` 并给出 `reason`. 任务状态由卡片与详情的状态标签表达, 不写在按钮上 (前端 design.md §6.4). `TASK_COMPLETED` 守卫错误的 `problem` 与第 2 条 `reason` 相同.
- 第 6 条依赖请求方身份: 详情接口按请求头 `X-RP-Client-Id` 判定; WS 推送的摘要不含主按钮, 详情由前端按 `tasks_rev` 变化重新请求.
- 后端连接中断由前端外壳处理 (按钮禁用), 不在这里推导.
- 本表与 B6 `task_select` 守卫使用同一组判定函数 (`check_selectable`), 保证 "按钮可点" 与 "命令能成功" 一致.

---

## 3. 任务平台适配器 (`platform/`)

### 3.1 协议

```python
class TaskPlatform(Protocol):
    async def get_me(self) -> PlatformAccount: ...
    async def list_assignments(
        self, cursor: str | None, pending_reports: dict[str, list[str]]
    ) -> AssignmentPage: ...
    async def report_batch(
        self, report: BatchReport, report_ids: list[str]
    ) -> ReportAck: ...
```

| 方法 | 返回 | 说明 |
| --- | --- | --- |
| `get_me` | `PlatformAccount(account_id, display_name, role)` | 当前登录账号 |
| `list_assignments(cursor, pending_reports)` | `AssignmentPage(items: list[TaskCheckpoint], removed: list[str], cursor: str, full: bool, report_checks: list[TaskCheckpoint])` | `pending_reports` 以平台任务 ID 为键. `items` 是分配列表的全量 / 增量变化, 同样附带该任务查询范围的报告确认. `report_checks` 对查询中未出现在 `items` 的每个任务补充完整 checkpoint, 不改变其分配状态 |
| `report_batch(report, report_ids)` | `ReportAck(report_id: str, checkpoint: TaskCheckpoint)` | `report_ids` 含本报告及本任务其余未确认 ID. 同一 `report_id` 和相同 payload 只累计一次, 每次成功返回本次读取的 checkpoint, 包含本报告确认. 相同 ID 携带不同 payload 按协议错误拒绝. 业务拒收不登记为已接收, 平台调整后允许相同 ID 和原 payload 再次校验 |

**错误分类** (适配器把底层异常统一映射, B11 只处理这四类):

| 异常 | 含义 | B11 处理 |
| --- | --- | --- |
| `PlatformUnavailable` | 网络不可达, 超时, 5xx | 同步: `offline`; 上报: `failed`, 退避重试 |
| `PlatformAuthError` | 401 / 令牌失效 | 账号置 `expired`, 同步与上报暂停, 等待重新登录 (本期模拟平台不会抛出) |
| `PlatformRejected(code, message)` | 4xx 业务拒绝 (任务已取消, 代号不符, 超出目标) | 上报: `rejected`, 记录平台原因, 不自动重试 |
| `PlatformProtocolError` | 返回体不符合契约 | 同步: `error`; 上报: `failed` (退避重试), 记录告警日志 |

### 3.2 上游数据对象 (`platform/dto.py`)

```jsonc
// PlatformTask
{
  "task_id": "t_pick_cup",            // 平台任务 ID, 与本机 tasks.id 分开存储 (§9.3)
  "revision": 12,                     // 定义、累计数、接收报告集合的共同版本, 每次变化递增
  "code": "pick_cup",                 // 录制代号, ^[A-Za-z0-9_-]{1,64}$, 写入录制配置 task
  "title": "抓取水杯放入托盘",
  "status": "active",                 // active | paused | completed | cancelled
  "target": 60,                       // 目标段数, ≥ 1
  "platform_done": 24,                // 平台已结算段数 (汇总全部采集电脑)
  "priority": "high",                 // high | normal | low
  "due_date": "2026-12-20",           // 可空, 本地日期
  "requirements": {                   // 各项可空 = 不限 / 未指定
    "device": "pnlink",               // pnlink | pico | null
    "hands": "right",                 // left | right | both | null
    "max_sec": 60,                    // 单段上限 (秒)
    "scene": "桌面 · 白色托盘 · 3 种水杯"
  },
  "instruction": "1. 站在桌前标记点...\n2. ...",   // 纯文本, 保留换行
  "references": [{ "kind": "video", "name": "示范视频: 标准动作", "url": "https://..." }],
  "note": "本周优先完成, 周五前至少 40 段.",
  "assigned_by": "王组长",
  "assigned_at": "2026-12-08T10:12:00+08:00",
  "completed_at": null,
  "updated_at": "2026-12-14T09:00:00+08:00"
}
```

```jsonc
// BatchReport (本机 → 平台)
{
  "report_id": "4f1c…",               // UUID4, 幂等键, 入队时生成, 重发不变
  "task_id": "t_pick_cup",
  "code": "pick_cup",                 // 批次实际使用的录制代号 (批次快照)
  "account_id": "op_zhangxiao",
  "station_id": "station-01",
  "batch": {
    "batch_id": "b_…", "name": "20261214-上午",
    "started_at": "…", "ended_at": "…",
    "device": "pnlink", "wearer": "李明"
  },
  "valid_count": 4,
  "segments": [                       // 只含有效段; 不含录制数据本身
    { "session_id": "20261214_092311_931f78f7", "status": "accepted", "outcome": "成功", "duration_s": 42.3 }
  ],
  "client": { "app_version": "…", "schema": 1 }
}
```

```jsonc
// TaskCheckpoint (同一平台事务 / 一致性快照内读取)
{
  "task": { "task_id": "t_pick_cup", "revision": 12, "platform_done": 24 /* 及 PlatformTask 其余字段 */ },
  "checked_report_ids": ["4f1c…", "7a02…"],
  "accepted_report_ids": ["4f1c…"]
}
```

`BatchReport.task_id` 使用平台 ID, 页面 URL、命令参数和 `batches.task_id` 使用本机 ID. 适配器边界不暴露本机存储主键给平台. checkpoint 校验和写入遵循 §2.2.

### 3.3 期望的平台 HTTP 契约 (`HttpTaskPlatform`, 待与平台确认)

平台尚未开发, 以下是本系统期望的最小接口, 作为与平台团队讨论的起点. 字段不一致时由适配器转换, B11 与前端不变.

| 方法与路径 | 请求 | 成功响应 | 主要错误 |
| --- | --- | --- | --- |
| `GET /api/v1/me` | `Authorization: Bearer <token>` | `PlatformAccount` | 401 |
| `POST /api/v1/assignments/query` | Bearer 令牌, `{cursor, pending_reports: {<平台任务ID>: [<report_id>, ...]}}` | `AssignmentPage`, 见 §3.1 | 401, 400 (游标失效 → 客户端改全量) |
| `POST /api/v1/tasks/{task_id}/batch-reports` | `Idempotency-Key: <report_id>`, `{report: BatchReport, report_ids: string[]}` | `200 {report_id, checkpoint: TaskCheckpoint}` | 401; 409 `TASK_CANCELLED` / `TASK_PAUSED`*; 422 `CODE_MISMATCH` / `OVER_TARGET`* |

\* 是否拒收暂停或超出目标的上报由平台决定. 本系统建议平台**接收**已在本机完成的批次 (现场已经采完, 拒收只会制造对账问题), 仅对代号不符等数据错误拒收.

登录 (令牌获取, 刷新, 存放) 由账号平台定义后补充; 预计令牌存放在 `<data_dir>/auth/token.json` (权限 `0600`, 不入日志).

### 3.4 本地管理员与模拟平台

#### 本地管理员 (`LocalAdminTaskPlatform`)

- 默认 `RP_TASK_SOURCE=local`，真机与 `--mock` 都使用本地 `admin` 账户，任务身份为 `admin`，角色为 `admin`，前端不显示“模拟账号”。
- 首次启动、登录和定时同步不会创建任务。在任务页点击“同步”后，创建唯一的“本地全流程体验任务”，目标为 2 段有效数据。
- 重复同步、并发同步、重新登录和重启均保留同一任务与结算进度，采满后仍保留这一个已完成任务。不会生成第二个任务。
- 任务选择、准备检查、正式采集、段验收、批次收尾和报告去重沿用正常流程。报告在本机结算，无需远程管理服务。回传、质检和归档继续使用现有数据模块。
- 本地任务及结算记录存放在 `<data_dir>/platform/local_admin.json`，任务镜像和批次报告仍写入 SQLite。旧夹具、旧任务和历史采集文件保留，旧任务不出现在本地管理员的任务列表中。
- 默认任务不规定 PN-Link 或 PICO，可按现场设备选择。创建任务不会生成录制文件，也不会代替段验收或质检。
- `POST /tasks` 不能为本地管理员增加任务。只有显式设置 `RP_TASK_SOURCE=mock` 的开发夹具模式支持该接口。

#### 模拟平台 (`MockTaskPlatform`)

- 读写夹具文件 `RP_PLATFORM_FIXTURE` (JSON: `{account, tasks[], reports{}}`), 文件不存在时写入内置演示数据 (与前端原型一致的 8 个任务; `--mock` 时沿用原 `pick_cup`, `fold_towel`, `pour_water` 三个代号).
- `list_assignments`: 每次全量返回 (`full=True`), 被删除的任务出现在 `removed[]`. 夹具任务含 `revision`, `reports` 保存已接收报告的原 payload. 请求中的每个任务都返回完整报告查询结果; 被撤回任务的对账定义保留为非分配记录, 避免删除分配导致待确认报告无法对账. 文件 mtime 仅用于变化检测, 不能替代任务版本.
- `report_batch`: 首先按 `report_id` 查询已接收报告, 相同 payload 的重试直接返回当前 checkpoint, 即使任务随后取消也不重复拒收. 首次接收时把 `valid_count` 累加到对应任务的 `platform_done`, `revision + 1`, 与接收记录一起原子写回夹具. 未接收报告遇到任务 `cancelled` 或代号不符时抛 `PlatformRejected`, 不登记接收记录. 同步和上报读写共用文件锁, 写临时文件再原子替换.
- `RP_PLATFORM_MOCK_OFFLINE=1` 时所有方法抛 `PlatformUnavailable`.
- 开发夹具模式下可直接编辑夹具文件分配任务, 修改已有任务时同时递增其 `revision`, 下一次同步 (最长 5 分钟, 或点 "同步") 生效. 同版本内容变化按协议错误处理, 保留本机缓存.

---

## 4. 身份会话 (`tasks/identity.py`)

| 字段 | 说明 |
| --- | --- |
| `state` | `signed_in` / `signed_out` / `expired` |
| `account` | `{account_id, display_name, role}`; `signed_out` 时为空 |
| `station_id` | `RP_STATION_ID` |
| `mock` | 使用模拟平台时为 `true`, 前端显示 "模拟账号" |

- **本期**: 启动时调用 `get_me()`; 成功则 `signed_in` 并写入 `settings["tasks.account"]`; 网络失败时用缓存账号保持 `signed_in` (离线可用). 模拟平台始终返回夹具账号.
- **任务归属**: 镜像中每个任务带 `account_id`. 平台任务列表、下拉和可选性按当前账号隔离, 兼容本地任务按 §9.3 保留; 切换账号后旧账号的任务保留在库中 (供追溯), 不出现在列表.
- **登录 / 退出 / 切换** (账号平台接入后实现, 本期接口返回 `501 NOT_AVAILABLE`):
  - 仅当当前批次为**未绑定任务的草稿**且无活跃段, 待验收段时允许, 否则返回 `409 BATCH_IN_PROGRESS`.
  - 退出后 `state = signed_out`, 同步停止; 旧账号未确认的上报保留, 等该账号再次登录时继续发送 (待平台确认是否允许以采集电脑凭据代发).
- 采集模块不依赖登录: `signed_out` 时任务下拉为空, 体验一段照常可用.

---

## 5. 任务镜像同步 (`tasks/sync.py`)

### 5.1 触发时机

| 触发 | 说明 |
| --- | --- |
| 启动 | 先用缓存发布快照, 再后台同步 |
| 定时 | 每 `tasks_sync_interval_s` (300 s) |
| 手动 | `POST /api/v1/tasks/sync`. `tasks_sync_min_gap_s` (10 s) 内的重复请求合并为一次, 返回当前进行中的同步 |
| 上报确认后 | 不额外同步 (确认响应已带最新任务), 但若有其他待发上报则继续发送 |
| 同步成功后 | 唤醒上报循环, 立即尝试发送积压的 `pending` / `failed` 上报 |

同步与上报共用 `platform_lock` (`asyncio.Lock`), 同步请求另按 10 s 窗口合并. 平台请求完成后才短暂获取 B6 采集编排锁合并镜像和处理草稿, 保证锁顺序一致且现场命令不等待网络. 采集命令不获取 `platform_lock`.

### 5.2 合并规则

先验证响应的 checkpoint 完整性和版本 (§2.2). 对 `items` 中每个任务, 按 `(account_id, platform_task_id)` 定位镜像, 新建时生成本机 UUID 主键, 在一个 B10 事务内写入镜像与报告确认 (`source='platform'`, `assigned=1`, `synced_at=now`). `report_checks` 只更新已有镜像和报告确认, 不把撤回的任务重新标为已分配. 不按 `tasks.id` 或录制代号合并本地任务 (§9.3):

| 变化 | 处理 | 采集侧影响 |
| --- | --- | --- |
| 新任务 | 插入 | 出现在列表与下拉 |
| 目标段数, 指令, 要求, 截止, 优先级变化 | 按版本覆盖 | 草稿按下述刷新规则应用最新定义并写变更日志. 已开始批次保留开始时快照, 写 `任务 {标题} 的要求已更新, 本批次继续按开始时的要求采集.` |
| `platform_done` 与报告确认变化 | checkpoint 原子合并 | 重算进度; 当前草稿绑定任务达到目标时解绑, 未达到时刷新默认计划段数 |
| 状态 → `paused` / `cancelled` / `completed`, 或撤回分配 | 按版本覆盖 | 当前**草稿**批次绑定该任务: 解除绑定, 写警告日志 `任务 {标题} {已暂停 / 已取消 / 已采完 / 已撤回}, 已从草稿批次移除. 请重新选择任务.`; 已开始的批次照常采完, 写警告日志 `本批次可以采完, 之后不能再选这个任务.` |
| 录制代号变化 | 按版本覆盖 `name` 列 | 已绑定草稿同步更新代号并失效相关准备确认, 开始时重新应用遥操配置; 已开始 / 已关闭批次保留 `batches.task_name` 快照. 写变更日志, 建议平台在首次上报后锁定代号 |
| 出现在 `removed[]` 或全量同步中缺失 | `assigned=0` (有本机批次) 或删除 | 同 `cancelled` |

`removed[]` 与列表中的 ID 均为平台 ID, 按当前账号和 `platform_task_id` 映射本机行. `full=True` 时以 `items` 的分配列表为准 (不包含仅对账的 `report_checks`), 本账号下其余 `source='platform'` 且 `assigned=1` 的任务按 "缺失" 处理. 合并后若当前批次相关任务变化, `mark_dirty("capture")`.

**草稿刷新与最终校验**:

1. 草稿绑定任务变为不可选 (暂停、取消、撤回、平台完成或 `settled ≥ target`) 时调用 B6 `unbind_task(reason)`, 清空任务 ID、代号和任务拥有的元数据及锁定列表, 重置任务准备项, 记录具体原因. 人工填写的备注、穿戴者等独立字段保留.
2. 草稿仍可选时更新 `task_revision`、代号和任务提供的字段. 上次由任务锁定、这次已取消要求的字段恢复默认值并解除锁定, 不保留上一版要求. 任务未提供且此前也未锁定的人工字段保留. `target_is_default=true` 时重新按 `target-settled` 预填计划段数, 人工改过的计划段数保留.
3. `batch_start` 在采集编排锁内重新执行 `check_selectable`, 刷新草稿, 校验锁定字段、设备与计划段数, 成功时保存任务要求快照. 若遥操应用配置存在 `await`, 完成后比较草稿的 `task_revision` 和准备条件, 有变化则保持草稿并返回 `409 TASK_CHANGED` 提示重新检查, 不能把旧配置提交为 `open`.
4. `open` / `ending` 批次不刷新代号或要求, 设备限制也按开始快照判断. 同步只更新任务视图并写日志, 不打断批次.

### 5.3 同步状态

写入 `settings["tasks.sync"] = {state, cursor, last_success_at, last_error, last_attempt_at}`:

| `state` | 进入条件 | 摘要文案 (`sync.text`) |
| --- | --- | --- |
| `ok` | 最近一次同步成功 | `已同步 HH:mm` |
| `syncing` | 同步进行中 | `同步中…` |
| `offline` | `PlatformUnavailable` | `离线 · 使用 HH:mm 的缓存` |
| `error` | `PlatformProtocolError` 等 | `同步失败 · 使用 HH:mm 的缓存` |
| `stale` (派生) | `state ∈ {offline, error}` 且距 `last_success_at` 超过 24 h | `任务信息已 N 小时未更新` (覆盖上两行) |
| `signed_out` / `expired` | 账号状态 | `未登录` / `登录已过期 · 使用 HH:mm 的缓存` |

`sync.title` 给出完整的 "对象 + 问题 + 下一步", 前端放在悬停提示中. 缓存时间跨日时显示 `MM-DD HH:mm`.

---

## 6. 进度上报队列 (`tasks/reports.py`)

### 6.1 入队

B6 `wizard_close` 在采集编排锁内准备结束快照, **关闭批次和报告入队是一组 B10 写操作**:

1. B11 `prepare_batch_report(batch)` 只构造报告, 不写库、不请求平台. 体验、未绑定任务、本地任务 (`source='local'`) 返回空报告; 平台任务按关闭时有效段生成固定 payload 和 `report_id`.
2. B6 调用 `AppStore.close_batch_with_report(closed_batch, report)` 一次提交 `batches.state='closed'`、`ended_at`、向导清理与 `task_reports(state='pending')` 插入. 扩展 `SQLiteEngine` 的分组写入结果, 为本调用明确返回 `committed` / `buffered` / `rejected`, 现有 bool 入口保持兼容. `close_batch_with_report` 使用一次分组事务提交 statements, 不先调用已有的独立 `save_batch()` / `save_wizard()` 再入队. `(batch_id, kind)` 唯一索引防止重复报告, 重试复用原报告与 ID, 不重新生成 payload.
3. 事务失败时整组回滚或作为一个 `BufferedWrite` 进入 FIFO 缓冲. 内存标记该组待落库, 只有确认已入缓冲才更新批次内存态; 缓冲已满则关闭命令失败、保留原向导和批次, 不宣告成功. 上报循环只读取已提交的报告, 不能发送只存在于内存缓冲的报告.
4. 成功提交或接受整组缓冲后才切换到新草稿、发布 `tasks` / `capture` 脏标记. 已落库则唤醒上报循环, 缓冲则在 flush 成功后唤醒. 向导第 5 步的 `report_preview` 在关闭前按预计结束快照生成, 关闭成功后的累计以已提交结果为准.

进程在提交前退出, 数据库保留原批次与向导, 重启可继续结束; 提交后退出, 数据库同时具有关闭批次和报告, 重启直接重发队列. 不依赖“关闭之后再发事件”补建报告.

### 6.2 状态机

```mermaid
stateDiagram-v2
    [*] --> pending: 批次关闭入队
    pending --> sending: 上报循环取出
    sending --> acked: checkpoint 确认 (镜像与确认一起写入)
    failed --> acked: 同步对账确认
    pending --> acked: 同步对账确认
    sending --> failed: PlatformUnavailable / ProtocolError / 超时
    failed --> sending: 到达 next_attempt_at, 或同步成功唤醒
    sending --> rejected: PlatformRejected
    rejected --> pending: 操作员 "重新上报"
    sending --> pending: 后端重启 (sending 视为未发出)
    acked --> [*]
```

- **发送顺序**: 按 `created_at` 升序, 串行发送, 一个失败不阻塞后续 (各自退避).
- **退避**: `failed` 后 `next_attempt_at = now + backoff[attempts]` (30, 60, 120, 300, 900 s, 之后固定 900 s); `attempts` 与 `last_error` 记录在行上, 详情 `title` 展示.
- **确认回写**: 同步与上报都走同一个 checkpoint 合并方法 (§2.2), `acked`、`remote_revision`、`platform_done` 和任务其他字段在同一事务写入. 先对账再发送尚未确认的报告. 上报回执版本过旧时不能独立标记 `acked`, 保持待确认并重新查询.
- **拒收**: 记录 `reject_code`, `last_error` (平台原文), 不自动重试. "重新上报" 置回 `pending` 并保持同一 `report_id` (平台按幂等键可识别为同一批次).
- **体积**: 单个报告只含有效段的摘要字段, 一批 100 段约 15 KB, 不做分片.
- **补记修订, 质检不合格**: 本期不发送修订报告 (见前端文档 §13 #2), `task_reports` 预留 `kind` 列 (`batch` / `revision`) 以便后续扩展.

---

## 7. 接入契约

### 7.1 REST 端点

所有路径以 `/api/v1` 为前缀. 访问控制沿用 [capture.md §2.1](./capture.md#21-访问控制与操作端租约).

| 方法与路径 | 权限 | 说明 |
| --- | :-: | --- |
| `GET /me` | 只读 | 返回 `AccountView` (`state`, `account`, `station_id`, `mock`) |
| `GET /tasks/mine` | 只读 | 返回 `TaskListView`: `{items: TaskCardView[], counts: {todo, done, all}, sync: SyncView, rev}`. 一次返回当前账号的平台任务及兼容本地任务 (数量级几十), `tab` / `q` 过滤由前端按 `tab` 与 `search_text` 字段执行 |
| `GET /tasks/{task_id}` | 只读 | `task_id` 为本机主键. 返回 `TaskDetailView` (含按请求方计算的 `primary`). 不属于当前账号的平台任务返回 `404 TASK_NOT_FOUND`; 本地任务兼容见 §9.3 |
| `POST /tasks/sync` | 只读* | 触发一次同步 (合并 10 s 内的重复请求), 立即返回 `{state: "syncing" \| "ok" \| ..., rev}`; 结果经 WS 推送. *只刷新镜像, 不改业务数据, 只读窗口也可调用 |
| `POST /tasks/reports/{report_id}/retry` | 操作端 | 仅 `rejected` 状态可用, 否则 `409 REPORT_NOT_RETRYABLE`. 支持 `X-RP-Command-Id` 幂等 |
| `GET /tasks` (已有) | 只读 | 保留兼容, 返回当前账号可选任务的旧格式 `{id, name, target, done}` (`done = settled`). 新代码使用 `/tasks/mine` |
| `POST /tasks` (已有) | 操作端 | 仅 `RP_TASK_SOURCE=mock` 时可用, 改为写入模拟平台夹具 (再触发同步); `local` 与 `platform` 来源时返回 `409 TASKS_MANAGED_BY_PLATFORM` |
| `POST /auth/login`, `POST /auth/logout` | 操作端 | 预留, 本期返回 `501 NOT_AVAILABLE` |

"去采集" 与 "体验一段" **不新增接口**, 分别使用已有命令 `task_select` 与 `trial_select` (`POST /api/v1/commands/{name}`), 见 §8.1.

### 7.2 WebSocket 推送

- **`AppSnapshot` 扩展**: 新增 `tasks: TasksSummaryView`:

  | 字段 | 说明 |
  | --- | --- |
  | `account` | `AccountView` |
  | `sync` | `SyncView {state, text, tone, title, last_success_at}` |
  | `counts` | `{todo, due_soon, overdue, report_tasks, pending_reports, report_issue: bool}`. 概览条的状态筛选 (前端 design.md §4.1) 只用 `due_soon` / `overdue` / `report_tasks`, 三者分别等于带 `due_soon` / `overdue` / `report` 标记的任务数 (按任务计, 跨全部标签页), 即点开筛选后列表显示的卡片数. `pending_reports` 为这些任务未确认报告的批次数 (只用于筛选片的 `title`), `report_issue` 表示其中有失败或拒收. `todo` 保留给兼容旧前端, 新前端不显示 |
  | `current_task_id` | 当前批次绑定的任务 |
  | `home` | `"capture"` (当前批次 `open` / `ending`, 或采集页模式为 `capturing` / `saving` / `review`) 或 `"tasks"` |
  | `rev` | 任务视图版本号, 镜像, 上报, 同步状态, 当前批次绑定 / 有效段数、批次状态和操作端租约变化时递增 |

- **`delta topic: "tasks"`**: 摘要变化时推送 (同步状态切换, 计数变化, `rev` 递增). 前端任务页观察到 `rev` 变化时防抖 (150 ms) 重新请求 `/tasks/mine` 与当前详情. 列表不进快照, 避免拖慢采集页的 100 ms 推送.
- **`capture` 视图**: `BatchView.task_options` 改由 B11 提供 (见 §8.1); 新增 `BatchView.task_title`.

### 7.3 视图模型 (`contracts/tasks.py`)

| 模型 | 核心字段 |
| --- | --- |
| `TaskCardView` | `id` (本机主键), `source: "local" \| "platform"`, `code`, `title`, `target`, `assigned_by`, `progress: TaskProgressView`, `status: {id, label}`, `due: {date, short, long, overdue, overdue_days, soon} \| None`, `flags: list[{id, label, tone}]`, `tab: "todo" \| "done" \| "none"`, `current: bool`, `sort_key: list[int \| str]`, `search_text` |
| `TaskProgressView` | `platform`, `pending`, `rejected`, `current`, `settled`, `done`, `remaining` |
| `TaskDetailView` | 继承 `TaskCardView` + `assigned_at`, `priority: {id, label}`, `requirements: list[{key, label, value, value_id?, tone?, extra?}]` (`key` 依次为 `code`, `device`, `hands`, `max_sec`, `scene`, `due`, `priority`, `assigned_by`, `assigned_at`, 前端按 3 × 3 图例显示; 详情标题区不再单列代号与分配信息), `instruction`, `references: list[{kind, name, url, host}]`, `references_offline: bool`, `note`, `batches: list[TaskBatchRowView]`, `primary: TaskPrimaryView`, `stale: bool`, `progress_labels: {platform, pending}`, `progress_help` (本地任务使用本地口径文案) |
| `TaskBatchRowView` | `batch_id`, `name`, `current`, `live`, `started_at`, `wearer`, `valid` (平台批次取关闭时报告快照, 当前 / 本地批次按原口径), `report: {state, label, tone, title?, report_id?}`, `retry_enabled`, `data_href` (`/data?batch=<批次名>`) |
| `TaskPrimaryView` | `label`, `action: "select" \| "goto_capture" \| None`, `enabled`, `reason`, `secondary: {label, action} \| None` |
| `TasksSummaryView` | 见 §7.2 |
| `AccountView` | `state`, `account: {account_id, display_name, role} \| None`, `station_id`, `mock` |

### 7.4 错误码

统一使用 `ErrorDetail(code, object, problem, next_step)`.

| code | HTTP | 场景 |
| --- | :-: | --- |
| `TASK_NOT_FOUND` | 404 | 任务不存在或不属于当前账号 |
| `TASK_PAUSED` / `TASK_CANCELLED` / `TASK_COMPLETED` | 409 | `task_select` 时任务不可选 (`TASK_COMPLETED` 已存在) |
| `NOT_SIGNED_IN` | 409 | 未登录时 `task_select` / `batch_start` (体验除外) |
| `TASK_CHANGED` | 409 | 开始批次应用配置期间任务要求变化, 保持草稿并提示重新检查 |
| `TASK_DEVICE_MISMATCH` | 409 | `batch_start` 时输入设备与任务要求不符 |
| `REPORT_NOT_RETRYABLE` | 409 | 重新上报非 `rejected` 的报告 |
| `TASKS_MANAGED_BY_PLATFORM` | 409 | `platform` 来源下调用 `POST /tasks` |
| `NOT_AVAILABLE` | 501 | 登录 / 退出接口 (本期) |
| `NOT_OPERATOR` | 403 | 沿用 |

---

## 8. 对采集编排 (B6) 的改动

### 8.1 命令与视图

| 位置 | 改动 |
| --- | --- |
| `task_select` | 参数增加可选 `from: "tasks" \| "batchbar"` (仅用于日志来源). 校验改为调用 `TaskService.check_selectable(task_id)` (§2.4 第 2 - 4 条与 `NOT_SIGNED_IN`), 再走原有草稿批次校验. 本地任务保留原可选性并遵守登录规则. 成功后: 计划段数 = `remaining` (按 `settled`); 用 `requirements_for(task_id)` 预填批次元数据 `instruction`, `scene`, `hands`, `max_sec` 并记录 `meta_locked = [...]`、`task_revision`、`target_is_default=true`; 日志 `为本批次选择任务 {标题} (来自任务页), 替换原任务 {代号}` |
| `batch_start` | 开始前重新校验归属、状态、剩余量并刷新草稿 (§5.2), 任务字段以刷新结果为准. 校验设备不匹配返回 `TASK_DEVICE_MISMATCH`; 异步应用配置期间任务版本改变返回 `TASK_CHANGED`, 保持草稿 |
| `wizard_close` | 先构造报告, 再通过 `close_batch_with_report` 原子关闭、清理向导并入队, 提交 / 缓冲确认后才切换内存批次 (§6.1) |
| 向导第 5 步摘要 | `WizardSummaryView` 增加 `task_progress: {added, done, target, offline}` |
| `task_options` | 由 `TaskService.capture_options()` 提供: 当前账号的平台任务及兼容本地任务, `status ∈ {not_started, in_progress}`, 字段增加 `title`, 按 §2.3 排序 |
| `PrecheckView` | 增加 `task_title`, `meta_locked: list[str]`, `requirements` (显示 "来自任务") |
| 同步变化 | `TaskService` 合并后若影响当前批次 (§5.2), 通过 `engine.append_log(...)` 写入采集页 "最近操作", 草稿批次解绑走 B6 内部方法 `unbind_task(reason)` |

### 8.2 `list_tasks` 的替换

现有 `AppStore.list_tasks()` 被 B6 三处调用 (`batch.py`, `snapshot.py`, `queries.py`). 改为:

- `AppStore.task_progress_rows(account_id)`: 一次 SQL 返回镜像行 + `pending` / `rejected` 聚合 (§9.2);
- `TaskService` 在内存中组装视图; B6 只通过 `TaskService` 读取任务, 不再直接查 `tasks` 表.

---

## 9. 存储: Migration v6 (`store/schema.py`)

### 9.1 表结构

迁移按合入顺序编号: v2 二级索引, v3 / v4 登录认证 (auth.md), v5 数据域 (data.md), 任务模块为 **v6**, 内容互不依赖. 任务模块分支合入前曾把本迁移记为 v3 (与认证冲突): `apply_migrations` 识别 "有 `task_reports`, 无 `auth_sessions`" 的库, 把该记录改为 v6 后再补齐 v3 - v5, 这类本地开发库无需手工处理.

```sql
-- tasks: 扩展为平台任务镜像. name 继续作为录制代号, 保持 B6 现有引用不变.
ALTER TABLE tasks ADD COLUMN source TEXT NOT NULL DEFAULT 'local';      -- local | platform
ALTER TABLE tasks ADD COLUMN platform_task_id TEXT;                     -- 平台外部 ID, 本地任务为空
ALTER TABLE tasks ADD COLUMN remote_revision INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN account_id TEXT;                           -- 平台任务的分配账号
ALTER TABLE tasks ADD COLUMN assigned INTEGER NOT NULL DEFAULT 1;       -- 0 = 已撤回分配
ALTER TABLE tasks ADD COLUMN title TEXT;
ALTER TABLE tasks ADD COLUMN status TEXT NOT NULL DEFAULT 'active';     -- active | paused | completed | cancelled
ALTER TABLE tasks ADD COLUMN platform_done INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal';
ALTER TABLE tasks ADD COLUMN due_date TEXT;
ALTER TABLE tasks ADD COLUMN requirements_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE tasks ADD COLUMN instruction TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN references_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN assigned_by TEXT;
ALTER TABLE tasks ADD COLUMN assigned_at TEXT;
ALTER TABLE tasks ADD COLUMN completed_at TEXT;
ALTER TABLE tasks ADD COLUMN remote_updated_at TEXT;
ALTER TABLE tasks ADD COLUMN synced_at TEXT;

UPDATE tasks SET platform_done = base_done, title = name WHERE source = 'local';

CREATE TABLE IF NOT EXISTS task_reports (
    report_id       TEXT PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'batch',      -- batch | revision (预留)
    task_id         TEXT NOT NULL,
    batch_id        TEXT NOT NULL,
    account_id      TEXT NOT NULL,
    valid_count     INTEGER NOT NULL,
    payload_json    TEXT NOT NULL,
    state           TEXT NOT NULL,                      -- pending | sending | failed | acked | rejected
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error      TEXT,
    reject_code     TEXT,
    created_at      TEXT NOT NULL,
    acked_at        TEXT,
    FOREIGN KEY (batch_id) REFERENCES batches(id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_task_reports_batch ON task_reports(batch_id, kind);
CREATE INDEX IF NOT EXISTS idx_task_reports_state ON task_reports(state, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_tasks_account ON tasks(account_id, assigned, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_platform_identity
    ON tasks(account_id, platform_task_id) WHERE source = 'platform';
```

- `base_done` 保留不删 (SQLite 删列需重建表), 新代码不再读取.
- `batches.task_name` 已是代号快照. `batches.meta_json` 增加 `meta_locked`、`task_revision`、`target_is_default` 与开始时 `task_requirements` 快照; 旧批次没有这些键时保持原有语义, 不把当前平台要求追溯应用到已开始批次.
- 同步状态与账号缓存使用已有 `settings` 表 (`tasks.sync`, `tasks.account`), 不建表.

### 9.2 进度查询

```sql
SELECT t.*,
       COALESCE(SUM(CASE WHEN b.state = 'closed'
                          AND (r.state IN ('pending','sending','failed')
                               OR (t.source = 'local' AND r.report_id IS NULL))
                         THEN CASE WHEN t.source = 'local' THEN v.valid ELSE r.valid_count END
                         ELSE 0 END), 0) AS pending,
       COALESCE(SUM(CASE WHEN b.state = 'closed' AND r.state = 'rejected'
                         THEN r.valid_count ELSE 0 END), 0) AS rejected
FROM tasks t
LEFT JOIN batches b ON b.task_id = t.id AND b.trial = 0
LEFT JOIN (SELECT batch_id, COUNT(*) AS valid FROM segments
           WHERE origin != 'external' AND status IN ('accepted','deferred')
           GROUP BY batch_id) v ON v.batch_id = b.id
LEFT JOIN task_reports r ON r.batch_id = b.id AND r.kind = 'batch'
WHERE (t.source = 'local' AND t.active = 1) OR (t.source = 'platform' AND t.account_id = :account_id)
GROUP BY t.id;
```

当前批次的 `current` 由 B6 内存态提供, 不进 SQL.

### 9.3 旧任务升级与首次同步

- v2 任务全部保留为 `source='local'`, `tasks.id`、`batches.task_id` 和 `batches.task_name` 不变. `base_done` 迁入 `platform_done`, 已关闭批次继续按原有效段公式累计. 不为这些批次自动生成平台报告.
- 新平台镜像使用独立的本机 UUID `tasks.id`, 外部 ID 存入 `platform_task_id`. upsert 只匹配 `(account_id, platform_task_id)` 且 `source='platform'`, 不把恰好同 ID、同代号的 local 行改成 platform. 同步只撤回平台行, 不删除旧本地任务.
- 例子中原本地 `t_pick_cup` 的基数 24 + 已关闭批次 4 = 28, 首次同步后仍为 28. 即使平台也返回外部 ID `t_pick_cup`, 它成为另一条有独立主键的任务, 其平台累计仍为平台给出的数值. 页面与采集下拉为旧任务显示 `本地任务` 标记, 详情显示 `本地累计` 与 `本机已结算`, 批次记录显示 `本地任务, 无需上报`. 这些批次不计入待上报计数. 未启用的旧任务 (`active=0`) 仍不出现在可选列表.
- 本期保留旧本地任务的浏览和采集能力, 签入账号可见本机历史本地任务, 不把其进度合并到任何平台任务. `signed_out` 时仍只提供体验入口. 若后续需要把本地历史转移到平台任务, 必须提供显式映射、基数确认与批次去重的迁移流程, 本期不自动认领或上报.
- 新库不生成旧本地任务种子。默认本地管理员任务由首次手动同步创建，只有显式选择 `RP_TASK_SOURCE=mock` 才生成八任务夹具。已有库中的历史任务与数据保留。

---

## 10. 关键时序

### 10.1 打开网页 → 看到任务 → 去采集

```mermaid
sequenceDiagram
    autonumber
    participant FE as 前端
    participant GW as B1
    participant TS as B11 TaskService
    participant PF as 平台适配器
    participant B6 as B6
    Note over TS,PF: 后端启动: 缓存快照立即可用, 后台同步
    TS->>PF: get_me / list_assignments(cursor, pending_reports)
    PF-->>TS: account, task checkpoints
    TS->>TS: 合并镜像, rev++, mark_dirty("tasks")
    FE->>GW: WS 订阅 → snapshot.tasks (home = "tasks")
    FE->>GW: GET /tasks/mine, GET /tasks/{id}
    GW->>TS: 组装视图 (含 primary)
    FE->>GW: POST /commands/task_select {task_id, from: "tasks"}
    GW->>B6: cmd_task_select
    B6->>TS: check_selectable, requirements_for
    B6-->>GW: accepted (批次绑定, 元数据预填)
    GW-->>FE: 回执 + capture delta + tasks delta
    FE->>FE: 跳转 /capture
```

### 10.2 结束批次 → 上报 (含离线)

```mermaid
sequenceDiagram
    autonumber
    participant B6 as B6 wizard_close
    participant TS as B11 ReportOutbox
    participant DB as B10
    participant PF as 平台适配器
    B6->>TS: prepare_batch_report(batch)
    TS-->>B6: 固定报告 payload 与 report_id
    B6->>DB: 单事务关闭批次 + 清理向导 + 插入报告
    DB-->>B6: 已提交或整组接受缓冲
    Note over B6,DB: 提交确认后切换内存批次, 缓冲报告等待落库
    TS->>PF: report_batch(report, report_ids)
    alt 平台确认
        PF-->>TS: ReportAck(checkpoint)
        TS->>DB: 版本校验后, 确认集合 + 任务镜像同一事务
    else 网络不可达
        PF--xTS: PlatformUnavailable
        TS->>DB: failed, attempts+1, next_attempt_at
        Note over TS: 退避重试 / 同步成功后唤醒
    else 平台拒收
        PF--xTS: PlatformRejected(code, msg)
        TS->>DB: rejected, reject_code, last_error
    end
    TS-->>B6: mark_dirty("tasks", "capture")
```

---

## 11. 异常与降级矩阵

| 场景 | 后端行为 | 前端表现 |
| --- | --- | --- |
| 平台不可达 (启动时) | 用缓存账号与镜像, `sync.state=offline`; 无缓存时任务列表为空 | 概览条离线; 首次无缓存时显示 "暂时无法获取任务" + 体验一段 |
| 平台不可达 (运行中) | 保持镜像, 上报 `failed` 退避 | 离线标识, 待上报计数 |
| 缓存超过 24 h | `stale` 派生 | 错误色提示, 详情标注 "要求可能已更新" |
| 平台返回体不符合契约 | `error`, 告警日志写入 `logs/app.log`, 不覆盖镜像 | 同步失败标识 |
| 登录过期 (平台接入后) | `expired`, 同步与上报暂停, 镜像保留 | `登录已过期 · 使用 … 的缓存` |
| 任务在草稿期被暂停 / 取消 / 撤回 | 草稿解绑并写警告日志 | 采集页 "最近操作" 警告, 准备清单第 1 项回到未通过 |
| 任务在批次进行中被暂停 / 取消 | 批次继续, 结束后照常上报 | 采集页警告; 任务页 "回到采集" 仍可用 |
| 上报被拒 | `rejected`, 不重试 | 记录行 "平台拒收" + 重新上报 |
| B10 写降级 | 镜像确认整组缓冲, 关闭批次与报告为同一缓冲组; 发送循环只处理已落库的行, 缓冲满则关闭失败保留原批次 | 沿用采集模块 `db-degraded` 告警 |
| 夹具文件损坏 (模拟平台) | 抛 `PlatformProtocolError`, 不覆盖文件 | 同步失败标识, 日志给出文件路径 |
| 后端重启时有 `sending` 的上报 | 视为 `pending`, 先同步对账, 平台按 `report_id` 去重 | 无感 |
| 平台已接收但响应丢失 | 同步 checkpoint 原子确认报告并更新累计, 不再重复叠加 | 总进度不跳动 |
| 同步 / 上报旧版本响应晚到 | 整个 checkpoint 丢弃并重新对账, 不覆盖镜像或独立确认报告 | 保留较新进度 |

---

## 12. 分期实施、模拟模式与测试计划

### 12.1 分期

| 期 | 内容 | 完成标志 |
| --- | --- | --- |
| **T1 镜像与页面** | `platform/` (模拟, 含版本与对账契约), B11 身份 / 同步 / 视图, Migration v6 与旧任务隔离, `/me` 与 `/tasks/*` 只读接口, 快照扩展, B6 下拉过滤与 `task_select` 校验, 前端 `features/tasks/` 与侧栏改动 (T1 验收仅验证列表与选择, 批次进度闭环随 T2 一起交付) | 模拟模式下任务页与原型一致, 去采集可用, 采集页回归通过 |
| **T2 要求预填与上报** | 草稿同步刷新与开始最终校验, 批次元数据预填与锁定, `TASK_DEVICE_MISMATCH`, `ReportOutbox` 与关闭入队原子事务, 重新上报接口, 向导摘要 | 离线结束批次 → 恢复后自动上报, 进度不跳动 |
| **T3 接入真实平台** | `HttpTaskPlatform`, 登录 / 退出 / 切换, 令牌存储, 与平台联调契约差异 | 依赖账号与任务平台上线 |

T1 / T2 是内部开发拆分, 平台任务的采集与进度闭环一起交付. 不单独部署仅能选择平台任务、却尚不能在关闭批次时持久化报告的 T1 版本.

### 12.2 模拟模式

- 默认在真机和 `--mock` 下都使用 `LocalAdminTaskPlatform`，各自的任务记录位于 `<data_dir>/platform/local_admin.json`。`--mock` 选择模拟硬件及数据模块示例数据。新采集并保存的模拟段也会在隔离的模拟板端目录生成小型占位文件，用于体验回传、回放、质检和归档。真机路径不会调用该生成逻辑。八任务开发夹具需要显式设置 `RP_TASK_SOURCE=mock`，存放在 `<data_dir>/platform/fixture.json`。
- `RP_PLATFORM_MOCK_OFFLINE=1` 覆盖离线路径; 删除夹具中的任务覆盖撤回路径; 把任务 `status` 改为 `paused` / `cancelled` 覆盖状态变化路径.

### 12.3 测试矩阵 (`app/backend/tests/tasks/`)

| 测试文件 | 覆盖 |
| --- | --- |
| `test_views.py` | 显示状态, 标记优先级, 截止日期边界 (当天 / 明天 / 昨天, 跨月), 排序键, 主按钮 7 条判定 (第 2-4 条 `label` 保持 `去采集`), 已暂停 / 已采完 / 已取消任务不标记逾期与今明截止, 任务要求图例的键顺序 |
| `test_progress.py` | §2.2 全部口径: 平台 + 待上报, 响应丢失后同步确认不重复, 旧版本 / 同版本冲突响应, 确认范围缺失拒绝合并, rejected 不计入, 本地任务与旧公式一致, 报告段数冻结, 当前批次只展示, `done` 封顶 |
| `test_sync.py` | 全量 / 增量合并, `removed[]`, 撤回保留与删除, 代号变化, 草稿解绑, 并发同步合并, 10 s 合并窗口, 离线 / 协议错误 / 过期判定 |
| `test_reports.py` | 入队条件 (体验, 本地任务不入队), 状态机全部迁移, 退避序列, 确认与 `platform_done` 同事务, 拒收不重试, 重新上报保持 `report_id`, 重启后 `sending → pending` |
| `test_local_admin.py` | 手动创建唯一两段任务、同步幂等、完整采集与结算、重启恢复、旧夹具隔离、真机空录制库 |
| `test_mock_platform.py` | 夹具生成, 幂等累加, 重复请求返回当前 checkpoint, 接收成功后响应丢失, 拒收后原 ID 可再校验, 版本递增, 离线开关, 损坏文件 |
| `tests/store/test_migration_tasks.py` | v2 → 最新及首次平台同步保留旧任务 24+4=28, 同外部 ID / 代号不覆盖 local, 不补报旧批次, 新库直接建到最新版本, 合入前分支的 "v3 = 任务" 库补齐认证与数据表 |
| `tests/gateway/test_tasks_routes.py` | 端点权限 (只读 / 操作端), 404 归属, 错误码, 快照与 delta 字段 |
| `tests/workflow/test_task_binding.py` | `task_select` 新守卫, 预填与锁定, `TASK_DEVICE_MISMATCH`, `wizard_close` 原子关闭入队 (提交前 / 后崩溃, 整组缓冲和缓冲满), 草稿要求 / 代号刷新与解除旧锁定, 达到目标解绑, 异步开始期间版本变化, 已开始快照不变, 同步变化写入采集日志 |

前端 (`app/frontend/web/`) 增加任务页组件测试: 列表 / 详情只渲染后端字段, 主按钮各状态, 去采集成功跳转与失败就近提示, 搜索 / 筛选 / URL 一致性、空结果清空详情, 直接打开进行中场景的首页, 抽屉与键盘.

---

## 13. 待与平台确认

| # | 问题 | 本系统当前假设 |
| :-: | --- | --- |
| 1 | 接口形态与字段 (§3.3) | 以本文契约为起点, 差异由适配器吸收; 必须提供同版本累计与报告确认语义, 仅返回累计数无法保证不重复计数 |
| 2 | 登录方式与令牌生命周期 | Bearer 令牌, 本机加密存储方案待定; 本期模拟账号 |
| 3 | 已暂停 / 超出目标的批次上报是否接收 | 建议接收, 仅数据错误拒收 |
| 4 | 补记修订, 质检不合格是否回报 | 本期不回报, 预留 `kind = revision` |
| 5 | 同一任务分配给多人 / 多台电脑时的超采处理 | 以平台为准, 本机不做全局锁 |
| 6 | 录制代号是否在首次上报后锁定 | 建议锁定; 本机以批次快照兜底 |
| 7 | 采集电脑凭据代发旧账号的上报 | 待定; 本期账号固定, 不涉及 |
| 8 | 批次开始时是否通知平台 | 本期不通知 |

---

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [任务页前端设计](../../frontend/docs/tasks/design.md)
