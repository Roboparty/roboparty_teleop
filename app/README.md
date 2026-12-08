# 数据采集系统 | 文档总览

本文档是 `app` 数据采集系统文档的总入口. 原有长文已按阅读目的拆为独立 Part, 并补充了工程结构与技术栈基线; 请按需阅读单篇, 或按推荐顺序从启动, 系统事实, 业务流程读到前后端设计与工程落地.

## Part 导览与关联

| Part | 内容 / 适用场景 | 与其他 Part 的关系 |
| --- | --- | --- |
| [**I 启动与现场准备**](./docs/01-startup.md) | 原第 1 节: 从机器人上电到系统进入可录制状态. 适用于现场操作员; 系统尚未就绪时从这里开始. | 实际操作入口; 技术原理见 Part II, 录制业务见 Part III. |
| [**II 数据链路与系统事实**](./docs/02-data-flow.md) | 原第 2 节: 输入, 处理, 发布, 录制, 落盘与观测的完整数据链路. 理解系统行为, 定位数据或网络问题时查阅. | 系统事实底座, 为启动排查, 业务规则及前后端设计提供依据. |
| [**III 业务流程与数据生命周期**](./docs/03-workflow.md) | 原第 3 节: 单段采集, 批次管理, 回传, 质检, 回溯与异常处置. 现场采集业务的主流程; 以 Part I 就绪为前置. | 依赖 Part I 的就绪条件和 Part II 的数据事实, 并由 Part IV / V 落地. |
| [**IV 前端交互与产品边界**](./docs/04-frontend.md) | 原第 4 节: 页面结构, 采集页, 数据页, 设置页及前后端职责. 适用于产品与前端实现; 业务语义以 Part III 为准. | 把 Part III 的业务规则转化为页面和交互, 并定义 Part V 的能力需求. |
| [**V 后端功能与交付方案**](./docs/05-backend.md) | 原第 5 节: 后端架构, 模块, 状态, 接口, 部署, 测试与交付. 适用于后端设计与实现. | 实现 Part IV 所需能力, 遵循 Part II 的技术事实和 Part III 的业务语义. |
| [**VI 工程结构与技术栈**](./docs/06-engineering.md) | 生产代码目录落点, 前后端技术栈选型, 环境边界与开发部署形态. 适用于初始化工程与前后端开发. | 承接 Part IV 与 Part V 的设计, 将原型与架构方案落为生产工程. |

> **生产技术栈速览** (详见 [Part VI](./docs/06-engineering.md)): 前端位于 `app/frontend/web/`, 采用 **React 19 + TypeScript + Vite 8 + CSS Tokens / CSS Modules**, 构建使用 **Node.js 24 LTS**. 后端位于 `app/backend/`, 采用 **Python 3.10+ (`asyncio`) + FastAPI + Uvicorn + Pydantic v2 + SQLite (WAL) + `httpx` / `websockets` (反代) + 独立 ROS 2 Humble 探针子进程**.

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

- 本页只负责文档导航, Part 关系和阅读建议; 详细操作与设计内容维护在对应 Part 文件中.
- Part I–V 对应原 README 的第 1–5 节, 编号尽量沿用, 便于已有交叉引用和讨论定位; Part VI 为新增的工程落地基线.
- 跨 Part 的业务语义以 Part III 为准; 系统链路与状态事实以 Part II 为准; 工程目录与技术栈选型以 Part VI 为准.
