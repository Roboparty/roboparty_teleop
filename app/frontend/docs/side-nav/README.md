# 侧边导航栏 prototype

侧边导航栏的界面与交互设计见 [design.md](./design.md).

## 目录

```
side-nav/
├── design.md          设计文档
├── README.md          本文件
├── assets/
│   └── layout.svg     design.md 中的布局示意图
└── prototype/
    ├── index.html          演示页结构
    ├── main.js             演示用路由与数据
    ├── side-nav.js         生成的普通脚本入口, 提供 createBrand 与 createSideNav
    ├── side-nav.css        可复用样式入口
    ├── build-side-nav.mjs  生成或检查 JS 入口
    ├── src/
    │   ├── controller.js   当前页、悬停展开与回调
    │   ├── view.js         品牌与导航的 DOM 渲染, 复用链接交互
    │   └── width.js        展开宽度测量与更新
    └── styles/
        ├── tokens.css      共享设计变量
        ├── brand.css       品牌样式
        ├── layout.css      侧栏容器布局与测量探针
        ├── controls.css    导航项与图标
        └── demo.css        仅演示页加载的外壳样式
```

## 启动

原型是静态文件, 无需安装依赖, 无需构建. 用 Chrome / Edge 直接打开 `prototype/index.html` 即可.

Firefox 默认不允许 `file://` 页面加载所在目录之外的字体文件 (共享字体在 `app/frontend/assets/fonts/`), 需要用静态服务器打开, 例如在 `app/frontend` 下运行 `python3 -m http.server`, 再访问 `/feature/side-nav/prototype/`.

## 维护

组件代码改在 `prototype/src/` 下。仓库保留生成后的 `side-nav.js`, 以便直接打开 HTML, 同时让采集页继续通过原路径引用。修改组件 JS 后在 `prototype/` 下运行:

```sh
node build-side-nav.mjs
node build-side-nav.mjs --check
```

仅生成或检查入口需要 Node.js, 浏览器运行和样式修改无需构建。

## 字体

- 英文与数字: Barlow (SIL OFL 1.1), 随仓库分发, 位于 `app/frontend/assets/fonts/barlow/`.
- 中文: 汉仪旗黑是商业字体, 不随仓库分发. 机器已安装时优先使用, 否则按 DESIGN.md 回退到 PingFang SC, Microsoft YaHei, Noto Sans CJK SC.
- `fonts.css` 用 `unicode-range` 把中英文两条回退链分开, 拉丁字符不会被中文回退字体抢走.
- 浏览器通过 `fonts.css` 里的 `local()` 查找系统字体, 因此"已安装"指汉仪旗黑能被浏览器按名称识别. 取得授权后建议把字体文件放进 `assets/fonts/hyqihei/` 并补充 `@font-face`, 不依赖操作员电脑上的安装.

## 组件接口

```js
// 先引入 side-nav.js, 得到全局函数 createBrand 与 createSideNav

// 品牌标识: 挂在页面顶部栏左侧
createBrand(brandEl, {
  logoSrc,                      // 蓝色版标识的 URL
  href: "#/tasks",              // 首页链接 (正式外壳按后端下发的 home 决定去任务页或采集页)
  label: "任务",                // 首页名称, 无障碍文案 "RoboParty, 返回任务"
  onNavigate: (ev) => {},       // 可选, 提供时由调用方接管跳转
});

// 侧边导航栏: 挂在顶部栏下方的 <aside>
const nav = createSideNav(asideEl, {
  items: [                      // 顺序即显示顺序
    { id: "tasks",    label: "任务", href: "#/tasks",    icon: ICONS.tasks },
    { id: "capture",  label: "采集", href: "#/capture",  icon: ICONS.capture },
    { id: "data",     label: "数据", href: "#/data",     icon: ICONS.data },
    { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings },
  ],
  current: "tasks",             // 当前页 id
  onNavigate: (id) => {},       // 可选, 提供时由调用方接管跳转 (单页路由)
  onToggle: (collapsed) => {},  // 可选, 悬停展开或收起后调用
});

nav.setCurrent("data");         // 更新选中项
nav.isCollapsed();              // 当前是否收起
```

- 布局由页面外壳负责: 顶部栏通栏, 左侧放标识, 右侧放全局状态栏; 其下左侧放侧边导航栏, 右侧是内容区. 见 `prototype/index.html`.
- 侧栏默认收起, 没有展开 / 收起按钮. 鼠标移入立即展开, 移出 80 ms 后收起; 键盘焦点进入侧栏时立即展开, 离开或按 Esc 收起; 触屏不展开.
- 展开的导航面板浮在内容区上方 (`z-index: 15`, 低于顶部栏和弹窗), 侧栏在布局中始终只占收起宽度, 页面内容不重排.
- 内容区不显示功能区域名 (旧版 `#page-name` 已移除), 当前页由导航项的选中态表示.
- 状态由根元素的 `data-collapsed="true" | "false"` 反映, 样式据此切换. 收起宽度由 `--rp-side-nav-collapsed-width` 控制, 侧栏从 `--rp-header-height` 处开始, 顶部栏高度应使用同一个变量.
- 侧栏自身 `position: sticky`, 需放在顶部栏下方以 flex 横排的行容器里.
- `icon` 可选, 是 24×24 线性图标的 SVG 内部标记 (`<path>` 等), 组件统一包成 20 px 的 `<svg>`, 描边色跟随文字, 对屏幕阅读器隐藏. 原型的图标定义在 `main.js` 的 `ICONS`, 任务, 数据, 设置取自 Lucide (ISC 许可), 采集为自绘.
- 侧栏不显示任何状态, 没有徽标接口.
- 展开宽度由组件按导航名称自动计算, 限制在 `--rp-side-nav-min-width` (120 px) 与 `--rp-side-nav-max-width` (240 px, 窄屏 200 px) 之间, 结果写在侧栏元素的 `--rp-side-nav-width` 上. 名称过长显示省略号, 悬停提示给出全称.
- 导航项渲染为普通链接, 按住 Ctrl / Cmd / Shift / Alt 的点击不会被 `onNavigate` 拦截.
- 原型引用共享标识素材而非复制. 正式工程需把标识路径换成构建后的资源地址.
