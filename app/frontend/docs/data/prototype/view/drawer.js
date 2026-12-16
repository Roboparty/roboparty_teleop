// 分 · 详情抽屉 (设计 §4): 以录制编号为主线回答全链路回溯问题. 路径只在这里与清理确认页展示.
import { fmtDur } from "../mock/format.js";
import { OUTCOMES } from "../mock/validate.js";
import { actionBtn, compactTable, inlineJob, moreMenu, outcomeTag, primaryBtn } from "./common.js";
import { attr, closeBtn, esc, icon, tag } from "./dom.js";


// 分区: 采集页分区标题 (.sec) — 图标块 + 小标题 (14 px / 600) + 一句说明 (12 px), 右侧放分区内操作; 内容不缩进.
const SEC_ICON = { forensic: "alert", timeline: "history", machine: "shield", sheet: "clipboard", derived: "layers", paths: "folder" };
const sec = (id, title, body, { extra = "", sub = "", cls = "" } = {}) => `<section class="dp-sec sec${cls ? ` ${cls}` : ""}" id="dp-sec-${id}" aria-labelledby="dp-sec-${id}-t">
  <div class="sec__head"><span class="sec__ico" aria-hidden="true">${icon(SEC_ICON[id])}</span>
    <div class="sec__hd"><h3 class="sec__title" id="dp-sec-${id}-t">${title}</h3>${sub ? `<p class="sec__sub">${sub}</p>` : ""}</div>
    ${extra ? `<div class="sec__aside">${extra}</div>` : ""}</div>
  ${body ? `<div class="dp-sec__body">${body}</div>` : ""}</section>`;
const kv = (pairs) => `<dl class="dp-kv">${pairs.filter(Boolean).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
const copyBtn = (text, key, ui, label = "复制") => {
  const done = ui.copied === key;
  return `<button type="button" class="btn btn--secondary btn--sm${done ? " is-done" : ""}" data-act="copy" data-text="${esc(text)}" data-copy-key="${esc(key)}" data-k="${esc(key)}" aria-label="${esc(`${label} ${text}`)}">${done ? `${icon("check", "ico--sm")}已复制` : label}</button>`;
};
const toggle = (key, open, label, ui) => `<button type="button" class="btn btn--link btn--sm" aria-expanded="${open}" data-act="dr-toggle" data-key="${esc(key)}" data-k="dt-${esc(key)}">${esc(label)} ${icon(open ? "chevron" : "chevronRight", "ico--sm")}</button>`;

function head(d, ui) {
  const id = d.session_id;
  const menuKey = "drawer-more";
  const main = d.active_job ? inlineJob(d.active_job, id, "dr-job") : d.next_action ? primaryBtn(d.next_action, id, "dr-primary", "btn--sm") : "";
  const tags = [d.task_name, d.batch_name].filter(Boolean).map(esc).join(" · ");
  return `<header class="dp-dr__head">
    <div class="dp-dr__bar">
      <button type="button" class="btn btn--link btn--sm dp-dr__back" data-act="drawer-close" data-k="dr-back">${icon("back", "ico--sm")}返回列表</button>
      <h2 class="dp-dr__title tnum" id="dp-dr-title">${esc(id)}</h2>
      ${copyBtn(id, `dr-id`, ui)}
      <span class="spacer"></span>
      ${closeBtn('data-act="drawer-close"', "收起详情", "dr-close")}
    </div>
    <div class="dp-dr__tags">${tag(d.stage_pill.text, d.stage_pill.tone)}${d.trial ? tag("体验") : ""}${d.has_sheet ? "" : tag("无记录单")}${d.flags.includes("field_redo") ? tag("现场判重采") : ""}
      <span class="dp-dr__sub">${tags} · <span class="tone-${d.location.tone}">${esc(d.location.main)}</span>${d.location.sub ? ` · ${esc(d.location.sub)}` : ""}</span></div>
    <div class="dp-dr__actions">${main}${moreMenu(d.actions.filter((a) => a.id !== "detail"), { id, menuKey, open: ui.menu === menuKey, text: "更多" })}</div>
  </header>`;
}

function timeline(d, ui) {
  const openKey = ui.drawer.open.tl;
  const nodes = d.timeline.map((s, i) => {
    const mark = s.state === "done" ? icon("check") : s.state === "error" ? "!" : String(i + 1);
    const open = openKey === s.key;
    return `<li class="dp-tl__node is-${s.state}">
      <button type="button" class="dp-tl__btn" aria-expanded="${open}" data-act="dr-toggle" data-key="tl" data-value="${s.key}" data-k="tl-${s.key}" title="${s.history.length ? "查看该阶段的修订与事件记录" : "暂无记录"}">
        <span class="dp-tl__dot" aria-hidden="true">${mark}</span>
        <span class="dp-tl__title">${esc(s.title)}</span>
        <span class="dp-tl__meta tnum">${esc([s.time, s.person].filter(Boolean).join(" · ") || "—")}</span>
        <span class="dp-tl__sum">${esc(s.summary)}</span>
      </button></li>`;
  }).join("");
  const cur = d.timeline.find((s) => s.key === openKey);
  const hist = cur ? `<div class="dp-tl__hist"><h4>${esc(cur.title)} · 修订与事件记录</h4>${cur.history.length ? `<ol>${cur.history.map((h) => `<li><span class="tnum muted">${esc(h.time)}</span>${esc(h.text)}</li>`).join("")}</ol>` : `<p class="help">暂无记录.</p>`}</div>` : "";
  return sec("timeline", "生命周期时间线", `<ol class="dp-tl">${nodes}</ol>${hist}`, { sub: "点击阶段查看修订与事件" });
}

function forensic(d) {
  const g = d.forensic;
  if (!g) return "";
  return sec("forensic", "异常原因与取证指引", `
    <div class="dp-forensic">
      <p class="dp-forensic__title">${esc(g.title)}</p>
      <p>${esc(g.note)}</p>
      ${kv([
        g.error && ["录制器错误", `<code>${esc(g.error)}</code>`],
        g.missing?.length && ["缺失话题", `<span class="tone-err">${esc(g.missing.join(", "))}</span>`],
        g.queueDropped != null && ["队列丢弃", `<span class="tnum">${g.queueDropped}</span>`],
      ])}
      <h4>取证指引</h4>
      <ol class="dp-steps">${g.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
    </div>`, { cls: "is-alert" });
}

function machine(d, ui) {
  const m = d.machine;
  const open = ui.drawer.open;
  if (!m) return sec("machine", "完整性与机器元数据", `<p class="help">${esc(d.machine_missing_reason)}.</p>`);
  const tiles = [
    ["是否已收尾", m.counts_final ? "已收尾" : "未收尾", m.counts_final ? `${m.status}` : "closed_time_ns 为空", m.counts_final ? "ok" : "err"],
    ["缺失话题", `${m.missing_topics.length} / ${m.expected}`, m.missing_topics.length ? m.missing_topics.join(", ") : `${m.expected} 路话题均有消息`, m.missing_topics.length ? "err" : "ok"],
    ["队列丢弃", `${m.queue_dropped} 次`, "写入队列溢出次数", m.queue_dropped ? "err" : "neutral"],
    ["传输校验", d.transfer_info ? d.transfer_info.status_text : d.local_state === "present" ? "未经系统校验" : "未回传", d.transfer_info ? `来源 ${d.transfer_info.source_host}` : "—", d.local_verified ? "ok" : d.local_state === "present" ? "warn" : "neutral"],
  ].map(([k, v, sub, tone]) => `<div class="dp-tile is-${tone}"><span class="dp-tile__k">${esc(k)}</span><b class="tnum">${esc(v)}</b><span class="dp-tile__sub" title="${esc(sub)}">${esc(sub)}</span></div>`).join("");
  const egoText = m.ego_enabled ? `启用 · ${esc(m.ego.name)} ${esc(m.ego.serial)} · ${m.ego.width}×${m.ego.height} ${esc(m.ego.codec)} ${m.ego.fps} fps · IMU ${m.ego.imu_rate} Hz` : "未启用";
  const counts = compactTable(["话题", { label: "消息数", num: true }],
    m.topic_counts.map((t) => [`<code>${esc(t.topic)}</code>${t.missing ? ` ${tag("缺失", "err")}` : ""}`, t.count.toLocaleString("en-US")]),
    { rowCls: (i) => (m.topic_counts[i].missing ? "is-err" : "") });
  const t = d.transfer_info;
  const transfer = t ? `<div class="dp-sub">
      <h4>回传一致性</h4>
      ${kv([["来源", `<code>${esc(t.source_host)}:${esc(t.remote_root)}</code>`], ["状态", esc(t.status_text)], ["完成时间", `<span class="tnum">${esc(t.completed_at)}</span>`], ["文件数", `<span class="tnum">${t.file_count}</span>`]])}
      ${toggle("files", !!open.files, open.files ? "收起文件清单" : "查看文件清单与 SHA256", ui)}
      ${open.files ? compactTable(["文件", { label: "大小", num: true }, "SHA256"],
        t.files.map((f) => [`<code>${esc(f.path)}</code>`, esc(f.bytes), `<code class="dp-hash" title="${esc(f.sha256)}">${esc(f.sha256.slice(0, 16))}…</code>`])) : ""}
    </div>` : "";
  const r = d.replay_summary;
  const replay = `<div class="dp-sub" id="dp-sec-replay">
      <h4>回放报告摘要</h4>
      ${kv([["回放缓存", r.status === "complete" ? `已生成 · <span class="tnum">${esc(r.rrd_bytes)}</span> · <span class="tnum muted">${esc(r.built_at)}</span>` : esc(r.status_text)], r.status === "complete" && ["告警", r.warnings.length ? `<span class="tone-warn">${r.warnings.length} 条</span>` : "无"]])}
      ${r.warnings.length ? `<ul class="dp-warns">${r.warnings.map((w) => `<li>${icon("alert", "ico--sm")}<span>${esc(w.zh)}<code class="dp-warns__en">${esc(w.en)}</code></span></li>`).join("")}</ul><p class="help">回放报告告警不含时刻, 不提供定位.</p>` : ""}
      ${r.brief.length ? toggle("brief", !!open.brief, open.brief ? "收起各路频率" : "查看各路频率与最大间隔", ui) : ""}
      ${r.brief.length && open.brief ? compactTable(["话题", { label: "频率 Hz", num: true }, { label: "最大间隔 ms", num: true }],
        r.brief.map((b) => [`<code>${esc(b.topic)}</code>`, b.hz, b.max_gap ?? "—"])) : ""}
    </div>`;
  return sec("machine", "完整性与机器元数据", `
    <div class="dp-tiles">${tiles}</div>
    ${kv([
      ["schema_version", `<span class="tnum">${m.schema_version}</span>${m.schema_version !== 6 ? ` ${tag("旧格式", "warn")}` : ""}`],
      ["开始时间", `<span class="tnum">${esc(m.started_at)}</span>`],
      ["收尾时间", `<span class="tnum">${esc(m.closed_at)}</span>`],
      ["时长", `<span class="tnum">${esc(fmtDur(m.duration_s))}</span> <span class="muted">(closed_time_ns − start_time_ns)</span>`],
      ["总字节数", `<span class="tnum">${m.total_bytes.toLocaleString("en-US")} B</span>`],
      ["EGO", egoText],
      ["时间戳", `${esc(m.timezone)} · ${esc(m.timestamp_source)}`],
    ])}
    <div class="dp-sub"><h4>话题消息数 (${m.expected} 路)</h4>${counts}</div>
    ${transfer}${replay}`);
}

function sheet(d, ui) {
  const s = d.sheet;
  const dr = ui.drawer;
  const form = dr.sheetForm;
  const errs = dr.sheetErrors || {};
  const busy = ui.busy.has("supplement");
  const btn = s.mode
    ? (form ? "" : s.mode === "fill"
      ? `<button type="button" class="btn btn--primary btn--sm" data-act="sheet-open" data-k="sh-open">补填记录单</button>`
      : `<button type="button" class="btn btn--secondary btn--sm" data-act="sheet-open" data-k="sh-open">修订</button>`)
    : `<span class="help" title="${esc(s.blocked_reason)}">${esc(s.blocked_reason)}</span>`;
  const marks = s.marks.length ? `<ul class="dp-marks">${s.marks.map((m) => `<li><span class="dp-mark tnum">${esc(m.at)}</span>${esc(m.tag)}</li>`).join("")}</ul>` : `<span class="muted">无</span>`;
  const body = form ? `<form class="dp-form" data-act="sheet-form" novalidate>
      <p class="help">${s.mode === "fill" ? "补填后该段不再计入待补记." : "修订不覆盖原记录, 每次保存追加一个新版本."}</p>
      <div class="ios-group">
        <div class="ios-row" role="radiogroup" aria-labelledby="sh-outcome-k"><span class="ios-row__k" id="sh-outcome-k">采集结论<span class="req">*</span></span>
          <div class="ios-seg">${OUTCOMES.map((o) => `<label class="ios-seg__opt"><input type="radio" name="sh-outcome" value="${o}" data-act="sheet-input" data-field="outcome" data-k="sh-o-${o}"${attr(form.outcome === o, "checked")}><span>${o}</span></label>`).join("")}</div></div>
        <label class="ios-row"><span class="ios-row__k">穿戴者<span class="req">*</span></span><input class="ios-input" data-act="sheet-input" data-field="wearer" value="${esc(form.wearer)}" placeholder="填写姓名" data-k="sh-wearer" autocomplete="off"></label>
        <label class="ios-row ios-row--top"><span class="ios-row__k">现场备注</span><textarea class="ios-input" rows="2" placeholder="可选" data-act="sheet-input" data-field="note" data-k="sh-note">${esc(form.note)}</textarea></label>
      </div>
      ${["outcome", "wearer", "form"].map((k) => (errs[k] ? `<p class="field-error">${esc(errs[k])}</p>` : "")).join("")}
      <div class="dp-form__foot"><button type="submit" class="btn btn--primary btn--sm${busy ? " is-busy" : ""}" data-k="sh-save"${attr(busy, "disabled")}>${s.mode === "fill" ? "保存记录单" : "保存修订"}</button>
        <button type="button" class="btn btn--link btn--sm" data-act="sheet-cancel" data-k="sh-cancel">取消</button></div>
    </form>` : "";
  const hist = s.revisions.length ? `${toggle("revs", !!dr.open.revs, dr.open.revs ? "收起修订历史" : `修订历史 (v${s.revisions[0].revision})`, ui)}
    ${dr.open.revs ? `<ol class="dp-revs">${s.revisions.map((r) => `<li><b>v${r.revision}</b> <span class="tnum muted">${esc(r.time)}</span> · ${esc(r.outcome)} · 穿戴者 ${esc(r.wearer)}${r.note ? ` · ${esc(r.note)}` : ""}</li>`).join("")}</ol>` : ""}` : "";
  return sec("sheet", "采集记录单与补记", `
    ${kv([
      ["批次", s.batch ? esc(s.batch) : `<span class="muted">无记录单 (历史/命令行数据)</span>`],
      ["任务", esc(s.task || "—")],
      ["穿戴者", esc(s.wearer || "—")],
      ["输入设备", esc(s.device || "—")],
      ["运行配置", s.run_id ? `<code>${esc(s.run_id)}</code> · <code>${esc(s.config_hash)}</code>` : `<span class="muted">—</span>`],
      ["采集结论", outcomeTag(s.outcome, s.field_redo)],
      ["现场备注", s.note ? esc(s.note) : `<span class="muted">无</span>`],
      ["异常标记", marks],
    ])}
    ${body}
    <div class="dp-sec__foot">${hist}</div>`, s.mode ? { extra: btn } : { sub: esc(s.blocked_reason) });
}

function derived(d, ui) {
  if (!d.derived_details.length) return "";
  const items = d.derived_details.map((x) => `<div class="dp-derived">
      <div class="dp-derived__head">${tag("派生", "primary")}<b>上半身平滑 ${x.sigma_ms}ms</b><span class="spacer"></span>
        ${actionBtn(d.derived.find((z) => z.derived_id === x.id)?.actions.find((a) => a.id === "cleanup_processed"), { id: d.session_id, k: `dv-clean-${x.id}`, extra: ` data-derived="${esc(x.id)}"` })}</div>
      <p class="help tnum">sigma_ms = ${x.sigma_ms} · gap_ms = ${x.gap_ms} · ${esc(x.bytes)} · ${esc(x.created_at)} · 原录制 <span class="dp-code">${esc(d.session_id)}</span></p>
      ${compactTable(["关节 (smoothing_report.json)", { label: "步长 RMS 原始 (rad)", num: true }, { label: "平滑 (rad)", num: true }, { label: "最大改变量 (rad)", num: true }],
        x.joints.map((j) => [`<code>${esc(j.joint)}</code>`, j.raw_rms_step_rad.toFixed(4), j.smooth_rms_step_rad.toFixed(4), j.max_change_rad.toFixed(4)]))}
    </div>`).join("");
  return sec("derived", "后处理派生", items, { sub: "平滑同时抑制快速动作, 请对比后再决定是否采用" });
}

function paths(d, ui) {
  const open = !!ui.drawer.open.paths;
  return sec("paths", "物理路径与存储", open ? `<ul class="dp-paths">${d.paths.map((p) => `<li><span class="dp-paths__k">${esc(p.label)}</span><code class="dp-paths__v" title="${esc(p.path)}">${esc(p.path)}</code><span class="tnum muted">${esc(p.bytes)}</span>${copyBtn(p.path, `path-${p.key}`, ui)}</li>`).join("") || `<li class="muted">本机与板端均无副本</li>`}</ul>` : "", {
    extra: toggle("paths", open, open ? "收起" : `展开 (${d.paths.length})`, ui),
  });
}

export function renderDrawer(d, ui) {
  if (!d) return `<div class="dp-dr__body"><p class="help"><span id="dp-dr-title">该录制已不存在 (可能已被清理).</span> ${closeBtn('data-act="drawer-close"', "收起详情", "dr-close")}</p></div>`;
  return `${head(d, ui)}
    <div class="dp-dr__body" tabindex="-1">
      ${forensic(d)}${timeline(d, ui)}${machine(d, ui)}${sheet(d, ui)}${derived(d, ui)}${paths(d, ui)}
    </div>`;
}
