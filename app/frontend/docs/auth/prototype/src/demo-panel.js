// 原型演示面板 (不属于设计): 通过模拟后端的演示接口制造各种情况.
// 本处会话相关的操作用 getToken() 取当前令牌; 操作后调用 onChange() 立即同步, 重置数据后调用 onReset().
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { EXPIRY_WARN_MS } = LP.config;
  const { $ } = LP.dom;

  const SHORT_GRACE_S = 5;

  function mountDemoPanel({ demo, getToken, onChange, onReset }) {
    const panel = $("demo-panel");
    const toggle = $("demo-toggle");

    const withToken = (fn) => () => {
      const token = getToken();
      if (token) fn(token);
    };
    const actions = {
      expireSoon: withToken((t) => demo.expireIn(t, EXPIRY_WARN_MS - 1000)),
      expireNow: withToken((t) => demo.expireIn(t, -1)),
      kickSelf: withToken((t) => demo.kickSelf(t)),
      reset: () => {
        demo.reset();
        onReset();
      },
    };

    function render() {
      const d = demo.state();
      $("demo-backend-down").checked = d.backendDown;
      $("demo-short-grace").checked = d.graceS !== demo.DEFAULT_GRACE_S;
      $("demo-sim-state").textContent = d.sim ? `(${d.sim.online ? "在线" : "离线"}${d.sim.holding ? ", 占用中" : ""})` : "(未登录)";
    }

    toggle.addEventListener("click", () => {
      const collapsed = panel.dataset.collapsed === "true";
      panel.dataset.collapsed = String(!collapsed);
      toggle.setAttribute("aria-expanded", String(collapsed));
      $("demo-toggle-label").textContent = collapsed ? "收起演示面板" : "演示面板";
    });
    for (const btn of panel.querySelectorAll("[data-demo]")) {
      btn.addEventListener("click", () => {
        (actions[btn.dataset.demo] ?? demo[btn.dataset.demo])();
        onChange();
      });
    }
    $("demo-backend-down").addEventListener("change", (ev) => {
      demo.setBackendDown(ev.target.checked);
      onChange();
    });
    $("demo-short-grace").addEventListener("change", (ev) => {
      demo.setGrace(ev.target.checked ? SHORT_GRACE_S : demo.DEFAULT_GRACE_S);
      onChange();
    });

    render();
    return { render };
  }

  LP.mountDemoPanel = mountDemoPanel;
})();
