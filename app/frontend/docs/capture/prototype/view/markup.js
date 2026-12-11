export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const attr = (cond, name, value = "") => (cond ? ` ${name}${value !== "" ? `="${esc(value)}"` : ""}` : "");

// 线性图标 (24 px 网格, Lucide 风格, ISC 许可).
export const ICON = {
  check: '<path d="M20 6 9 17l-5-5"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  error: '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  chevronsUpDown: '<path d="m7 15 5 5 5-5"/><path d="m7 9 5-5 5 5"/>',
  edit: '<path d="M12 20h9"/><path d="M16.38 3.62a1 1 0 0 1 3 3L7.37 18.64a2 2 0 0 1-.86.5l-2.87.84a.5.5 0 0 1-.62-.62l.84-2.87a2 2 0 0 1 .5-.86z"/>',
  copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  expand: '<path d="M15 3h6v6"/><path d="m21 3-7 7"/><path d="M9 21H3v-6"/><path d="m3 21 7-7"/>',
  close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  maximize: '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/>',
  flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>',
  list: '<path d="M3 12h.01"/><path d="M3 18h.01"/><path d="M3 6h.01"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M8 6h13"/>',
  mocap: '<circle cx="12" cy="4.5" r="2"/><path d="M12 7.5v6"/><path d="m6 9.5 6-1.5 6 1.5"/><path d="m8.5 21 3.5-7.5 3.5 7.5"/>',
  headset: '<path d="M3 9.5A2.5 2.5 0 0 1 5.5 7h13A2.5 2.5 0 0 1 21 9.5v5a2.5 2.5 0 0 1-2.5 2.5h-3.2l-1.8-2.4a1.9 1.9 0 0 0-3 0L8.7 17H5.5A2.5 2.5 0 0 1 3 14.5z"/>',
  eye: '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
  // 左栏任务卡的分区图标与资源图例.
  hardDrive: '<path d="M22 12H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><path d="M6 16h.01"/><path d="M10 16h.01"/>',
  cpu: '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  cloudUpload: '<path d="M12 13v8"/><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="m8 17 4-4 4 4"/>',
  laptop: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
  film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
  history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  clipboard: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
  play: '<path d="M6 4.5v15a1 1 0 0 0 1.52.85l12-7.5a1 1 0 0 0 0-1.7l-12-7.5A1 1 0 0 0 6 4.5z"/>',
  timer: '<path d="M10 2h4"/><path d="m12 14 3-3"/><circle cx="12" cy="14" r="8"/>',
  hourglass: '<path d="M5 3h14M5 21h14M7 3v4l10 10v4M17 3v4L7 17v4"/>',
  hash: '<path d="M4 9h16"/><path d="M4 15h16"/><path d="M10 3 8 21"/><path d="M16 3l-2 18"/>',
  steps: '<path d="M10 12h11"/><path d="M10 18h11"/><path d="M10 6h11"/><path d="M4 10h2"/><path d="M4 6h1v4"/><path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>',
  next: '<circle cx="12" cy="12" r="10"/><path d="m12 16 4-4-4-4"/><path d="M8 12h8"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
  save: '<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
  // 单段采集流程: 卡片级"更多" (横向三点), 各步骤主按钮的前置图标 (开录 = 实心圆点, 复原 = 逆时针箭头, 刷新状态).
  more: '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>',
  dot: '<circle cx="12" cy="12" r="6"/>',
  undo: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  radio: '<path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9"/><path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5"/><circle cx="12" cy="12" r="2"/><path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5"/><path d="M19.1 4.9C23 8.8 23 15.1 19.1 19"/>',
};
export const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICON[name]}</svg>`;
export const spin = '<span class="spin" aria-hidden="true"></span>';
export const TONE = { success: "is-ok", warn: "is-warn", error: "is-err", primary: "is-primary", busy: "is-busy", neutral: "" };

// 快捷键提示: 有快捷键的按钮一律在按钮内标出键盘按键 (只标键盘, 设备按键标在流程进度的步骤上).
export const keyHint = (keys) => {
  const k = (keys || []).find((x) => x.dev === "键盘");
  return k ? ` <kbd aria-hidden="true">${esc(k.key)}</kbd>` : "";
};
export const keyShortcut = (keys) => {
  const k = (keys || []).find((x) => x.dev === "键盘");
  return k ? ` aria-keyshortcuts="${esc(k.key)}"` : "";
};

// 单选 (radiogroup 内的 role=radio 按钮): roving tabindex, 只有选中项 (无选中时为第一项) 在 Tab 序列中; 方向键切换见 controller/events.js.
export const radioAttrs = (checked, isTabStop) => ` role="radio" aria-checked="${checked}" tabindex="${isTabStop ? 0 : -1}"`;

// iOS 弹出按钮 (pop-up button): 行内显示当前值 + 上下箭头, 点开为圆角菜单, 当前项前打勾. 替代原生 <select>.
// 菜单的开合, 键盘与焦点沿用"更多"菜单 (data-act="ui" data-ui="menu"); 选中项为 data-act="pick", data-field 区分字段.
export function iosPopup({ id, field, value, options, open, labelledby, describedby = "", disabled = false }) {
  const items = options.map((o) => `<button type="button" class="ios-menu__item" role="menuitemradio" aria-checked="${o === value}" tabindex="-1" data-act="pick" data-field="${esc(field)}" data-value="${esc(o)}" data-k="${esc(id)}-opt-${esc(o)}">
      <span class="ios-menu__check" aria-hidden="true">${o === value ? icon("check") : ""}</span><span>${esc(o)}</span></button>`).join("");
  return `<div class="menu ios-pop">
    <button type="button" class="ios-pop__btn" id="${esc(id)}" aria-haspopup="menu" aria-expanded="${open}" aria-labelledby="${esc(labelledby)} ${esc(id)}"${attr(describedby, "aria-describedby", describedby)} data-act="ui" data-ui="menu" data-menu="${esc(id)}" data-k="${esc(id)}"${attr(disabled, "disabled")}>
      <span class="ios-pop__v">${esc(value)}</span>${icon("chevronsUpDown", "ios-pop__ico")}</button>
    ${open ? `<div class="menu__pop ios-menu" role="menu" aria-labelledby="${esc(labelledby)}">${items}</div>` : ""}</div>`;
}

// 弹窗 / 全屏流程右上角的叉号 (取消 / 关闭), 与 Esc 等效时标出 (Esc). 默认获得焦点: 确认类弹窗打开时 Enter 不会直接执行主操作.
export function closeBtn(attrs, { label = "取消", esc: viaEsc = true, autofocus = true } = {}) {
  const t = esc(viaEsc ? `${label} (Esc)` : label);
  return `<button type="button" class="head-btn" ${attrs} aria-label="${t}" title="${t}"${autofocus ? " data-autofocus" : ""}>${icon("close")}</button>`;
}

export function actionButton(a, cls = "btn btn--secondary btn--sm") {
  const titleAttr = attr(a.title, "title", a.title);
  const disAttr = attr(a.disabled || a.busy, "disabled");
  const busyCls = a.busy ? " is-busy" : "";
  const lead = a.busy ? spin : "";
  if (a.act === "cmd") return `<button type="button" class="${cls}${busyCls}" data-act="cmd" data-cmd="${esc(a.cmd)}" data-k="act-${esc(a.cmd)}"${keyShortcut(a.keys)}${titleAttr}${disAttr}>${lead}${esc(a.label)}${a.busy ? "" : keyHint(a.keys)}</button>`;
  if (a.act === "nav-closed") return `<button type="button" class="${cls}" data-act="nav-closed" data-target="${esc(a.target)}"${titleAttr}>${esc(a.label)}</button>`;
  if (a.act === "ui") return `<button type="button" class="${cls}" data-act="ui" data-ui="${esc(a.ui)}"${titleAttr}>${esc(a.label)}</button>`;
  return "";
}
