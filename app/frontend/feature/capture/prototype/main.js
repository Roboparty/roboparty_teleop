import { mountCapture } from "./capture.js";
import { mountDemoPanel } from "./demo/panel.js";
import { createMockBackend } from "./mock-backend.js";

// 页面外壳: 品牌标识与侧边导航栏, 直接使用 side-nav 原型的组件 (createBrand, createSideNav).
// 原型只实现采集页: 其他导航项的点击不跳转.

// 导航图标与 side-nav/prototype/main.js 相同. 数据, 设置取自 Lucide (ISC 许可), 采集为自绘.
const ICONS = {
  capture:
    '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/>' +
    '<path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>' +
    '<circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>',
  data:
    '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
  settings:
    '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>' +
    '<circle cx="12" cy="12" r="3"/>',
};

const PAGES = [
  { id: "capture", label: "采集", href: "#/capture", icon: ICONS.capture },
  { id: "data", label: "数据", href: "#/data", icon: ICONS.data },
  { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings },
];

createBrand(document.getElementById("brand"), {
  logoSrc: "../../../assets/logo/logo矢量_蓝色.svg",
  href: PAGES[0].href,
  label: PAGES[0].label,
  onNavigate: () => {}, // 已在采集页
});

createSideNav(document.getElementById("side-nav"), {
  items: PAGES,
  current: "capture",
  onNavigate: () => {}, // 原型只包含采集页, 其他模块不跳转
  collapsed: true,
  onToggle: (collapsed) => { document.getElementById("page-name").hidden = !collapsed; },
});

// 其他模块: 标为不可用. 组件只拦截无修饰键的点击, 这里把带修饰键的点击 (新标签页打开) 也一并拦下.
for (const a of document.querySelectorAll('#side-nav .side-nav__item:not([data-page="capture"])')) {
  a.setAttribute("aria-disabled", "true");
  a.title = `${a.textContent.trim()} (原型未包含)`;
  a.addEventListener("click", (ev) => ev.preventDefault());
}

document.getElementById("page-name").textContent = "采集";
if (location.hash !== PAGES[0].href) history.replaceState(null, "", PAGES[0].href);

// ?scene=<场景 id> 直接载入演示场景 (id 见 mock/presets.js 的 PRESETS), ?demo=0 收起演示面板.
const params = new URLSearchParams(location.search);
const backend = createMockBackend();
const scene = params.get("scene");
if (scene) backend.reset(scene);
const capture = mountCapture(backend);
// 演示面板默认展开; 窗口较窄时默认收起, 避免遮挡页面.
const demo = params.get("demo");
mountDemoPanel(document.getElementById("demo"), {
  backend,
  collapsed: demo === "0" || (demo !== "1" && innerWidth < 1200),
  onPreset(id) {
    capture.resetTransientState();
    backend.reset(id);
  },
});
