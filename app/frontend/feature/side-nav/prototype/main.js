// 单页应用路由用 hash 模拟. 正式实现中由前端路由接管.
const PAGES = [
  { id: "capture", label: "采集", href: "#/capture", desc: "准备 → 批次 → 一段四拍 → 段验收" },
  { id: "data", label: "数据", href: "#/data", desc: "回传 → 质检 → 归档 → 清理", badgeLabel: "待办" },
  { id: "settings", label: "设置", href: "#/settings", desc: "默认值 / 连接 / 一键诊断" },
];

const idFromHash = () => PAGES.find((p) => location.hash === p.href)?.id ?? "capture";

const nav = createSideNav(document.getElementById("side-nav"), {
  logoSrc: "../../../assets/logo/logo矢量_蓝色.svg",
  items: PAGES,
  current: idFromHash(),
  onNavigate: (id) => { location.hash = PAGES.find((p) => p.id === id).href; },
});

function render() {
  const page = PAGES.find((p) => p.id === idFromHash());
  nav.setCurrent(page.id);
  document.getElementById("page-title").textContent = page.label + "页";
  document.getElementById("page-desc").textContent = page.desc;
  document.title = `${page.label} · RoboParty 遥操作`;
}
addEventListener("hashchange", render);
render();

const input = document.getElementById("badge-count");
const syncBadge = () => nav.setBadge("data", Number(input.value));
input.addEventListener("input", syncBadge);
syncBadge();
