# Part VI | 工程结构与技术栈

[← 返回总览](../README.md)

[← 上一 Part: 后端功能与交付方案](./05-backend.md)

- **目标**: 明确 `app` 生产代码的目录落点, 前后端技术栈选型, 环境边界与开发部署形态.
- **输入**: Part IV 的前端交互边界, Part V 的后端模块设计, `app/frontend/DESIGN.md` 视觉规范及 `app/frontend/docs/` 模块设计文档.
- **输出**: 可直接据此初始化前后端工程和联调的工程基线.
- **关联**: 业务语义以 Part III 为准, 页面交互以 Part IV 和 `app/frontend/docs/*/design.md` 为准, 后端模块与接口契约以 Part V, `app/backend/docs/capture.md`, `app/backend/docs/data.md` 和 `app/backend/docs/tasks.md` 为准.

## 6 工程结构与技术栈

本节面向**前端和后端开发者**, 将 Part IV 与 Part V 的产品与架构设计落为可构建, 可测试, 可现场离线部署的生产工程方案. 核心原则是**原型与生产隔离, 后端与 `rp_teleop` 环境隔离, 现场部署极简**.

### 6.1 目录规划与边界

生产代码统一落在 `app/` 下, 与设计文档和静态原型分目录存放, 不修改 `rp_teleop/` 和根仓库 `unified_teleop/` 的既有行为:

```text
app/
├── README.md                   # 文档总览与导航
├── docs/                       # Part I–VI 系统设计与工程文档
├── frontend/
│   ├── DESIGN.md               # 视觉与交互规范
│   ├── assets/                 # 品牌标识, Barlow 字体, 线框图
│   ├── docs/                   # 各功能模块设计文档与静态原型 (仅用于设计与交互评审)
│   └── web/                    # 前端生产工程 (Vite + React + TypeScript)
│       ├── package.json
│       ├── pnpm-lock.yaml
│       ├── tsconfig.json
│       ├── vite.config.ts
│       ├── src/
│       │   ├── app/            # 外壳, 侧边导航, 路由, 全局状态栏, API / WS 客户端
│       │   ├── shared/         # DESIGN.md tokens 与基础样式, 弹窗/焦点原语, 通用组件
│       │   └── features/       # tasks / capture / data / settings 业务页面模块
│       ├── tests/              # 组件测试与端到端测试
│       └── dist/               # 生产构建产物 (不入版本库, 由后端 B1 静态托管)
└── backend/                    # 后端生产工程 (独立 uv / Python 项目)
    ├── pyproject.toml          # 独立依赖与配置, 不污染根项目和 rp_teleop/.venv
    ├── uv.lock                 # 后端依赖锁文件
    ├── src/rp_app/             # 按 Part V §5.17 划分 B1–B11 模块
    │   ├── gateway/            # B1: REST, WebSocket, 操作端令牌, 预览/回放反代, 静态托管
    │   ├── hub/                # B2: 状态中枢 (全量快照 + 增量推送)
    │   ├── teleop/             # B3: 遥操进程管理, 档位 A/B 桥接, 日志解析, 遥测
    │   ├── robotlink/          # B4: SSH 通道 + probe/ (独立 ROS 2 Humble 探针进程)
    │   ├── readiness/          # B5: 就绪检查项注册, 人工确认, 一键诊断与修复
    │   ├── workflow/           # B6: 批次, 段状态机, 步骤推导, 软/硬守卫, 验收
    │   ├── library/            # B7: 板端与本机合并, 阶段与下一步动作推导, 待办计数
    │   ├── qc/                 # B8: L1–L4 清单, 结论校验, Rerun 回放查看器管理
    │   ├── jobs/               # B9: 长任务队列, 资源锁, 执行体 (transfer / replay / cleanup / smooth)
    │   ├── store/              # B10: SQLite(WAL), 设置, 配置覆盖层生成
    │   ├── tasks/              # B11: 账号会话, 任务镜像同步, 进度与视图推导, 上报队列
    │   └── platform/           # 任务平台适配器: 客户端协议, 模拟平台 (夹具), HTTP 客户端 (预留)
    ├── data/                   # 运行数据 (app.db, overlays/, jobs/, logs/, 不入版本库)
    └── tests/                  # 日志契约测试, 假遥操, 假机器人, 状态机与任务引擎测试
```

#### 目录与职责边界

| 目录 | 定位 | 边界约定 |
| --- | --- | --- |
| `app/frontend/docs/` | 模块设计文档与静态原型 | 存放各功能模块的 `design.md` 与可点击静态原型 (`prototype/`, 保持无构建可独立打开, 仅作设计与交互参考, 不直接改成生产代码) |
| `app/frontend/web/` | 生产前端工程 | 承载统一 SPA (任务 / 采集 / 数据 / 设置); 复用 `app/frontend/assets/` 的字体与标识, 打包输出到 `dist/` |
| `app/backend/` | 生产后端工程 | 独立 `pyproject.toml` 与 `.venv`; 通过导入标准库工具或子进程调用复用 `rp_teleop`, 不改写 `rp_teleop` 运行时 |
| `app/backend/data/` | 本机运行态目录 | 存放 SQLite 数据库, 配置覆盖层, 任务与运行日志; 与 `recordings/` 分离, 加入 `.gitignore` |

### 6.2 前端技术栈

**核心选型**: `React 19 + TypeScript + Vite 8 + CSS Tokens / CSS Modules`

| 层次 | 选型 | 职责与约定 |
| --- | --- | --- |
| UI 框架 | **React 19** | 声明式组件树, 承载任务, 采集, 数据, 设置四个页面及质检工作区 |
| 语言与契约 | **TypeScript** | REST 类型从 FastAPI 的 OpenAPI 生成, 覆盖命令回执, `409 confirm_required` 及统一错误结构. `/api/v1/stream` 的 `snapshot / delta / event` 类型从后端单独导出的 JSON Schema 生成 |
| 构建工具 | **Vite 8** | 开发期代理 `/api`, `/preview`, `/replay`, 并为 `/api` 和 `/preview` 启用 WebSocket 代理. 生产期构建为纯静态 `dist/` (含本地字体, 图标与标定示意图), 零外网 / CDN 依赖 |
| 路由 | **React Router** | 轻量单页路由 (`tasks` / `capture` / `data` / `settings` 及质检工作区), 不引入 SSR 框架 |
| 状态与通信 | **Zustand + 原生 `fetch` / `WebSocket`** | 单一 store 承接后端推送的权威状态与版本号 `rev`, 配合细粒度 selector 避免 200 ms 遥测刷新打断输入与焦点; 写命令统一封装幂等 `command_id` 与软限制二次确认流程 |
| 样式体系 | **CSS Tokens + CSS Modules** | 直接沿用 `DESIGN.md` 与原型沉淀的 `--rp-*` / `--cp-*` CSS 变量体系, 不强套 Ant Design / MUI 等重样式组件库 |
| 无障碍交互原语 | **轻量 Headless 原语 (如 Radix UI)** | 用于对话框, 弹层菜单, 单选组等需要严格焦点陷阱, `Esc` 归位与方向键导航的场景, 保持 100% 自定义视觉 |
| 测试 | **Vitest + Testing Library + Playwright** | 覆盖视图模型渲染, 软/硬限制交互, 快捷键与焦点管理, 以及操作端 / 只读端端到端回归 |

前端类型生成同时读取 OpenAPI 与 WebSocket 消息 Schema. 联调和构建检查先从当前后端模型导出并重新生成类型, 再运行 `tsc --noEmit`.

#### 选型理由

1. **匹配"前端无逻辑, 视图模型驱动"架构**: Part V 5.4 明确后端下发 `mode`, `step`, `primary`, `actions`, `banners` 与 `reason`, 前端只渲染并提交意图. TypeScript 配合后端 Pydantic Schema 生成类型, 可在编译期拦截前后端字段漂移.
2. **避免手写 DOM 拼接随页面扩展失控**: 现有采集页原型已涵盖复杂手风琴清单, 局部表单状态, 模态预览, 快捷键与焦点保持; 后续叠加数据页批量表格, 行级回传进度, 侧滑详情抽屉, 两阶段删除确认与质检工作区后, 声明式组件 + headless 焦点原语比手写模板字符串与手动 DOM diff 更稳健.
3. **完整保留 `DESIGN.md` 与原型视觉**: 原型已打磨好品牌蓝 `#0A3C96` 色阶, 竖向步骤轨, 设备单选卡与分组列表样式. 使用 CSS Tokens + CSS Modules 可直接迁移原型样式资产, 避免对抗重型组件库的默认主题.
4. **满足采集现场离线要求**: 生产构建为纯静态产物, 运行时直接由后端托管, 不依赖外网 CDN, 也不需要现场机器安装 Node.js.

### 6.3 后端技术栈

**核心选型**: `Python 3.10+ (asyncio) + FastAPI + Uvicorn + Pydantic v2 + SQLite (WAL) + httpx / websockets (反代) + 独立 ROS 2 Humble 探针子进程`

| 层次 / 模块 | 选型 | 职责与约定 |
| --- | --- | --- |
| 运行时与包管理 | **Python 3.10+ (`asyncio`) + `uv`** | 与根仓库和 `rp_teleop` 保持同一语言与工具链, 独立 `app/backend/pyproject.toml` 隔离依赖 |
| B1 接入网关 | **FastAPI + Uvicorn** | 提供 REST `/api/v1/*`, WebSocket `/api/v1/stream`, 操作端令牌校验, REST OpenAPI 导出以及前端 `dist/` 静态托管 |
| B1 预览与回放反代 | **`httpx` + `websockets`** | `/preview/*` 代理 Viser 的 HTTP 与 WebSocket. `/replay/*` 代理 Rerun 查看器页面与静态资源, 并由 B1 通过同源 HTTP 路由提供已校验的 `.rrd` 数据流 |
| 数据模型与契约 | **Pydantic v2** | 定义状态域快照, 视图模型, 命令请求/回执, 守卫确认体和统一错误结构. 从 B2 实际序列化的 `snapshot / delta / event` 消息模型显式导出 JSON Schema, 供前端生成类型 |
| B2 状态中枢 | **进程内 `asyncio` 事件/快照总线** | 维护权威内存快照, 单调版本号 `rev` 与订阅队列, 向全部 WS 连接广播 `snapshot / delta / event`; 单机单实例无需 Redis |
| B3 遥操服务 | **`asyncio.create_subprocess_exec`** | 启动 `run_pnlink.sh` / `run_pico_controller.sh`, 档位 A 通过管道 stdin 注入按键并逐行解析 stdout 日志与 `logs/performance/*.log` |
| B4 机器人链路 (SSH) | **复用 `rp_teleop` 标准库工具** | 导入 `rp_teleop/src/rp_teleop/recording/transfer.py` (`list_recordings`, `Remote.query`, `deletion_plan`, `delete_recording`, `transfer_lock`). B4 / B7 / B9 在线程池或子进程执行同步 SSH 与文件操作. 同一清理操作的锁、校验和删除在同一工作单元内执行 |
| B4 机器人链路 (ROS) | **独立 ROS 2 Humble 探针子进程** | 使用系统 `/usr/bin/python3` 加载 Humble 与 `CAPTURE_SETUP`, 订阅 `/recording/status` 并承接 `takeover_stop`; 通过本机 IPC (Unix Socket 或 JSON Lines) 与主后端通信 |
| B9 任务引擎 | **进程内 `asyncio` 调度器 + 子进程 + SQLite** | 管理 `transfer`, `replay_build`, `cleanup_*`, `smooth`, `prepare_replay_env` 的排队, 资源锁 (`local-root` / `robot-ssh` / `session`), 录制闸门与重启恢复 (`running -> interrupted`), 无需 Celery |
| B10 存储与配置 | **SQLite (WAL) + `aiosqlite` / `sqlite3` + `PyYAML`** | 存储批次, 运行记录, 段验收, 标记, 质检, 归档, 确认与任务记录; 版本化 SQL 迁移; 生成不可变配置覆盖层 (`data/overlays/<hash>/`), 仓库配置文件保持只读 |
| 测试 | **`pytest` + `pytest-asyncio` + `httpx`** | 覆盖日志契约测试, 假遥操脚本, 假机器人目录, 状态机与守卫测试, 任务引擎并发与恢复测试 |

B8 将已校验的回放缓存与查看器会话绑定, 在 `.venv-replay` 中用 `rerun --serve-web --bind 127.0.0.1 --web-viewer-port <port> <同源 .rrd URL>` 托管查看器. Rerun 0.33.1 将 HTTP URL 交给浏览器加载, 以本地文件路径启动时则会另开 gRPC 服务供本机工具使用.

B1 返回同源 iframe 地址 `/replay/<viewer_id>/viewer/`, 将其 `url` 参数设为当前浏览器入口下 `/replay/<viewer_id>/recording.rrd` 的完整 HTTP(S) URL. 开发代理须保留浏览器入口的主机和端口. B1 将查看器页面及相对资源转发到内部 Web 端口, 并按有效会话从本机文件流式返回 `.rrd`. 联调须从采集电脑及另一台局域网机器打开同一段回放, 确认可加载录制且请求均经过当前入口.

#### 选型理由

1. **零重写复用 `rp_teleop` 已验证规则**: `transfer.py` 的删除计划, 文件指纹校验, 传输锁和远端查询均仅依赖 Python 标准库. 后端采用 Python 3.10+ 可直接导入复用, 保证网页与 `./record` 行为完全一致, 不存在两套规则漂移.
2. **与仓库生态一致**: 根仓库与 `rp_teleop` 均为 Python 3.10+ / `uv` / `pytest`, 团队无需维护多套后端语言栈.
3. **天然适配 IO 密集编排与实时推送**: 高频运动学计算仍在独立的 `rp_teleop` 五进程中完成; 后端核心工作是子进程管道控制, 日志流解析, SSH/rsync 长任务调度, 本机 IPC 与 WebSocket 广播, `asyncio` + FastAPI 正是最匹配的模型.
4. **单机部署零外部中间件**: 采集电脑单机单实例部署, SQLite (WAL) + 进程内状态中枢 + 进程内任务引擎不依赖 PostgreSQL, Redis, RabbitMQ 或 Nginx, 现场故障面最小, 一条命令即可拉起.
5. **环境彻底隔离**: ROS 探针作为独立系统 Python 子进程运行, 后端主进程使用独立 `uv` 环境, `rp_teleop` 保持自身 `.venv`, 回放保持 `.venv-replay`, 任一环境异常互不牵连.

### 6.4 开发与部署形态

```mermaid
flowchart LR
    subgraph DEV["开发联调"]
        D_FE["Vite Dev Server<br/>HMR + /api、/preview、/replay 代理"] --> D_BE["FastAPI / Uvicorn<br/>(app/backend)"]
    end
    subgraph PROD["现场运行 (采集电脑 · 单入口)"]
        P_BR["浏览器<br/>http://127.0.0.1:&lt;port&gt;"] <-->|"同源 HTTP / WS"| P_BE["FastAPI / Uvicorn<br/>托管 web/dist + API + 反代"]
        P_BE <--> P_PR["ROS 探针<br/>系统 Python + Humble"]
        P_BE <--> P_TP["rp_teleop<br/>独立 .venv"]
        P_BE --> P_OF["离线工具<br/>transfer / replay / smooth"]
    end
```

#### 环境要求对照

| 机器角色 | 必需环境 | 说明 |
| --- | --- | --- |
| 开发 / 构建机 | Python 3.10+, `uv`, **Node.js 24 LTS**, `pnpm` | 前端 `package.json` 将 Vite 限定在 8.x, `engines.node` 设为 `^24.0.0`, 提交 `pnpm-lock.yaml` 并用 `pnpm install --frozen-lockfile` 安装 |
| 采集现场电脑 (Ubuntu 22.04) | Python 3.10+, `uv`, ROS 2 Humble + `CAPTURE_SETUP`, `rsync`, 免密 SSH (无口令密钥 + `known_hosts`, `robo` 不配置免密 sudo) | 部署预构建的 `dist/` 和预装的 Python 环境, 现场由后端直接托管静态资源 |

离线交付前, 在目标机按对应锁文件准备 `app/backend/.venv`, `rp_teleop/.venv` 和 `rp_teleop/.venv-replay`. 遥操环境包含现场所用设备的依赖, 回放环境包含 `replay` extra. 如果沿用会执行依赖同步的 `uv run` 启动脚本, 同步所需的解释器和依赖缓存也要随部署准备. 验收时保留机器人链路并断开外网, 以 `UV_OFFLINE=1` 启动后端和遥操, 用未生成缓存的本机录制验证首次回放.

#### 本机录制接口安装

板端录制使用 schema 6。本仓库的 `interfaces/capture_recorder` 只生成 ROS 消息与服务类型，包含 `RecordingStatus`、`VideoPacket`、`VectorSample`、`StartRecording` 和 `StopRecording`，不会构建或启动机器人控制、录制器或 EGO 驱动。接口定义快照固定来源见 `app/backend/tests/fixtures/wbc_v6/README.md`。

采集电脑需安装 ROS 2 Humble、`rosidl` 生成依赖、CMake、C/C++ 编译器与 Python 3.10 ROS 环境。首次构建或接口定义更新后，从仓库根目录运行

```bash
bash scripts/build_capture_interfaces.sh
```

默认产物位于 `install/capture_interfaces/`，该路径已加入 Git 忽略。构建脚本结束前会在新安装环境中导入并检查五种接口的 ROS 类型支持。本构建固定针对 ROS 2 Humble 与系统 Python 3.10。更换采集电脑架构后需在目标电脑重新构建，不要复制机器人 ARM64 的安装产物。

App ROS 探针和 `rp_teleop` 启动器会优先读取 `CAPTURE_SETUP`，再发现仓库内的默认安装，最后才接受当前进程已经加载的完整接口。五种接口任一缺失或类型支持加载失败都会报错。自定义安装可设置

```bash
export CAPTURE_SETUP=/absolute/path/to/install/capture_interfaces/setup.bash
```

只运行模拟模式、或明确禁用录制时，不要求安装采集接口。

#### 常用命令

以下命令在对应子目录执行 (`app/backend/` 或 `app/frontend/web/`):

| 场景 | 目录 | 命令 | 说明 |
| --- | --- | --- | --- |
| 安装后端依赖 | `app/backend` | `uv sync --locked` | 按 `uv.lock` 创建独立 `.venv` |
| 模拟模式启动 | `app/backend` | `uv run rp-app --mock --port 8090` | 启用无硬件 B3/B4 模拟适配器, 并托管 `web/dist` |
| 真机模式启动 | `app/backend` | `uv run rp-app --port 8090` | 默认仅监听 `127.0.0.1`; 局域网访问需显式加 `--host 0.0.0.0 --allow-lan`, 写操作仍受单操作端租约控制 |
| 查看 / 踢出登录会话 | `app/backend` | `uv run rp-app auth sessions` · `uv run rp-app auth kick --account admin` | 仅限服务端本机, 经本机管理令牌调用运行中的后端; 参数与输出见 [auth.md §5.2](../backend/docs/auth.md#52-服务端踢出入口-仅本机管理通道--cli) |
| 后端测试 | `app/backend` | `uv run pytest -v` | 运行日志契约, 假遥操, SSH Trigger, 覆盖层, SQLite 与工作流测试 |
| 安装前端依赖 | `app/frontend/web` | `pnpm install --frozen-lockfile` | 按 `pnpm-lock.yaml` 安装 (需 Node.js 24 LTS) |
| 导出并生成 TS 类型 | `app/frontend/web` | `pnpm run gen:types` | 导出 `openapi.json` 与 `ws-stream.schema.json` 并生成 `.d.ts` (使用临时目录, 不污染 `backend/data`) |
| 前端开发联调 | `app/frontend/web` | `pnpm dev` | 启动 Vite `127.0.0.1:5173`, 代理 `/api`, `/preview`, `/replay` 到后端 |
| 前端类型检查 | `app/frontend/web` | `pnpm run typecheck` | 执行 `tsc --noEmit` |
| 前端组件测试 | `app/frontend/web` | `pnpm test` | 执行 `vitest run` |
| 前端生产构建 | `app/frontend/web` | `pnpm run build` | 先 `tsc --noEmit`, 再打包纯静态产物到 `app/frontend/web/dist/` |

`rp-app` 支持的 CLI 参数: `--host`, `--port`, `--mock`, `--allow-lan`, `--data-dir`. 子命令 `rp-app auth sessions` / `rp-app auth kick (--session <id> | --account <name> [--all])` 用 `--port`, `--mock`, `--data-dir` 定位运行中的后端.

登录: 网页需先登录 (本期内置账号 `admin` / `admin`, 模拟模式同样要求登录), 会话 12 小时; 详见 [auth.md](../backend/docs/auth.md).

#### 环境变量参考

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `RP_APP_HOST` / `RP_APP_PORT` | `127.0.0.1` / `8090` | 后端监听地址与端口 (CLI `--host` / `--port` 优先) |
| `RP_APP_MOCK` | 未启用 | 设为 `1` / `true` / `yes` 时启用模拟模式 |
| `RP_APP_ALLOW_LAN` | 未启用 | 设为 `1` / `true` / `yes` 时允许非回环地址访问 (仍保持单操作端租约) |
| `RP_APP_DATA_DIR` | 真机 `app/backend/data/production`，模拟 `app/backend/data/mock` | SQLite (`app.db`), 配置覆盖层与运行日志目录. 如需继续使用旧数据，先核对其来源，再以 `--data-dir` 或本变量显式指定原目录 |
| `RP_APP_AUTH_SESSION_TTL_H` / `RP_APP_AUTH_SEAT_GRACE_S` | `12` / `300` | 登录会话有效期 (小时, 不滑动) / 占用者全部断线后保留账号占用的秒数 (`0` 立即释放) |
| `RP_APP_ADMIN_PASSWORD` / `RP_APP_ADMIN_TOKEN` | `admin` / 自动生成 | 内置 `admin` 密码 / 固定本机管理令牌 (默认每次启动随机生成并写入 `<data_dir>/admin.token`, `0600`)。真机模式启用 LAN 时必须配置非空且不同于 `admin` 的密码，否则拒绝启动 |
| `RP_APP_TAKEOVER_STOP` | 未启用 | 验证板端支持按 `session_id` 停止非本客户端发起的录制后，设为 `1` 启用真机网页接管停止 |
| `RP_TELEOP_DIR` | `<repo>/rp_teleop` | `rp_teleop` 目录路径 |
| `CAPTURE_SETUP` | 空 (优先发现仓库 `install/capture_interfaces/setup.bash`，其次检查当前 ROS 环境) | 本机 ROS 2 Humble 完整 `capture_recorder` 接口 `setup.bash` 路径 |
| `ROS_DOMAIN_ID` / `RMW_IMPLEMENTATION` | `0` / `rmw_fastrtps_cpp` | 遥操, ROS 探针与板端 Trigger 调用共用的 DDS 配置 |
| `RP_ROBOT_USER` / `RP_ROBOT_HOST` / `RP_ROBOT_PORT` | 取自 `rp_teleop/configs/recording_transfer.json` | 覆盖板端 SSH 登录账号, 主机与端口 |
| `RP_ROBOT_REMOTE_ROOT` | 取自 `recording_transfer.json` | 覆盖板端录制目录 (`df` 磁盘检查与录制库使用) |
| `RP_ROBOT_DEPLOY_DIR` | `/home/robo/rp1_deploy_wbc` | 板端部署目录 (用于网页板端服务启停与分步使能 Trigger 调用) |
| `RP_ROBOT_SESSIONS` | `inference_session,joy_session,dexhand_session,capture_session` | 板端服务启停/状态检查的目标 `screen` 会话列表 (逗号分隔) |
| `RP_ROBOT_ROS_SETUP` | `/opt/ros/jazzy/setup.bash` | 板端 ROS 2 环境脚本路径 |
| `RP_ROBOT_DDS_PROFILE` | `assets/rt_fastdds_profile.xml` | 板端 Trigger 调用使用的 Fast DDS profile (相对 `RP_ROBOT_DEPLOY_DIR` 或绝对路径) |
| `RP_TASK_SOURCE` | 真机 `disabled`，`--mock` 模式 `mock` | `disabled` 保留本地采集且不生成演示任务，`mock` 读写本机演示夹具，`platform` 预留给尚未接入的任务平台。真机使用演示任务需显式设置 `RP_TASK_SOURCE=mock`。其余参数见 [tasks.md §1.3](../backend/docs/tasks.md#13-运行参数-configpy) |
| `RP_BACKEND_ORIGIN` | `http://127.0.0.1:8090` | 仅前端 Vite `pnpm dev` 使用, 指定后端代理目标 |

### 6.5 工程实施顺序

在 Part V 5.18 分期交付的基础上, 建议按以下顺序落地生产工程:

1. **P0 工程底座**: 初始化 `app/backend/` (B1 骨架, B2 状态中枢, B10 SQLite 与迁移, 静态托管与反代) 与 `app/frontend/web/` (Vite + React + TS, 外壳与侧边导航, 全局状态栏, WS 客户端, `DESIGN.md` tokens).
2. **业务模块落地**:
   - 按硬件解耦优先 (Part V 5.18 默认顺序): **P1 数据页** (B4-SSH, B7, B8, B9, B10) → **P2 设置与诊断** (B5 诊断, 覆盖层) → **P3 采集页** (B3 档位 A, B4-ROS 探针, B5 就绪, B6) → **P4 增强** (档位 B 控制接口, 孤立录制接管强化, 回放按时刻跳转).
   - 当前已完成 P0 底座与 P3 采集页 (`app/frontend/web/src/features/capture/` + `app/backend/src/rp_app/`), 后续按序补齐 P1 数据页与 P2 设置页.
   - **任务模块** (设计待审阅, 见 [tasks.md §12.1](../backend/docs/tasks.md#121-分期)) 只依赖已完成的 P0 + P3, 可与 P1 / P2 并行: T1 镜像与任务页 → T2 要求预填与进度上报 → T3 接入真实账号与任务平台 (依赖平台上线).


[← 返回总览](../README.md)

[← 上一 Part: 后端功能与交付方案](./05-backend.md)
