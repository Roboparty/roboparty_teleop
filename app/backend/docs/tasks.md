# 任务模块 (Tasks) 后端开发文档

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [任务页前端设计](../../frontend/docs/tasks/design.md) \| [采集模块后端设计](./capture.md) \| [数据模块后端开发文档](./data.md) \| [Part III 业务流程](../../docs/03-workflow.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

- **定位**: 任务模块后端的权威设计与开发文档, 与 [任务页前端设计](../../frontend/docs/tasks/design.md) 一一对应.
- **当前状态**: 任务列表、选择与要求预填、批次关闭入队和进度对账已实现; 真实 HTTP 任务平台待接入. 应用登录与会话见 [auth.md](./auth.md), `/api/v1` 任务路由要求有效应用会话, 写操作另需操作端租约. **任务平台身份与应用登录身份独立**, 当前由所选任务适配器提供 (§3.4、§4).
- **边界**: B11 任务与身份 (`tasks/`)、任务平台适配器 (`platform/`), 及 B1 路由、B2 快照、B6 采集守卫与 B10 存储的协作. 前端交互演示见 [prototype](../../frontend/docs/tasks/prototype/index.html).
- **核心约束**:
  1. **平台是任务定义的权威, 本机是段数据的权威**. 本机只缓存任务 (只读镜像), 不改任务; 平台只接收本机上报的批次结果, 不改本机的段.
  2. **任务平台离线不阻断现场采集**. 平台不可达或任务平台凭据过期时, 已缓存的任务仍可选可采, 上报等待恢复; 访问应用仍需有效的应用会话.
  3. **前端零业务逻辑**. 显示状态, 标记, 列表顺序, 进度拆分, 主按钮与不可用原因, 同步文案全部由 B11 下发.
  4. **不重复计数**. 任务进度 = 平台已结算 + 同一平台版本下尚未确认的本机报告段数. 累计数与报告确认集合一起合并, 旧版本响应不覆盖新版本 (§2.2, §3.1).

---

## 1. 架构、职责与代码落点

### 1.1 运行时装配与跨模块协作

```mermaid
flowchart TB
    FE["前端 SPA<br/>任务页 /tasks · 采集页 /capture"]

    subgraph GW["B1 接入网关 · gateway/"]
        R["/api/v1/me · /api/v1/tasks/*<br/>/api/v1/commands/task_select"]
    end

    subgraph HUB["B2 状态中枢 · hub/"]
        H["AppSnapshot.tasks<br/>delta topic: tasks"]
    end

    subgraph DOM["领域层"]
        B11["<b>B11 任务与身份 · tasks/</b><br/>AccountSession · TaskSync · TaskViews<br/>ReportOutbox"]
        B6["B6 采集编排 · workflow/<br/>task_select / batch_start 守卫<br/>wizard_close → 结算并入队上报"]
    end

    subgraph STORE["B10 存储 · store/"]
        DB["tasks (扩展) · task_reports<br/>settings: tasks.sync / tasks.account"]
    end

    subgraph ADP["适配层"]
        PF["<b>任务平台适配器 · platform/</b><br/>TaskPlatform 协议<br/>LocalAdminTaskPlatform (默认)<br/>MockTaskPlatform (开发夹具) · HttpTaskPlatform (预留)"]
    end

    EXT[("账号与任务平台<br/>(尚未开发)")]
    FIX[("&lt;data_dir&gt;/platform/*.json<br/>本地体验账本 / 开发夹具")]

    FE <--> GW
    GW --> B11
    GW --> B6
    B6 -->|"可选性校验 / 任务要求 / 批次结束事件"| B11
    B11 --> DB
    B11 --> PF
    B11 -.->|"mark_dirty"| HUB
    HUB -.-> GW
    PF -.->|"local / mock"| FIX
    PF -.->|"平台就绪后"| EXT
```

| 协作 | 方式 | 说明 |
| --- | --- | --- |
| B11 → 平台适配器 | 接口调用 | `get_me`, `list_assignments`, `report_batch`. B11 不知道 HTTP, 令牌, 夹具文件 |
| B6 → B11 | 接口调用 | `task_select` 与 `batch_start` 取可选性和任务要求; `wizard_close` 先调用 `TaskService.prepare_batch_report(batch)` 构造报告, 再由 B10 一次事务关闭批次并入队 |
| B11 → B6 | 查询与内部协作 | 查询当前批次用于视图判定; 合并镜像后同步调用草稿刷新 / 解绑方法并写日志, 不调用浏览器命令入口 |
| B11 → B10 | 存储调用 | 任务镜像与同步状态由 B11 经 `AppStore` 写入, 上报确认由 B11 写入. 报告首次插入由 B11 构造后交给 B6 的原子关闭事务, 不存在独立入队写操作 |
| B11 → B2 | 发布 | 镜像, 上报, 同步状态变化时 `mark_dirty("tasks")`; 影响采集下拉时同时 `mark_dirty("capture")` |

启动与停止 (挂入 `AppRuntime.start` / `stop`):

1. **启动**: B10 执行迁移 (任务表为 v6, 兼容见 §9.3) → 按 `RP_TASK_SOURCE` 构造适配器 → 恢复缓存身份与镜像 → 启动同步及上报循环. 首次同步最多等待 3 s, 网络失败后使用缓存; 配置错误或构造尚未实现的 HTTP 适配器会阻止启动.
2. **停止**: 取消同步循环与上报循环; 取消后最多等待后台任务退出 3 s (状态留在 `sending`, 重启后按 `pending` 重发, 平台按幂等键去重).

### 1.2 生产代码目录与模块映射

| 模块 | 文件路径 (`app/backend/src/rp_app/`) | 核心职责 |
| :-: | --- | --- |
| 平台适配器 | `platform/__init__.py`, `base.py`, `dto.py`, `local.py`, `mock.py`, `http.py` | `TaskPlatform` 协议与错误分类; 上游 DTO; 默认 `LocalAdminTaskPlatform` 与开发用 `MockTaskPlatform`; `HttpTaskPlatform` (平台就绪后实现, 本期仅保留桩并在构造时报错) |
| B11 身份 | `tasks/identity.py` | `AccountSession`: 任务平台身份、状态与采集电脑编号, 由适配器的 `get_me` 提供; 独立于应用会话 |
| B11 同步 | `tasks/sync.py` | `TaskSync`: 启动 / 定时 / 手动同步, 游标增量合并, 撤回处理, 同步状态与 24 h 过期判定 |
| B11 视图 | `tasks/views.py` | 纯函数: 进度拆分, 显示状态, 标记, 排序键, 主按钮判定, 列表 / 详情 / 摘要视图组装 |
| B11 上报 | `tasks/reports.py` | `ReportOutbox`: 批次结束入队, 发送, 指数退避重试, 确认回写, 拒收与手动重发 |
| B11 门面 | `tasks/service.py` | `TaskService`: 对 B1 / B6 暴露的统一接口, 持有上面四个组件 |
| 契约 | `contracts/tasks.py` | `AccountView`, `TaskCardView`, `TaskDetailView`, `TaskListView`, `TasksSummaryView`, `TaskPrimaryView`, `TaskBatchRowView` 等 Pydantic v2 模型; 导出进 `openapi.json` 与 `ws-stream.schema.json` |
| B1 路由 | `gateway/app.py` | 新增 `/api/v1/me`, `/api/v1/tasks/*` 路由 (见 §7.1) |
| B6 扩展 | `workflow/batch.py`, `workflow/snapshot.py`, `workflow/queries.py` | 守卫, 任务要求预填, 下拉过滤, 批次结束钩子 (见 §8) |
| B10 扩展 | `store/schema.py`, `store/database.py`, `store/tasks.py`, `store/sqlite.py` | 任务迁移, 任务镜像与上报队列的存取方法, `close_batch_with_report` 原子写入 (见 §9) |

### 1.3 运行参数 (`config.py`)

| 环境变量 / 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `RP_TASK_SOURCE` | `local` | 默认使用本地 `admin` 体验任务。`mock` 显式启用八任务开发夹具，`platform` 预留 HTTP 平台接入，`disabled` 关闭任务平台并保留本地采集。该设置独立于硬件模式 |
| `RP_PLATFORM_URL` | 空 | 平台根地址, `RP_TASK_SOURCE=platform` 时必填 |
| `RP_PLATFORM_FIXTURE` | `<data_dir>/platform/fixture.json` | 仅 `RP_TASK_SOURCE=mock` 使用的开发夹具。默认本地体验任务独立存放在 `<data_dir>/platform/local_admin.json` |
| `RP_PLATFORM_MOCK_OFFLINE` | `0` | `1` 时模拟平台始终不可达, 用于测试离线降级 |
| `RP_STATION_ID` | 主机名 | 采集电脑编号, 随上报发送, 平台据此区分来源 |
| `RP_APP_ACCOUNT_ID` / `RP_APP_ACCOUNT_NAME` | 夹具中的账号 | 仅 `mock` 来源覆盖夹具账号 (用于多账号测试) |
| `tasks_sync_interval_s` | `300` | 定时同步间隔 |
| `tasks_sync_min_gap_s` | `10` | `mock` / `platform` 手动同步最短间隔; 运行中或间隔内的请求不另发同步 (§5.1) |
| `tasks_stale_after_s` | `86400` | 同步失败且缓存年龄达到此值时返回 `stale` |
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
| 批次, 段, 验收 | 本机 (B6) | 唯一写入者 | `batches`, `segments`, `acceptances` |
| 上报记录 | 本机 (B11) | 唯一写入者 | `task_reports` |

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
- **版本与并发**. `task.revision` 是平台对该任务定义、累计数和已接收报告集合共同维护的单调递增整数. B11 同步与上报共用 `platform_lock`, 锁覆盖读取未确认 ID、平台请求和本地合并, 网络等待不占用 B6 采集编排锁; 镜像提交与草稿协调在同一同步调用中完成. 低于镜像 `remote_revision` 的 checkpoint 整体丢弃, 包括其中的报告确认, 对应报告保持原状态并重新对账. 同步响应中存在旧版本时不提交本次同步的镜像或游标, 重新查询以免漏掉变化. 同版本的任务内容必须一致, 否则按协议错误拒绝整个响应. 不用 `max(platform_done)` 代替版本校验, 平台可能合法下调累计数.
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

**列表顺序**: 后端按下列规则生成 `TaskListView.order` 的各标签页任务 ID 序列, 前端按序渲染, 不接收或重算 `sort_key`:
- `todo` / `all`: `(not current, priority_rank(high=0, normal=1, low=2), due_date or +∞, assigned_at)`; `all` 中 `completed` 其次, `cancelled` 最后.
- `done`: 完成时间倒序 (`completed_at` = 平台完成时间, 或本机 `settled` 首次达到 `target` 的批次关闭时间).

**撤回的任务**: 同步时平台不再返回 (或在 `removed[]` 中列出) 的任务置 `assigned = 0`. 若本机有该任务的批次记录, 保留镜像行供 "全部" 与数据页追溯; 否则物理删除.

### 2.4 主按钮判定 (`primary`)

[views.primary_for](../src/rp_app/tasks/views.py) 按下表自上而下取第一条:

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
- 第 6 条依赖请求方身份: 详情接口按请求头 `X-RP-Client-Id` 判定; WS 推送的摘要不含主按钮, 详情由前端按 `tasks.rev` 变化重新请求.
- 后端连接中断由前端外壳处理 (按钮禁用), 不在这里推导.
- 本表与 B6 `task_select` 守卫共用 `views.selection_block`; 命令由 `TaskService.check_selectable` 校验, 保证 "按钮可点" 与 "命令能成功" 一致.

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

远程任务平台的鉴权与令牌生命周期待确认 (§13); 应用登录与凭据存储由 [auth.md](./auth.md) 定义.

### 3.4 本地管理员与模拟平台

| `RP_TASK_SOURCE` | 适配器与用途 | 任务来源 |
| --- | --- | --- |
| `local` (默认) | `LocalAdminTaskPlatform`, 真机与 `--mock` 均适用 | 首次手动同步创建唯一两段体验任务 |
| `disabled` | `DisabledTaskPlatform`，显式关闭任务平台 | 保留本地采集，不生成体验任务或开发夹具 |
| `mock` | `MockTaskPlatform`, 开发和测试 | 八任务夹具, 支持旧本地任务兼容 |
| `platform` | `HttpTaskPlatform` | 尚未实现, 构造时报错 |

`--mock` 只选择模拟硬件及数据模块示例数据, 不切换任务来源. 配置值 `RP_TASK_SOURCE=local` 与任务行 `source='local'` 含义不同: 前者的体验任务仍作为 `source='platform'` 镜像走正常上报与结算流程, 后者指升级前的历史任务 (§9.3).

#### 本地管理员 (`LocalAdminTaskPlatform`)

- 默认 `RP_TASK_SOURCE=local`，真机与 `--mock` 都使用本地 `admin` 账户，任务身份为 `admin`，角色为 `admin`，前端不显示“模拟账号”。
- 首次启动、登录和定时同步不会创建任务。在任务页点击“同步”后，创建唯一的“本地全流程体验任务”，目标为 2 段有效数据。
- 重复同步、并发同步、重新登录和重启均保留同一任务与结算进度，采满后仍保留这一个已完成任务。不会生成第二个任务。
- 任务选择、准备检查、正式采集、段验收、批次收尾和报告去重沿用正常流程。报告在本机结算，无需远程管理服务。回传、质检和归档继续使用现有数据模块。
- 本地任务及结算记录存放在 `<data_dir>/platform/local_admin.json`，任务镜像和批次报告仍写入 SQLite。旧夹具、旧任务和历史采集文件保留，旧任务不出现在本地管理员的任务列表中。
- 默认任务不规定 PN-Link 或 PICO，可按现场设备选择。创建任务不会生成录制文件，也不会代替段验收或质检。
- `POST /tasks` 不能为本地管理员增加任务。只有显式设置 `RP_TASK_SOURCE=mock` 的开发夹具模式支持该接口。

#### 模拟平台 (`MockTaskPlatform`)

- 读写夹具文件 `RP_PLATFORM_FIXTURE` (JSON: `{account, tasks[], reports{}}`), 文件不存在时写入八任务演示数据, 使用 `pick_cup`, `fold_towel`, `pour_water` 等录制代号.
- `list_assignments`: 每次全量返回 (`full=True`), 列表中缺失的任务按撤回处理. 夹具任务含 `revision`, `reports` 保存已接收报告的原 payload. 请求中的每个任务都返回完整报告查询结果; 被撤回任务的对账定义保留为非分配记录, 避免删除分配导致待确认报告无法对账.
- `report_batch`: 首先按 `report_id` 查询已接收报告, 相同 payload 的重试直接返回当前 checkpoint, 即使任务随后取消也不重复拒收. 首次接收时把 `valid_count` 累加到对应任务的 `platform_done`, `revision + 1`, 与接收记录一起原子写回夹具. 未接收报告遇到任务 `cancelled` 或代号不符时抛 `PlatformRejected`, 不登记接收记录. 同步和上报读写共用文件锁, 写临时文件再原子替换.
- `RP_PLATFORM_MOCK_OFFLINE=1` 时所有方法抛 `PlatformUnavailable`.
- 开发夹具模式下可直接编辑夹具文件分配任务, 修改已有任务时同时递增其 `revision`, 下一次同步 (最长 5 分钟, 或点 "同步") 生效. 同版本内容变化按协议错误处理, 保留本机缓存.

---

## 4. 身份会话 (`tasks/identity.py`)

`AccountSession` 表示任务平台身份, 不是应用的 `auth_sessions`. `AccountView` 返回身份状态 (`signed_in` / `signed_out` / `expired`)、账号、采集电脑编号与 `mock` 标识; 完整字段见 [contracts/tasks.py](../src/rp_app/contracts/tasks.py).

- 启动恢复缓存身份, 同步时调用适配器 `get_me()`, 成功后持久化到 `settings["tasks.account"]`; 网络不可达时可继续使用缓存身份. `local` 返回本地 `admin`, `mock` 返回夹具账号并显示“模拟账号”.
- 平台镜像按 `account_id` 隔离. 当前来源对历史任务的可见性见 §9.3; 旧账号任务保留供追溯, 不在新账号列表中显示.
- `expired` 暂停任务同步与上报, 保留缓存供采集; `signed_out` 不提供任务选项, 可使用体验入口. 两者均不免除应用会话校验.
- **远程任务平台接入约束 (待实现)**: 身份与应用账号如何映射见 §13. 若提供单独的任务平台登录 / 退出 / 切换, 仅在无活跃段、无待验收段且当前批次为未绑定任务的草稿时允许; 退出后暂停同步, 旧账号未确认报告保留待其重新登录. 当前没有独立的任务平台登录端点, 应用 `/auth/login` 与 `/auth/logout` 的行为以 [auth.md](./auth.md) 为准.

---

## 5. 任务镜像同步 (`tasks/sync.py`)

### 5.1 触发时机

| 触发 | 说明 |
| --- | --- |
| 启动 | 先用缓存发布快照, 再后台同步 |
| 定时 | 每 `tasks_sync_interval_s` (300 s) |
| 手动 | `POST /api/v1/tasks/sync`: `local` 先幂等创建体验任务并等待一次同步完成, 不受 10 s 间隔限制; 其他来源请求后台同步, 运行中或距上次启动不足 10 s 时不另发请求 |
| 上报确认后 | 不额外同步 (确认响应已带最新任务), 但若有其他待发上报则继续发送 |
| 同步成功后 | 唤醒上报循环, 立即尝试发送积压的 `pending` / `failed` 上报 |

同步与上报共用 `platform_lock` (`asyncio.Lock`), 覆盖读取未确认报告、平台请求及镜像合并. 请求完成后, `TaskService.apply_plan` 同步提交合并并调用 B6 的 `reconcile_bound_task()`, 不另取 B6 锁. 采集命令不获取 `platform_lock`, 开始批次的最终校验及异步配置后的版本复核见 §5.2.

### 5.2 合并规则

按 §2.2 验证并原子合并 checkpoint. 镜像以 `(account_id, platform_task_id)` 定位, 新建时生成本机 UUID 主键; `items` 标为已分配, `report_checks` 只对账已有镜像, 不恢复已撤回分配. 历史任务身份保持独立 (§9.3):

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
| `stale` (视图派生) | `state ∈ {offline, error}` 且距 `last_success_at` 达到 24 h | `任务信息已 N 小时未更新` (覆盖上两行) |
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
- **补记修订, 质检不合格**: 本期不发送修订报告 (见 §13 #4), `task_reports` 预留 `kind` 列 (`batch` / `revision`) 以便后续扩展.

---

## 7. 接入契约

### 7.1 REST 端点

所有路径以 `/api/v1` 为前缀. 访问控制沿用 [capture.md §2.1](./capture.md#21-访问控制与操作端租约).

| 方法与路径 | 权限 | 说明 |
| --- | :-: | --- |
| `GET /me` | 只读 | 返回 `AccountView` (`state`, `account`, `station_id`, `mock`) |
| `GET /tasks/mine` | 只读 | 返回 `TaskListView` (`items`, `order`, `counts`, `sync`, `account`, `rev`), 任务可见性见 §3.4、§9.3. 前端按 `tab` / `search_text` 筛选, 按 `order` 渲染 |
| `GET /tasks/{task_id}` | 只读 | `task_id` 为本机主键. 返回 `TaskDetailView` (含按请求方计算的 `primary`). 不属于当前账号的平台任务返回 `404 TASK_NOT_FOUND`; 本地任务兼容见 §9.3 |
| `POST /tasks/sync` | 只读 | 按 §5.1 触发同步并返回 `{state, rev}`; 结果经 WS 推送. 允许只读窗口调用, `local` 来源可在此创建体验任务 |
| `POST /tasks/reports/{report_id}/retry` | 操作端 | 仅 `rejected` 状态可用, 否则 `409 REPORT_NOT_RETRYABLE`. 支持 `X-RP-Command-Id` 幂等 |
| `GET /tasks` | 只读 | 保留兼容, 返回当前账号可选任务的旧格式 `{id, name, target, done}` (`done = settled`). 新代码使用 `/tasks/mine` |
| `POST /tasks` | 操作端 | 仅 `RP_TASK_SOURCE=mock` 时可用, 改为写入模拟平台夹具 (再触发同步); `local` 与 `platform` 来源时返回 `409 TASKS_MANAGED_BY_PLATFORM` |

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

完整字段、枚举和空值约束以 [contracts/tasks.py](../src/rp_app/contracts/tasks.py) 为准, 由模型导出 OpenAPI 与 WS schema. 本节只说明职责:

| 模型 | 职责 |
| --- | --- |
| `TaskListView` / `TaskCardView` | 卡片、各标签页 ID 顺序、计数、搜索文本与身份 / 同步状态 |
| `TaskProgressView` | §2.2 的进度拆分 |
| `TaskDetailView` | 卡片信息加任务要求、说明、参考资料、批次记录、缓存提示和主按钮; 要求按后端次序渲染 |
| `TaskBatchRowView` | 当前 / 历史批次、有效段、上报状态、重试权限及数据页入口; 平台批次有效段取关闭报告快照 |
| `TaskPrimaryView` | §2.4 的动作、可用性、原因与辅助入口 |
| `TasksSummaryView` | §7.2 的快照摘要 |
| `AccountView` / `SyncView` | §4 的任务平台身份与 §5.3 的同步反馈 |

### 7.4 错误码

统一使用 `ErrorDetail(code, object, problem, next_step)`.

| code | HTTP | 场景 |
| --- | :-: | --- |
| `TASK_NOT_FOUND` | 404 | 任务不存在或不属于当前账号 |
| `TASK_PAUSED` / `TASK_CANCELLED` / `TASK_COMPLETED` | 409 | `task_select` 时任务不可选 (`TASK_COMPLETED` 已存在) |
| `NOT_SIGNED_IN` | 409 | 任务平台身份未签入时 `task_select` / `batch_start` (体验除外) |
| `TASK_CHANGED` | 409 | 开始批次应用配置期间任务要求变化, 保持草稿并提示重新检查 |
| `TASK_DEVICE_MISMATCH` | 409 | `batch_start` 时输入设备与任务要求不符 |
| `REPORT_NOT_FOUND` | 404 | 报告不存在或不属于当前任务平台账号 |
| `REPORT_NOT_RETRYABLE` | 409 | 重新上报非 `rejected` 的报告 |
| `TASKS_MANAGED_BY_PLATFORM` | 409 | 非 `mock` 来源调用 `POST /tasks` |
| `NOT_OPERATOR` | 403 | 沿用 |

---

## 8. 与采集编排 (B6) 的协作

### 8.1 命令与视图

| 位置 | 行为 |
| --- | --- |
| `task_select` | 参数含可选 `from: "tasks" \| "batchbar"` (仅用于日志来源). 校验调用 `TaskService.check_selectable(task_id)` (§2.4 第 2 - 4 条与 `NOT_SIGNED_IN`), 再走原有草稿批次校验. 兼容本地任务遵守相同任务身份规则. 成功后: 计划段数 = `remaining` (按 `settled`); 用 `requirements_meta(info)` 预填批次元数据 `instruction`, `scene`, `hands`, `max_sec` 并记录 `meta_locked = [...]`、`task_revision`、`target_is_default=true`; 日志 `为本批次选择任务 {标题} (来自任务页), 替换原任务 {代号}` |
| `batch_start` | 开始前重新校验归属、状态、剩余量并刷新草稿 (§5.2), 任务字段以刷新结果为准. 校验设备不匹配返回 `TASK_DEVICE_MISMATCH`; 异步应用配置期间任务版本改变返回 `TASK_CHANGED`, 保持草稿 |
| `wizard_close` | 先构造报告, 再通过 `close_batch_with_report` 原子关闭、清理向导并入队, 提交 / 缓冲确认后才切换内存批次 (§6.1) |
| 向导第 5 步摘要 | `WizardSummaryView.task_progress` 可空; 非空时包含新增段数、累计、目标、离线标记及后端文案 `text`, 见 [contracts/capture.py](../src/rp_app/contracts/capture.py) |
| `task_options` | 由 `TaskService.capture_options()` 提供: 当前来源下可见的可选任务 (§9.3), `status ∈ {not_started, in_progress}`, 含 `title`, 按 §2.3 排序 |
| `PrecheckView` | `task_title`、`meta`、`meta_locked` 展示并锁定任务要求; `task_device` / `device_block` 表达设备限制, 见 [contracts/capture.py](../src/rp_app/contracts/capture.py) |
| 同步变化 | `TaskService` 合并后若影响当前批次 (§5.2), 通过 `engine.append_log(...)` 写入采集页 "最近操作", 草稿批次解绑走 B6 内部方法 `unbind_task(reason)` |

### 8.2 任务查询边界

B6 通过 `TaskService` 获取任务视图、选择信息和要求. B11 用 `AppStore.task_progress_rows(account_id)` 一次读取镜像与聚合进度 (§9.2); `AppStore.list_tasks()` 仅保留旧格式兼容, 不作为 B6 的任务数据入口.

---

## 9. 存储: Migration v6 (`store/schema.py`)

### 9.1 表结构

完整 DDL、默认值与索引见 [store/schema.py](../src/rp_app/store/schema.py) 的 v6 迁移, 不在本文复制 SQL.

| 存储 | 职责与约束 |
| --- | --- |
| `tasks` | 任务镜像, 本机主键与平台 ID 分离; 平台身份唯一键为 `(account_id, platform_task_id)` 且仅约束 `source='platform'` |
| `task_reports` | 冻结 payload、有效段数、发送状态及重试信息; `report_id` 为幂等键, `(batch_id, kind)` 唯一 |
| `settings` | `tasks.sync` 同步状态与 `tasks.account` 身份缓存 |

迁移器仍兼容曾误标 v3 的开发库: 识别已有 `task_reports` 而无 `auth_sessions` 的库, 修正版本并补齐认证与数据迁移. 兼容验证见 [test_migration_tasks.py](../tests/store/test_migration_tasks.py).

- `base_done` 保留供旧格式 `AppStore.list_tasks()` 读取; B11 使用迁移后的 `platform_done` 与 §2.2 聚合口径.
- `batches.task_name` 已是代号快照. `batches.meta_json` 增加 `meta_locked`、`task_revision`、`target_is_default` 与开始时 `task_requirements` 快照; 旧批次没有这些键时保持原有语义, 不把当前平台要求追溯应用到已开始批次.

### 9.2 进度查询

查询实现见 [store/tasks.py](../src/rp_app/store/tasks.py) 的 `task_progress_rows`. 它聚合待确认 / 拒收报告、上报状态计数、批次数与最后关闭时间; 平台报告使用冻结的 `valid_count`, 历史本地任务使用已关闭批次的有效段 (§2.2). 当前批次的 `current` 由 B6 内存态提供, 不进 SQL. B11 再按身份与任务来源过滤可见范围.

### 9.3 旧任务升级与首次同步

- v2 任务全部保留为 `source='local'`, `tasks.id`、`batches.task_id` 和 `batches.task_name` 不变. `base_done` 迁入 `platform_done`, 已关闭批次继续按原有效段公式累计. 不为这些批次自动生成平台报告.
- 新平台镜像使用独立的本机 UUID `tasks.id`, 外部 ID 存入 `platform_task_id`. upsert 只匹配 `(account_id, platform_task_id)` 且 `source='platform'`, 不把恰好同 ID、同代号的 local 行改成 platform. 同步只撤回平台行, 不删除旧本地任务.
- 例子中原本地 `t_pick_cup` 的基数 24 + 已关闭批次 4 = 28, 首次同步后仍为 28. 即使平台也返回外部 ID `t_pick_cup`, 它成为另一条有独立主键的任务, 其平台累计仍为平台给出的数值. 显式 `mock` 模式下, 页面与采集下拉为旧任务显示 `本地任务` 标记, 详情显示 `本地累计` 与 `本机已结算`, 批次记录显示 `本地任务, 无需上报`. 这些批次不计入待上报计数. 未启用的旧任务 (`active=0`) 仍不出现在可选列表.
- 默认 `local` 模式保留历史行与采集文件, 但任务列表、详情与采集选项均隐藏旧任务. 显式 `mock` 模式下, 任务平台身份签入后保留历史本地任务的浏览和采集能力; `signed_out` 时只提供体验入口. 历史进度不合并到平台任务. 若后续需要把本地历史转移到平台任务, 必须提供显式映射、基数确认与批次去重的迁移流程, 本期不自动认领或上报.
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
    Note over TS,PF: 后端启动: 恢复缓存, 启动同步 (见 §1.1)
    TS->>PF: get_me / list_assignments(cursor, pending_reports)
    PF-->>TS: account, task checkpoints
    TS->>TS: 合并镜像, rev++, mark_dirty("tasks")
    FE->>GW: WS 订阅 → snapshot.tasks (home = "tasks")
    FE->>GW: GET /tasks/mine, GET /tasks/{id}
    GW->>TS: 组装视图 (含 primary)
    FE->>GW: POST /commands/task_select {task_id, from: "tasks"}
    GW->>B6: cmd_task_select
    B6->>TS: check_selectable, requirements_meta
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
| 缓存达到 24 h | `stale` 派生 | 错误色提示, 详情标注 "要求可能已更新" |
| 平台返回体不符合契约 | `error`, 告警日志写入 `logs/app.log`, 不覆盖镜像 | 同步失败标识 |
| 任务平台凭据过期 (平台接入后) | `expired`, 同步与上报暂停, 镜像保留 | `登录已过期 · 使用 … 的缓存` |
| 任务在草稿期被暂停 / 取消 / 撤回 | 草稿解绑并写警告日志 | 采集页 "最近操作" 警告, 准备清单第 1 项回到未通过 |
| 任务在批次进行中被暂停 / 取消 | 批次继续, 结束后照常上报 | 采集页警告; 任务页 "回到采集" 仍可用 |
| 上报被拒 | `rejected`, 不重试 | 记录行 "平台拒收" + 重新上报 |
| B10 写降级 | 镜像确认整组缓冲, 关闭批次与报告为同一缓冲组; 发送循环只处理已落库的行, 缓冲满则关闭失败保留原批次 | 沿用采集模块 `db-degraded` 告警 |
| 夹具文件损坏 (模拟平台) | 抛 `PlatformProtocolError`, 不覆盖文件 | 同步失败标识, 日志给出文件路径 |
| 后端重启时有 `sending` 的上报 | 视为 `pending`, 先同步对账, 平台按 `report_id` 去重 | 无感 |
| 平台已接收但响应丢失 | 按 §2.2 对账恢复 | 总进度不跳动 |
| 同步 / 上报旧版本响应晚到 | 按 §2.2 拒绝旧 checkpoint 并重新对账 | 保留较新进度 |

---

## 12. 接入状态与验证

### 12.1 真实平台接入

任务与采集闭环已实现. 待办为 `HttpTaskPlatform`、任务平台身份与应用账号的映射、平台凭据管理, 以及 §13 的契约确认.

### 12.2 演示与模拟

任务来源见 §3.4. `--mock` 模拟硬件时, 新保存的模拟段会在隔离的模拟板端目录生成小型占位文件, 供体验回传、回放、质检与归档; 真机路径不生成这些文件. 显式 `RP_TASK_SOURCE=mock` 下可用 `RP_PLATFORM_MOCK_OFFLINE=1`、删除夹具任务或修改状态验证降级与同步变化.

### 12.3 测试矩阵 (`app/backend/tests/tasks/`)

| 测试文件 | 主要覆盖 |
| --- | --- |
| `test_views.py` | 状态、标记、排序、进度拆分与主按钮 |
| `test_sync.py` | checkpoint 校验与原子合并、旧版本 / 同版本冲突、撤回、草稿协调、同步间隔及离线 |
| `test_reports.py` | 报告冻结、响应丢失后去重、拒收与重试 |
| `tests/store/test_tasks.py` | 关闭批次、清理向导与报告入队的事务回滚及缓冲重放 |
| `test_local_admin.py` | 首次手动创建唯一两段任务、结算、重启恢复与历史任务隔离 |
| `test_mock_platform.py` | 夹具、幂等回执、版本、离线与文件损坏 |
| `tests/store/test_migration_tasks.py` | 历史累计、身份隔离、不补报旧批次与开发库版本兼容 |
| `tests/gateway/test_tasks_routes.py` | 端点权限、归属、错误码、快照与 delta |
| `tests/workflow/test_task_binding.py` | 要求预填与锁定、设备守卫、异步开始版本复核、草稿刷新与开始快照 |

前端组件测试位于 [web/tests/features/tasks](../../frontend/web/tests/features/tasks), 覆盖后端字段渲染、选择与跳转、搜索 / 筛选 / URL、空态和抽屉. [原型测试](../../frontend/docs/tasks/prototype/tests) 验证独立演示的模拟行为与交互.

---

## 13. 待与平台确认

| # | 问题 | 本系统当前假设 |
| :-: | --- | --- |
| 1 | 接口形态与字段 (§3.3) | 以本文契约为起点, 差异由适配器吸收; 必须提供同版本累计与报告确认语义, 仅返回累计数无法保证不重复计数 |
| 2 | 远程任务平台身份如何映射应用账号、如何鉴权及管理令牌 | 当前由适配器独立提供任务身份; 远程方案待定, 不改变已实现的应用认证契约 |
| 3 | 已暂停 / 超出目标的批次上报是否接收 | 建议接收, 仅数据错误拒收 |
| 4 | 补记修订, 质检不合格是否回报 | 本期不回报, 预留 `kind = revision` |
| 5 | 同一任务分配给多人 / 多台电脑时的超采处理 | 以平台为准, 本机不做全局锁 |
| 6 | 录制代号是否在首次上报后锁定 | 建议锁定; 本机以批次快照兜底 |
| 7 | 采集电脑凭据代发旧账号的上报 | 待定; 本期账号固定, 不涉及 |
| 8 | 批次开始时是否通知平台 | 本期不通知 |

---

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [任务页前端设计](../../frontend/docs/tasks/design.md)
