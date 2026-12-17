// 质检工作区 (设计 §5.2): 进入 / 离开, 离线回放打开与重试, 播放与按时刻定位, 告警确认, L3 目检与结论提交.
import { hasErrors, validateQc } from "../mock/validate.js";
import { $ } from "../view/dom.js";
import { fieldErrors } from "./runtime.js";

export function createQc({ backend, ui, render, navigate, listHash, getView, run, toast, toastError, copy }) {
  let playTimer = 0;

  function enter(id) {
    const q = backend.qc(id);
    ui.qc = {
      id, form: { conclusion: null, reason: "", ranges: "", operator: q?.operator_default || "", touched: false },
      errors: {}, saved: null, cursor: 0, playing: false, open: {}, viewTab: "joints", highlight: null, seekHint: null, opening: false, openError: null,
    };
    ui.drawer = null;
    ui.dialog = null;
    scrollTo(0, 0);
    sync();
  }
  function leave(id) {
    stopPlay();
    backend.command("replay_close", { id }); // 释放查看器与 viewer 锁
    ui.qc = null;
  }
  /** 离开页面时释放查看器. */
  function release() {
    if (ui.qc) backend.command("replay_close", { id: ui.qc.id });
  }

  /** 同一工作区只保留一个打开请求; 失败保持到显式重试; 过期回调不再更新页面. */
  async function openReplay({ reset = false, close = false } = {}) {
    const s = ui.qc;
    if (!s || s.opening || (s.openError && !reset)) return;
    const current = () => ui.qc === s && ui.route.name === "qc" && ui.route.id === s.id;
    s.opening = true;
    s.openError = null;
    let res;
    try {
      if (close) {
        await backend.command("replay_close", { id: s.id });
        if (!current()) return;
      }
      res = await backend.command("replay_open", { id: s.id });
    } catch (error) {
      res = { error: { code: "REPLAY_OPEN_FAILED", object: s.id, problem: error.message || "打开回放失败", next_step: "请重试打开回放" } };
    }
    if (!current()) return;
    s.opening = false;
    s.openError = res.error || null;
    if (res.error) toastError(res.error);
    render();
  }

  /** 进入工作区与每次后端状态变化: 缓存就绪即打开查看器; 结论默认选中建议值 (用户改选后不再覆盖). */
  function sync() {
    const s = ui.qc;
    if (!s || ui.route.name !== "qc") return;
    const q = backend.qc(s.id);
    if (!q) return;
    if (q.suggested && !s.form.touched && !s.form.conclusion) s.form.conclusion = q.suggested;
    if (q.replay.state === "opening") openReplay();
  }

  // ---------- 回放播放与定位 ----------
  function stopPlay() {
    clearInterval(playTimer);
    playTimer = 0;
    if (ui.qc) ui.qc.playing = false;
  }
  function togglePlay() {
    const s = ui.qc;
    const duration = backend.qc(s.id).viewer.duration;
    if (s.playing) { stopPlay(); return render(); }
    if (s.cursor >= duration) s.cursor = 0;
    s.playing = true;
    playTimer = setInterval(() => {
      s.cursor = Math.min(duration, s.cursor + 0.1);
      if (s.cursor >= duration) stopPlay();
      render();
    }, 100);
    return render();
  }
  function seekMark(t, at) {
    const s = ui.qc;
    s.highlight = t;
    if (backend.demo.get().seekSupported) {
      s.cursor = t;
      s.seekHint = null;
    } else {
      copy(at);
      s.seekHint = `查看器暂不支持按时刻跳转: 已高亮该标记并复制时刻 ${at}, 请在时间轴手动定位`;
    }
    render();
  }

  // ---------- 结论 ----------
  async function save() {
    const s = ui.qc;
    const q = backend.qc(s.id);
    const f = { ...s.form };
    const current = () => ui.qc === s && ui.route.name === "qc" && ui.route.id === s.id;
    s.errors = validateQc(q.l1.warnings, f);
    if (hasErrors(s.errors)) return render();
    return run("qc_save", { id: q.session_id, conclusion: f.conclusion, reason: f.reason, ranges: f.ranges, operator: f.operator }, {
      onOk: (r) => {
        if (!current()) return;
        s.saved = { revision: r.revision, conclusion: f.conclusion };
        toast(`已保存质检结论 (第 ${r.revision} 次记录)`, "ok");
      },
      onError: (e) => { if (current()) s.errors = fieldErrors(e); },
    });
  }
  /** 勾选类草稿命令: 失败时撤回勾选. */
  function toggleDraft(el, name, args) {
    const checked = el.checked;
    return run(name, { id: ui.qc.id, key: el.dataset.key, ...args(checked) }, { key: `${name}-${el.dataset.key}` }).then((r) => { if (r?.error) el.checked = !checked; });
  }
  function next() {
    navigate(listHash({ ...ui.params, tab: "pending", subfilter: "qc", q: "" }));
    const row = getView()?.rows[0];
    if (!row) return toast("待质检已全部处理完", "ok");
    ui.focusId = row.session_id;
    render();
    return $(`[data-k="row-${CSS.escape(row.session_id)}"]`)?.focus();
  }

  const actions = {
    "qc-back": () => navigate(listHash(ui.params)),
    "qc-next": next,
    "qc-reopen": () => openReplay({ reset: true, close: true }),
    "qc-tab": (el) => { ui.qc.viewTab = el.dataset.tab; render(); },
    "qc-play": togglePlay,
    "qc-open": (el) => { ui.qc.open[el.dataset.key] = !ui.qc.open[el.dataset.key]; render(); },
    "qc-ack": (el) => toggleDraft(el, "qc_ack", (checked) => ({ acked: checked })),
    "qc-l3": (el) => toggleDraft(el, "qc_l3", (checked) => ({ checked })),
    "qc-l3-all": () => run("qc_l3", { id: ui.qc.id, all: backend.qc(ui.qc.id).l3.map((i) => i.key) }),
    "qc-mark": (el) => seekMark(Number(el.dataset.t), el.dataset.at),
    "qc-input": (el) => {
      if (el.type !== "radio") return;
      Object.assign(ui.qc.form, { conclusion: el.value, touched: true });
      ui.qc.errors = {};
      ui.qc.saved = null;
      render();
    },
  };
  const inputs = {
    "qc-input": (t) => {
      if (t.type === "radio") return;
      ui.qc.form[t.dataset.field] = t.value;
      delete ui.qc.errors[t.dataset.field];
      if (t.dataset.field === "operator") render(); // 质检人为空时保存按钮置灰
    },
    "qc-seek": (t) => { ui.qc.cursor = Number(t.value); render(); },
  };
  const changes = { "qc-input": (t) => { if (t.type !== "radio") render(); } };
  const submits = { "qc-form": save };

  return { enter, leave, release, sync, openReplay, stopPlay, actions, inputs, changes, submits };
}
