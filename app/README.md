# 数据采集系统 | 文档总览

本文档是 `app` 数据采集系统文档的总入口. 原有长文已按阅读目的拆为独立 Part, 并补充了工程结构与技术栈基线; 请按需阅读单篇, 或按推荐顺序从启动, 系统事实, 业务流程读到前后端设计与工程落地.

## Part 导览与关联

| Part | 内容 / 适用场景 | 与其他 Part 的关系 |
| --- | --- | --- |
| [**I 启动与现场准备**](./docs/01-startup.md) | 原第 1 节: 从机器人上电到系统进入可录制状态. 适用于现场操作员; 系统尚未就绪时从这里开始. | 实际操作入口; 技术原理见 Part II, 录制业务见 Part III. |
| [**II 数据链路与系统事实**](./docs/02-data-flow.md) | 原第 2 节: 输入, 处理, 发布, 录制, 落盘与观测的完整数据链路. 理解系统行为, 定位数据或网络问题时查阅. | 系统事实底座, 为启动排查, 业务规则及前后端设计提供依据. |
| [**III 业务流程与数据生命周期**](./docs/03-workflow.md) | 原第 3 节: 单段采集, 批次管理, 回传, 质检, 回溯与异常处置. 现场采集业务的主流程; 以 Part I 就绪为前置. | 依赖 Part I 的就绪条件和 Part II 的数据事实, 并由 Part IV / V 落地. |
| [**IV 前端交互与产品边界**](./docs/04-frontend.md) | 原第 4 节: 页面结构, 采集页, 数据页, 设置页, 任务页及前后端职责. 适用于产品与前端实现; 业务语义以 Part III 为准. | 把 Part III 的业务规则转化为页面和交互, 并定义 Part V 的能力需求. |
| [**V 后端功能与交付方案**](./docs/05-backend.md) | 原第 5 节: 后端架构, 模块, 状态, 接口, 部署, 测试与交付. 适用于后端设计与实现. | 实现 Part IV 所需能力, 遵循 Part II 的技术事实和 Part III 的业务语义. |
| [**VI 工程结构与技术栈**](./docs/06-engineering.md) | 生产代码目录落点, 前后端技术栈选型, 环境边界与开发部署形态. 适用于初始化工程与前后端开发. | 承接 Part IV 与 Part V 的设计, 将原型与架构方案落为生产工程. |

> **生产技术栈速览** (详见 [Part VI](./docs/06-engineering.md)): 前端位于 `app/frontend/web/`, 采用 **React 19 + TypeScript + Vite 8 + CSS Tokens / CSS Modules**, 构建使用 **Node.js 24 LTS**. 后端位于 `app/backend/`, 采用 **Python 3.10+ (`asyncio`) + FastAPI + Uvicorn + Pydantic v2 + SQLite (WAL) + `httpx` / `websockets` (反代) + 独立 ROS 2 Humble 探针子进程**.

## 本地管理员体验

当前尚无远程管理服务。默认使用 `admin` / `admin` 登录本地管理账户。
在“任务”页首次点击“同步”，创建唯一的两段体验任务。任务选择、采集、验收、批次收尾、回传、质检及归档均沿用正常流程。重复同步与重启保留任务及进度。

真机与 `--mock` 默认都使用该本地任务。`--mock` 额外启用模拟硬件和数据页示例数据。
如需八任务开发夹具，显式设置 `RP_TASK_SOURCE=mock`。
真机模式不会生成示例录制，数据页仍会显示所配置目录与数据库中已有的真实或历史记录。共用状态栏的“待录制”表示设备空闲。

## 快速启动

以下命令均以仓库根目录为起点. 完整开发命令, 类型生成, 测试与环境变量说明见 [Part VI 6.4](./docs/06-engineering.md#64-开发与部署形态).

**1. 准备依赖并构建前端** (首次运行或前端代码变更后执行):

```bash
cd app/backend && uv sync --locked
```

```bash
cd app/frontend/web && pnpm install --frozen-lockfile && pnpm run build
```

**2. 模拟模式启动** (不连接实机机器人, 单入口访问 `http://127.0.0.1:8090`):

```bash
cd app/backend && uv run rp-app --mock --port 8090
```

**3. 真机模式启动** (采集电脑已按 [Part VI 6.4](./docs/06-engineering.md#64-开发与部署形态) 配好环境与机器人免密 SSH 后, 每次启动前仅需手动完成以下现场操作):

- [1.2 机器人上电](./docs/01-startup.md#12-机器人上电) (使用 EGO 相机时先拔 USB 再上电, 启动完成后插回)
- [1.5 接入采集设备](./docs/01-startup.md#15-接入采集设备) (PN-Link 接线穿戴与 DJ06 蓝牙, 或 PICO PC Service 与头显校准)

> 其余步骤([1.3 板端驱动与录制服务启停](./docs/01-startup.md#13-启动板端驱动与录制服务)——启动时输入一次性 `robo` sudo 密码, 电机使能/复位/推理, DDS 网卡白名单自检修复, 电脑端遥操启动与数据回传)均可直接在网页端触发.

```bash
cd app/backend && uv run rp-app --port 8090
```

**4. 前端开发热更新联调** (先启动上方后端 8090, 再运行 Vite 访问 `http://127.0.0.1:5173`):

```bash
cd app/frontend/web && pnpm dev
```

## 推荐阅读路径

- **现场采集**: Part I → Part III; 遇到链路或数据状态疑问时查 Part II.
- **理解系统**: Part II → Part I / Part III, 先建立数据流与系统边界, 再看操作和业务规则.
- **产品与研发**: Part III → Part IV → Part V → Part VI; 同时以 Part II 校验技术事实.

```mermaid
flowchart LR
    F["Part II\n数据链路与系统事实"] --> A["Part I\n启动与现场准备"]
    F --> B["Part III\n业务流程与数据生命周期"]
    A --> B
    B --> C["Part IV\n前端交互与产品边界"]
    B --> D["Part V\n后端功能与交付方案"]
    F --> C
    F --> D
    C --> D
    C --> E["Part VI\n工程结构与技术栈"]
    D --> E
```

## 维护约定

- 本页负责文档导航, Part 关系, 阅读建议与快速启动入口; 详细操作, 设计内容与完整工程参考维护在对应 Part 文件中.
- Part I–V 对应原 README 的第 1–5 节, 编号尽量沿用, 便于已有交叉引用和讨论定位; Part VI 为新增的工程落地基线.
- 跨 Part 的业务语义以 Part III 为准; 系统链路与状态事实以 Part II 为准; 工程目录与技术栈选型以 Part VI 为准.
