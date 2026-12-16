// 「最近操作」: 沿用 capture/prototype/view/log.js 的结构与行为 (筛选, 前 3 行限高, 上下渐隐).
// 自己保存日志条目与筛选状态; 根元素内需有 .lg-sum, .lg-filter, .lg-list.
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { hms } = LP.format;

  const LEVELS = { info: "信息", ok: "成功", warn: "警告", error: "错误" };
  const MAX_ENTRIES = 30;
  const VISIBLE_ROWS = 3;
  const isAttn = (e) => e.level === "warn" || e.level === "error";

  function createActivityLog(root, { source = "账号" } = {}) {
    const sum = root.querySelector(".lg-sum");
    const filterEl = root.querySelector(".lg-filter");
    const list = root.querySelector(".lg-list");
    let entries = [];
    let filter = "all";

    // 筛选按钮只建一次, 之后原地更新, 点击后焦点不丢失.
    const chips = ["all", "attn"].map((key) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip";
      btn.setAttribute("role", "radio");
      btn.dataset.filter = key;
      return btn;
    });
    filterEl.replaceChildren(...chips);

    function setFilter(key) {
      filter = key;
      render();
    }

    function render() {
      const nWarn = entries.filter((e) => e.level === "warn").length;
      const nErr = entries.filter((e) => e.level === "error").length;
      const nAttn = nWarn + nErr;

      sum.innerHTML =
        `共 ${entries.length} 条` +
        (nErr ? `<span class="lg-sum__n lg-sum__n--error">${nErr} 错误</span>` : "") +
        (nWarn ? `<span class="lg-sum__n lg-sum__n--warn">${nWarn} 警告</span>` : "");

      const labels = { all: "全部", attn: `警告与错误${nAttn ? ` ${nAttn}` : ""}` };
      for (const chip of chips) {
        const active = chip.dataset.filter === filter;
        chip.textContent = labels[chip.dataset.filter];
        chip.setAttribute("aria-checked", String(active));
        chip.tabIndex = active ? 0 : -1;
      }

      const rows = filter === "attn" ? entries.filter(isAttn) : entries;
      if (!rows.length) {
        const li = document.createElement("li");
        li.className = "lg-empty";
        li.textContent = entries.length ? "没有警告或错误" : "暂无操作";
        list.replaceChildren(li);
      } else {
        list.replaceChildren(...rows.map(rowNode));
      }
      syncHeight();
    }

    function rowNode(e) {
      const li = document.createElement("li");
      li.className = `lg-row lg-row--${e.level}`;
      li.innerHTML = '<time class="lg-t"></time><span class="lg-lv"></span><span class="lg-who"></span><span class="lg-text"></span>';
      li.querySelector(".lg-t").textContent = hms(e.at);
      li.querySelector(".lg-lv").textContent = LEVELS[e.level] || LEVELS.info;
      li.querySelector(".lg-who").textContent = source;
      li.querySelector(".lg-text").textContent = e.text;
      return li;
    }

    // 按前 3 行的实际高度限制列表, 正文换行时也能完整显示.
    function syncHeight() {
      const height = [...list.children].slice(0, VISIBLE_ROWS).reduce((sum, row) => sum + row.offsetHeight, 0);
      list.style.maxHeight = height ? `${height}px` : "";
      syncFade();
    }

    function syncFade() {
      list.classList.toggle("is-more", list.scrollHeight - list.clientHeight - list.scrollTop > 1);
      list.classList.toggle("is-scrolled", list.scrollTop > 1);
    }

    filterEl.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-filter]");
      if (btn) setFilter(btn.dataset.filter);
    });
    // 两项互斥: 与其他单选一样用方向键切换.
    filterEl.addEventListener("keydown", (ev) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(ev.key)) return;
      ev.preventDefault();
      setFilter(filter === "all" ? "attn" : "all");
      chips.find((c) => c.dataset.filter === filter).focus();
    });
    list.addEventListener("scroll", syncFade);
    addEventListener("resize", syncHeight);

    render();

    return {
      add(level, text) {
        entries.unshift({ at: Date.now(), level, text });
        entries.length = Math.min(entries.length, MAX_ENTRIES);
        render();
      },
      clear() {
        entries = [];
        filter = "all";
        render();
      },
      /** 从隐藏变为可见后重新测量高度. */
      syncHeight,
    };
  }

  LP.createActivityLog = createActivityLog;
})();
