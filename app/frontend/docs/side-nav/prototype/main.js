// 单页应用路由用 hash 模拟. 正式实现中由前端路由接管.
// 任务, 数据, 设置图标取自 Lucide (ISC 许可): clipboard-list, database, settings; 采集图标为自绘. 正式工程按所选图标库替换.
const ICONS = {
  tasks:
    '<rect width="8" height="4" x="8" y="2" rx="1" ry="1"/>' +
    '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>' +
    '<path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
  // 采集: 取景框 + 录制点 (自绘, 沿用 Lucide 24 px 网格与线性风格). 取景四角表示"框住画面采集", 中心实心点是通用的"录制"符号.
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
  { id: "tasks", label: "任务", href: "#/tasks", icon: ICONS.tasks, desc: "我的任务 → 任务要求 → 去采集" },
  { id: "capture", label: "采集", href: "#/capture", icon: ICONS.capture, desc: "准备 → 批次 → 单段采集流程 → 段验收" },
  { id: "data", label: "数据", href: "#/data", icon: ICONS.data, desc: "回传 → 质检 → 归档 → 清理" },
  { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings, desc: "默认值 / 连接 / 一键诊断" },
];

const idFromHash = () => PAGES.find((p) => location.hash === p.href)?.id ?? "tasks";

// 品牌标识始终回到任务页, 不受批次状态影响.
const TASKS_PAGE = PAGES.find((page) => page.id === "tasks");
createBrand(document.getElementById("brand"), {
  logoSrc: "../../../assets/logo/logo矢量_蓝色.svg",
  href: TASKS_PAGE.href,
  label: TASKS_PAGE.label,
  onNavigate: () => { location.hash = TASKS_PAGE.href; },
});

const nav = createSideNav(document.getElementById("side-nav"), {
  items: PAGES,
  current: idFromHash(),
  onNavigate: (id) => { location.hash = PAGES.find((p) => p.id === id).href; },
});

function render() {
  const page = PAGES.find((p) => p.id === idFromHash());
  nav.setCurrent(page.id);
  document.getElementById("page-desc").textContent = page.desc;
  document.title = `${page.label} · RoboParty 遥操作`;
}
addEventListener("hashchange", render);
render();
