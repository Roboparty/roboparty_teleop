# 采集模块 (Capture) 后端设计

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [应用认证与会话](./auth.md) \| [采集页前端设计](../../frontend/docs/capture/design.md) \| [Part III 业务流程](../../docs/03-workflow.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

- **定位**: 采集模块后端的权威详细设计, 由 [Part V 后端功能与交付方案](../../docs/05-backend.md) 拆分并引用.
- **权威基准**: 以生产代码 `app/backend/src/rp_app/` 为准; 本文记录的接口、命令、状态字段、守卫码、超时与存储行为均以当前实现为准.
- **边界**: 本文覆盖采集页后端 (B1 接入网关, B2 状态中枢, B3 遥操服务与待机预览/PICO PC Service, B4 机器人链路与板端服务/使能控制, B5 采集就绪评估, B6 采集编排, B10 采集元数据与不可变覆盖层). 数据模块见 [data.md](./data.md); 任务与身份模块及其对 B6 / B10 的扩展见 [tasks.md](./tasks.md). 设置页诊断修复仍维护在 [Part V](../../docs/05-backend.md).

---

## 1. 架构、职责与代码落点

### 1.1 运行时装配 (`AppRuntime`)

采集模块采用单进程 `asyncio` 架构, 由 `gateway/runtime.py` 中的 `AppRuntime` 将各模块装配为统一运行时; 支持通过 `--mock` / `RP_APP_MOCK=1` 无缝切换硬件无关模拟适配器 (`MockTeleopService`, `MockRobotLinkService`, `MockPicoPcServiceManager`, `MockStandbyPreviewService`), 领域层 (B5 / B6) 与网关/中枢/存储 (B1 / B2 / B10) 保持完全一致.

```mermaid
flowchart TB
    FE["前端 SPA (采集页)<br/>只渲染 AppSnapshot, 发送命令意图"]

    subgraph GW["B1 接入网关 · gateway/"]
        B1["FastAPI + Uvicorn<br/>REST / WS / 操作端租约 / 幂等回执<br/>/preview 反代 / 姿态图 / dist 静态托管"]
    end

    subgraph HUB["B2 状态中枢 · hub/"]
        B2["StateHub<br/>单调 rev · 100 ms 合并推送<br/>256 条增量回放 · 3 s 断线租约宽限"]
    end

    subgraph DOM["领域层"]
        B5["B5 就绪评估 · readiness/<br/>7 项准备清单 · 人工确认有效期与失效"]
        B6["B6 采集编排 · workflow/<br/>批次 · 段状态机 · 节拍步骤 · 守卫与确认令牌<br/>硬件按键门禁 · 标定引导 · 结束批次向导"]
    end

    subgraph STORE["B10 存储与覆盖层 · store/"]
        DB["AppStore (SQLite WAL)<br/>11 张表 · 写失败 512 条内存缓冲"]
        OV["overlays.py<br/>不可变遥操 / FastDDS 覆盖层"]
    end

    subgraph ADP["适配层"]
        B3["B3 遥操服务 · teleop/<br/>档位 A 管道桥 · 日志解析 · 遥测<br/>待机 3D 预览 · PICO PC Service 管理"]
        B4["B4 机器人链路 · robotlink/<br/>独立 ROS 2 Humble 探针 + 自动恢复<br/>SSH 板端启停 · 白名单 Trigger · df"]
    end

    TP["rp_teleop 子进程<br/>(独立 uv 环境 · 5 进程 · Viser)"]
    SP["待机 3D 预览子进程<br/>(configs/teleop/preview.yaml)"]
    PICO["XRoboToolkit PC Service<br/>(RoboticsServiceProcess)"]
    PR["ROS 2 Humble 探针子进程<br/>(/usr/bin/python3)"]
    RB["机器人板端 (ROS 2 Jazzy)<br/>screen 会话 · Trigger · capture_recorder"]

    FE <-->|"REST / WS / /preview"| B1
    B1 --> B6
    B1 --> DB
    B2 -.->|"snapshot / delta / event"| B1
    B6 --> B5 & B3 & B4 & DB
    B3 --> OV
    B3 -.->|"事件回调"| B6
    B4 -.->|"RecordingStatusFact"| B6
    B6 -.->|"mark_dirty / publish"| B2
    B3 <-->|"stdin/stdout + 性能日志"| TP
    B3 <--> SP
    B3 <--> PICO
    B4 <-->|"JSON Lines IPC"| PR
    PR <-->|"DDS /recording/*"| RB
    B4 <-->|"SSH BatchMode / -tt"| RB
```

启动与停止顺序 (`AppRuntime.start` / `stop`):
1. **启动**: 启动 B2 推送协程 → 启动 B4 ROS 探针 → 刷新板端/本机磁盘 → 检查板端 screen 会话 → 检查 PICO PC Service (两项检查失败仅记录告警日志, 不阻塞启动) → 发布初始 `capture` 状态 → 后台启动待机 3D 预览与 PICO PC Service 5 秒轮询监控.
2. **停止**: 取消 PICO 监控与待机预览任务 (异常退出记录日志) → 等待在途命令结束 → 取消 B6 定时器 → 依次停止待机预览, 遥操子进程 (`force=True`), ROS 探针, 状态中枢, 刷盘并关闭 SQLite 连接 (`AsyncExitStack` 保证前一步抛错时后续步骤仍执行).

### 1.2 生产代码目录与模块映射

| 模块 | 文件路径 (`app/backend/src/rp_app/`) | 核心职责 |
| :-: | --- | --- |
| 配置/入口 | `config.py`, `main.py` | 环境变量与仓库基线加载 (`AppConfig`, `RobotConfig`), CLI `rp-app` 启动入口 |
| 契约/导出 | `contracts/`, `export_schemas.py` | Pydantic v2 REST/WS/视图模型契约; 导出 `openapi.json` 与 `ws-stream.schema.json` |
| B1 网关 | `gateway/runtime.py`, `app.py`, `access.py`, `commands.py`, `proxy.py`, `duplex.py` | `AppRuntime` 适配器装配与启停, FastAPI 路由与静态托管, 本机访问 ASGI 中间件与操作端依赖, 命令幂等与在途屏蔽, `/preview` HTTP/WS 反代, WS 双向泵 |
| B2 中枢 | `hub/state_hub.py` | `StateHub`: `rev` 递增, 100 ms 脏合并刷新, 256 条历史回放, 操作端租约与 3 s 断线宽限 |
| B3 遥操 | `teleop/process.py`, `service.py`, `parser.py`, `telemetry.py`, `preview.py`, `pico_service.py`, `mocks.py` | 公共子进程运行时基元, 档位 A 子进程生命周期与按键注入, 契约化日志解析, 性能日志遥测, 待机 3D 预览, PICO PC Service 探测与守护启动, 硬件无关 Mock 适配器 |
| B4 链路 | `robotlink/ssh.py`, `probe.py`, `probe_worker.py`, `board_diagnostics.py`, `board_services.py`, `control.py`, `service.py`, `mocks.py` | 共享 SSH 校验与受限子进程原语, 独立 ROS 2 Humble 探针监督与网卡自愈, 孤立录制接管停止, 板端启动诊断与 `screen` 服务启停, 白名单 `std_srvs/Trigger` 分步控制, 门面协调与 `df` 查询, 硬件无关 Mock 适配器 |
| B5 就绪 | `readiness/acks.py`, `checklist.py`, `service.py` | 人工确认 (`robotReady`, `calibrated`, `previewOk`) 的有效期, 活跃续期, 持久化与依赖失效 (`calibrated` → `previewOk`); 以 `ReadinessFacts` 为输入的 7 项准备清单纯函数评估; `ReadinessService` 门面 |
| B6 编排 | `workflow/engine.py`, `receipts.py` | `CaptureWorkflowEngine`: 批次/段/节拍步骤推导, 软硬守卫与确认令牌, 硬件门禁同步, 标定引导, 段验收, 结束批次向导, 告警去重日志; 命令结果到回执状态的判定 (`classify_outcome`) |
| B10 存储 | `store/schema.py`, `store/sqlite.py`, `store/database.py`, `store/overlays.py` | 版本化 Schema/索引迁移、SQLite WAL 连接与严格 FIFO 512 条写失败缓冲引擎、业务元数据存储与不可变 `rp_teleop`/FastDDS 配置覆盖层生成 |

### 1.3 运行参数与默认阈值 (`config.py`)

完整环境变量清单见 [Part VI §6.4](../../docs/06-engineering.md#环境变量参考). 采集后端核心默认参数如下:

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `host` / `port` / `allow_lan` | `127.0.0.1` / `8090` / `False` | 默认仅允许本机回环访问 (`127.0.0.1`, `::1`); 启用 `--allow-lan` 后允许局域网客户端访问, 写操作仍由单操作端租约控制 |
| `data_dir` | `data/production` (模拟为 `data/mock`) | 存放 `app.db`, `overlays/`, `logs/` |
| `takeover_stop_enabled` | `False` (`RP_APP_TAKEOVER_STOP=1` 开启; 模拟模式默认 `True`) | 真机是否允许网页经 B4 探针发起孤立录制接管停止 |
| `ack_ttl_s` | `1800.0` (30 分钟) | `robotReady` 人工确认默认有效期, 活跃操作期间自动续期 |
| `record_start_timeout_s` | `45.0` | 开录请求确认超时, 超时后置 `result_unknown=True` |
| `status_timeout_s` | `3.0` | ROS 探针录制状态过期阈值, 超时判为 `unknown` |
| `telemetry_stale_s` | `2.0` | 性能日志 mtime 过期阈值, 超时判为 `stale` |
| `per_seg_gb` | `0.6` | 单段预估占用空间 (GB), 用于"约可再录 N 段"估算 |
| `robot.sessions` | `inference_session`, `joy_session`, `dexhand_session`, `capture_session` | 板端服务检查与启停目标 `screen` 会话 |
| `robot.service_*_timeout_s` | start `360.0` / stop `90.0` / check `20.0` | 板端 SSH 服务启停与检查超时 |
| `pico_service_dir` | `/opt/apps/roboticsservice` (`RP_PICO_SERVICE_DIR`) | XRoboToolkit PC Service 安装目录; `RP_PICO_PC_SERVER_IP` 可指定首选局域网 IP |

---

## 2. 接入契约与状态推送 (B1 / B2)

### 2.1 访问控制与操作端租约

应用会话、账号占用和服务端踢出由 [auth.md](./auth.md) 维护。受保护查询与预览要求有效会话，采集业务写请求还要求该会话占用账号并持有操作端租约。账号占用离线宽限与下述标签页租约宽限各自独立，释放与恢复规则见 [auth.md §2](./auth.md#2-概念与状态模型)。

- **本机访问中间件 (`LocalOnlyMiddleware`)**: 纯 ASGI 中间件, 同时覆盖 HTTP 与全部 WebSocket 端点 (含 `/api/v1/stream` 与 `/preview`). 未启用 `allow_lan` 时, 非回环客户端 HTTP 请求返回 `403`, WebSocket 握手以关闭码 `1008` 拒绝.
- **单操作端租约 (`StateHub`)**:
  - 浏览器会话通过 `sessionStorage` 维护客户端标识, REST 请求携带请求头 `X-RP-Client-Id`, WebSocket 通过 `?client_id=<id>` 传入.
  - 当前无操作端时，首个建立 WS 连接或发起业务写请求且具备账号占用资格的客户端自动获得操作权。
  - 采集写接口 (`POST /api/v1/commands/{command_name}`、`POST /api/v1/tasks`) 通过 `require_operator` 依次校验有效会话、账号占用和 `is_operator(client_id)`。未占用账号返回 `403 ACCOUNT_WATCH_ONLY`，未持有租约返回 `403 NOT_OPERATOR`。`POST /api/v1/operator/claim` 缺少请求头时返回 `400 MISSING_CLIENT_ID`，错误均使用平铺的 `ErrorDetail`。
  - 操作端断开全部 WS 标签页后, 启动 **`RELEASE_GRACE_S = 3.0` 秒**宽限定时器, 避免页面刷新瞬间丢失操作权; 超时仍未重连则自动移交给其他具备账号占用资格的在线订阅者 (无则置空) 并推送 `operator` delta.
  - 已占用账号的只读标签页可调用 `POST /api/v1/operator/claim` 接管租约，持有者可调用 `POST /api/v1/operator/release` 主动释放。未占用账号的会话需先通过认证模块取得占用。

### 2.2 REST 与 WebSocket 端点一览

表中的“只读”表示无需操作端租约，应用会话门禁与白名单见 [auth.md §4](./auth.md#4-接口契约)。

| 方法与路径 | 模块 | 鉴权/约束 | 说明 |
| --- | :-: | --- | --- |
| `GET /api/v1/health` | B1 | 只读 | 返回 `{"ok": true, "mock_mode": bool, "rev": int}` |
| `GET /api/v1/state` | B2 | 只读 | 返回完整 `AppSnapshot`，包含 `rev`、`server_time_ms`、`mock_mode`、`operator`、`capture`、`tasks` 与可选 `data` |
| `WS /api/v1/stream?client_id=&since=` | B2 | 只读 | 公共状态流支持快照与续传，另按会话定向发送 `session`，详见 §2.4 与 auth.md §7 |
| `POST /api/v1/operator/claim` | B1 / B2 | 会话占用账号，需 `X-RP-Client-Id` | 抢占/认领操作端租约, 返回 `OperatorView` |
| `POST /api/v1/operator/release` | B1 / B2 | 需 `X-RP-Client-Id` | 释放操作端租约, 返回 `OperatorView` |
| `GET /api/v1/tasks` | B11 | 只读 | 兼容旧任务列表结构, 返回当前账号可选任务; 新任务页使用 `/api/v1/tasks/mine` |
| `POST /api/v1/tasks` | B11 | 仅操作端 | 兼容旧接口形状，仅显式 `RP_TASK_SOURCE=mock` 时可新增或更新夹具任务并同步镜像。 任务端点见 [tasks.md §7.1](./tasks.md#71-rest-端点) |
| `POST /api/v1/commands/{command_name}` | B1 → B6 | 仅操作端 | 采集模块统一写命令入口 (共 40 条命令, 见 [§6.5](#65-采集命令全量清单-post-apiv1commandscommand_name)) |
| `GET /api/v1/pose-assets/{filename}` | B1 | 只读 | 提供 PN-Link 标定姿态图 (`rp_teleop/docs/assets/pnlink_sop/*.webp`, 严格匹配 `^[a-z0-9_]+\.webp$`) |
| `ANY /preview`, `ANY /preview/{subpath}` | B1 | 只读 | HTTP 反向代理到当前激活的本机 Viser 预览服务 |
| `WS /preview`, `WS /preview/{subpath}` | B1 | 只读 | WebSocket 双向反向代理到当前激活的本机 Viser 预览服务 |
| `GET /{full_path:path}` | B1 | 只读 | 托管 `app/frontend/web/dist/` 静态前端 SPA (`index.html` 附 `Cache-Control: no-cache`, `/api/*` 未命中返回 404) |

### 2.3 命令幂等、在途屏蔽与确认令牌协议

- **请求体 (`CommandRequest`)**: `{command_id?, confirm_token?, who?, args}`. 未传 `command_id` 时由网关生成随机 hex.
- **幂等与在途去重 (`gateway/commands.py` · `CommandExecutor`)**:
  - 幂等键为 `(client_id, command_id)`.
  - 已完成回执缓存于 LRU `OrderedDict` (上限 512 条), 重复提交直接返回相同结果.
  - 正在执行的相同键复用同一 `asyncio.Task`, 并以 `asyncio.shield(task)` 包装: **单个 HTTP 调用方断连不会取消已发往硬件的执行任务**.
  - 收到 `ConfirmRequiredError` (HTTP `409`) 时**不写入幂等缓存**, 便于用户确认后以新/原流程重发.
- **正常回执 (`CommandReceipt`, HTTP `200`)**:
  - `{command_id, command, status: "confirmed" | "failed" | "unknown", rev, data, error}`. 当前网关生产实现的普通成功命令统一返回 `confirmed`; `accepted` 虽保留在 `CommandReceipt` 类型声明中, 但当前不作为外层命令回执赋值, 机器人控制中的“已受理”属于 `robot_control` 子步骤状态.
  - 执行结束后立即调用 `hub.publish_state_change("capture")` 推进 `rev`, 随后广播 `event: "command_receipt"`.
  - 特殊部分失败/未知回执映射 (B6 `workflow/receipts.py` · `classify_outcome`, 网关仅组装回执):
    - `wrap_up`: 停止或复原任一步失败时返回 `status="failed"`, `error.code="WRAP_UP_FAILED"`.
    - `board_services_start` / `board_services_stop`: 结果为 `failed` / `unknown` 时映射 `status` 与 `BOARD_SERVICES_FAILED` / `BOARD_SERVICES_UNKNOWN`.
    - `pico_service_start`: 启动失败映射 `PICO_SERVICE_NOT_INSTALLED` / `PICO_SERVICE_FAILED`; 若 PC Service 已就绪但自动重连 PICO 遥操失败, 映射 `TELEOP_START_FAILED`.
- **统一错误 (`ErrorDetail`, HTTP `400 / 403 / 404 / 409 / 500`)**: `{code, object, problem, next_step}` (对象 + 问题 + 下一步).
- **二次确认协议 (`ConfirmRequiredResponse`, HTTP `409`)**:
  - 返回 `{"code": "confirm_required", "confirm": {code, title, text, confirm_label, token, rev, resolve_cmd}}`.
  - 令牌为单次有效, **60 秒过期**, 绑定 `cmd` (存在 `resolve_cmd` 时绑定 `resolve_cmd`), `scope_key` 以及**领域状态指纹** (`_confirmation_fingerprint`, 覆盖当前操作相关的关键业务状态而不被高频遥测刷新误伤). 过期, 不匹配或状态已变化时返回 `409` (`INVALID_CONFIRM_TOKEN` / `EXPIRED_CONFIRM_TOKEN` / `MISMATCH_CONFIRM_TOKEN` / `STALE_CONFIRM_TOKEN`).

### 2.4 状态推送与前端视图模型 (`StateHub` & `contracts/`)

本节维护采集与租约的公共状态消息。`AppSnapshot` 另包含任务摘要与可选数据摘要，对应主题见 [tasks.md §7](./tasks.md#7-接入契约) 和 [data.md §2.3](./data.md#23-websocket-增量推送与待办联动)。按会话定向的 `session` 消息由 [auth.md §7](./auth.md#7-实时推送) 维护，独立于 `rev` 与历史回放。

- **消息类型**:
  - `snapshot`: `{type: "snapshot", rev, data: AppSnapshot}`
  - `delta`: `{type: "delta", topic: "capture", rev, data: CaptureStateView}` 或 `{type: "delta", topic: "operator", rev, data: OperatorView}`, 按 `topic` 区分 (由 `publish_state_change` 发布)
  - `event`: `{type: "event", event: "control_event" | "recording_finished" | "command_receipt" | "notice", rev, data}` (生产中网关广播 `control_event` 与 `command_receipt`)
- **合并与断线续传**:
  - 后台刷新协程每 `0.1 s` 检查脏标记并合并广播一次 `capture` delta; 关键命令完成时同步立即广播.
  - `StateHub` 保留最近 256 条历史消息; 重连携带 `since=rev` 且缺口在缓冲范围内时按序补发增量, 否则下发完整 `snapshot`.
  - 每个订阅队列上限 256, 慢消费者溢出时丢弃最旧消息以保鲜.
- **视图模型 (`CaptureStateView`)**: 前端零业务逻辑, 完全基于后端下发的字段渲染:
  - 模式与清单: `mode` (`not_ready | ready | capturing | saving | review`), `checks[]` (7 项), `pass_count`, `focus_preview`, `device`, `robot_mode`, `board_services`.
  - 批次与检查: `batch` (`BatchView`), `precheck` (`PrecheckView`), `batch_applying`, `disk_alert`.
  - 单段与验收: `beats` (`BeatsView`: 4 步状态 + `primary` / `alt` 按钮及禁用原因与设备键位提示), `seg` (`SegmentActiveView`), `marked_tags`, `rec_unknown`, `result_unknown`, `review` (`ReviewView`).
  - 采集页状态栏、预览与辅助包含 `statusbar` (`StatusbarView`), `telemetry[]` (三路 `TelemetryChannelView`), `preview` (`PreviewView`), `log[]` (最近 30 条 `ActivityLogEntryView`), `more` (`MoreMenuView`), `calib` (`CalibrationView`), `wizard` (`WizardView`), `restore_note`, `mark_enabled`, `mark_tags`, `wearers`, `last_wearer`, `shortcuts_enabled`.
- **类型同步**: `rp_app.export_schemas` 导出 `openapi.json` 与 `StreamSchemaBundle` 的 `ws-stream.schema.json`, 前端通过 `pnpm run gen:types` 生成 TypeScript 定义.

### 2.5 预览反向代理 (`gateway/proxy.py`)

- 仅允许转发到本机回环地址 (`127.0.0.1`, `localhost`, `::1`), 防止 SSRF.
- `AppRuntime.active_preview_url()` 优先级: **遥操运行中且已上报 `preview_url` → 指向实时遥操 Viser; 否则回落到待机 3D 预览 URL**. 前端通过 `/preview/?src=<run_id | standby_instance_id>` 强制 iframe 在实例切换时刷新.
- HTTP 反代剥离 hop-by-hop 头及响应侧 `content-encoding` / `content-length` (`httpx` 已解压 `.content`), WS 反代透传子协议与双向文本/二进制帧.

---

## 3. 遥操服务、待机预览与 PICO PC Service (B3)

### 3.1 遥操进程生命周期与启动装配 (`teleop/service.py`)

```mermaid
stateDiagram-v2
    [*] --> stopped
    stopped --> starting: start(device, task, publish)
    starting --> running: source/body/left/right 四个 worker 全部 ready
    starting --> failed: 启动超时 (60s) 或进程异常退出
    running --> stopping: stop()
    stopping --> stopped: Esc + SIGINT/SIGTERM/SIGKILL 退出
    running --> failed: 进程异常退出 / 控制队列溢出
    failed --> starting: 重新选择设备或重试启动
```

- **启动方式 (零改动复用 `rp_teleop`)**:
  1. 调用 `store.overlays.build_teleop_overlay()` 生成不可变配置目录 (`data/overlays/<hash>/`), 写入当前批次任务名并将性能日志目录指向 `data/logs/performance`.
  2. 探测本机可读的 `/dev/input/event*`: 匹配 `DJ-06`/`DJ06` 追加 `--dj06`, 匹配 `Xbox`/`X-Box` 追加 `--gamepad`.
  3. 以干净环境 (剔除 `VIRTUAL_ENV`, `PYTHONHOME`, `PYTHONPATH`, `UV_PROJECT_ENVIRONMENT`, `CONDA_*`, 设置 `NO_COLOR=1`, `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, `ROS_DOMAIN_ID`, `ROS_LOCALHOST_ONLY=0`, `RMW_IMPLEMENTATION`, 可选 `CAPTURE_SETUP` 与 `FASTRTPS_DEFAULT_PROFILES_FILE`) 执行:
     ```bash
     source "<teleop_dir>/scripts/ros_environment.sh"
     rp_source_ros "<teleop_dir>"
     exec uv run --locked --inexact [--extra pn --extra dexpilot | --extra gmr] \
       python -m rp_teleop --config "<overlay.config_path>" \
       --recording --hardware-gate [--publish] [--dj06] [--gamepad]
     ```
  4. **启动顺序保护**: `--publish` 仅在 B5 中 `robotReady` 人工确认有效时才带上; 子进程使用 `start_new_session=True` 与 Linux `prctl(PR_SET_PDEATHSIG, SIGTERM)`, 避免后端异常退出后残留孤儿进程.
  5. 完整输出追加落盘至 `data/logs/teleop_YYYYMMDD_HHMMSS_<device>.log`.
- **就绪与异常**:
  - 四个工作进程 (`source`, `body`, `left`, `right`) 全部打印 `[worker] name=<name> ready:` 后状态转为 `running`; 60 秒未就绪则强制终止并置 `failed`.
  - 运行中异常退出时置 `failed`, **不自动重启**; B6 随之将遥操阶段复位为 `standby`, 失效 `robotReady` 与 `previewOk` (PICO 同时失效 `calibrated`), 并立即按 B4 状态检查是否出现孤立录制.
- **退出守卫与逐级终止**:
  - `recording_active=True` 且 `force=False` 时直接抛出 `RECORDING_ACTIVE` 拒绝退出.
  - 停止时先写入 `Esc` (`\x1b`), 再按 `(5 s → SIGINT, 3 s → SIGTERM, 2 s → SIGKILL)` 对进程组逐级升级.

### 3.2 档位 A 命令注入与硬件控制门禁

- **串行与间隔**: 所有写 `stdin` 命令在 `_cmd_lock` 内串行执行, 任意两条命令之间强制间隔 `COMMAND_SPACING_S = 0.045` 秒 (> 2 个 50 Hz 控制周期), 防止落入同一控制批次.
- **序号匹配**: 后端作为 `keyboard` 源唯一写入者, 递增 `_sent_seq` 并等待 `[control] source=keyboard seq=<N>` 回执 (默认超时 3 秒).

| 命令名 (`send_command`) | 注入字节 | 说明与特判 |
| --- | :-: | --- |
| `follow` | `a` | 若返回的 `lanes` 均非 `armed`, 判为失败 `NO_FRESH_INPUT` |
| `restore` | `x` | 目标回站姿 |
| `publish_toggle` | `e` | 上层优先走幂等封装 `publish_set(enabled)` (已一致则直接返回 `confirmed`) |
| `record_start` | `b` | 日志附带 `request_id=<id>`, 由 B6 绑定当前活跃段 |
| `record_stop` | `s` | 触发遥操录制客户端停止自己发起的录制 |
| `pn_calibrate` | (`x` →) `c` | 非 `stand` 模式时先注入 `x` 等待站姿, 再注入 `c` |
| `pn_capture_start` / `pn_capture_stop` / `pn_hand_reset` | `n` / `f` / `r` | PN-Link 辅助指令 |
| `hw_lock` / `hw_unlock` | `{` / `}` | 配合 `--hardware-gate` 动态锁定/解锁采集手柄按键 (`set_hardware_controls`) |

- **硬件控制门禁 (`--hardware-gate`)**:
  - 遥操启动后硬件按键默认处于锁定态 (`hardware_controls_unlocked=False`).
  - B6 在每次状态迁移时计算门禁目标: 仅当 `teleop.status == "running"`、`batch.state == "open"`、无批次应用/向导/标定/待验收/体验完成/孤立录制/结果未知且 **7 项准备清单全部通过**时解锁, 否则立即加锁.
  - 若设备按键在未解锁窗口下仍触发了跟随 (如时序竞态), B6 记录告警并自动调度一次 `restore`.

### 3.3 日志契约与遥测 (`teleop/parser.py`, `teleop/telemetry.py`)

- **日志解析 (`TeleopLogParser`)**:
  - 去除 ANSI 转义并按标记前缀拆分粘连输出 (`[control-received]`, `[control-error]`, `[control]`, `[state]`, `[worker]`, `[pn]`, `[recording]`, `[dj06]`, `[gamepad]`, `[pico]`, `[pico-button]`).
  - 提取事实: 运行模式 (`mode`), 发布许可 (`E`), 通道 `arm` 状态与 `RECORD_START` 的 `request_id`, `HW_LOCK`/`HW_UNLOCK` 状态, 通道健康度 (`live` / `waiting/stale`), 预览地址 (`RP1 preview: http...`), 辅助设备在线态 (`connected` / `disconnected` / `none`), PN 标定倒计时/姿态/进度/成败, 以及 `[recording]` 交叉验证信息.
  - **旧版 PICO 手柄静止待机适配 (`legacy_controller_freshness`)**: 当 `[worker] name=source ready:` 含 `legacy controller freshness` 时, 若 `stand` 模式下身体流为 `live` 且左/右手此前曾 `live`, 仅因静止出现 `waiting/stale` (`publication permitted` 或 `E off`), 有效健康度映射为 `idle` ("手柄静止待机"), 不误报断流; 收到 `"device missing"` 时清零 `lane_seen_live` 并触发 `pico_disconnected`.
- **性能遥测 (`PerformanceTelemetryReader`)**:
  - 从 `data/logs/performance/{body,left,right}.log` 末尾读取最近 4096 字节中的最后一条含 `streams` 的 JSON, 提取主通道 `hz` 与 `age_ms`.
  - 未连接时返回 `state="na"`; 若文件 mtime 距今超过 `telemetry_stale_s` (2.0 s), 强制置 `state="stale"` 并用文件年龄兜底 `age_ms`.

### 3.4 待机 3D 预览 (`teleop/preview.py`)

- 后端启动后在后台拉起 `uv run --locked --inexact python -m rp_teleop --config configs/teleop/preview.yaml --host 127.0.0.1 --port <8080 或动态空闲端口>`, 使用干净环境与 `PR_SET_PDEATHSIG(SIGTERM)`, 启动超时 30 秒, 日志写入 `data/logs/standby_preview.log`.
- 使用户在未连接 PN-Link / PICO 前即可看到 3D 机器人预览; 当实时遥操运行并输出 `preview_url` 后, B1 自动无缝切至实时预览流.

### 3.5 PICO PC Service 管理 (`teleop/pico_service.py`)

- **进程探测**: 检查 `<pico_service_dir>/RoboticsServiceProcess` 是否安装, 扫描 `/proc` 排除僵尸进程 (`Z`) 识别运行中 PID, 区分 `managed_by_app` (本应用启动) 与外部已启动, 形成状态 `unknown | not_installed | stopped | starting | running | failed`.
- **头显连接 IP 推荐 (`detect_pc_server_ips`)**: 读取 `ip -4 -o addr show up` 与默认路由, 排除回环/链路本地/虚拟网卡 (`docker`, `br-`, `virbr`, `veth`, `tun`, `tap`, `Meta`, `tailscale`, `wg`), 机器人网段, `10.42.0.0/24` (PN-Link) 与 `198.18.0.0/15`, 按「显式 `RP_PICO_PC_SERVER_IP` → Wi-Fi (`wl*`) → 有线 (`en*`/`eth*`) → 路由 metric」排序展示给操作员核对头显 PC Server 地址.
- **单实例守护启动 (`ensure_running`)**: 加锁复核避免重复启动; 按 `runService.sh` 约定拼装 `LD_LIBRARY_PATH`, `QT_PLUGIN_PATH`, `QT_QML_PATH`, 独立会话启动并写入 `data/logs/pico-service_*.log`, 持续校验 0.8 秒确认未闪退.
- **周期监控**: 当所选设备为 `pico` 且服务处于 `running` 时, `AppRuntime` 每 `5.0 s` 复检一次进程存活.

---

## 4. 机器人链路、板端服务与分步使能 (B4)

### 4.1 独立 ROS 2 Humble 探针与自动恢复 (`robotlink/probe_worker.py`, `probe.py`)

- **独立进程隔离**: 通过 `bash -c` 加载 `rp_teleop/scripts/ros_environment.sh` (`rp_source_ros`) 后, 以系统 `/usr/bin/python3 -u probe_worker.py` 运行, 剔除 `VIRTUAL_ENV`/`CONDA_*`, 使主后端 `uv` 环境与系统 ROS 2 Humble 完全隔离.
- **通信与订阅**:
  - 节点订阅 `/recording/status`, QoS 为 `depth=1, RELIABLE, TRANSIENT_LOCAL`.
  - 通过 stdin/stdout JSON Lines 通信: 探针上报 `ready`, `unavailable`, `status` (完整镜像 `state, result, error, elapsed_seconds, session_id, path, request_id, missing_topics, counts_final, stamp_ns`), `takeover_result`; 主进程下发 `takeover_stop`, `shutdown`.
  - **权威性与过期**: 录制状态以 B4 探针为准; `status_timeout_s = 3.0` 秒无新消息时 `current_status()` 返回 `state="unknown"` (保留原 `session_id`, `elapsed_seconds`, `request_id` 等供前端展示与停录判断).
- **探针自愈 (`_freshness_loop` / `_maybe_recover_probe`)**:
  - 每 `0.5 s` 检查新鲜度与网卡状态: 解析生效 `fastdds_robot_link.xml` 中的 `<interfaceWhiteList><address>` 验证本机 UDP 可绑定性, 并比对 `/sys/class/net/*/carrier_changes` 快照.
  - 在非停止中, 非永久不可用 (ROS/接口缺失) 且无在途 `takeover_stop` 时, 满足以下任一条件自动在 `_probe_lock` 下重启探针 (冷却 `2.0 s`):
    1. 探针进程意外退出;
    2. 白名单 IP 从不可绑定转为可绑定, 或网卡 `carrier_changes` 发生变化 (网线插拔/网卡就绪);
    3. 板端 screen 会话为 `running` / `partial`, 但探针持续超过 `8.0 s` 无数据 (或在 `check_board_services` / `start_board_services` 之后立即触发复核重启).

### 4.2 孤立录制接管停止 (`takeover_stop`)

- **开关**: 真机模式需显式设置 `RP_APP_TAKEOVER_STOP=1` 才启用 (`takeover_supported=True`); 未开启时前端仅展示"在板端处理"指引与刷新状态按钮.
- **双重会话核验**: 在 `RobotLinkService.takeover_stop()` 与 `probe_worker.py` 发送 `/recording/stop` 前**两次核对**当前活跃 `(session_id, request_id)` 与目标完全一致, 防止误停新开始的录制.
- **超时**: 等待 `/recording/stop` 服务 `5 s`, 异步调用等待 `15 s`, 外部等待 `20 s`; 超时返回结果未知, 绝不自动重试.

### 4.3 板端服务 SSH 生命周期管理 (`robotlink/board_services.py`, `board_diagnostics.py`, `ssh.py`)

全部 SSH 操作均为固定白名单命令, 强制 `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ConnectTimeout=8`, 且由 `_op_lock` 串行保护:

- **会话检查 (`check_sessions`, 超时 20 s)**: 校验 `deploy_dir` 存在与 `screen` 命令可用后执行 `screen -ls` (仅将 `rc=1` 且含 `No Sockets found` 视为干净空会话, 其余错误保持 `unknown`), 推导 `unknown | stopped | partial | running`, 并附带可操作的 SSH 错误中文诊断 (主机指纹变更, 未登记 `known_hosts`, 免密未配等).
- **启动服务 (`start_services(ego, password)`, 超时 360 s)**:
  1. 启动前新鲜执行 `check_sessions()`, 发现**任意**目标会话存活即拒绝重复启动.
  2. 执行 `./tools/start_rp1_teleop.sh --capture` (勾选 EGO 时追加 `--ego`).
  3. **一次性 sudo 密码安全边界**: 仅当传入密码时使用 `ssh -tt` 交互 PTY; PTY 原始字节**不落盘、不回传**, 仅在内存中匹配 sudo 提示注入一次密码, 检测到密码错误立即发送 `Ctrl-C` (`\x03`); 本地日志文件 `data/logs/board-start_*.log` 仅记录固定退出状态/超时 + 白名单静态提示.
  4. 启动失败后, 仅对**非 sudo 会话** (`SAFE_DIAG_SESSIONS = {capture_session, dexhand_session, joy_session}`, 排除运行 sudo 的 `inference_session`) 拉取最近时间窗口内的 `log/teleop/<session>.log` 尾部 30 行进行自动归因 (如 `No EGO connected`, `Multiple devices connected`, `Nothing to record`) 并追加诊断块.
  5. 超时不自动重试, 返回 `status="unknown"` 并附日志路径; 成功后复核全部目标 screen 会话均在运行 (同时明确提示 `screen` 仅防重复启动, 不代表组件健康).
- **停止服务 (`stop_services(before_stop)`, 超时 90 s)**:
  1. 停止前新鲜执行 `check_sessions()`, 随后在**无 `await` 间隙**下同步执行 B6 传入的安全守卫 (`_assert_board_stop_safe`): 确认无在途板端控制、本机遥操已退出、无活跃/孤立录制, 且满足「ROS 探针确认 `idle`」或「标准 4 会话配置下 `capture_session` 已退出」.
  2. 执行 `./tools/stop_rp1_teleop.sh`, 超时返回 `unknown`, 完成后复核全部目标会话已退出.

### 4.4 机器人白名单 Trigger 分步控制 (`robotlink/control.py`)

仅允许调用以下 5 个固定动作对应的板端 `std_srvs/Trigger` 服务 (经 SSH 执行内联 `REMOTE_TRIGGER_CLIENT`, 单服务 `wait_for_service` 8 s / 调用 8 s / 外层 SSH `30 s`, 输出带 `{"rp_app_control": 1}` 标记的 JSON):

| 动作 `action` | 显示名 | 并发组 | 顺序调用的 ROS 服务 | 二次确认 | 语义与安全约束 |
| --- | --- | :-: | --- | :-: | --- |
| `enable` | 使能并回零双手 | `normal` | `/init_motors` → `/dexhand_left/reset` → `/dexhand_right/reset` | 是 | `/init_motors` 未成功时跳过左右手; 左右手成功回执记为 `accepted` ("已受理, 不代表回零已完成") |
| `reset` | 复位关节 | `normal` | `/reset_joints` | 是 | 区分于遥操复原 (`X`) |
| `start_inference` | 开始推理 | `normal` | `/start_inference` | 是 | 回执仅代表受理, 仍须现场目视确认 |
| `stop_inference` | 停止推理 | `stop` | `/stop_inference` | **否** | 独立锁通道, 递增 `_epoch` 抢占取消 `normal` 组未发送的子步骤 |
| `disable` | 电机失能 | `disable` | `/deinit_motors` | 是 | 独立锁通道, 递增 `_epoch` 抢占取消 `normal` 组未发送的子步骤; 提示先确认物理支撑 |

- **并发抢占**: `normal` 组共享 `_normal_lock` 串行; `stop` 与 `disable` 各自拥有独立锁, 触发时立即递增 `_epoch`, 使进行中的 `enable` 在下一个子步骤前自动跳过并标为 `skipped`.
- **永不自动重试**: 超时或输出不可解析时一律返回 `status="unknown"`, 交由操作员现场核实.
- **能力边界**: 后端能确认录制状态/时长/编号/结果/磁盘/screen 会话/服务受理回执; **不能确认**实机是否物理使能/在推理/站姿安全、目标是否被实机执行、或 PICO 头显内校准质量, 这些边界通过人工确认项与预览"显示的是目标"标注如实表达.

### 4.5 磁盘空间采集 (`refresh_disk`)

- 板端经 SSH 执行 `df -Pk <remote_root>` (`ConnectTimeout=5`, 超时 8 s) 解析可用 GB (失败保留最近值或 `None`); 本机经 `shutil.disk_usage` 读取 `local_recordings_dir` (不存在时回退 `repo_root`) 可用 GB.

---

## 5. 采集就绪评估 (B5 采集侧)

生产代码 `ReadinessService` (`readiness/service.py`) 评估 **7 项**准备清单, 全部通过自动得出就绪结论; 人工确认记录持久化到 SQLite `acks` 表, 重启后保留仍在有效期内的确认.

- **职责划分**: `acks.py` 的 `AckBook` 只持有仍勾选的确认, 写穿到 `acks` 表; 读取无副作用 (过期即视为未勾选, 重启加载时过滤, 无需回写). `checklist.py` 的 `evaluate_checklist(facts, checked)` 是纯函数, 输入由 B6 `workflow/queries.py` 的 `build_readiness_facts` 汇总. `ReadinessService` 仅组合两者, 对 B6 暴露 `evaluate` / `all_pass` / `is_checked` / `set_ack` / `invalidate` / `touch_activity`.
- **依赖失效**: 清除 `calibrated` 或使其由未勾选变为勾选时, 自动清除 `previewOk` (新的或失去的标定都必须重新核对预览); 调用方只需声明触发事件对应的上游确认项.
- **使能按钮可用性**: `robot` 项内网页使能按钮的 `enabled` / `reason` 由 B6 `build_robot_control_buttons` 生成, 与 `robot_control` 命令共用同一守卫规则 `guards.robot_control_block` (板端服务启停中, 链路离线, 已有 `normal` 组动作在途, 录制/待验收/未结段), 按钮与命令执行结果始终一致; `stop` / `disable` 组不受此规则约束.

```mermaid
flowchart LR
    T1["1. task 任务<br/>选择任务或体验一段"]
    T2["2. link 机器人链路与录制服务<br/>自动 · 探针在线且状态非 unknown"]
    T3["3. robot 机器人使能<br/>选择 web/board + 人工确认 robotReady"]
    T4["4. device 输入设备<br/>选择 + 三路 live/idle (+ PICO PC Service)"]
    T5["5. calib 标定<br/>PN 引导 / PICO 人工"]
    T6["6. preview 预览核对<br/>人工确认 previewOk"]
    T7["7. publish 发布许可与站姿<br/>自动 · publish=true 且站姿(或段内)"]
    T4 --> T5 --> T6
    T1 & T2 & T3 & T6 & T7 --> R(["全部通过 = ready"])
```

| 序号 | `id` | 名称 | 方式 | 通过条件 | 阻塞/前置 | 人工确认失效条件 |
| :-: | --- | --- | --- | --- | --- | --- |
| 1 | `task` | 任务 | 选择 | 当前批次已绑定 `task_id` 或选择 `trial=True` | 无批次时等待创建 | — |
| 2 | `link` | 机器人链路与录制服务 | 自动 | 板端服务未在启停中, `probe_available=True`, `rec_state ∈ {idle, recording, saving, starting}` | — | — |
| 3 | `robot` | 机器人使能 | 选择 + 确认 | `robot_mode ∈ {web, board}` 且 `robotReady` 确认有效 (默认 TTL 30 min, 活跃操作自动续期) | — | 链路重连, 遥操异常退出, 板端服务启停, 切换使能方式, `stop_inference`/`disable`, `normal` 控制失败, 结束批次 |
| 4 | `device` | 输入设备 | 选择 + 自动 | 已选 `pnlink`/`pico`, `device_state=="connected"`, 三路有效健康度均为 `live` 或 `idle`; PICO 还要求 `pico_service.state=="running"` | — | — |
| 5 | `calib` | 标定 | PN: 引导 / PICO: 人工 | `calibrated` 确认有效 | `device` 未通过且未标定时阻塞 | 更换设备, 更换穿戴者, `calib_start` 开始标定, PICO 重新校准, PICO 遥操异常退出, 结束批次 |
| 6 | `preview` | 预览核对 | 人工 | `previewOk` 确认有效 | `calib` 未通过且未核对时阻塞 | 更换设备, 更换穿戴者, 标定开始/完成/失败, 取消勾选 `calibrated`, 遥操异常退出, 结束批次 |
| 7 | `publish` | 发布许可与站姿 | 自动 | `publish==True` 且 (`teleop_phase=="standby"` 或已在段内) | — | — |

- **采集中不退回未就绪**: 一旦进入活跃段, 跟随/复原/保持中, 存在待验收段或孤立录制, 页面模式由 B6 保持在 `capturing` / `saving` / `review`, 不因某项失效而强行切回 `not_ready`.

---

## 6. 采集编排、状态机与命令清单 (B6)

### 6.1 核心实体与页面模式推导

- **实体**:
  - **批次 (`batches`)**: 无活跃批次 (`draft / open / ending`) 时自动创建 `draft` 批次 (默认名 `YYYYMMDD-上午/下午/晚上`, 按 12 点 / 18 点分段), 草稿期可改名, 换任务或切体验; `batch_start` 成功后置 `open` 并锁定任务; 体验批次 `trial=True`, 任务名 `trial_HHMMSS`, 计划段数 1, 跳过批次前检查.
  - **活跃段 (`_ActiveSegment`)**: 绑定 `seq`, `trial`, `request_id`, `run_id`, `session_id`, `origin` (`page` / `device:<source>`), `followed`, `marks[]`, 并同步持久化到 `settings["active_segment"]` 以防后端重启丢失状态.
  - **待验收段 (`_PendingReview`)**: 录制保存完成后生成, `opened` 初始为 `False` (不自动跳转验收卡, 由操作员点击 `open_review` 进入).
  - **孤立录制 (`_OrphanRecording`)**: B4 处于 `starting / recording / saving`, 但无匹配的活跃段或对应遥操 `run_id` 已不再运行.
- **页面模式推导 (`_page_mode`)**:
  1. `_review` 存在且 `opened=True` → `review`
  2. `_review` 存在且未打开 → `capturing` (留在单段流程展示"进入验收"及复原提醒)
  3. `rec_state == "saving"` 且存在活跃段或孤立录制 → `saving`
  4. 存在活跃段, 孤立录制或 `teleop_phase != "standby"` → `capturing`
  5. 否则按 7 项准备清单全部通过与否 → `ready` / `not_ready`

### 6.2 段状态机与重启恢复

```mermaid
stateDiagram-v2
    [*] --> Idle: 就绪且批次 open
    Idle --> Starting: record_start (页面或设备按键)
    Starting --> Recording: B4 状态 recording 且匹配 request_id → 绑定 session_id
    Starting --> ResultUnknown: 45s 超时 / 遥操退出 / 后端重启恢复 active_segment
    ResultUnknown --> Recording: refresh_status 确认已开始 (匹配)
    ResultUnknown --> Idle: refresh_status 确认板端 idle (新鲜时间戳)
    ResultUnknown --> Orphan: 确认请求已不属于当前遥操 run_id
    Recording --> Saving: stop_save / wrap_up / 设备停录
    Saving --> PendingReview: B4 状态 idle|error + result(saved|incomplete)
    PendingReview --> ReviewOpened: open_review
    ReviewOpened --> Idle: accept / defer / redo (体验批次自动打开结束向导)
```

- **早到保存竞态对账 (`_early_finish`)**: 若 `record_start` 下发期间 ROS 探针先收到完成结果, 暂存至 `_early_finish`, 待 `[control] action=RECORD_START request_id=...` 到达后通过 `_reconcile_start_status()` 补齐对账.
- **无归属/外部录制**: 任何不匹配当前活跃段的完成结果由 `_handle_external_recording_finished()` 记入 `segments` (`seq=0, origin="external", status="deferred"`), 写入 `external_saved` 事件, 不进入本页段验收, 引导去数据页补记.

### 6.3 单段节拍步骤推导 (`_build_beats`)

四步固定节拍: **1 跟随 → 2 开录 → 3 保存 → 4 复原**. 后端根据 `rec_state`, `teleop_phase`, `_seg`, `_review`, `_orphan` 与 `_trial_done()` 直接产出 `step`, 4 个 `BeatStepView`, `primary`, `alt`, `note`, `note_warn`, `primary_first` 以及当前设备键位提示 (`键盘` + 优先显示已连接的 `DJ06` / `Xbox` / `PICO 手柄`).

| 条件 | 主按钮 (`primary`) | 次按钮 (`alt`) | 关键说明 |
| --- | --- | --- | --- |
| 体验批次已录完且无待验收 | 结束体验 (`wizard_open`) | 非站姿时: 直接复原 | 阻止继续跟随/开录 (`TRIAL_DONE`) |
| 待验收且未打开 (`!rv.opened`), 已回站姿 | 进入验收 (`open_review`) | — | 第 4 步已完成 |
| 待验收且未打开, 仍在跟随/复原中 | **复原** (提醒色 `warn`) / 复原中… | 进入验收 (`open_review`) | `primary_first=True`, 建议先复原但不阻断验收 |
| `saving` | 跟随中: **复原** (`warn`); 复原中: 复原中…; 站姿: 保存中… | — | 不必等保存结束即可复原 |
| 存在孤立录制 (`starting`/`recording`) | 处理板端录制 (`stop_save`, `warn`) | — | 触发孤立录制弹窗 |
| `starting` 或开录确认中 | 开始中… (置灰) | 非站姿/非复原时: 直接复原 | — |
| 录制中 + 站姿且未跟随 (`!seg.followed`) | 开始跟随 (`follow`) | 停止并保存 (`stop_save`) | 提示当前录到的是站姿静止数据 |
| 录制中 + 跟随过渡中 (`_in_transition`) | 过渡中 (置灰) | — | 过渡窗口 `transition_ms + 300 ms` (mock 40 ms) |
| 录制中 + 保持 (`hold`) | 重新跟随 (`follow`) | 停止并保存 (`stop_save`) | 输入恢复后需重新跟随 |
| 录制中 + 正常执行 / 已回站姿 | 停止并保存 (`stop_save`) | — | 若 `rec_state=="unknown"`, 保留停止入口并隐藏 `alt` |
| 待录制 + 复原中 | 复原中… (置灰) | — | 复原窗口 `transition_ms` |
| 待录制 + 保持 (`hold`) | 重新跟随 (`follow`) | 直接复原 (`restore`) | — |
| 待录制 + 跟随过渡中 | 过渡中 (置灰) | — | 过渡期内硬限制 `RECORD_IN_TRANSITION` |
| 待录制 + 跟随且过渡结束 | 开始录制 (`record_start`) | 直接复原 (`restore`) | 第 2 步就绪 |
| 待录制 + 站姿 | 开始跟随 (`follow`) | — | 第 1 步就绪 |

### 6.4 守卫规则: 硬限制与二次确认

**核心硬限制守卫码 (`_check_hard_guard` / `_board_stop_safety_guard` / `robot_control`)**:

| 守卫码 | 典型触发场景 |
| --- | --- |
| `BUSY` | 同命令在途, 板端服务/控制/PC Service/批次应用/退出遥操进行中, 存在未确认开录请求 |
| `NOT_READY` | 准备清单 7 项未全部通过时发起 `follow` 或 `record_start` |
| `BATCH_NOT_OPEN` / `BATCH_LOCKED` / `BATCH_ALREADY_OPEN` / `NO_TASK` | 批次未开, 已锁定换任务, 重复开批次或未选任务 |
| `TRIAL_DONE` | 体验批次已有一段非外部录制后再次 `follow` 或 `record_start` |
| `PENDING_ACCEPT` | 上一段未验收时 `follow`, `record_start`, `calib_open`, `recalibrate`, `change_wearer` |
| `RECORD_UNKNOWN` | 录制状态为 `unknown` 时 `follow`, `record_start`, `orphan_stop`, 或停止板端服务时无法确认板端空闲 |
| `RESULT_UNKNOWN` | 开录 45 秒超时结果未知时禁止 `record_start` 与 `follow` (仅允许 `refresh_status`) |
| `RECORDING_ACTIVE` | 录制/保存期间禁止 `select_device`, 标定/换人, 退出遥操, 启停板端服务, 正常组板端控制 |
| `RECORD_IN_TRANSITION` / `IN_TRANSITION` | 跟随过渡中禁止 `record_start`; 复原过渡中禁止 `follow` / `record_start` |
| `NO_FRESH_INPUT` | 遥操未运行或某路输入超时时禁止 `follow` |
| `ALREADY_FOLLOWING` / `ALREADY_STANDBY` / `NOT_STANDBY` / `NOT_RECORDING` | 动作与当前运行态冲突 |
| `ORPHAN_RECORDING` / `NO_ORPHAN` / `TAKEOVER_UNSUPPORTED` | 存在孤立录制阻断 `follow`/`wrap_up`/`change_wearer`, 或不可接管 |
| `TELEOP_RUNNING` / `SESSIONS_EXIST` / `ALREADY_RUNNING` / `ALREADY_STOPPED` / `BOARD_UNKNOWN` / `ROBOT_OFFLINE` | 板端服务启停与板端控制前置守卫 |
| `WIZARD_OPEN` / `NO_WIZARD` / `WIZARD_STEP_LOCKED` | 结束批次向导步骤顺序强约束 |

**二次确认弹窗 (`409 confirm_required`)**:

| `confirm.code` | 触发命令 | `resolve_cmd` | 说明 |
| --- | --- | --- | --- |
| `RECORD_BEFORE_FOLLOW` | `record_start` | 无 (同命令带 token 重发) | 软限制: 尚未跟随先开录, 提示录到站姿静止数据 |
| `PUBLISH_OFF` | `follow` | 无 | 软限制: 发布许可已关闭, 目标不会发给机器人 |
| `ORPHAN_RECORDING` | `record_start`, `select_device`, `batch_start` (需重启或换人时), `stop_save`, `orphan_stop` | `orphan_stop` (可接管) 或 `orphan_refresh` (不可接管) | 引导先停止并保存或板端处理后刷新, 完成后再由操作员重试原操作 |
| `BOARD_SERVICES_STOP` | `board_services_stop` | 无 | 确认物理支撑并失能, 说明软件操作不等于急停 |
| `ROBOT_ENABLE` / `ROBOT_RESET` / `ROBOT_START_INFERENCE` / `ROBOT_DISABLE` | `robot_control` | 无 | `stop_inference` 免确认, 其余 4 项均需二次确认 |

### 6.5 采集命令全量清单 (`POST /api/v1/commands/{command_name}`)

| 分组 | 命令名 | 参数 (`args`) | 核心行为 |
| --- | --- | --- | --- |
| **板端服务** | `board_services_check` | — | SSH 检查 4 个 screen 会话 + 刷新磁盘 |
| | `board_services_start` | `{ego?: bool, password?: str, require_password?: bool}` | 失效 `robotReady`, SSH 启动板端服务, 成功后刷新磁盘 |
| | `board_services_stop` | — (需确认) | 失效 `robotReady`, 同步安全守卫后停止板端服务; 若向导已退出遥操则自动勾选 `board_closed` |
| **板端使能** | `select_robot_mode` | `{mode: "web" \| "board"}` | 持久化 `robot_mode`, 变更时失效 `robotReady` |
| | `robot_control` | `{action: "enable" \| "reset" \| "start_inference" \| "stop_inference" \| "disable"}` | 经 B4 调用白名单 Trigger; 停推理/失能立即失效 `robotReady`; `normal` 失败亦失效 `robotReady` |
| **人工确认** | `set_check` | `{field: "robotReady" \| "calibrated" \| "previewOk", value: bool}` | 持久化确认项; 取消 `calibrated` 连带失效 `previewOk` |
| **输入设备** | `pico_service_check` | — | 探测 `RoboticsServiceProcess` 与推荐 IP |
| | `pico_service_start` | — | 守护启动 PC Service; 若当前已选 `pico` 且遥操未运行且满足守卫, 自动重连 PICO 遥操 |
| | `select_device` | `{device: "pnlink" \| "pico"}` | 切换设备失效 `calibrated` + `previewOk`; 选 `pico` 先确保 PC Service 运行, 再启动 B3 遥操并记录 `RUN` |
| **单段控制** | `publish_toggle` | `{enabled?: bool}` | 有 `enabled` 按目标态幂等设置, 否则取反 |
| | `follow` | — (发布关需确认) | 发送 `A`, 进入跟随及过渡计时 |
| | `restore` | — | 发送 `X`, 进入复原过渡, 计时结束回 `standby` |
| | `record_start` | — (违序/孤立需确认) | 创建并持久化 `_ActiveSegment`, 启动 45 s 超时器, 发送 `B` |
| | `stop_save` | — (孤立需确认) | 发送 `S` 停止当前遥操发起的录制 |
| | `wrap_up` | — | 组合命令: `stop_save` 后立即 `restore` (若非站姿/复原中), 各自独立报障 |
| | `mark` | `{tag: str, off?: bool, note?: str}` | 录制中按近似秒数 (`_current_elapsed_s`) 增删异常标签 |
| | `refresh_status` | — (放弃已开录段需确认) | 刷新 B4 录制状态; 若 `result_unknown` 且板端返回新鲜 `idle` 且未报告本段: 未确认开录的段直接清理; 已开录 (`was_recording` 或已有 `session_id`) 的段需确认 `SEGMENT_RESULT_LOST` 后放弃, 写 `segment_events(kind="result_lost")` |
| **标定与换人** | `calib_open` / `recalibrate` | — | PICO 仅失效确认并提示头显校准; PN-Link 打开 5 阶段引导并先自动 `restore` |
| | `calib_ready` | `{value: bool}` | 勾选第 ① 步传感器就位确认 |
| | `calib_start` | — | 失效旧 `calibrated` + `previewOk`, 注入 `pn_calibrate` (`C`) |
| | `calib_retry` / `calib_close` | — | 重置至第 ① 步 / 关闭引导 (进行中关闭记录作废日志) |
| | `change_wearer` | `{wearer: str}` | 更新穿戴者列表与当前批次穿戴者, 失效 `calibrated` + `previewOk` |
| **批次管理** | `batch_rename` | `{name: str}` | 修改批次名 (最多 40 字符) |
| | `task_select` | `{taskId \| task_id: str, from?: "tasks"}` | 草稿批次绑定当前账号可选任务, 预填任务要求与默认计划段数, 开始前重新校验任务状态、归属、剩余量及输入设备要求, 见 [tasks.md §8.1](./tasks.md#81-命令与视图) |
| | `trial_select` / `trial_cancel` | — | 切换/取消体验一段 (`trial_HHMMSS`, 计划 1 段) |
| | `batch_start` | `{target?, meta?, wearer?}` | 校验计划段数与单段上限, 刷新磁盘; 若任务名与遥操生效值不同则重启遥操应用覆盖层, 成功后置 `open` (失败保持 `draft`); 穿戴者变更时连带触发 `change_wearer` |
| **段验收** | `open_review` | — | 将 `_review.opened` 置为 `True`, 页面切入 `review` 模式 |
| | `accept` / `defer` / `redo` | `{completion?, tags?, note?}` | `accept` 必选 `成功/失败/中断`; 更新段状态, 同步保留标签的 `marks`, 追加 `acceptances` 修订与 `segment_events`; 体验批次验收后自动打开结束向导 |
| **结束向导** | `wizard_open` | — | 打开并持久化 5 步结束批次向导 |
| | `wizard_set` | `{field: "robotSupported" \| "boardClosed" (及下划线别名), value: bool}` | 按步骤顺序强制写入第 2 步 / 第 4 步确认 |
| | `exit_teleop` | — | 第 3 步: 校验步骤 1/2 及无录制后调用 `teleop.stop()`, 持久化 `exited=True` |
| | `wizard_close` | — | 若已完成 `exited`, 关闭批次 (`closed`), 失效 `robotReady`/`calibrated`/`previewOk`, 清空设备并立即新建下一个 `draft` 批次 |
| **孤立处理与日志** | `orphan_stop` | — (需确认) | 调用 `robot.takeover_stop`, 写入 `takeover` 段事件 |
| | `orphan_refresh` | — | 刷新 B4 状态, 若板端已回 `idle`/`error` 则清除孤立标记 |
| | `note` | `{text: str, level?: "info" \| "ok" \| "warn" \| "error"}` | 由前端写入操作日志 (如只读提示, 快捷键拒绝原因) |

### 6.6 磁盘告警与去重活动日志

- **磁盘告警 (`_evaluate_disk_low`)**: 在进入就绪, `batch_start` 以及每段保存完成后 (含体验批次) 触发. 以 `min(board_gb, local_gb)` (板端不可读时取 `local_gb`) 除以 `per_seg_gb = 0.6` 估算 `segs`; 当 `segs < 3` 或 `remaining > 0 且 segs < remaining` 时置 `_disk_low=True`, 输出 `disk_alert` 横幅并写入告警日志.
- **去重告警 (`_sync_alerts`)**: 对 `orphan-*`, `rec-unknown`, `input-<ch>`, `publish-off`, `dj06-lost`, `disk-low`, `db-degraded` 维护活跃集合, 持续期间只写入一次; 活动日志 `_log` 最多保留最新 30 条.

---

## 7. 采集元数据持久化与不可变覆盖层 (B10 采集侧)

### 7.1 SQLite (WAL) 存储模型 (`store/database.py`)

`AppStore` (`store/database.py`) 组合 `SQLiteEngine` (`store/sqlite.py`) 与版本化迁移 (`store/schema.py`), 使用本机单文件 SQLite (`<data_dir>/app.db`), 开启 `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`, `busy_timeout=5000`. 当前迁移版本为 v6; 下图展示 B10 的基础采集表结构, 后续任务、身份与数据扩展见对应模块文档:

```mermaid
erDiagram
    TASKS ||--o{ BATCHES : "binds (non-trial)"
    BATCHES ||--o{ SEGMENTS : contains
    BATCHES ||--o| WIZARD_STATE : tracks
    RUNS ||--o{ SEGMENTS : "produced during"
    SEGMENTS ||--o{ ACCEPTANCES : "revisions (append-only)"
    SEGMENTS ||--o{ MARKS : flags
    SEGMENTS ||--o{ SEGMENT_EVENTS : timeline

    TASKS {
        text id PK
        text name
        int target
        int base_done
        int active
        text created_at
    }
    BATCHES {
        text id PK
        text name
        text task_id
        text task_name
        int trial
        text device
        int target_count
        text wearer
        text meta_json
        text state
        text started_at
        text ended_at
    }
    RUNS {
        text run_id PK
        text device
        text config_hash
        text args_json
        text started_at
        text ended_at
    }
    SEGMENTS {
        text session_id PK
        text request_id
        text batch_id FK
        text run_id
        int seq
        int trial
        text origin
        text result
        int counts_final
        text missing_topics_json
        real duration_s
        text status
        text created_at
    }
    ACCEPTANCES {
        int id PK
        text session_id FK
        int revision
        text outcome
        text wearer
        text tags_json
        text notes
        text created_at
    }
    MARKS {
        int id PK
        text session_id FK
        text tag
        text note
        real elapsed_s
        text wall_time
    }
    SEGMENT_EVENTS {
        int id PK
        text session_id
        text kind
        text detail_json
        text created_at
    }
    ACKS {
        text item PK
        text batch_id
        int checked
        text valid_until
        text updated_at
    }
    SETTINGS {
        text key PK
        text value_json
        text updated_at
    }
    WIZARD_STATE {
        text batch_id PK
        int robot_supported
        int exited
        int board_closed
        text updated_at
    }
```

- **B10 基础表清单 (11 张)**: 上述 10 张业务表 + `schema_migrations(version, applied_at)`. 任务与身份扩展后的完整迁移见 [tasks.md §9](./tasks.md#9-存储-migration-v6-storeschemapy).
- **演示任务种子**: 仅在 `--mock` 模式且 `tasks` 表为空时写入 3 条演示任务 (`pick_cup`, `fold_towel`, `pour_water`); 真机模式不自动注入假任务.
- **任务累计进度**: 平台任务按平台已结算段数加本机尚未确认的有效报告段数计算; 批次条再叠加当前批次进度并封顶于任务目标. 本地任务沿用旧公式. 具体口径与 Migration v6 见 [tasks.md §2.2](./tasks.md#22-进度口径) 与 [§9](./tasks.md#9-存储-migration-v6-storeschemapy).
- **写失败降级缓冲**: 遇到 `sqlite3.Error` 不抛出中断录制, 而是回滚事务、置 `write_degraded=True` 并将原子语句组按严格 FIFO 写入最多 512 组的内存缓冲; 缓冲未清空前新写入排入队尾, 在下次写入或优雅停机时自动 `flush_buffered_writes()`. 缓冲满时保留已有队列并拒绝新写入, 累计记录溢出组数, 经 `_sync_alerts` 明确提示可能丢失记录, 不静默淘汰旧写入.

### 7.2 不可变运行覆盖层 (`store/overlays.py`)

`rp_teleop` 仓库配置文件始终保持只读, 所有覆盖层文件通过同目录临时文件 + `os.replace` 原子落盘:
- **遥操覆盖层 (`build_teleop_overlay`)**:
  1. 校验任务名符合 `^[A-Za-z0-9_-]{1,64}$`.
  2. 读取基线 `configs/teleop/{pnlink,pico}.yaml`, 将顶层相对路径键 (`robot`, `hands`, `body`, `controller`, `dexpilot`, `dj06`, `gamepad`) 与 `pn.provider.path` 全部改写为仓库内绝对路径; 按需覆盖 `pn_overrides` (`server_ip`, `server_port`, `local_ip`).
  3. 强制 `logging.performance = true`, `logging.performance_dir = <data_dir>/logs/performance`, 将当前任务名写入独立 `recording.yaml`.
  4. 计算内容 SHA-256 前 16 位作为 `config_hash`, 原子写入不可变目录 `<data_dir>/overlays/<hash>/{recording.yaml, <device>.yaml, manifest.json}` 并记录至 `runs.config_hash`.
- **FastDDS 覆盖层 (`build_dds_overlay`)**: 校验 IPv4 地址合法性, 复制 `configs/ros/fastdds_robot_link.xml` 并替换全部 `<address>` 节点, 按渲染后的 XML 内容 SHA-256 前 12 位原子写入 `<data_dir>/overlays/dds_<12位哈希>/fastdds_robot_link.xml`.

---

## 8. 关键时序、异常降级与测试覆盖

### 8.1 关键场景时序

#### 场景 A: 准备清单到开始批次 (含板端启停与启动顺序保护)

```mermaid
sequenceDiagram
    participant FE as 前端
    participant GW as B1 网关
    participant WF as B6 编排
    participant RD as B5 就绪
    participant RL as B4 链路
    participant TS as B3 遥操
    FE->>GW: POST commands/task_select
    GW->>WF: 草稿批次绑定任务 (第 1 项通过)
    FE->>GW: POST commands/board_services_start (ego, 一次性 sudo 密码)
    WF->>RL: SSH -tt 启动板端 4 个 screen 会话
    RL-->>WF: ROS 探针读到 /recording/status = idle (第 2 项通过)
    FE->>GW: POST commands/select_robot_mode (web/board) + robot_control + set_check(robotReady)
    WF->>RD: 持久化 robotReady (30 min TTL, 第 3 项通过)
    FE->>GW: POST commands/select_device (pnlink / pico)
    Note over WF,TS: 若为 pico 先确保 XRoboToolkit PC Service 运行
    WF->>TS: 生成覆盖层并启动 rp_teleop (--recording --hardware-gate --publish)
    TS-->>WF: 4 workers ready + 三路 live/idle (第 4 项通过)
    FE->>GW: calib_open → calib_ready → calib_start (或 PICO set_check calibrated)
    TS-->>WF: calibration complete (第 5 项通过)
    FE->>GW: POST commands/set_check(previewOk=true)
    RD-->>WF: 7 项全部通过 → ready (自动检查磁盘)
    FE->>GW: POST commands/batch_start (计划段数, meta, wearer)
    Note over WF,TS: 若任务名与遥操生效值不同, 先重启遥操应用新覆盖层
    WF->>TS: 解锁硬件按键门禁 (hw_unlock)
    WF-->>FE: 批次置为 open, 可开始跟随
```

#### 场景 B: 单段采集与设备按键协同

```mermaid
sequenceDiagram
    participant FE as 前端
    participant WF as B6 编排
    participant TS as B3 遥操
    participant RL as B4 探针
    Note over TS: 穿戴者按 DJ06/Xbox/PICO 跟随键 (硬件门禁已解锁)
    TS-->>WF: teleop_control (source=dj06, action=A, mode=follow)
    WF-->>FE: 推进至步骤 2, 启动 transition_ms+300ms 过渡窗口
    FE->>WF: POST commands/record_start (过渡结束后)
    WF->>TS: 写入按键 b
    TS-->>WF: control action=RECORD_START request_id=...
    RL-->>WF: /recording/status = recording + session_id (绑定活跃段)
    WF-->>FE: 步骤 3 (执行任务中), 开放 mark / stop_save / wrap_up
    FE->>WF: POST commands/stop_save (或 wrap_up 一键收尾)
    WF->>TS: 写入按键 s (wrap_up 紧接 x)
    RL-->>WF: saving → idle + saved/incomplete + counts_final + missing_topics
    WF->>WF: 写入 segments/marks/segment_events, 生成 _PendingReview, 异步查磁盘
    WF-->>FE: 留在单段流程显示「进入验收」(若仍在跟随优先提醒「复原」)
    FE->>WF: open_review → accept / defer / redo
```

### 8.2 异常与降级策略

| 故障场景 | 影响域 | 生产代码降级行为 | 前端表现 |
| --- | --- | --- | --- |
| 遥操进程崩溃 / 队列溢出 | B3 → `failed` | **不自动重启**; 复位 `standby`, 失效 `robotReady`/`previewOk` (PICO 含 `calibrated`); 立即按 B4 状态判定是否存在孤立录制 | 输入状态"连接断开"; 若板端仍在录制则触发孤立录制提示 |
| 后端进程重启 | 全部重建 | B10 恢复活跃批次, `wizard_state`, 有效 `acks` 与 `settings["active_segment"]` (有未完结段则置 `result_unknown=True` 禁止重复开录); 原遥操进程因 `PR_SET_PDEATHSIG` 随父进程退出, 若板端仍在录制则自动识别为孤立录制 | 展示"结果未知"或"板端已有进行中的录制", 引导刷新或接管处理; 板端已空闲且不再报告该段 (录制进程重启) 时, 刷新状态并确认放弃本段即可恢复 |
| ROS 探针退出 / 网卡插拔 / 建链延迟 | B4 探针 | 3 s 无消息转 `unknown`; `_freshness_loop` 按网卡 `carrier_changes`, 白名单 IP 可绑定性与 8 s 静默自动重启探针恢复 | 链路未通过或录制计时变灰 ("板端可能仍在录制"), 恢复后自动复通并失效 `robotReady` |
| 录制中状态变为 `unknown` | B4 / B6 | 保留 `was_recording` 与停止入口; 禁止退出遥操与停止板端服务; 不提示"录制已停止" | 计时变灰, 保留"停止并保存", 告警日志提示检查网线 |
| 开录 45 s 无结果 | B6 | 置 `result_unknown=True`, 硬限制禁止再次 `record_start` / `follow`, 仅允许 `refresh_status` | 状态栏"结果未知", 提示刷新状态 |
| 输入单路中断 | B3 / B6 | 跟随中转 `hold` 记录故障通道, **不自动停录**, 不退回 `not_ready` | 状态栏"输入中断, 保持", 告警日志指明通道与下一步 |
| DJ06 断连 | B3 / B6 | 记录 `dj06-lost` 去重告警, 页面与键盘控制照常 | 告警提示先停录再重连并重启遥操 |
| PICO PC Service 未装/未启/退出 | B3 / B5 | 5 s 监控感知退出; 准备项 4 不通过; 提供手动检测/启动并支持自动重连 PICO 遥操 | 清单项展示 PC Service 状态, 推荐 IP 与启动按钮 |
| 一键收尾部分失败 | B6 / B1 | 停录与复原相互独立执行, 任一步失败均完成另一步并汇总报错 (`WRAP_UP_FAILED`) | 回执 `status="failed"`, 日志列出失败子步骤 |
| 板端 SSH 服务/Trigger 超时 | B4 | 绝不自动重试, 返回 `status="unknown"` 并附日志路径 | 日志告警并引导点击重新检查或现场核实 |
| SQLite 写入失败 | B10 | **不阻塞录制**; 失败 SQL 进 512 条内存缓冲并标 `write_degraded=True`, 后续自动重试刷盘 | 活动日志写入 `db-degraded` 告警 |

### 8.3 生产测试覆盖 (`app/backend/tests/`)

测试目录按 `src/rp_app` 的包结构组织; 共享夹具在 `conftest.py`, 测试替身与构造器在 `support/` (离线 `RobotLinkService`, 脚本化板端 SSH, 假探针脚本, HTTP 命令客户端, SQLite 写故障注入). 测试不访问真实网络与硬件.

| 测试目录 / 文件 | 覆盖范围 |
| --- | --- |
| `teleop/test_parser.py`, `teleop/test_telemetry.py` | 档位 A 日志解析契约 (`[control]`, `[state]`, `[worker]`, `[pn]`, `[recording]`, `[dj06]`, `[gamepad]`, 粘连行, legacy PICO 空闲, 遥测读取) |
| `teleop/test_service.py`, `teleop/test_preview.py` | 假遥操子进程端到端集成 (启动 ready, 按键注入与 `seq` 确认, `NO_FRESH_INPUT`, 退出升级, 取消等待清理), 待机 3D 预览生命周期与回退 |
| `teleop/test_pico_service.py` | `RoboticsServiceProcess` `/proc` 探测, 局域网 IP 排序, 守护启动与崩溃识别 |
| `robotlink/test_probe.py` | B4 ROS 探针自动恢复 (网卡上线/抖动, 板端已启动但探针静默重启, stderr 排空, 并发锁保护, 接管停止快速失败) |
| `robotlink/test_board_services.py`, `robotlink/test_board_diagnostics.py` | SSH 板端 `screen` 检查, 重复启动拒绝, 一次性 sudo PTY 防泄露, 非 sudo 日志诊断 |
| `robotlink/test_control.py` | 白名单 SSH Trigger 协议解析, `normal` 串行与 `stop`/`disable` `_epoch` 抢占, 超时不重试 |
| `store/` | SQLite WAL 迁移/持久化/写失败缓冲队列, 不可变遥操与 FastDDS 覆盖层生成 |
| `readiness/test_acks.py` | 人工确认项过期, 标定变更连带作废预览确认, 续期 |
| `workflow/` | 录制归属与开录超时, 重启恢复, 一键收尾, 输入设备与硬件按键门控, 验收与向导, 板端服务停止同步安全守卫, 选择 PICO 自动拉起与重连, 孤立录制拦截 |
| `gateway/` | REST/WS 契约, 操作端租约与 3 s 宽限, 命令幂等与在途屏蔽, 7 项就绪, 软硬守卫与确认令牌指纹, 仅本机访问守卫, 预览代理, schema 导出, 单段/体验/孤立录制/向导全流程 |
| `test_config.py` | 数据目录与环境变量覆盖 |

---

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [采集页前端设计](../../frontend/docs/capture/design.md)
