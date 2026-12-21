// /data/:sessionId/qc — full-screen QC workspace (frontend design §5.2): does this segment pass?
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import type { IconName } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { useAppStore } from "../../shared/store/appStore";
import { dataApi, errText, fieldErrors, type Qc } from "./api";
import { DataProvider, useData, useReadOnly } from "./context";
import { DialogHost, type DialogState } from "./Dialogs";
import { fmtDur } from "./format";
import { useLive } from "./hooks";
import { StagePage, ViewerFrame, ViewerSketch, type ViewerUi } from "./QcViewer";
import { ActionButton, CompactTable, copyText, FieldError, Ico, OutcomeTag, Spin, Tag, Toggle } from "./ui";
import "./data.css";

const HEARTBEAT_MS = 60_000;
const RANGE = /^\d{1,2}:\d{2}(\.\d)?\s*-\s*\d{1,2}:\d{2}(\.\d)?$/;
const parseRanges = (text: string) => text.split(/[,，;；、\n]+/).map((r) => r.trim()).filter(Boolean);

interface Form {
  conclusion: string | null;
  reason: string;
  ranges: string;
  operator: string;
  touched: boolean;
}

function validate(q: Qc, f: Form): Record<string, string> {
  const err: Record<string, string> = {};
  if (!f.conclusion) err.conclusion = "请选择质检结论";
  if (f.conclusion === "passed" && q.l1.warnings.some((w) => !w.acked)) err.conclusion = "存在未逐条确认\"已确认无影响\"的告警, 不能选择合格";
  if (f.conclusion === "passed" && !q.l1.passed) err.conclusion = "L1 完整性检查未全部通过 (含回放报告), 不能选择合格";
  if (f.conclusion && f.conclusion !== "passed" && !f.reason.trim()) err.reason = f.conclusion === "rejected" ? "选择不合格时必须填写原因" : "选择有条件可用时必须填写原因";
  if (f.conclusion === "conditional") {
    const ranges = parseRanges(f.ranges);
    if (!ranges.length) err.ranges = "选择有条件可用时必须填写问题时间段, 如 00:12-00:18";
    else if (ranges.some((r) => !RANGE.test(r))) err.ranges = "时间段格式为 mm:ss-mm:ss, 多段用逗号分隔";
  }
  if (!f.operator.trim()) err.operator = "请填写质检人";
  return err;
}

/** Checklist section: the capture page's section heading (.sec) — icon tile + small title, status tag and in-section actions on the right. */
function QcSec({ id, icon, title, aside, children }: { id: string; icon: IconName; title: string; aside?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <section className="qc-sec sec" aria-labelledby={`qc-${id}`}>
      <div className="sec__head">
        <span className="sec__ico" aria-hidden="true"><Ico name={icon} /></span>
        <div className="sec__hd"><h3 className="sec__title" id={`qc-${id}`}>{title}</h3></div>
        {aside && <div className="sec__aside">{aside}</div>}
      </div>
      <div className="qc-sec__body">{children}</div>
    </section>
  );
}

const L2_COLS = ["话题", { label: "消息数", num: true }, { label: "频率 Hz", num: true }, { label: "最大间隔 ms", num: true },
  { label: "超时缺口", num: true, title: "超过新鲜度阈值 (100 ms, 双手 250 ms) 的间隔次数" }, { label: "序号缺口", num: true, title: "仅 EGO 话题带设备序号" }, { label: "非数值", num: true }];

function QcWorkspace({ id }: { id: string }) {
  const navigate = useNavigate();
  const { run, toast, busy, bump } = useData();
  const readOnly = useReadOnly();
  const claimControl = useAppStore((s) => s.claimControl);
  const { data: q, error } = useLive<Qc>(() => dataApi.qc(id), [id]);
  const [form, setForm] = useState<Form>({ conclusion: null, reason: "", ranges: "", operator: "", touched: false });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<{ revision: number; conclusion: string } | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [viewer, setViewer] = useState<ViewerUi>({ cursor: 0, playing: false, tab: "joints", highlight: null });
  const [seekHint, setSeekHint] = useState<string | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const opening = useRef(false);
  const alive = useRef(true);
  const operatorSeeded = useRef(false);

  useEffect(() => {
    alive.current = true;
    document.documentElement.scrollTop = 0;
    return () => {
      alive.current = false;
      void dataApi.replayClose(id); // release the viewer and its cleanup lock
    };
  }, [id]);

  /** One open request per workspace; failures hold until an explicit retry; stale answers are ignored. */
  const openReplay = useCallback(async (reset = false) => {
    if (opening.current || (openError && !reset)) return;
    opening.current = true;
    setOpenError(null);
    if (reset) await dataApi.replayClose(id);
    const res = await dataApi.replayOpen(id);
    opening.current = false;
    if (!alive.current) return;
    if (!res.ok) {
      setOpenError(errText(res.error));
      if (res.error.code === "NOT_OPERATOR") toast(errText(res.error), "warn");
    }
    bump();
  }, [id, openError, toast, bump]);

  useEffect(() => {
    if (!q) return;
    if (!operatorSeeded.current) {
      operatorSeeded.current = true;
      setForm((f) => ({ ...f, operator: f.operator || q.operator_default }));
    }
    if (q.suggested && !form.touched && !form.conclusion) setForm((f) => ({ ...f, conclusion: q.suggested ?? null }));
    if (q.replay.state === "opening" && !openError) void openReplay();
  }, [q, form.touched, form.conclusion, openError, openReplay]);

  // Keep the viewer alive while the workspace is open.
  const ready = q?.replay.state === "ready";
  useEffect(() => {
    if (!ready) return;
    const t = setInterval(() => void dataApi.replayHeartbeat(id), HEARTBEAT_MS);
    return () => clearInterval(t);
  }, [ready, id]);

  // Mock viewer playback.
  useEffect(() => {
    if (!viewer.playing || !q) return;
    const dur = Math.max(1, q.viewer.duration);
    const t = setInterval(() => setViewer((v) => {
      const cursor = Math.min(dur, v.cursor + 0.1);
      return { ...v, cursor, playing: cursor < dur };
    }), 100);
    return () => clearInterval(t);
  }, [viewer.playing, q]);

  const back = () => navigate("/data");
  if (!q) {
    return (
      <main className="dp rp-data is-qc" aria-label="质检">
        <div className="qc">
          <header className="qc-top">
            <button type="button" className="btn btn--secondary btn--sm" onClick={back}><Ico name="back" className="ico--sm" />返回数据列表</button>
            <h1 className="qc-top__title">{error?.code === "NOT_FOUND" ? "录制不存在" : "质检"}</h1>
          </header>
          <div className="qc-stage">{error ? <p>{error.code === "NOT_FOUND" ? `录制 ${id} 不存在或已被清理.` : errText(error)}</p> : <><Spin /><p>正在读取质检清单…</p></>}</div>
        </div>
      </main>
    );
  }

  const toggleDraft = async (key: string, call: () => ReturnType<typeof dataApi.qcAck>) => {
    await run(key, call);
  };
  const save = async (ev: React.FormEvent) => {
    ev.preventDefault();
    const submitted = { ...form };
    const err = validate(q, submitted);
    setErrors(err);
    if (Object.keys(err).length) return;
    await run("qc_save", () => dataApi.qcSave(q.session_id, { conclusion: submitted.conclusion, reason: submitted.reason, ranges: submitted.ranges, operator: submitted.operator }), {
      onOk: (r) => {
        if (!alive.current) return;
        setSaved({ revision: r.revision ?? 0, conclusion: submitted.conclusion ?? "" });
        toast(`已保存质检结论 (第 ${r.revision} 次记录)`, "ok");
      },
      onError: (e) => { if (alive.current) setErrors(fieldErrors(e)); },
    });
  };
  const seekMark = async (t: number, at: string) => {
    setViewer((v) => ({ ...v, highlight: t, cursor: q.seek_supported ? t : v.cursor }));
    if (!q.seek_supported) {
      await copyText(at);
      setSeekHint(`查看器暂不支持按时刻跳转: 已高亮该标记并复制时刻 ${at}, 请在时间轴手动定位`);
    }
  };
  const nextSegment = () => navigate("/data?sub=qc");
  const redo = () => void run(`redo-${q.session_id}`, () => dataApi.redo(q.session_id), {
    onOk: (r) => toast(`${r.already ? "已登记过重采需求" : "已安排重采"}，批次「${r.batch}」待重采 ${r.redo} 段${r.batch_closed ? "。原批次已关闭，请新建批次补采" : "，采集页批次条同步显示"}`, "ok"),
    onError: (e) => toast(errText(e), "warn"),
  });

  const l1 = q.l1;
  const pending = l1.items.some((i) => i.passed == null);
  const unacked = l1.warnings.filter((w) => !w.acked).length;
  const l3done = q.l3.filter((i) => i.checked).length;
  const stage = StagePage({
    replay: q.replay, openError, opening: opening.current,
    onReopen: () => void openReplay(true),
    onClaim: async () => { await claimControl(); setOpenError(null); bump(); },
    onCancelBuild: () => void run("cancel-build", () => dataApi.cancelRecordingJob(q.session_id), { onOk: () => toast("已取消生成", "info") }),
    onBack: back,
    onSettings: () => navigate("/settings"),
  });
  const needReason = !!form.conclusion && form.conclusion !== "passed";
  const noOperator = !form.operator.trim();
  const saving = busy("qc_save");
  const savedLabel = saved && q.conclusions.find((c) => c.id === saved.conclusion)?.label;

  return (
    <main className="dp rp-data is-qc" aria-label="质检">
      <div className="qc">
        <header className="qc-top">
          <button type="button" className="btn btn--secondary btn--sm" onClick={back}><Ico name="back" className="ico--sm" />返回数据列表</button>
          <h1 className="qc-top__title">质检 <span className="tnum">{q.session_id}</span></h1>
          <span className="qc-top__meta">{[q.task, q.batch, fmtDur(q.duration_s), q.ego_applicable ? "含 EGO" : "纯关节"].filter(Boolean).join(" · ")}</span>
          <span className="spacer" />
          <span className="tag tag--primary"><Ico name="lock" className="ico--sm" />离线回放 · 不向机器人发送指令</span>
        </header>
        <p className="qc-boundary" role="note">校验通过只代表复制一致, 回放生成完整只代表缓存完整, 都不代表适合训练</p>
        <div className="qc-grid">
          <section className="qc-view" aria-label="离线回放视图">
            {stage ?? (q.replay.mock || !q.replay.iframe_url
              ? <ViewerSketch q={q} ui={viewer} set={(p) => setViewer((v) => ({ ...v, ...p }))}
                  onTogglePlay={() => setViewer((v) => ({ ...v, playing: !v.playing, cursor: !v.playing && v.cursor >= q.viewer.duration ? 0 : v.cursor }))} />
              : <ViewerFrame replay={q.replay} />)}
          </section>
          <aside className="qc-panel" aria-label="检查清单与结论">
            <div className="qc-panel__body">
              <QcSec id="l1" icon="shield" title="L1 完整性" aside={pending ? <Tag tone="primary">生成中</Tag> : l1.passed ? <Tag tone="ok">通过</Tag> : <Tag tone="err">未通过</Tag>}>
                <ul className="qc-chk">
                  {l1.items.map((i) => (
                    <li key={i.key} className={i.passed == null ? "is-pending" : i.passed ? "is-ok" : "is-err"}>
                      <span className="qc-chk__ico" aria-hidden="true">{i.passed == null ? <Spin /> : <Ico name={i.passed ? "check" : "close"} className="ico--sm" />}</span>
                      <span><b>{i.label}</b><span className="qc-chk__d">{i.detail}</span></span>
                      <span className="sr-only">{i.passed == null ? "生成中" : i.passed ? "通过" : "未通过"}</span>
                    </li>
                  ))}
                </ul>
                {l1.warnings.length > 0 && (
                  <div className="qc-warns">
                    <h4>回放报告告警 {l1.warnings.length} 条{unacked ? <> · <span className="tone-warn">{unacked} 条待确认</span></> : " · 已全部确认"}</h4>
                    <ul>
                      {l1.warnings.map((w) => (
                        <li key={w.key}>
                          <span className="qc-warns__t">{w.zh}
                            <button type="button" className="btn btn--link btn--sm" aria-expanded={!!open[`en-${w.key}`]} onClick={() => setOpen((o) => ({ ...o, [`en-${w.key}`]: !o[`en-${w.key}`] }))}>原文</button>
                            {open[`en-${w.key}`] && <code className="dp-warns__en">{w.en}</code>}
                          </span>
                          <label className="qc-ack">
                            <input type="checkbox" className="dp-check" checked={w.acked} disabled={busy(`ack-${w.key}`)} onChange={(ev) => void toggleDraft(`ack-${w.key}`, () => dataApi.qcAck(q.session_id, w.key, ev.target.checked))} />
                            <span>已确认无影响</span>
                          </label>
                        </li>
                      ))}
                    </ul>
                    <p className="help">报告告警不含时刻, 不提供定位. 缓存重建后需重新确认.</p>
                  </div>
                )}
              </QcSec>

              <QcSec id="l2" icon="activity" title="L2 信号质量"
                aside={<Toggle open={!!open.l2} label={open.l2 ? "收起" : `查看各路数值 (${q.l2.rows.length} 路)`} onClick={() => setOpen((o) => ({ ...o, l2: !o.l2 }))} />}>
                {open.l2 && (q.l2.rows.length ? (
                  <>
                    <div className="qc-table-wrap">
                      <CompactTable cols={L2_COLS} className="qc-l2"
                        rows={q.l2.rows.map((r) => [<span title={r.topic}>{r.label}</span>, (r.count ?? 0).toLocaleString("en-US"), r.hz ?? "—", r.max_gap ?? "—", r.stale ?? "—", r.seq ?? "—", r.nonfinite])} />
                    </div>
                    {q.l2.videos.length > 0 && (
                      <p className="qc-videos"><Ico name="film" className="ico--sm" />双目视频: {q.l2.videos.map((v) => `${v.label} ${v.frames} 帧 / ${v.duration_s ?? "—"} s`).join("; ")}</p>
                    )}
                    <p className="help">只展示数值与报告告警, 不做合格 / 不合格判定 (阈值由数据使用方决定). "质量为 0"的时段请在回放视图 Quality 页签目检.</p>
                    {q.l2.has_ego && <p className="help">机器人时钟与 EGO 时钟未自动跨设备同步, 请勿据此评判跨设备同步精度.</p>}
                  </>
                ) : <p className="help">回放报告生成后显示.</p>)}
              </QcSec>

              <QcSec id="l3" icon="film" title="L3 内容目检" aside={<>
                <span className="muted tnum">{l3done} / {q.l3.length}</span>
                <button type="button" className="btn btn--secondary btn--sm" disabled={l3done === q.l3.length}
                  onClick={() => void run("l3-all", () => dataApi.qcL3(q.session_id, { all: q.l3.map((i) => i.key) }))}>全部正常</button>
              </>}>
                <div className="qc-l3">
                  {q.l3.map((i) => (
                    <label key={i.key} className="check">
                      <input type="checkbox" checked={i.checked} onChange={(ev) => void toggleDraft(`l3-${i.key}`, () => dataApi.qcL3(q.session_id, { key: i.key, checked: ev.target.checked }))} />
                      <span>{i.label}</span>
                    </label>
                  ))}
                </div>
              </QcSec>

              <QcSec id="l4" icon="flag" title="L4 任务结果" aside={<span className="help">来自采集页段验收 (只读)</span>}>
                <dl className="dp-kv">
                  <dt>采集结论</dt><dd><OutcomeTag outcome={q.l4.outcome} fieldRedo={q.l4.field_redo} /></dd>
                  <dt>穿戴者</dt><dd>{q.l4.wearer || "—"}</dd>
                  <dt>现场备注</dt><dd>{q.l4.note || <span className="muted">无</span>}</dd>
                  <dt>异常标记</dt>
                  <dd>
                    {q.l4.marks.length ? (
                      <ul className="qc-marks">
                        {q.l4.marks.map((m) => (
                          <li key={m.elapsed_s}>
                            <button type="button" className={cx("dp-mark dp-mark--btn tnum", viewer.highlight === m.elapsed_s && "is-hl")} title="定位到该时刻" onClick={() => void seekMark(m.elapsed_s, m.at)}>
                              <Ico name="flag" className="ico--sm" />{m.at}
                            </button>
                            <span>{m.tag}</span>
                          </li>
                        ))}
                      </ul>
                    ) : <span className="muted">无</span>}
                    {seekHint && <p className="help" role="status">{seekHint}</p>}
                  </dd>
                </dl>
              </QcSec>

              {q.history.length > 0 && (
                <QcSec id="hist" icon="history" title="历史质检记录" aside={<span className="help">只追加, 不覆盖</span>}>
                  <ol className="dp-revs">
                    {q.history.map((h) => (
                      <li key={h.revision}><b>#{h.revision}</b> <Tag tone={h.tone}>{h.text}</Tag> <span className="tnum muted">{h.time}</span> · 质检人 {h.operator}{h.ranges.length ? ` · ${h.ranges.join(", ")}` : ""}{h.reason ? ` · ${h.reason}` : ""}</li>
                    ))}
                  </ol>
                </QcSec>
              )}
            </div>

            <div className="qc-panel__foot">
              {saved && (
                <div className="qc-saved" role="status">
                  <Ico name="okCircle" className="ico--sm" /><span>已保存第 {saved.revision} 次质检记录 · {savedLabel}</span>
                  <span className="qc-saved__acts">
                    {saved.conclusion === "passed" && !q.archived && (
                      <button type="button" className="btn btn--primary btn--sm" onClick={() => setDialog({ type: "archive", id: q.session_id, legacy: false, operator: form.operator })}>标记已归档</button>
                    )}
                    {saved.conclusion === "rejected" && <ActionButton action={q.redo_action} variant="primary" size="btn--sm" onAction={(a) => (a.enabled ? redo() : toast(a.disabled_reason ?? "当前不可用", "warn"))} />}
                    <button type="button" className="btn btn--secondary btn--sm" onClick={nextSegment}>返回列表检查下一段</button>
                  </span>
                </div>
              )}
              <form className="dp-form qc-form" noValidate onSubmit={save}>
                <p className="ios-list__head" id="qc-concl-k">结论{q.suggested ? ` · 建议: ${q.suggested_text}` : ""}</p>
                <div className="ios-seg qc-concls" role="radiogroup" aria-labelledby="qc-concl-k">
                  {q.conclusions.map((c) => (
                    <label key={c.id} className="ios-seg__opt" title={q.suggested === c.id ? "建议结论: L1 不通过 → 不合格; 通过但有告警 → 有条件可用; 否则合格" : undefined}>
                      <input type="radio" name="qc-concl" value={c.id} checked={form.conclusion === c.id}
                        onChange={() => { setForm((f) => ({ ...f, conclusion: c.id, touched: true })); setErrors({}); setSaved(null); }} />
                      <span>{c.label}</span>
                      {q.suggested === c.id && <span className="qc-sugg">建议</span>}
                    </label>
                  ))}
                </div>
                <FieldError msg={errors.conclusion} />
                {q.l4.failed_hint && form.conclusion !== "rejected" && <p className="help tone-warn">{q.l4.failed_hint}</p>}
                <div className="ios-group">
                  {form.conclusion === "conditional" && (
                    <label className="ios-row"><span className="ios-row__k">时间段<span className="req">*</span></span>
                      <input className="ios-input tnum" placeholder="如 00:12-00:18, 多段用逗号分隔" value={form.ranges} autoComplete="off"
                        onChange={(ev) => { setForm((f) => ({ ...f, ranges: ev.target.value })); setErrors(({ ranges: _r, ...e }) => e); }} />
                    </label>
                  )}
                  <label className="ios-row ios-row--top"><span className="ios-row__k">原因{needReason && <span className="req">*</span>}</span>
                    <textarea className="ios-input" rows={2} placeholder={needReason ? "必填: 写明不可用或需注意的原因" : "可选"} value={form.reason}
                      onChange={(ev) => { setForm((f) => ({ ...f, reason: ev.target.value })); setErrors(({ reason: _r, ...e }) => e); }} />
                  </label>
                  <label className="ios-row"><span className="ios-row__k">质检人<span className="req">*</span></span>
                    <input className="ios-input" placeholder="填写姓名" value={form.operator} autoComplete="off" onChange={(ev) => setForm((f) => ({ ...f, operator: ev.target.value }))} />
                  </label>
                </div>
                <FieldError msg={errors.ranges} />
                <FieldError msg={errors.reason} />
                {noOperator ? <p className="help">请填写质检人后保存，默认填入上次输入的姓名。</p> : <FieldError msg={errors.operator} />}
                <button type="submit" className={cx("btn btn--primary btn--block qc-save", saving && "is-busy")} disabled={saving || noOperator || readOnly}
                  title={readOnly ? "只读观看, 请先接管操作" : noOperator ? "请先填写质检人" : ""}>
                  {saving && <Spin />}保存质检结论
                </button>
                <FieldError msg={errors.form} alert />
              </form>
            </div>
          </aside>
        </div>
      </div>
      <DialogHost dialog={dialog} onClose={() => setDialog(null)} />
    </main>
  );
}

export function QcPage(): React.ReactElement {
  const { sessionId = "" } = useParams();
  return (
    <DataProvider>
      <QcWorkspace key={sessionId} id={sessionId} />
    </DataProvider>
  );
}
