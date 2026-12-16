// 各视图共用的 DOM 小工具.
(() => {
  const LP = (window.LoginPrototype ??= {});

  const $ = (id) => document.getElementById(id);

  // <dl> 键值对; 值可以是文本或节点.
  function fillFacts(dl, rows) {
    dl.replaceChildren(
      ...rows.flatMap(([k, v]) => {
        const dt = document.createElement("dt");
        dt.textContent = k;
        const dd = document.createElement("dd");
        dd.append(v);
        return [dt, dd];
      }),
    );
  }

  // 状态圆点 + 文字. base 为组件类名 (如 "tag", "kv__status"), tone 为 "ok" | "warn".
  function statusNode(base, tone, text) {
    const el = document.createElement("span");
    el.className = `${base} ${base}--${tone}`;
    const dot = document.createElement("span");
    dot.className = `sb-dot sb-dot--${tone}`;
    dot.setAttribute("aria-hidden", "true");
    el.append(dot, text);
    return el;
  }

  // 按钮处理中: 旋转图标 + 处理中文案 (DESIGN.md 状态反馈). 是否禁用由调用方决定.
  function renderBusy(btn, busy, label, busyLabel) {
    btn.classList.toggle("is-busy", busy);
    if (!busy) return btn.replaceChildren(label);
    const spin = document.createElement("span");
    spin.className = "spin";
    spin.setAttribute("aria-hidden", "true");
    btn.replaceChildren(spin, busyLabel);
  }

  // dialog 自身也包含内边距, 仅凭 target 无法区分内部留白与外部遮罩.
  function isBackdropClick(ev, dialog) {
    if (ev.target !== dialog) return false;
    const rect = dialog.getBoundingClientRect();
    return ev.clientX < rect.left || ev.clientX >= rect.right || ev.clientY < rect.top || ev.clientY >= rect.bottom;
  }

  LP.dom = { $, fillFacts, statusNode, renderBusy, isBackdropClick };
})();
