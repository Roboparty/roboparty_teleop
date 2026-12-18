# 登录与会话 (Auth) 后端设计

默认的 `admin` 是本地管理账户，用于体验和检测平台全流程。当前无需远程管理服务。首次在任务页点击“同步”创建唯一的两段体验任务，重复同步和重启保留进度。默认任务来源为 `local`，详细行为见 [任务模块](./tasks.md#34-本地管理员与模拟平台)。

[← 返回 Part V 后端总览](../../docs/05-backend.md) \| [登录前端设计](../../frontend/docs/auth/design.md) \| [采集模块后端设计](./capture.md) \| [Part VI 工程结构](../../docs/06-engineering.md)

- **定位**: 具身数据采集平台的账号登录, 登录会话, "同一账号只能在一处操作" 与服务端踢出会话的后端开发文档. 界面与交互以 [auth/design.md](../../frontend/docs/auth/design.md) 为准, 交互原型见 [auth/prototype/index.html](../../frontend/docs/auth/prototype/index.html).
- **状态**: 已实现. 后端位于 `app/backend/src/rp_app/auth/` (及 `auth_cli.py`), 前端位于 `app/frontend/web/src/features/auth/`. 代码事实以 `app/backend/src/rp_app/` 为准.
- **边界**: 账号的创建, 停用, 改密由外部账号管理平台负责 (尚未开发). 本系统只做客户端登录: 校验账号密码, 签发本机会话, 约束同一账号的操作位置. 本期内置唯一账号 `admin` / `admin`.

---

## 1. 范围与原则

| 做 | 不做 (本期) |
| --- | --- |
| `POST /api/v1/auth/login` 校验账号密码, 签发 12 小时固定会话 (HttpOnly Cookie) | 账号增删改, 改密, 找回密码 (归账号管理平台) |
| 除白名单外的 REST, WebSocket, 预览反代都要求有效会话 | 角色与细粒度权限 (本期只有管理员) |
| 同一账号同一时刻只有一个会话可以操作 (**账号占用**), 其余同账号会话只读 | 登录失败锁定, 验证码 |
| 离线宽限默认 **5 分钟 (300 s)**, 可配置; 支持**服务端主动踢出**会话并立即释放占用 | 网页端管理其他用户会话 |
| 账号占用与已有**操作端租约**叠加, 操作权 = 占用账号 + 持有租约 | 把账号写入批次 / 录制段元数据 (预留, 见第 11 节) |
| 账号来源做成可替换的提供方, 将来接入账号管理平台不改接口 | HTTPS 终止 (本机访问为主, 见第 12 节) |

原则沿用 [Part V 5.1](../../docs/05-backend.md):

- **前端无逻辑**: 会话模式 (`active` / `watch`), 占用者信息, 账号是否空闲, 释放原因与宽限时限都由后端给出, 前端只渲染.
- **一个事实只有一个写入者**: 会话与占用只由 `auth/` 写; 操作端租约仍只由 `StateHub` 写, `auth/` 通过资格回调约束它.
- **如实表达边界**: 会话到期, 退出, 断线或被服务端踢出只影响网页, **不**停止遥操, 录制和板端服务.

> 本设计取代 [Part V 5.1](../../docs/05-backend.md) "后端不做的事" 中 "多用户账号" 一条, Part V 待实现阶段同步修改.

## 2. 概念与状态模型

| 概念 | 粒度 | 持有者 | 生命周期 | 存储 |
| --- | --- | --- | --- | --- |
| **登录会话** (`AuthSession`) | 一个浏览器 (Cookie) | 账号 | 登录 → 退出 / 到期 (固定 12 小时, 不滑动, 录制不延后) / 被服务端踢出 | SQLite `auth_sessions` |
| **账号占用** (`AccountSeat`) | 一个账号 | 该账号的一个会话 | 登录或「在此处操作」获得 → 退出 / 到期 / 被服务端踢出 / 离线超过 5 分钟 (默认 300 s, 可配置) 释放 | SQLite `auth_seats` + 内存定时器 |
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
- **服务端踢出不自动恢复**: 服务端主动踢出会话时, 会同时撤销会话并清空 `session_id` 与 `last_holder`, 立即释放占用; 原浏览器即使重连也必须重新登录.

## 3. 模块与代码落点

新增 `rp_app/auth/` 包, 归入接入层 (B1), 依赖平台层存储 (B10), 不依赖领域层.

| 文件 | 职责 |
| --- | --- |
| `auth/provider.py` | `AccountProvider` 协议与 `BuiltinAccountProvider` (本期唯一实现, 内置 `admin`) |
| `auth/sessions.py` | 令牌生成与哈希, 会话签发, 查询, 撤销 (区分 `logout` / `kicked`), 到期定时器 |
| `auth/seats.py` | `AccountSeats`: 每账号的占用者, `last_holder`, `release_reason`, 在线连接计数, 宽限定时器 (默认 300 s) |
| `auth/service.py` | `AuthService`: 组合上面三者, 对外提供 `login` / `logout` / `resolve` / `occupy` / `attach` / `detach` / `view` / `list_sessions` / `kick_session` / `kick_account` |
| `contracts/auth.py` | `LoginRequest`, `SessionView`, `PlaceView`, `SessionMessage`, `AdminSessionItem`, `KickRequest`, `KickResponse` |
| `store/schema.py` | 迁移版本 3: `auth_sessions`, `auth_seats` |
| `store/sqlite.py` / `store/database.py` | 会话与占用的读写方法 (SQL 只出现在存储层) |
| `gateway/access.py` | 新增会话依赖 `require_session`, 本机管理鉴权 `require_local_admin`, 修改 `operator_dependency`; WS 握手校验 |
| `gateway/app.py` | 新增 `/api/v1/auth/*` 与仅本机管理路由 `/api/v1/admin/auth/*`; `/api/v1/stream`, `/preview` 接入会话校验 |
| `gateway/runtime.py` | `AppRuntime` 装配 `AuthService`, 签发本机管理令牌文件, 把资格回调交给 `StateHub` |
| `hub/state_hub.py` | 租约自动分配与 `claim_operator` 只考虑**有资格**的客户端; 支持按会话定向推送与定向关闭 |
| `main.py` | CLI 入口: 无子命令时启动后端 (原有行为不变); `auth` 子命令交给 `auth_cli.py` |
| `auth_cli.py` | `rp-app auth sessions` / `rp-app auth kick`: 读取 `<data_dir>/admin.token`, 经本机管理通道调用**运行中的**后端 (不直接读写数据库, 保证踢出的实时效果), 渲染表格与错误 |
| `config.py` | 新增配置项, 见第 9 节 |

### 3.1 账号提供方

```python
@dataclass(frozen=True)
class Account:
    account: str          # 登录名, 唯一
    display_name: str     # 界面显示名, 如 "管理员"
    roles: tuple[str, ...] = ()


class AccountProviderUnavailable(Exception):
    """账号来源暂时不可用 (将来的远程平台超时 / 5xx)."""


class AccountProvider(Protocol):
    async def authenticate(self, account: str, password: str) -> Account | None:
        """账号密码正确返回 Account, 错误返回 None, 来源不可用时抛 AccountProviderUnavailable."""


class BuiltinAccountProvider:
    """本期唯一实现: 内置管理员账号. 密码比较使用 hmac.compare_digest."""
```

- `BuiltinAccountProvider` 只认 `admin`, 密码取配置 `RP_APP_ADMIN_PASSWORD` (默认 `admin`). 账号名比较前去首尾空格, 区分大小写.
- 将来新增 `PlatformAccountProvider` (经 `httpx` 调用账号管理平台), 由配置选择, 其余模块不变 (第 11 节).

## 4. 接口契约

### 4.1 会话凭据

| 项 | 规则 |
| --- | --- |
| 令牌 | `secrets.token_urlsafe(32)`, 只在 `Set-Cookie` 中出现一次. 库中只存 `sha256(token)` |
| Cookie | `rp_session_<数据库路径摘要>=<token>; Path=/; HttpOnly; SameSite=Strict; Max-Age=<剩余秒数>`. 不设 `Domain`; 本机 HTTP 访问不设 `Secure`, 配置 HTTPS 时加上. `Max-Age` 与会话剩余时间一致, 到期后浏览器不再发送该 Cookie (见 4.4 关于 `AUTH_SESSION_EXPIRED` 的说明) |
| 会话标识 | 另生成公开的 `session_id` (`ses_` + 12 位随机), 用于 `SessionView`, `OperatorView`, 管理命令与日志. 不能用来认证 |
| 一处 = 一个浏览器 | 同一浏览器的标签页共享 Cookie, 即同一会话. 隐身窗口, 不同浏览器是不同会话 |

前端不读取令牌。同源 `fetch` 和 WebSocket 握手自动携带 Cookie。Vite 经代理转发到 8090 时同样适用。Cookie 按主机共享，不按端口隔离。

Cookie 后缀取数据库规范绝对路径的 SHA-256 前 16 位，使独立 worktree、正式模式和 mock 模式互不覆盖。切换端口仍可恢复同一数据库的会话。数据库迁移到不同路径后，需重新登录。

兼容旧的 `rp_session`。仅在没有当前数据库专属 Cookie 时读取旧 Cookie，并由当前数据库验证令牌。受保护 REST 请求验证成功后，以原会话剩余有效期写入专属 Cookie。已有专属 Cookie 时不回退到旧 Cookie。登录和退出只设置或删除当前数据库的专属 Cookie，保留其他数据库及旧共享 Cookie。退出仍会撤销当前数据库中对应的旧会话。

### 4.2 面向前端的端点

| 方法与路径 | 鉴权 | 说明 |
| --- | --- | --- |
| `POST /api/v1/auth/login` | 公开 | 请求 `LoginRequest`. 成功 `200 SessionView` + `Set-Cookie`. 若请求已带有效会话, 先撤销旧会话再签发新会话 (同一浏览器换账号) |
| `POST /api/v1/auth/logout` | 公开, 幂等 | 撤销当前会话 (如有, `revoked_reason="logout"`), 释放占用, 关闭该会话全部 WS (`4401 AUTH_REQUIRED`), 清除 Cookie. 返回 `204` |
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
| 409 | `ACCOUNT_IN_USE` | 账号 admin / 已被另一处占用 (192.168.1.40). / 请等待对方退出后重试. | `occupy` 时账号被有效占用 (并发) |
| 422 | (FastAPI 默认) | | 请求体缺字段或参数非法 |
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
- 到期定时器: 签发会话时以 `loop.call_at` 安排到期回调; 进程重启后从库中恢复未到期会话的定时器.
- 每次占用变化后, 向受影响账号的全部在线会话推送新的 `SessionView` (第 7 节).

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
4. **后续账号管理平台对接**: 平台通过同一 `AuthService.kick_session` / `kick_account` 能力实现远程强制下线, 无需更改核心会话与推送逻辑.

> 审计日志: 每次服务端踢出均按 `操作者(local-admin), 目标 session_id/account, 原因, 释放结果` 记录服务端日志.

## 6. 与操作端租约的整合

现有 `StateHub` 的租约以 `client_id` (标签页) 为单位, 并在首个订阅者到来或持有者断线后自动分配给 "下一个订阅者". 登录后需要增加**资格**约束: 只有所属会话占用账号的客户端才能持有租约.

| 修改点 | 规则 |
| --- | --- |
| `client_id` 与会话绑定 | `WS /api/v1/stream` 握手通过后, `AuthService.attach(session, client_id)` 记录映射; REST 请求的 `client_id` 与会话的对应关系以请求自身的 Cookie 为准 |
| `StateHub` 资格回调 | 构造时注入 `is_eligible: Callable[[str], bool]` (由 `AuthService` 提供: 该 `client_id` 的会话是否 `active`). 自动分配 (首个订阅, 断线移交, `is_operator` 的 "无持有者时自动获得") 只选有资格的客户端 |
| 占用变化时 | 若租约持有者失去资格 (所属会话被接手, 退出, 到期, 或被服务端踢出), 立即按移交规则交给下一个有资格客户端或置空, 推送 `operator` delta |
| `POST /api/v1/operator/claim` | 先校验会话; `watch` 会话返回 `403 ACCOUNT_WATCH_ONLY`. `active` 会话照旧可接管 (同一浏览器标签页之间, 或将来不同账号之间) |
| `require_operator` 依赖 | `require_session` → `watch` 则 `403 ACCOUNT_WATCH_ONLY` → `is_operator(client_id)` 否则 `403 NOT_OPERATOR` |
| `OperatorView` | 增加 `holder_account: str \| None`, `holder_session_id: str \| None`, 便于前端区分 "另一窗口持有" 与 "另一账号持有" |

多账号时: 账号 B 登录而账号 A 正在操作, B 是 `active` (占用自己的账号) 但没有租约, 显示已有的「接管操作」. 本期只有 `admin`, 不会出现.

采集设备按键 (DJ06, PICO 等) 触发的遥操与录制变化不经过网页, 不受会话与租约约束, 照常推送到所有已登录页面.

## 7. 实时推送

`AppSnapshot` 对所有连接相同, 而 `SessionView` 因会话而异, 因此新增一种**按连接定向**的消息, 不进入 `rev` 序列与 256 条回放历史:

```json
{ "type": "session", "data": { "...": "SessionView" } }
```

| 时机 | 推送对象 |
| --- | --- |
| WS 建立后, 紧跟首个 `snapshot` | 本连接 |
| 本账号占用变化 (被占用, 释放, 被接手, 恢复, 服务端踢出释放) | 该账号全部在线会话的全部连接 |
| 同账号新会话上线或下线 (`others` 变化) | 占用者会话的全部连接 |

- `StateHub` 增加按 `client_id` 集合定向投递与定向关闭 (指定 close code 与 reason) 的方法; `AuthService` 维护 `session_id → {client_id}` 映射并决定投递与关闭对象.
- `contracts/stream.py` 增加 `SessionMessage`, 并纳入 `StreamSchemaBundle`, 经 `pnpm run gen:types` 生成前端类型.
- 到期提醒 (剩余 10 分钟) 由前端根据 `expires_at` 与 `server_time_ms` 计算, 后端不额外推送.
- 会话退出, 到期或被服务端踢出时, 直接以 `4401` 及对应 `reason` (`AUTH_REQUIRED` / `AUTH_SESSION_EXPIRED` / `AUTH_SESSION_KICKED`) 关闭其全部 WS 连接.

## 8. 存储

`store/schema.py` 的版本 3 引入会话表，版本 4 为操作权表增加 `grace_expires_at`，已有数据自动升级。

```sql
CREATE TABLE IF NOT EXISTS auth_sessions (
    session_id     TEXT PRIMARY KEY,          -- 公开标识 ses_xxx
    token_hash     TEXT NOT NULL UNIQUE,      -- sha256(token) 的十六进制
    account        TEXT NOT NULL,
    display_name   TEXT NOT NULL,
    created_at     TEXT NOT NULL,             -- ISO 8601
    expires_at     TEXT NOT NULL,
    revoked_at     TEXT,                      -- 退出或被踢出时间, NULL 表示未撤销
    revoked_reason TEXT,                      -- 'logout' | 'kicked' | NULL
    client_ip      TEXT NOT NULL DEFAULT '',
    agent          TEXT NOT NULL DEFAULT '',
    last_seen_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_account ON auth_sessions(account);

CREATE TABLE IF NOT EXISTS auth_seats (
    account        TEXT PRIMARY KEY,
    session_id     TEXT,                      -- 当前占用者, NULL 表示空闲
    last_holder    TEXT,                      -- 最后的占用者, 用于自动恢复 (退出/到期/踢出时清空)
    release_reason TEXT,                      -- 'logout' | 'expired' | 'offline' | 'kicked' | NULL
    grace_expires_at TEXT,                     -- 持久化的离线保留截止时间，在线时 NULL
    updated_at     TEXT NOT NULL
);
```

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
| `RP_APP_ADMIN_PASSWORD` | `admin` | 内置管理员密码. 本期按需求保持 `admin`, 预留覆盖能力 |
| `RP_APP_ADMIN_TOKEN` | (自动生成) | 可选: 固定本机管理令牌. 未设置时启动自动生成并写入 `<data_dir>/admin.token` (`0600`) |

- 以上字段加入 `AppConfig` (`auth_session_ttl_s`, `auth_seat_grace_s`, `admin_password`, `admin_token`), 由 `load_config()` 读取.
- `--mock` 模式同样要求登录, 行为与真机一致.
- 日志不输出密码, 会话令牌, 管理令牌与 Cookie. 登录成功 / 失败按 `账号, ip, 结果` 记录; 服务端踢出按 `session_id, account, reason` 记录.

## 10. 前端对接要点

正式前端 (`app/frontend/web/`) 需配合的改动, 详细交互见 [auth/design.md](../../frontend/docs/auth/design.md):

- 全站标题 (`index.html` 与路由 `document.title`) 统一为 **"具身数据采集平台"**.
- 新增 `/login` 路由与路由守卫: 启动时 `GET /api/v1/auth/session`, `401` 则按错误码跳 `/login?reason=<expired|kicked|invalid>&next=<原路径>`.
- `shared/api/http.ts`: 任意响应 `401` 时清理状态并按 `code` 跳登录页; `X-RP-Client-Id` 请求头保持不变.
- 到期提示兜底: 会话到期后浏览器已丢弃 Cookie, REST 只会返回 `AUTH_REQUIRED`. 若此前已知的 `session.expires_at` 已过 (WS 断开或休眠后台标签页错过 `4401` 时), 前端按 `expired` 展示提示, 而不是 "尚未登录".
- `shared/api/stream.ts`: 处理 `type: "session"` 消息写入 store; 关闭码 `4401` 时不重连, 按 `reason` (`AUTH_SESSION_EXPIRED` / `AUTH_SESSION_KICKED` / `AUTH_REQUIRED`) 跳登录页.
- `HeaderStatus`: `session.mode === "watch"` 时显示 "只读观看 (本账号已在另一处登录)" 与「在此处操作」; 原有 "另一窗口持有操作权" + 「接管操作」只在 `active` 但未持租约时显示.
- 账号菜单与退出登录; 「最近操作」中的账号记录由前端根据 `session` 消息的变化 (含 `release_reason`) 生成.

## 11. 后续扩展

| 方向 | 方案 |
| --- | --- |
| 接入账号管理平台 | 新增 `PlatformAccountProvider` (经 `httpx` 调用平台认证接口, 超时 5 s). 平台只负责校验身份 (认证方式待平台设计确定, 如账号密码透传 / OAuth / 令牌交换), 会话仍由本机签发, 接口与前端不变. 平台不可用时登录返回 `503 AUTH_PROVIDER_UNAVAILABLE`, 已登录会话不受影响 |
| 平台侧停用 / 远程踢出 | 可选: 定期 (如每 10 分钟) 向平台复核在线会话, 或接收平台下线回调, 直接复用 `AuthService.kick_account` / `kick_session` |
| 记录采集人 | `batches` / `segments` 增加 `created_by_account` 等列, 由 B6 在开批次, 开录时从操作会话写入; 数据页显示采集人. 本期不做 |
| 角色与权限 | `Account.roles` 映射为能力列表, 写入 `SessionView.capabilities`, 写接口按能力校验. 本期不做 |
| 登录失败限制 | 按 `(ip, account)` 计数, 连续失败后递增延迟. 启用 `--allow-lan` 场景再评估 |

## 12. 安全说明

- 密码比较与管理令牌比较均使用 `hmac.compare_digest`; 内置密码只在配置中, 不入库.
- 库中只存会话令牌哈希, 库文件泄露不能直接冒用会话.
- `HttpOnly` 防止页面脚本读取令牌; `SameSite=Strict` 阻止跨站请求携带 Cookie, 本期不另做 CSRF 令牌.
- 服务端踢出接口严格限定回环地址 (`127.0.0.1` / `::1`) 且要求 `0600` 本机管理令牌, 防止本机或局域网浏览器脚本越权踢人.
- 默认只监听本机. 启用 `--allow-lan` 后账号密码与 Cookie 以明文 HTTP 传输, 部署文档需提示仅在受信任的现场网络使用; 如需跨网段访问, 应在前面加 HTTPS 反向代理并开启 `Secure`.

## 13. 测试

在 `tests/gateway/` 新增 `test_auth.py`, 在 `tests/` 新增 `test_auth_cli.py`, 并调整现有夹具: `tests/conftest.py` 的 `client` 默认先以 `admin` 登录, 另提供未登录的 `anon_client`; `tests/support/api.py` 的 `Api` 增加 `login()` / `logout()` / `session()` / `occupy()` / `admin_sessions()` / `admin_kick()`. 宽限与到期把配置调到秒级以下 (如 `auth_seat_grace_s=0.3`, `auth_session_ttl_s=1`).

| 用例 | 期望 |
| --- | --- |
| 正确账号密码 | `200`, `mode=active`, `grace_s=300`, 响应带 `HttpOnly` `SameSite=Strict` Cookie, 库中只有令牌哈希 |
| 错误密码 / 未知账号 | 均为 `401 AUTH_INVALID_CREDENTIALS`, 文案相同 |
| 未登录访问 `/api/v1/state`, 写命令, `/api/v1/pose-assets/*`, `/preview` | `401 AUTH_REQUIRED`; `WS /api/v1/stream` 以 `4401` 关闭 |
| 白名单 | `/api/v1/health`, 静态 SPA 无需登录 |
| 同账号第二处登录 | 第二处 `mode=watch`, `occupied_by` 指向第一处; 写命令与 `operator/claim` 返回 `403 ACCOUNT_WATCH_ONLY` |
| 第一处退出 | 第二处收到 `session` 消息 `account_free=true`, `release_reason="logout"`, `mode` 仍为 `watch`; `occupy` 后 `active` |
| 并发 `occupy` | 一个成功, 另一个 `409 ACCOUNT_IN_USE` |
| 占用者断线 < 宽限 (默认 300 s, 配置可改) 后重连 | 仍为占用者, 租约规则不变 |
| 占用者断线 > 宽限, 无人接手, 再重连 | 自动恢复 `active` |
| 占用者断线 > 宽限, 另一处 `occupy`, 原处重连 | 原处 `watch`; 原处标签页若持有租约, 已被移交或置空 |
| 服务端踢出占用会话 (按 `session_id` 或 `account`) | 被踢会话 WS 以 `4401 AUTH_SESSION_KICKED` 关闭, 后续 REST 返回 `401 AUTH_SESSION_KICKED`; 租约立即移交/置空; 另一只读会话立即收到 `account_free=true`, `release_reason="kicked"`; 被踢者不会自动恢复占用 |
| 服务端踢出鉴权 | 非本机 IP 或缺失 / 错误管理令牌调用 `/api/v1/admin/auth/*` 返回 `403 ADMIN_LOCAL_ONLY` |
| 会话到期 | 已建立的 WS 以 `4401 AUTH_SESSION_EXPIRED` 关闭; 占用释放 (`release_reason="expired"`); 浏览器 Cookie 已过期 → REST `401 AUTH_REQUIRED`, 仍携带旧令牌 → `401 AUTH_SESSION_EXPIRED`; 录制不受影响 |
| `rp-app auth` CLI | `sessions` 列出占用者 / 只读会话与占用行; `kick --account` 踢出占用者并使其后续请求 `401 AUTH_SESSION_KICKED`; 未知会话, 错误令牌返回退出码 `1` 并打印后端文案; 缺令牌文件, 后端未运行返回 `2`; `--session` 与 `--account` 互斥 |
| 同一浏览器两个标签页 | 同一会话; 租约在两者间按原规则「接管」 |
| 后端重启 | 未到期会话仍有效，沿用持久化的保留截止时间，已到期则释放 |
| 切换独立后端 / worktree / mock | Cookie 各自保留，登录和退出不覆盖其他数据库的凭据 |
| 旧共享 Cookie 升级 | 验证后迁移到专属 Cookie，保持原会话到期时间 |
| 退出登录 | `204`, Cookie 清除, 该会话全部 WS 以 `4401` 关闭, 再次退出仍 `204` |
| 契约 | `export_schemas` 输出包含 `/api/v1/auth/*` 与 `SessionMessage`, `test_schemas.py` 覆盖 |

## 14. 已确认决策与远期待定

| # | 问题 | 状态与结论 |
| --- | --- | --- |
| 1 | 离线宽限时间与服务端强释放 | **已确认**: 默认 **5 分钟 (300 s)**, `RP_APP_AUTH_SEAT_GRACE_S` 可配置; 支持**服务端主动踢出** (`AuthService.kick_*` + 仅本机管理端点 + `rp-app auth` CLI) |
| 2 | 会话到期时是否为正在录制的会话延期 | **已确认**: 不延期. 到期只影响网页, 录制与遥操继续 |
| 3 | `GET /api/v1/pose-assets/*` 是否需要登录 | **已确认**: 需要. 页面登录后才会请求 |
| 4 | 将来账号平台的认证方式 (账号密码透传 / OAuth / 令牌交换) | **远期待定**: 待外部账号管理平台设计确定, 本设计通过 `AccountProvider` 隔离协议差异 |
