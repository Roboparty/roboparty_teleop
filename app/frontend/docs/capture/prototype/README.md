# 采集页交互原型

在 Chrome 中直接打开本目录的 `index.html` 即可预览。页面加载随仓库提供的 `capture.bundle.js`，支持 `file://` 访问。

通过地址查询参数切换演示状态，例如 `index.html?scene=ready&demo=1`。`scene` 的可选值见 `mock/presets.js`，`demo=1` 展开演示面板，`demo=0` 收起演示面板。

## 修改与构建

源码入口为 `main.js`，模拟状态和命令位于 `mock/`，页面渲染位于 `view/`。修改 JavaScript 源码后，在本目录执行构建，再刷新页面。

构建复用 `app/frontend/web` 的 Vite 依赖，需要 Node.js 24。首次构建前，在 `app/frontend/web` 目录执行 `pnpm install --frozen-lockfile`。

```bash
node tools/build-bundle.mjs
```

将重新生成的 `capture.bundle.js` 与源码一同提交。以下命令检查生成文件与源码是否同步，并验证生成文件的 JavaScript 语法。

```bash
node tools/build-bundle.mjs --check
node --check capture.bundle.js
```

## 交互回归

- 载入 `ready` 场景，点击“发现进行中的录制”。打开结束批次向导，第 1 步应提示先核对板端录制，支撑确认和退出遥操均保持禁用。关闭向导后，通过“处理板端录制”确认停止并保存，完成后可重新打开向导继续。
- 注入前取消“后端可接管”，确认弹窗应提供“已在板端处理, 刷新状态”。此演示命令模拟板端已停止后的刷新结果。
- 载入 `ready` 场景，勾选“只读观看”，点击“穿戴者按设备键”，页面应同步显示跟随状态。页面按钮和键盘快捷键仍按浏览器操作租约检查权限。
