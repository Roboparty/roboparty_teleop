# 任务页交互原型

界面与交互设计见 [../design.md](../design.md), 原型说明见其中 §12.

纯静态页面, 无需安装依赖, 无需构建. 用 Chrome / Edge 直接打开本目录的 `index.html` 即可. Firefox 需在 `app/frontend` 下运行 `python3 -m http.server`, 再访问 `/docs/tasks/prototype/`.

地址参数: `?scene=<id>` 载入演示场景 (`normal`, `in_batch`, `offline`, `ack_lost`, `legacy`, `stale`, `readonly`, `empty`, `signed_out`), `?demo=0` 收起演示面板, `?demo=1` 展开.

## 目录

```
prototype/
├── index.html        页面结构, 复用 ../../side-nav/prototype/ 的外壳组件与 ../../capture/prototype/capture.css 的通用部件及演示面板样式
├── tasks.css         任务页布局 (--tk-*) 与任务页特有部件样式 (通用部件与演示面板样式直接复用 capture.css)
├── mock-backend.js   模拟后端: 夹具, 进度口径, 状态推导, 主按钮判定, 命令与平台侧事件 (window.TasksMock)
├── view.js           渲染与交互, 只渲染 TasksMock 的视图 (window.TasksView)
├── main.js           外壳, 侧栏 (任务 → 采集 → 数据 → 设置), hash 路由, 演示面板
└── tests/            无依赖 Node 回归与文档 SQL 的 SQLite 契约校验
```

文件均为普通脚本 (非 ES 模块), 以便 `file://` 直接打开. `mock-backend.js` 中的推导对应 [后端开发文档](../../../../backend/docs/tasks.md) §2, 修改规则时两处同步.

## 回归要点

- `normal`: 选中 "抓取水杯放入托盘" 点 "去采集", 跳到采集占位页并在 "最近操作" 看到选择记录; 返回后该任务带 "当前批次" 标签, 主按钮为 "回到采集".
- `in_batch`: 打开网页直接进入采集占位页 (首页规则); 回到任务页, 其他任务 "去采集" 禁用并说明原因, 提供 "回到采集".
- 搜索 "折叠" 后列表、详情与 URL 均为 `fold_towel`, "去采集" 实际绑定同一任务. 搜索无结果时详情无业务主按钮, URL 回到 `#/tasks`.
- `offline` 的进度为平台 20 + 本机待上报 4 = 24. 恢复平台连接后同步, 进度成为平台 24 + 本机待上报 0 = 24.
- `ack_lost` 的平台已经接收 4 段, 本机仍保留失败报告. 点同步后确认该报告, 总进度保持 24, 再次同步不增加段数.
- `legacy` 的本地历史任务为 24 + 4 = 28, 与同代号平台任务分开显示. 同步不覆盖历史累计, 本地批次不计入待上报计数.
- 选任务后注入 "平台修改选中任务要求与代号", 草稿更新到新要求. 再重放旧响应, 详情与草稿不回退. 已开始批次仍保留开始时的要求.
- 注入 "平台完成选中任务" 或暂停事件, 草稿解绑并清除任务要求. 已开始批次保留绑定并能回到采集.
- 拒收演示只使用未确认或新增的模拟批次, 不撤销已确认历史. 重新上报确认后才增加平台累计, 重复点击不重复计数.
- 窗口窄于 1100 px: 点卡片滑出详情抽屉, `Esc` 关闭并回到卡片, `↑` `↓` 切换任务.

## 自动回归

在仓库根目录执行, 仅需已有 Node.js 和 Python 3, 不需安装前端依赖.

```bash
node --test app/frontend/docs/tasks/prototype/tests/*.test.cjs
python3 -B -m unittest discover -s app/frontend/docs/tasks/prototype/tests -p 'test_*.py' -v
```

Node 测试加载原型真实脚本, 使用最小 DOM 替身检查渲染和命令状态, 不能替代布局、焦点与真实浏览器验证. SQLite 测试直接提取后端设计文档的迁移和进度查询 SQL, 验证升级、首次同步、报告段数冻结及关闭事务的约束. 后端任务模块尚未生产编码, 这些测试不代表生产持久化、写缓冲和崩溃恢复已经实现.
