// 页面自身的界面状态 (路由参数, 多选, 抽屉, 菜单, 弹窗, 表单草稿). 业务状态全部来自模拟后端.

export const SUB_LABELS = { transfer: "待回传", qc: "待质检", deferred: "待补记", cleanup: "可清理" };
export const DEFAULT_PARAMS = { tab: "pending", subfilter: null, location: "all", batch: "", q: "" };

export function createUi() {
  return {
    route: { name: "list", id: null },
    params: { ...DEFAULT_PARAMS },
    selection: new Set(), // 严格不预选
    focusId: null, // 键盘高亮行
    drawer: null, // { id, section, sheetForm, sheetErrors, open: {} }
    menu: null, // 打开的"更多"菜单 key
    dialog: null, // { type, ... }
    busy: new Set(), // 正在提交的命令 key, 防止重复提交
    refreshing: false,
    toast: null,
    copied: null,
    noticeOpen: {},
    qc: null, // { id, form, errors, saved, cursor, playing, highlight }
    returnFocus: null,
  };
}

// ---------- hash 路由: #/data?tab=…&batch=… 与 #/data/<录制编号>/qc ----------
export function parseHash(hash) {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const q = new URLSearchParams(query);
  const m = path.match(/^\/data\/([^/]+)\/qc$/);
  const params = {
    tab: ["pending", "all", "abnormal"].includes(q.get("tab")) ? q.get("tab") : DEFAULT_PARAMS.tab,
    subfilter: SUB_LABELS[q.get("sub")] ? q.get("sub") : null,
    location: ["all", "local", "remote"].includes(q.get("loc")) ? q.get("loc") : "all",
    batch: q.get("batch") || "",
    q: q.get("q") || "",
  };
  return { route: m ? { name: "qc", id: decodeURIComponent(m[1]) } : { name: "list", id: null }, params };
}

export function listHash(p) {
  const q = new URLSearchParams();
  if (p.tab !== DEFAULT_PARAMS.tab) q.set("tab", p.tab);
  if (p.subfilter) q.set("sub", p.subfilter);
  if (p.location !== "all") q.set("loc", p.location);
  if (p.batch) q.set("batch", p.batch);
  if (p.q) q.set("q", p.q);
  const s = q.toString();
  return `#/data${s ? `?${s}` : ""}`;
}
export const qcHash = (id) => `#/data/${encodeURIComponent(id)}/qc`;
