# 顶部栏 prototype

顶部栏的界面与交互设计见 [design.md](./design.md).

## 目录

```
top-bar/
├── design.md          设计文档
├── README.md          本文件
├── assets/
│   └── layout.svg     design.md 中的布局示意图
└── prototype/
    ├── index.html     演示页, 含"数据待办数量"输入框, 用于试徽标
    ├── top-bar.css    样式 (字体族来自 ../../assets/fonts/fonts.css)
    ├── top-bar.js     组件 (普通脚本, 无依赖)
    └── main.js        演示用路由与数据
```

## 启动

原型是静态文件, 无需安装依赖, 无需构建. 用 Chrome / Edge 直接打开 `prototype/index.html` 即可.

Firefox 默认不允许 `file://` 页面加载所在目录之外的字体文件 (共享字体在 `app/frontend/assets/fonts/`), 需要用静态服务器打开, 例如在 `app/frontend` 下运行 `python3 -m http.server`, 再访问 `/feature/top-bar/prototype/`.

## 字体

- 英文与数字: Barlow (SIL OFL 1.1), 随仓库分发, 位于 `app/frontend/assets/fonts/barlow/`.
- 中文: 汉仪旗黑是商业字体, 不随仓库分发. 机器已安装时优先使用, 否则按 DESIGN.md 回退到 PingFang SC, Microsoft YaHei, Noto Sans CJK SC.
- `fonts.css` 用 `unicode-range` 把中英文两条回退链分开, 拉丁字符不会被中文回退字体抢走.
- 浏览器通过 `fonts.css` 里的 `local()` 查找系统字体, 因此"已安装"指汉仪旗黑能被浏览器按名称识别. 取得授权后建议把字体文件放进 `assets/fonts/hyqihei/` 并补充 `@font-face`, 不依赖操作员电脑上的安装.

## 组件接口

```js
// 先引入 top-bar.js, 得到全局函数 createTopBar
const bar = createTopBar(headerEl, {
  logoSrc,                      // 蓝色版标识的 URL
  items: [                      // 顺序即显示顺序
    { id: "capture",  label: "采集", href: "#/capture" },
    { id: "data",     label: "数据", href: "#/data", badgeLabel: "待办" },
    { id: "settings", label: "设置", href: "#/settings" },
  ],
  current: "capture",           // 当前页 id
  onNavigate: (id) => {},       // 可选, 提供时由调用方接管跳转 (单页路由)
});

bar.setCurrent("data");         // 更新选中项
bar.setBadge("data", 12);       // 更新徽标数量, 0 隐藏
bar.statusSlot;                 // 给全局状态栏预留的挂载元素
```

- `badgeLabel` 只给带徽标的项设置, 同时用作无障碍文案中的名称.
- 导航项渲染为普通链接, 按住 Ctrl / Cmd / Shift / Alt 的点击不会被 `onNavigate` 拦截.
- 原型引用共享标识素材而非复制. 正式工程需把标识路径换成构建后的资源地址.
