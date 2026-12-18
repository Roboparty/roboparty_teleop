# 登录与会话 (Auth) 后端设计

当前使用本地内置管理员，无需远程账号服务。管理员体验任务见 [任务模块](./tasks.md#34-本地管理员与模拟平台)。

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [登录前端设计](../../frontend/docs/auth/design.md) \| [采集模块后端设计](./capture.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

本文说明已实现的账号认证、登录会话、账号占用和服务端踢出。界面与交互见 [前端设计](../../frontend/docs/auth/design.md)，演示入口及其模拟边界见 [原型演示](../../frontend/docs/auth/design.md#12-原型演示)。

---

## 1. 范围与原则

| 做 | 不做 (本期) |
| --- | --- |
| `POST /api/v1/auth/login` 校验账号密码, 签发默认 12 小时的固定期限会话 (HttpOnly Cookie) | 账号增删改, 改密, 找回密码 (归账号管理平台) |
| 除白名单外的 REST, WebSocket, 预览反代都要求有效会话 | 角色与细粒度权限 (本期只有管理员) |
| 同一账号同一时刻只有一个会话可以操作 (**账号占用**), 其余同账号会话只读 | 登录失败锁定, 验证码 |
| 离线宽限默认 **5 分钟 (300 s)**, 可配置; 支持**服务端主动踢出**会话并立即释放占用 | 网页端管理其他用户会话 |
| 账号占用与已有**操作端租约**叠加, 操作权 = 占用账号 + 持有租约 | 把账号写入批次 / 录制段元数据 |
| 通过 `AccountProvider` 隔离账号认证来源 | HTTPS 终止 (本机访问为主, 见第 12 节) |

原则沿用 [Part V 5.1](../../docs/05-backend.md):

- 会话模式、占用者、空闲状态、释放原因与宽限由后端判定，前端负责呈现和交互。
- **一个事实只有一个写入者**: 会话与占用只由 `auth/` 写; 操作端租约仍只由 `StateHub` 写, `auth/` 通过资格回调约束它.
- **如实表达边界**: 会话到期, 退出, 断线或被服务端踢出只影响网页, **不**停止遥操, 录制和板端服务.

## 2. 概念与状态模型

| 概念 | 粒度 | 持有者 | 生命周期 | 存储 |
| --- | --- | --- | --- | --- |
| **登录会话** (`AuthSession`) | 一个浏览器 (Cookie) | 账号 | 登录 → 退出 / 到期 (默认 12 小时，不滑动，录制不延后) / 被服务端踢出 | SQLite `auth_sessions` |
| **账号占用** (`Seat`) | 一个账号 | 该账号的一个会话 | 登录或「在此处操作」获得 → 退出 / 到期 / 被服务端踢出 / 离线超过 5 分钟 (默认 300 s, 可配置) 释放 | SQLite `auth_seats` + 内存定时器 |
| **操作端租约** (已有) | 整个系统 | 一个标签页 (`client_id`) | 见 [capture.md 2.1](./capture.md#21-访问控制与操作端租约) | 内存 (`StateHub`) |

一个请求能否执行写操作:

```
有效会话  ∧  该会话占用其账号  ∧  StateHub.is_operator(client_id)
```

### 2.1 会话的模式

会话本身不存模式, 模式由占用关系**派生**:

| `mode` | 条件 | 前端表现 |
| --- | --- | --- |
| `active` | 本会话是其账号的有效占用者 | 可操作 (仍需持有操作端租约, 同一浏览器标签页之间沿用「接管操作」) |
| `watch` | 账号被另一个会话有效占用, 或账号空闲但本会话不是最后的占用者 | 只读观看, 「在此处操作」在 `account_free` 时可用 |

### 2.2 账号占用状态机

```mermaid
stateDiagram-v2
    [*] --> Free
    Free --> Held: 登录 (账号空闲)<br/>或 POST /auth/occupy<br/>或最后的占用者重连
    Held --> Held: 刷新 / 断线后宽限内重连
    Held --> Grace: 占用会话的全部实时连接断开
    Grace --> Held: 宽限内重连
    Grace --> Free: 宽限 (默认 300 s) 到期 (记住 last_holder)
    Held --> Free: 退出登录 / 会话到期 / 服务端踢出 (清除 last_holder)
    Grace --> Free: 会话到期 / 服务端踢出 (清除 last_holder)
    Free --> Held: 另一会话 occupy (覆盖 last_holder)
```

- **有效占用者**: `auth_seats.session_id` 指向的会话未退出, 未被踢出, 未到期, 且在线或仍在宽限内.
- **在线**: 该会话至少有一条 `WS /api/v1/stream` 连接. 只发 REST 请求不算在线 (正式前端始终保持实时连接).
- **自动恢复**: 宽限到期后账号变为空闲但记住 `last_holder`. 若 `last_holder` 在别人占用前重连, 自动恢复占用 (前端设计 6.3); 其他会话必须显式调用 `occupy`, 账号释放时不会自动把只读会话切为可操作.
- 被踢会话立即撤销，重连须重新登录。若目标是当前或最后占用者，同时释放其占用并清除 `last_holder`，阻止自动恢复。

## 3. 模块与代码落点

`rp_app/auth/` 属于接入层 B1，依赖平台层存储 B10。下表路径相对 `app/backend/src/rp_app/`。

| 文件 | 职责 |
| --- | --- |
| `auth/provider.py` | `AccountProvider` 协议与 `BuiltinAccountProvider` (本期唯一实现, 内置 `admin`) |
| `auth/sessions.py` | 令牌生成与哈希, 会话签发, 查询, 撤销 (区分 `logout` / `kicked`), 到期定时器 |
| `auth/seats.py` | `AccountSeats`: 每账号的占用者, `last_holder`, `release_reason`, 在线连接计数, 宽限定时器 (默认 300 s) |
| `auth/service.py` | `AuthService`: 组合上面三者, 对外提供 `login` / `logout` / `resolve` / `occupy` / `attach` / `detach` / `view` / `list_sessions` / `kick_session` / `kick_account` |
| `contracts/auth.py` | `LoginRequest`, `SessionView`, `PlaceView`, `SessionMessage`, `AdminSessionItem`, `KickRequest`, `KickResponse` |
| `store/schema.py` | 会话和占用表的定义及迁移，见第 8 节 |
| `store/sqlite.py` / `store/database.py` | 会话与占用的读写方法 (SQL 只出现在存储层) |
| `gateway/access.py` | 会话依赖、操作端校验和本机管理鉴权 |
| `gateway/cookies.py` | 数据库专属 Cookie 的签发、清理与旧 Cookie 兼容 |
| `gateway/app.py` | 认证与管理路由装配，REST、实时流和预览的会话校验 |
| `gateway/runtime.py` | `AppRuntime` 装配 `AuthService`, 签发本机管理令牌文件, 把资格回调交给 `StateHub` |
| `hub/state_hub.py` | 租约自动分配与 `claim_operator` 只考虑**有资格**的客户端; 支持按会话定向推送与定向关闭 |
| `main.py` | CLI 入口: 无子命令时启动后端 (原有行为不变); `auth` 子命令交给 `auth_cli.py` |
| `auth_cli.py` | `rp-app auth sessions` / `rp-app auth kick`: 读取 `<data_dir>/admin.token`, 经本机管理通道调用**运行中的**后端 (不直接读写数据库, 保证踢出的实时效果), 渲染表格与错误 |
| `config.py` | 认证配置，见第 9 节 |

### 3.1 账号提供方

定义见 [auth/provider.py](../src/rp_app/auth/provider.py)。`AccountProvider.authenticate` 校验账号密码，成功返回 `Account`，凭据错误返回 `None`，来源不可用时抛出 `AccountProviderUnavailable`。

当前唯一实现 `BuiltinAccountProvider` 只接受 `admin`。账号去首尾空格后区分大小写，密码保留原文，默认 `admin`，通过 `RP_APP_ADMIN_PASSWORD` 覆盖。账号名与密码均使用 `hmac.compare_digest` 比较。外部平台边界见第 11 节。

## 4. 接口契约

### 4.1 会话凭据

| 项 | 规则 |
| --- | --- |
| 令牌 | `secrets.token_urlsafe(32)`，通过 `Set-Cookie` 交给浏览器，库中只存 `sha256(token)`。兼容迁移时可重写同一令牌的 Cookie |
| Cookie | `rp_session_<数据库路径摘要>=<token>; Path=/; HttpOnly; SameSite=Strict; Max-Age=<剩余秒数>`. 不设 `Domain`，当前固定 `Secure=False`，没有 HTTPS 自动切换或配置开关，部署限制见第 12 节。`Max-Age` 与会话剩余时间一致, 到期后浏览器不再发送该 Cookie (见 4.4 关于 `AUTH_SESSION_EXPIRED` 的说明) |
| 会话标识 | 另生成公开的 `session_id` (`ses_` + 12 位随机), 用于 `SessionView`, `OperatorView`, 管理命令与日志. 不能用来认证 |
| 一处 = 一个浏览器 | 同一浏览器的标签页共享 Cookie, 即同一会话. 隐身窗口, 不同浏览器是不同会话 |

前端不读取令牌。同源 `fetch` 和 WebSocket 握手自动携带 Cookie。Vite 经代理转发到 8090 时同样适用。Cookie 按主机共享，不按端口隔离。

Cookie 后缀取数据库规范绝对路径的 SHA-256 前 16 位，使独立 worktree、正式模式和 mock 模式互不覆盖。切换端口仍可恢复同一数据库的会话。数据库迁移到不同路径后，需重新登录。

兼容旧的 `rp_session`。仅在没有当前数据库专属 Cookie 时读取旧 Cookie，并由当前数据库验证令牌。受保护 REST 请求验证成功后，以原会话剩余有效期写入专属 Cookie。已有专属 Cookie 时不回退到旧 Cookie。登录和退出只设置或删除当前数据库的专属 Cookie，保留其他数据库及旧共享 Cookie。退出仍会撤销当前数据库中对应的旧会话。

### 4.2 面向前端的端点

| 方法与路径 | 鉴权 | 说明 |
| --- | --- | --- |
| `POST /api/v1/auth/login` | 公开 | 请求 `LoginRequest`. 成功 `200 SessionView` + `Set-Cookie`. 凭据校验成功后，先撤销请求携带的有效旧会话，再签发新会话 |
| `POST /api/v1/auth/logout` | 公开, 幂等 | 撤销当前会话（如有，`revoked_reason="logout"`），按第 5.1 节处理其占用， 关闭该会话全部 WS (`4401 AUTH_REQUIRED`), 清除 Cookie. 返回 `204` |
| `GET /api/v1/auth/session` | 需会话 | 返回 `200 SessionView`. 前端启动时用它判断是否已登录 |
| `POST /api/v1/auth/occupy` | 需会话 | 「在此处操作」. 账号空闲或本会话已占用时返回 `200 SessionView`; 被有效占用时 `409 ACCOUNT_IN_USE` |

`LoginRequest`:

```json
{ "username": "admin", "password": "admin" }
```

`SessionView`:

```json
{
  "session_id": "ses_8f2c1a7d90be",
  "account": "admin",
  "display_name": "管理员",
  "created_at": "2026-12-14T13:40:02+08:00",
  "expires_at": "2026-12-15T01:40:02+08:00",
  "mode": "watch",
  "account_free": false,
  "release_reason": null,
  "grace_s": 300,
  "occupied_by": {
    "session_id": "ses_31d0c4e2aa17",
    "ip": "192.168.1.23",
    "agent": "Chrome · Windows",
    "created_at": "2026-12-14T13:12:45+08:00",
    "online": true,
    "last_seen_at": "2026-12-14T13:40:01+08:00"
  },
  "others": []
}
```

| 字段 | 说明 |
| --- | --- |
| `mode` | `active` / `watch`, 见 2.1 |
| `account_free` | 账号当前无有效占用者. `watch` 时决定「在此处操作」是否可用 |
| `release_reason` | 账号刚释放时的原因: `"logout"` / `"expired"` / `"offline"` / `"kicked"` / `null`, 供只读端在「最近操作」给出准确文案 |
| `occupied_by` | 仅 `watch` 且账号被占用时给出, 用于 "账号已在另一处登录" 对话框与按钮提示 |
| `others` | 仅 `active` 时给出: 同账号其余在线会话的 `PlaceView` 列表, 前端据此提示 "在另一处以只读方式登录" |
| `ip` / `agent` | `ip` 取 ASGI `client`; `agent` 由 `User-Agent` 粗略归纳为 "浏览器 · 系统", 不回传原始 UA |
| `grace_s` | 当前离线宽限 (默认 300 秒), 供前端格式化展示 (如 "5 分钟") |

### 4.3 白名单与校验顺序

请求依次经过: `LocalOnlyMiddleware` (已有) → 会话校验 (或管理端点专用本机校验) → 操作端校验 (仅写接口).

| 无需会话 | 需要会话 | 仅服务端本机管理 |
| --- | --- | --- |
| `GET /api/v1/health` | 其余全部 `/api/v1/*` (含 `GET /api/v1/state`, `GET /api/v1/tasks`, `GET /api/v1/pose-assets/*`) | `GET /api/v1/admin/auth/sessions` |
| `POST /api/v1/auth/login`, `POST /api/v1/auth/logout` | `WS /api/v1/stream` | `POST /api/v1/admin/auth/kick` |
| 静态前端 `GET /{full_path}` (SPA 自己跳转登录页) | `ANY /preview*`, `WS /preview*` | |

会话校验以 FastAPI 依赖实现 (`require_session`), 在 `create_app` 中对受保护路由统一挂载; WebSocket 端点在 `accept()` 前校验, 失败时以关闭码 **`4401`** 拒绝. 不用全局中间件, 避免误拦静态资源.

### 4.4 错误码

全部沿用平铺的 `ErrorDetail {code, object, problem, next_step}`.

| HTTP | `code` | 文案 (对象 / 问题 / 下一步) | 场景 |
| --- | --- | --- | --- |
| 401 | `AUTH_INVALID_CREDENTIALS` | 账号 / 账号或密码错误. / 请检查后重试. | 登录失败. 不区分账号不存在与密码错误 |
| 401 | `AUTH_REQUIRED` | 登录 / 尚未登录或登录已失效. / 请重新登录. | 无 Cookie, 令牌未知, 已退出 |
| 401 | `AUTH_SESSION_EXPIRED` | 登录 / 登录已过期. / 请重新登录. | 请求仍携带已到期会话的令牌 (库中仍有记录且 `expires_at` 已过). 注意: 浏览器按 `Max-Age` 在到期时丢弃 Cookie, 所以到期后的普通请求通常得到的是 `AUTH_REQUIRED`; 到期提示主要靠 WS `4401 AUTH_SESSION_EXPIRED`, 前端兜底规则见第 10 节 |
| 401 | `AUTH_SESSION_KICKED` | 登录 / 当前登录已被服务端下线. / 请重新登录. | 会话被服务端主动踢出 (`revoked_reason="kicked"`) |
| 403 | `ACCOUNT_WATCH_ONLY` | 操作端 / 当前页面为只读观看, 账号 admin 已在另一处操作. / 请等待对方退出后点击「在此处操作」. | `watch` 会话调用写接口或 `operator/claim` |
| 403 | `NOT_OPERATOR` (已有) | 不变 | `active` 会话, 但本标签页未持有操作端租约 |
| 403 | `ADMIN_LOCAL_ONLY` | 管理接口 / 仅允许服务端本机调用并需携带有效管理令牌. / 请在服务端本机使用 `rp-app auth` 命令操作. | 非回环地址或缺少 / 错误的管理令牌调用 `/api/v1/admin/auth/*` |
| 404 | `AUTH_SESSION_NOT_FOUND` | 会话 / 不存在、已退出或已过期 / 请查看当前会话列表 | 踢出无效会话 |
| 409 | `ACCOUNT_IN_USE` | 账号 admin / 已被另一处占用 (192.168.1.40). / 请等待对方退出后重试. | `occupy` 时账号被有效占用 (并发) |
| 422 | (FastAPI 默认) | | 请求体缺字段或参数非法 |
| 500 | `AUTH_SESSION_STORE_FAILED` | 登录 / 无法保存登录会话 / 请稍后重试，持续失败时检查磁盘与日志 | 会话签发写库失败 |
| 503 | `AUTH_PROVIDER_UNAVAILABLE` | 账号服务 / 暂不可用. / 请稍后重试或联系管理员. | 账号来源不可用 (将来的远程平台) |

WebSocket 关闭码:

| 关闭码 | 场景 | 前端处理 |
| --- | --- | --- |
| `4401` | 握手时无有效会话; 连接期间会话退出, 到期, 或被服务端踢出 | 跳登录页. `reason` 字段为 `AUTH_REQUIRED` / `AUTH_SESSION_EXPIRED` / `AUTH_SESSION_KICKED`, 用于选择提示文案 |
| `1008` (已有) | 非本机访问且未启用 `--allow-lan` | 不变 |

## 5. 账号占用与服务端踢出 (`AccountSeats` / `AuthService`)

单进程 `asyncio`, 所有占用与踢出变更在事件循环内串行执行, 无需锁.

### 5.1 占用事件处理

| 事件 | 处理 |
| --- | --- |
| `login` 成功 | 新建会话. 若账号无有效占用者, 写 `auth_seats(account, session_id, last_holder=session_id, release_reason=None)`, 返回 `active`; 否则返回 `watch` |
| `attach(session, client_id)` (WS 订阅建立) | 会话连接数 +1, 取消该会话的宽限定时器. 若账号空闲且 `last_holder == session`, 恢复占用 |
| `detach(session, client_id)` (WS 断开) | 连接数 -1. 归零且本会话是占用者时保存截止时间并启动宽限定时器 (`auth_seat_grace_s`, 默认 **300 s**; 配置为 `0` 时立即释放) |
| 宽限到期 | 清空 `auth_seats.session_id`, 保留 `last_holder`, 记 `release_reason="offline"`; 推送账号状态变化 |
| `occupy(session)` | 有效占用者存在且不是本会话 → `409`; 否则写入本会话为占用者与 `last_holder`, 清空 `release_reason` |
| `logout` / 到期 | 撤销会话 (`revoked_reason="logout"` 或到期); 若是占用者或 `last_holder`, 一并清空并记 `release_reason="logout"` / `"expired"`; 释放其租约资格; 关闭其全部 WS (`4401`) |
| `kick_session(session_id)` / `kick_account(account, scope)` | 撤销目标会话 (`revoked_at=now`, `revoked_reason="kicked"`), 取消其宽限与到期定时器; 若涉及占用者或 `last_holder`, 立即清空并记 `release_reason="kicked"`; 立即通知 `StateHub` 移交或清空其操作端租约; 关闭被踢会话全部 WS (`4401 AUTH_SESSION_KICKED`); 向该账号其余在线会话推送新 `SessionView` |

- 宽限 300 s 与 `StateHub` 的租约宽限 `RELEASE_GRACE_S = 3.0` 相互独立: 页面刷新在 3 s 内重连时两者都不变; 断线 3 - 300 s 时租约可能移交给本会话的其他标签页, 但账号仍被占用.
- 会话签发时安排到期回调，进程重启后恢复未到期会话的定时器。
- 每次占用变化后, 向受影响账号的全部在线会话推送新的 `SessionView` (第 7 节).
- 退出、到期或踢出仅清理目标会话持有的占用及恢复资格。结束普通只读会话不会释放其他会话的占用。

### 5.2 服务端踢出入口 (仅本机管理通道 + CLI)

为防止任何浏览器 (包括本机浏览器上的网页脚本) 未授权踢人, 服务端踢出**不**开放给普通 Cookie 会话, 而是通过**严格回环 + 本机管理令牌**的管理端点与 CLI 提供:

1. **管理令牌**: 后端启动时生成随机管理令牌 (若配置了环境变量 `RP_APP_ADMIN_TOKEN` 则使用配置值), 写入 `<data_dir>/admin.token` (文件权限 `0600`, 进程退出时清理).
2. **仅本机管理端点** (无论是否开启 `--allow-lan`, 均强制校验客户端 IP 属于 `127.0.0.1` / `::1` 且 `Authorization: Bearer <token>` 匹配, 使用 `hmac.compare_digest` 比较):
   - `GET /api/v1/admin/auth/sessions`: 列出当前未退出且未到期的会话及账号占用情况 (含 `session_id`, `account`, `mode`, `ip`, `agent`, `created_at`, `expires_at`, `last_seen_at`, `online`, `grace_remaining_s`).
   - `POST /api/v1/admin/auth/kick`: 按指定目标踢出会话, 返回 `{ "kicked_session_ids": [...], "account_released": true }`.
     - 按单个会话踢出: `{ "session_id": "ses_31d0c4e2aa17" }`
     - 按账号踢出当前占用者 (默认, `scope="seat"`): `{ "account": "admin", "scope": "seat" }`
     - 按账号踢出全部会话 (`scope="all"`): `{ "account": "admin", "scope": "all" }`
3. **CLI 快捷命令** (`rp_app/auth_cli.py`, 由 `rp_app/main.py` 的 `auth` 子命令进入; 读取 `<data_dir>/admin.token` 并调用 `http://127.0.0.1:<port>/api/v1/admin/auth/*`, 不经过 `HTTP(S)_PROXY`):
   - `rp-app auth sessions` — 表格打印有效会话 (含宽限剩余时间) 及每个账号的占用情况
   - `rp-app auth kick --account admin` — 踢出 `admin` 的当前占用会话 (默认 `--scope seat`; `--all` 等同 `--scope all`, 踢出该账号全部会话)
   - `rp-app auth kick --session ses_31d0c4e2aa17` — 踢出指定会话 (`--session` 与 `--account` 二选一)
   - 定位后端: `--port` / `--mock` / `--data-dir` 与启动后端时保持一致 (也可写在 `auth` 前, 如 `rp-app --mock auth sessions`; 同样读取 `RP_APP_PORT` / `RP_APP_MOCK` / `RP_APP_DATA_DIR`). `--mock` 只用于选中 mock 数据目录以找到令牌文件.
   - 退出码: `0` 成功 (含 "没有可踢的会话"); `1` 后端拒绝 (如 `AUTH_SESSION_NOT_FOUND`, `ADMIN_LOCAL_ONLY`), 打印其 `problem` / `next_step`; `2` 本地问题 (找不到 / 读不了令牌文件, 连不上后端) 或参数错误.

   ```text
   $ rp-app --mock auth sessions
   会话              账号   状态                       地址          浏览器            登录于       最近活动  到期
   ses_31d0c4e2aa17  admin  操作中                     127.0.0.1     Chrome · Linux    12-16 10:57  在线      12-16 22:57
   ses_8a02f1c4d9e3  admin  只读                       192.168.1.40  Edge · Windows    12-16 11:02  在线      12-16 23:02
   占用: admin → ses_31d0c4e2aa17

   $ rp-app --mock auth kick --account admin
   已踢出 1 个会话: ses_31d0c4e2aa17
   账号已空闲, 其他页面可点击「在此处操作」.
   ```

   占用者离线但仍在宽限内时状态列为 `操作 (离线, 宽限剩 4m12s)`; 账号空闲时最后一行为 `占用: admin → 空闲 (离线超时; ses_… 重连可自动恢复)` 等.

> 审计日志: 每次服务端踢出均按 `操作者(local-admin), 目标 session_id/account, 原因, 释放结果` 记录服务端日志.

## 6. 与操作端租约的整合

`StateHub` 的租约以标签页 `client_id` 为单位。自动分配与接管均受资格约束，只有所属会话占用账号的客户端才能持有租约。

| 修改点 | 规则 |
| --- | --- |
| `client_id` 与会话绑定 | `WS /api/v1/stream` 握手通过后, `AuthService.attach(session, client_id)` 记录映射; REST 请求的 `client_id` 与会话的对应关系以请求自身的 Cookie 为准 |
| `StateHub` 资格回调 | 构造时注入 `is_eligible: Callable[[str], bool]` (由 `AuthService` 提供: 该 `client_id` 的会话是否 `active`). 自动分配 (首个订阅, 断线移交, `is_operator` 的 "无持有者时自动获得") 只选有资格的客户端 |
| 占用变化时 | 若租约持有者失去资格 (所属会话被接手, 退出, 到期, 或被服务端踢出), 立即按移交规则交给下一个有资格客户端或置空, 推送 `operator` delta |
| `POST /api/v1/operator/claim` | 先校验会话; `watch` 会话返回 `403 ACCOUNT_WATCH_ONLY`. `active` 会话照旧可接管 (同一浏览器标签页之间, 或将来不同账号之间) |
| `require_operator` 依赖 | `require_session` → `watch` 则 `403 ACCOUNT_WATCH_ONLY` → `is_operator(client_id)` 否则 `403 NOT_OPERATOR` |
| `OperatorView` | 增加 `holder_account: str \| None`, `holder_session_id: str \| None`, 便于前端区分 "另一窗口持有" 与 "另一账号持有" |

采集设备按键 (DJ06, PICO 等) 触发的遥操与录制变化不经过网页, 不受会话与租约约束, 照常推送到所有已登录页面.

## 7. 实时推送

`AppSnapshot` 对所有连接相同，`SessionView` 按会话定向推送。`session` 消息不进入 `rev` 序列与 256 条回放历史。

```json
{ "type": "session", "data": { "...": "SessionView" } }
```

| 时机 | 推送对象 |
| --- | --- |
| WS 建立后, 紧跟首个 `snapshot` | 本连接 |
| 本账号占用变化 (被占用, 释放, 被接手, 恢复, 服务端踢出释放) | 该账号全部在线会话的全部连接 |
| 同账号新会话上线或下线 (`others` 变化) | 占用者会话的全部连接 |

- `AuthService` 决定受影响的连接，`StateHub` 按 `client_id` 定向投递或关闭。
- `SessionMessage` 定义见 [contracts/auth.py](../src/rp_app/contracts/auth.py)，由 `StreamSchemaBundle` 汇总，经 `pnpm run gen:types` 生成前端类型。
- 到期前 10 分钟的提醒由前端根据 `expires_at` 定时生成，后端不额外推送。
- 会话退出, 到期或被服务端踢出时, 直接以 `4401` 及对应 `reason` (`AUTH_REQUIRED` / `AUTH_SESSION_EXPIRED` / `AUTH_SESSION_KICKED`) 关闭其全部 WS 连接.

## 8. 存储

`store/schema.py` 的版本 3 引入会话表，版本 4 为操作权表增加 `grace_expires_at`，已有数据自动升级。

表定义与迁移见 [store/schema.py](../src/rp_app/store/schema.py)，读写由存储层负责。

| 表 | 关键数据与用途 |
| --- | --- |
| `auth_sessions` | 会话标识、令牌哈希、账号与显示名、签发及到期时间、撤销时间与原因、来源和最近活动时间 |
| `auth_seats` | 每账号的当前占用者、`last_holder`、`release_reason` 和 `grace_expires_at`。宽限到期保留 `last_holder`，该会话退出、到期或被踢出时清除其恢复资格 |

- 会话和占用关系入库，未到期 Cookie 可在重启后恢复登录。离线时保存 `grace_expires_at`，重启按剩余时间恢复，已经到期的保留立即释放。正常停服时为在线占用者记录断开时间，已经离线的占用者沿用原截止时间。旧数据库及异常退出没有截止时间时，以 `last_seen_at + auth_seat_grace_s` 恢复。在线会话每 10 秒保存活动时间，因此异常退出后的恢复时间最多可能提前约 10 秒。
- `revoked_reason` 持久化使被踢出后的浏览器在下次 REST 请求时也能拿到准确的 `401 AUTH_SESSION_KICKED`.
- `last_seen_at` 在 WS 断开、在线定期检查及 REST 请求时更新。REST 写入节流到每 10 秒一次。该字段用于展示离线时间，也用于旧数据库和异常退出后的保留期恢复。
- 启动时删除 `expires_at` 或 `revoked_at` 早于 7 天前的会话记录.
- 写失败沿用 `AppStore` 的处理方式; 会话签发写库失败时登录返回 `500`, 不签发只存在于内存的会话.

## 9. 配置

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `RP_APP_AUTH_SESSION_TTL_H` | `12` | 会话有效期 (小时), 固定期限, 不滑动 |
| `RP_APP_AUTH_SEAT_GRACE_S` | `300` | 占用会话全部连接断开后保留占用的秒数 (默认 5 分钟, 支持非负整数, `0` 表示断线立即释放) |
| `RP_APP_ADMIN_PASSWORD` | `admin` | 覆盖内置管理员密码 |
| `RP_APP_ADMIN_TOKEN` | (自动生成) | 可选: 固定本机管理令牌. 未设置时启动自动生成并写入 `<data_dir>/admin.token` (`0600`) |

- `load_config()` 将以上变量读入 `AppConfig` 的 `auth_session_ttl_s`、`auth_seat_grace_s`、`admin_password` 和 `admin_token`。
- `--mock` 模式同样要求登录, 行为与真机一致.
- 日志不输出密码, 会话令牌, 管理令牌与 Cookie. 登录成功 / 失败按 `账号, ip, 结果` 记录; 服务端踢出按 `session_id, account, reason` 记录.

## 10. 前端对接要点

界面、路由、只读反馈和操作日志见 [前端设计](../../frontend/docs/auth/design.md)。正式实现位于 `app/frontend/web/src/features/auth/`。

- 应用启动时查询当前会话。网络错误保留现有 Cookie，允许刷新重试。登录占用弹窗每秒查询，进入应用后通过 `session` 消息同步。
- 会话失效的 REST `401` 或实时流 `4401` 统一结束前端会话，保留目标路径并按原因返回登录页。`4401` 后不自动重连，`X-RP-Client-Id` 仍标识标签页。
- Cookie 到期后浏览器通常不再发送令牌，REST 返回 `AUTH_REQUIRED`。若已知的 `expires_at` 已过，前端仍按 `expired` 提示，覆盖休眠或断网错过 WS 到期通知的情况。
- 占用弹窗的换账号操作必须等待退出完成才允许新登录，防止旧退出响应清除新 Cookie。旧异步响应不得覆盖后续会话状态。

## 11. 扩展边界

当前不实现账号管理、细粒度权限、采集人元数据和登录失败限制。外部账号平台尚未接入，认证协议、超时、复核方式以及接口变化待平台需求确定。

已有扩展点为 `AccountProvider` 和统一会话撤销入口 `AuthService.kick_session` / `kick_account`。来源不可用时登录返回 `503 AUTH_PROVIDER_UNAVAILABLE`，已签发的本机会话继续按自身有效期校验。

## 12. 安全说明

- 密码比较与管理令牌比较均使用 `hmac.compare_digest`; 内置密码只在配置中, 不入库.
- 库中只存会话令牌哈希, 库文件泄露不能直接冒用会话.
- `HttpOnly` 防止页面脚本读取令牌; `SameSite=Strict` 阻止跨站请求携带 Cookie, 本期不另做 CSRF 令牌.
- 服务端踢出接口严格限定回环地址 (`127.0.0.1` / `::1`) 且要求 `0600` 本机管理令牌, 防止本机或局域网浏览器脚本越权踢人.
- 默认只监听本机. 真机模式启用 `--allow-lan` 或 `RP_APP_ALLOW_LAN=1` 时，必须设置非空且不同于 `admin` 的 `RP_APP_ADMIN_PASSWORD`，否则应用拒绝启动，避免把内置口令暴露到局域网。
- 默认只监听本机。启用 `--allow-lan` 并直接使用 HTTP 时，账号密码与 Cookie 明文传输，仅适用于受信任的现场网络。跨网段部署需 HTTPS 反向代理，并在代理侧为会话 Cookie 补上 `Secure`。应用当前固定 `Secure=False`，仅配置代理 HTTPS 不会自动改变此属性。

## 13. 测试

| 测试入口 | 关键约束 |
| --- | --- |
| [tests/gateway/test_auth.py](../tests/gateway/test_auth.py) | 凭据错误不泄露账号存在性，Cookie 与令牌哈希，路由门禁，账号占用与并发申请，标签页租约，离线释放与恢复，到期、退出和踢出，本机管理鉴权，契约导出 |
| [tests/gateway/test_auth_recovery.py](../tests/gateway/test_auth_recovery.py) | 数据库间 Cookie 隔离，旧 Cookie 迁移与优先级，退出兼容，重启沿用宽限截止时间，旧库及异常退出恢复 |
| [tests/test_auth_cli.py](../tests/test_auth_cli.py) | 会话列表、踢出目标、命令参数、退出码及后端不可达处理 |

在 `app/backend` 下运行 `uv run pytest tests/gateway/test_auth.py tests/gateway/test_auth_recovery.py tests/test_auth_cli.py`。前端交互测试位于 `app/frontend/web/tests/features/auth/`，原型测试见 [原型演示](../../frontend/docs/auth/design.md#12-原型演示)。
