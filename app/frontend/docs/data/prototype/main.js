import { mountData } from "./data.js";
import { mountDemoPanel } from "./demo/panel.js";
import { createMockBackend } from "./mock-backend.js";

// 页面外壳: 品牌标识与侧边导航栏, 直接使用 side-nav 原型的组件 (createBrand, createSideNav).
// 原型只实现数据页: 其他导航项的点击不跳转.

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
  onNavigate: () => {}, // 原型只包含数据页
});

createSideNav(document.getElementById("side-nav"), {
  items: PAGES,
  current: "data",
  onNavigate: (id) => { if (id === "data") location.hash = "#/data"; },
});

// 其他模块: 标为不可用. 组件只拦截无修饰键的点击, 这里把带修饰键的点击 (新标签页打开) 也一并拦下.
for (const a of document.querySelectorAll('#side-nav .side-nav__item:not([data-page="data"])')) {
  a.setAttribute("aria-disabled", "true");
  a.title = `${a.textContent.trim()} (原型未包含)`;
  a.addEventListener("click", (ev) => ev.preventDefault());
}
const brandLink = document.querySelector("#brand a");
brandLink?.addEventListener("click", (ev) => ev.preventDefault());

// ?scene=<场景 id> 载入演示场景 (见 mock/presets.js), ?demo=0 收起演示面板.
// 采集页"结束批次 → 去回传"的跳转形如 #/data?batch=<批次>&tab=pending, 直接写在地址的 hash 中.
const params = new URLSearchParams(location.search);
const backend = createMockBackend();
const route = backend.reset(params.get("scene") || "default");
const data = mountData(backend, { initialRoute: route });
const demo = params.get("demo");
mountDemoPanel(document.getElementById("demo"), {
  backend,
  collapsed: demo === "0" || (demo !== "1" && innerWidth < 1200),
  onPreset(id) {
    data.resetTransient();
    data.applyRoute(backend.reset(id) || { tab: "pending", batch: "", q: "", location: "all" });
  },
});
