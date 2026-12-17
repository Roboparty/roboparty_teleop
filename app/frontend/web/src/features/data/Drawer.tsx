// Detail drawer (design §4): the full trace of one recording. Paths appear only here and on the cleanup page.
import React, { useEffect, useRef, useState } from "react";
import { cx } from "../../shared/lib/cx";
import { dataApi, fieldErrors, type Detail } from "./api";
import { useData } from "./context";
import { fmtDur, fmtNum } from "./format";
import { type ActionHandler, ActionButton, CompactTable, CopyButton, FieldError, Ico, InlineJob, MoreMenu, OutcomeTag, PrimaryButton, Spin, Tag, Toggle } from "./ui";

export interface DrawerOpen {
  section?: string | null;
  tl?: string | null;
  sheet?: boolean;
}

// Sections use the capture page's section heading (.sec): icon tile + small title (14 px / 600) + one-line note (12 px),
// in-section actions on the right; content is not indented.
const SEC_ICON = { forensic: "alert", timeline: "history", machine: "shield", sheet: "clipboard", derived: "layers", paths: "folder" } as const;

function Sec({ id, title, extra, sub, cls, children }: {
  id: keyof typeof SEC_ICON;
  title: React.ReactNode;
  extra?: React.ReactNode;
  sub?: React.ReactNode;
  cls?: string;
  children?: React.ReactNode;
}) {
  return (
    <section className={cx("dp-sec sec", cls)} id={`dp-sec-${id}`} aria-labelledby={`dp-sec-${id}-t`}>
      <div className="sec__head">
        <span className="sec__ico" aria-hidden="true"><Ico name={SEC_ICON[id]} /></span>
        <div className="sec__hd"><h3 className="sec__title" id={`dp-sec-${id}-t`}>{title}</h3>{sub && <p className="sec__sub">{sub}</p>}</div>
        {extra && <div className="sec__aside">{extra}</div>}
      </div>
      {children && <div className="dp-sec__body">{children}</div>}
    </section>
  );
}

function Kv({ pairs }: { pairs: ([string, React.ReactNode] | false | null | undefined | 0 | "")[] }) {
  return (
    <dl className="dp-kv">
      {pairs.filter((p): p is [string, React.ReactNode] => Array.isArray(p)).map(([k, v]) => (
        <React.Fragment key={k}><dt>{k}</dt><dd>{v}</dd></React.Fragment>
      ))}
    </dl>
  );
}

function Timeline({ d, openKey, setOpenKey }: { d: Detail; openKey: string | null; setOpenKey: (k: string | null) => void }) {
  const cur = d.timeline.find((s) => s.key === openKey);
  return (
    <Sec id="timeline" title="生命周期时间线" sub="点击阶段查看修订与事件">
      <ol className="dp-tl">
        {d.timeline.map((s, i) => (
          <li key={s.key} className={`dp-tl__node is-${s.state}`}>
            <button type="button" className="dp-tl__btn" aria-expanded={openKey === s.key} title={s.history.length ? "查看该阶段的修订与事件记录" : "暂无记录"}
              onClick={() => setOpenKey(openKey === s.key ? null : s.key)}>
              <span className="dp-tl__dot" aria-hidden="true">
                {s.state === "done" ? <Ico name="check" /> : s.state === "error" ? "!" : i + 1}
              </span>
              <span className="dp-tl__title">{s.title}</span>
              <span className="dp-tl__meta tnum">{[s.time, s.person].filter(Boolean).join(" · ") || "—"}</span>
              <span className="dp-tl__sum">{s.summary}</span>
            </button>
          </li>
        ))}
      </ol>
      {cur && (
        <div className="dp-tl__hist">
          <h4>{cur.title} · 修订与事件记录</h4>
          {cur.history.length ? (
            <ol>{cur.history.map((h, i) => <li key={i}><span className="tnum muted">{h.time}</span>{h.text}</li>)}</ol>
          ) : <p className="help">暂无记录.</p>}
        </div>
      )}
    </Sec>
  );
}

function Forensic({ d }: { d: Detail }) {
  const g = d.forensic;
  if (!g) return null;
  return (
    <Sec id="forensic" cls="is-alert" title="异常原因与取证指引">
      <div className="dp-forensic">
        <p className="dp-forensic__title">{g.title}</p>
        <p>{g.note}</p>
        <Kv pairs={[
          !!g.error && ["录制器错误", <code>{g.error}</code>],
          g.missing.length > 0 && ["缺失话题", <span className="tone-err">{g.missing.join(", ")}</span>],
          g.queue_dropped != null && ["队列丢弃", <span className="tnum">{g.queue_dropped}</span>],
        ]} />
        <h4>取证指引</h4>
        <ol className="dp-steps">{g.steps.map((s) => <li key={s}>{s}</li>)}</ol>
      </div>
    </Sec>
  );
}

function Machine({ d, open, toggle }: { d: Detail; open: Record<string, boolean>; toggle: (k: string) => void }) {
  const m = d.machine;
  if (!m) return <Sec id="machine" title="完整性与机器元数据"><p className="help">{d.machine_missing_reason}.</p></Sec>;
  const t = d.transfer_info;
  const tiles: [string, string, string, string][] = [
    ["是否已收尾", m.counts_final ? "已收尾" : "未收尾", m.counts_final ? m.status : "closed_time_ns 为空", m.counts_final ? "ok" : "err"],
    ["缺失话题", `${m.missing_topics.length} / ${m.expected}`, m.missing_topics.length ? m.missing_topics.join(", ") : `${m.expected} 路话题均有消息`, m.missing_topics.length ? "err" : "ok"],
    ["队列丢弃", `${m.queue_dropped} 次`, "写入队列溢出次数", m.queue_dropped ? "err" : "neutral"],
    ["传输校验", t ? t.status_text : d.local_state === "present" ? "未经系统校验" : "未回传", t ? `来源 ${t.source_host}` : "—",
      d.local_verified ? "ok" : d.local_state === "present" ? "warn" : "neutral"],
  ];
  const ego = m.ego_enabled && m.ego
    ? `启用 · ${m.ego.name ?? ""} ${m.ego.serial ?? ""} · ${m.ego.width}×${m.ego.height} ${m.ego.codec ?? ""} ${m.ego.fps} fps · IMU ${m.ego.imu_rate} Hz`
    : "未启用";
  const r = d.replay_summary;
  return (
    <Sec id="machine" title="完整性与机器元数据">
      <div className="dp-tiles">
        {tiles.map(([k, v, sub, tone]) => (
          <div key={k} className={`dp-tile is-${tone}`}><span className="dp-tile__k">{k}</span><b className="tnum">{v}</b><span className="dp-tile__sub" title={sub}>{sub}</span></div>
        ))}
      </div>
      <Kv pairs={[
        ["schema_version", <><span className="tnum">{m.schema_version}</span>{m.schema_version !== 6 && <> <Tag tone="warn">旧格式</Tag></>}</>],
        ["开始时间", <span className="tnum">{m.started_at}</span>],
        ["收尾时间", <span className="tnum">{m.closed_at}</span>],
        ["时长", <><span className="tnum">{fmtDur(m.duration_s)}</span> <span className="muted">(closed_time_ns − start_time_ns)</span></>],
        ["总字节数", <span className="tnum">{fmtNum(m.total_bytes)} B</span>],
        ["EGO", ego],
        ["时间戳", `${m.timezone} · ${m.timestamp_source}`],
      ]} />
      <div className="dp-sub">
        <h4>话题消息数 ({m.expected} 路)</h4>
        <CompactTable cols={["话题", { label: "消息数", num: true }]}
          rows={m.topic_counts.map((tc) => [<><code>{tc.topic}</code>{tc.missing && <> <Tag tone="err">缺失</Tag></>}</>, fmtNum(tc.count)])}
          rowClass={(i) => (m.topic_counts[i].missing ? "is-err" : undefined)} />
      </div>
      {t && (
        <div className="dp-sub">
          <h4>回传一致性</h4>
          <Kv pairs={[
            ["来源", <code>{t.source_host}:{t.remote_root}</code>],
            ["状态", t.status_text],
            ["完成时间", <span className="tnum">{t.completed_at}</span>],
            ["文件数", <span className="tnum">{t.file_count}</span>],
          ]} />
          <Toggle open={!!open.files} label={open.files ? "收起文件清单" : "查看文件清单与 SHA256"} onClick={() => toggle("files")} />
          {open.files && (
            <CompactTable cols={["文件", { label: "大小", num: true }, "SHA256"]}
              rows={t.files.map((f) => [<code>{f.path}</code>, fmtNum(f.bytes), <code className="dp-hash" title={f.sha256}>{f.sha256.slice(0, 16)}…</code>])} />
          )}
        </div>
      )}
      <div className="dp-sub" id="dp-sec-replay">
        <h4>回放报告摘要</h4>
        <Kv pairs={[
          ["回放缓存", r.status === "complete" ? <>已生成 · <span className="tnum muted">{r.built_at}</span></> : r.status_text],
          r.status === "complete" && ["告警", r.warnings.length ? <span className="tone-warn">{r.warnings.length} 条</span> : "无"],
        ]} />
        {r.warnings.length > 0 && (
          <>
            <ul className="dp-warns">
              {r.warnings.map((w) => <li key={w.key}><Ico name="alert" className="ico--sm" /><span>{w.zh}<code className="dp-warns__en">{w.en}</code></span></li>)}
            </ul>
            <p className="help">回放报告告警不含时刻, 不提供定位.</p>
          </>
        )}
        {r.brief.length > 0 && <Toggle open={!!open.brief} label={open.brief ? "收起各路频率" : "查看各路频率与最大间隔"} onClick={() => toggle("brief")} />}
        {r.brief.length > 0 && open.brief && (
          <CompactTable cols={["话题", { label: "频率 Hz", num: true }, { label: "最大间隔 ms", num: true }]}
            rows={r.brief.map((b) => [<code>{b.topic}</code>, b.hz ?? "—", b.max_gap ?? "—"])} />
        )}
      </div>
    </Sec>
  );
}

function Sheet({ d, startEdit, onSaved }: { d: Detail; startEdit: boolean; onSaved: () => void }) {
  const s = d.sheet;
  const { run, busy, toast } = useData();
  const [form, setForm] = useState<{ outcome: string; wearer: string; note: string } | null>(startEdit && s.mode ? { ...s.defaults } : null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [showRevs, setShowRevs] = useState(false);
  const wearerRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (startEdit && s.mode) {
      setForm({ ...s.defaults });
      requestAnimationFrame(() => wearerRef.current?.focus({ preventScroll: true }));
    }
  }, [startEdit, d.session_id]);

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!form) return;
    const err: Record<string, string> = {};
    if (!s.outcomes.includes(form.outcome)) err.outcome = "请选择采集结论";
    if (!form.wearer.trim()) err.wearer = "请填写穿戴者";
    setErrors(err);
    if (Object.keys(err).length) return;
    await run("supplement", () => dataApi.supplement(d.session_id, form), {
      onOk: (r) => { setForm(null); toast(`记录单已保存 (第 ${r.revision} 版)`, "ok"); onSaved(); },
      onError: (e) => setErrors(fieldErrors(e)),
    });
  };
  const head = s.mode ? (
    form ? null : s.mode === "fill"
      ? <button type="button" className="btn btn--primary btn--sm" onClick={() => { setForm({ ...s.defaults }); requestAnimationFrame(() => wearerRef.current?.focus()); }}>补填记录单</button>
      : <button type="button" className="btn btn--secondary btn--sm" onClick={() => { setForm({ ...s.defaults }); requestAnimationFrame(() => wearerRef.current?.focus()); }}>修订</button>
  ) : null;
  const saving = busy("supplement");
  return (
    <Sec id="sheet" title="采集记录单与补记" extra={head} sub={s.mode ? undefined : s.blocked_reason}>
      <Kv pairs={[
        ["批次", s.batch ?? <span className="muted">无记录单 (历史/命令行数据)</span>],
        ["任务", s.task || "—"],
        ["穿戴者", s.wearer || "—"],
        ["输入设备", s.device || "—"],
        ["运行配置", s.run_id ? <><code>{s.run_id}</code> · <code>{s.config_hash}</code></> : <span className="muted">—</span>],
        ["采集结论", <OutcomeTag outcome={s.outcome} fieldRedo={s.field_redo} />],
        ["现场备注", s.note || <span className="muted">无</span>],
        ["异常标记", s.marks.length ? <ul className="dp-marks">{s.marks.map((m, i) => <li key={i}><span className="dp-mark tnum">{m.at}</span>{m.tag}</li>)}</ul> : <span className="muted">无</span>],
      ]} />
      {form && (
        <form className="dp-form" onSubmit={submit} noValidate>
          <p className="help">{s.mode === "fill" ? "补填后该段不再计入待补记." : "修订不覆盖原记录, 每次保存追加一个新版本."}</p>
          <div className="ios-group">
            <div className="ios-row" role="radiogroup" aria-labelledby="sh-outcome-k">
              <span className="ios-row__k" id="sh-outcome-k">采集结论<span className="req">*</span></span>
              <div className="ios-seg">
                {s.outcomes.map((o) => (
                  <label key={o} className="ios-seg__opt">
                    <input type="radio" name="sh-outcome" value={o} checked={form.outcome === o} onChange={() => setForm({ ...form, outcome: o })} />
                    <span>{o}</span>
                  </label>
                ))}
              </div>
            </div>
            <label className="ios-row"><span className="ios-row__k">穿戴者<span className="req">*</span></span>
              <input ref={wearerRef} className="ios-input" value={form.wearer} placeholder="填写姓名" autoComplete="off" onChange={(ev) => setForm({ ...form, wearer: ev.target.value })} />
            </label>
            <label className="ios-row ios-row--top"><span className="ios-row__k">现场备注</span>
              <textarea className="ios-input" rows={2} placeholder="可选" value={form.note} onChange={(ev) => setForm({ ...form, note: ev.target.value })} />
            </label>
          </div>
          <FieldError msg={errors.outcome} />
          <FieldError msg={errors.wearer} />
          <FieldError msg={errors.form} />
          <div className="dp-form__foot">
            <button type="submit" className={cx("btn btn--primary btn--sm", saving && "is-busy")} disabled={saving}>{saving && <Spin />}{s.mode === "fill" ? "保存记录单" : "保存修订"}</button>
            <button type="button" className="btn btn--link btn--sm" onClick={() => { setForm(null); setErrors({}); }}>取消</button>
          </div>
        </form>
      )}
      {s.revisions.length > 0 && (
        <div className="dp-sec__foot">
          <Toggle open={showRevs} label={showRevs ? "收起修订历史" : `修订历史 (v${s.revisions[0].revision})`} onClick={() => setShowRevs((x) => !x)} />
          {showRevs && (
            <ol className="dp-revs">
              {s.revisions.map((r) => (
                <li key={r.revision}><b>v{r.revision}</b> <span className="tnum muted">{r.time}</span> · {r.outcome ?? "待补记"} · 穿戴者 {r.wearer}{r.note ? ` · ${r.note}` : ""}</li>
              ))}
            </ol>
          )}
        </div>
      )}
    </Sec>
  );
}

function Derived({ d, onAction }: { d: Detail; onAction: ActionHandler }) {
  if (!d.derived_details.length) return null;
  return (
    <Sec id="derived" title="后处理派生" sub="平滑同时抑制快速动作, 请对比后再决定是否采用">
      {d.derived_details.map((x) => (
        <div key={x.id} className="dp-derived">
          <div className="dp-derived__head">
            <Tag tone="primary">派生</Tag><b>上半身平滑 {x.sigma_ms}ms</b><span className="spacer" />
            <ActionButton action={x.actions.find((a) => a.id === "cleanup_processed")} onAction={onAction} derived={x.id} />
          </div>
          <p className="help tnum">sigma_ms = {x.sigma_ms} · gap_ms = {x.gap_ms} · {fmtNum(x.bytes)} B · {x.created_at} · 原录制 <span className="dp-code">{d.session_id}</span></p>
          <CompactTable
            cols={["关节 (smoothing_report.json)", { label: "步长 RMS 原始 (rad)", num: true }, { label: "平滑 (rad)", num: true }, { label: "最大改变量 (rad)", num: true }]}
            rows={x.joints.map((j) => [<code>{j.joint}</code>, j.raw_rms_step_rad.toFixed(4), j.smooth_rms_step_rad.toFixed(4), j.max_change_rad.toFixed(4)])} />
        </div>
      ))}
    </Sec>
  );
}

function Paths({ d, open, toggle }: { d: Detail; open: boolean; toggle: () => void }) {
  return (
    <Sec id="paths" title="物理路径与存储" extra={<Toggle open={open} label={open ? "收起" : `展开 (${d.paths.length})`} onClick={toggle} />}>
      {open && (
        <ul className="dp-paths">
          {d.paths.length ? d.paths.map((p) => (
            <li key={p.key}>
              <span className="dp-paths__k">{p.label}</span>
              <code className="dp-paths__v" title={p.path}>{p.path}</code>
              <span className="tnum muted">{p.bytes != null ? `${fmtNum(p.bytes)} B` : "—"}</span>
              <CopyButton text={p.path} />
            </li>
          )) : <li className="muted">本机与板端均无副本</li>}
        </ul>
      )}
    </Sec>
  );
}

export function DrawerView({ d, missing, open, onClose, onAction, onCancelJob, onSaved }: {
  d: Detail | null;
  missing: boolean;
  open: DrawerOpen;
  onClose: () => void;
  onAction: ActionHandler;
  onCancelJob: () => void;
  onSaved: () => void;
}) {
  const [toggles, setToggles] = useState<Record<string, boolean>>({});
  const [tl, setTl] = useState<string | null>(open.tl ?? null);
  const body = useRef<HTMLDivElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const id = d?.session_id;

  useEffect(() => {
    setToggles(open.section === "paths" ? { paths: true } : {});
    setTl(open.tl ?? null);
    if (body.current) body.current.scrollTop = 0;
  }, [id, open]);
  useEffect(() => {
    if (!open.section || !d) return;
    requestAnimationFrame(() => document.getElementById(`dp-sec-${open.section}`)?.scrollIntoView({ block: "start" }));
  }, [open, d?.session_id]);
  // The drawer is modal: focus starts on its close button (the record-sheet form then takes it when opened for editing).
  useEffect(() => {
    closeRef.current?.focus({ preventScroll: true });
  }, [id]);

  const toggle = (k: string) => setToggles((t) => ({ ...t, [k]: !t[k] }));
  const closeBtn = (
    <button ref={closeRef} type="button" className="head-btn" aria-label="收起详情" title="收起详情 (Esc)" onClick={onClose}>
      <Ico name="close" />
    </button>
  );
  if (!d) {
    return (
      <div className="dp-dr__body">
        <p className="help"><span id="dp-dr-title">{missing ? "该录制已不存在 (可能已被清理)." : "正在加载…"}</span> {closeBtn}</p>
      </div>
    );
  }
  const main = d.active_job ? <InlineJob job={d.active_job} onCancel={onCancelJob} /> : d.next_action ? <PrimaryButton action={d.next_action} onAction={onAction} /> : null;
  const sub = [d.task_name, d.batch_name].filter(Boolean).join(" · ");
  return (
    <>
      <header className="dp-dr__head">
        <div className="dp-dr__bar">
          <button type="button" className="btn btn--link btn--sm dp-dr__back" onClick={onClose}><Ico name="back" className="ico--sm" />返回列表</button>
          <h2 className="dp-dr__title tnum" id="dp-dr-title">{d.session_id}</h2>
          <CopyButton text={d.session_id} />
          <span className="spacer" />
          {closeBtn}
        </div>
        <div className="dp-dr__tags">
          <Tag tone={d.stage_pill.tone}>{d.stage_pill.text}</Tag>
          {d.trial && <Tag>体验</Tag>}
          {!d.has_sheet && <Tag>无记录单</Tag>}
          {d.flags.includes("field_redo") && <Tag>现场判重采</Tag>}
          <span className="dp-dr__sub">{sub}{sub && " · "}<span className={`tone-${d.location.tone}`}>{d.location.main}</span>{d.location.sub ? ` · ${d.location.sub}` : ""}</span>
        </div>
        <div className="dp-dr__actions">
          {main}
          <MoreMenu actions={d.actions.filter((a) => a.id !== "detail")} onAction={onAction} text="更多" />
        </div>
      </header>
      <div className="dp-dr__body" tabIndex={-1} ref={body}>
        <Forensic d={d} />
        <Timeline d={d} openKey={tl} setOpenKey={setTl} />
        <Machine d={d} open={toggles} toggle={toggle} />
        <Sheet d={d} startEdit={!!open.sheet} onSaved={onSaved} />
        <Derived d={d} onAction={onAction} />
        <Paths d={d} open={!!toggles.paths} toggle={() => toggle("paths")} />
      </div>
    </>
  );
}
