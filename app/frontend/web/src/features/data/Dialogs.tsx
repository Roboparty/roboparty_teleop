// Confirmation layers (design §1.2, §4.2, §6): mark archived, generate smoothing, two-phase cleanup.
// Cancel lives only in the top-right X (also Esc / backdrop); the footer holds one primary button.
import React, { useEffect, useState } from "react";
import { Modal } from "../../shared/components/Modal";
import { cx } from "../../shared/lib/cx";
import { dataApi, errText, fieldErrors, type Job, type Plan, type Scope } from "./api";
import { useData } from "./context";
import { fmtBytes, fmtClock, shortId } from "./format";
import { FieldError, Ico, Spin } from "./ui";

export type DialogState =
  | { type: "archive"; id: string; legacy: boolean; operator: string }
  | { type: "smooth"; id: string }
  | { type: "cleanup"; targets: string[]; derived: string[]; scope?: string | null };

const blank = (v: string) => !v.trim();

function Frame({ title, children, footer, onClose, wide, role, dismissible = true }: {
  title: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
  onClose: () => void;
  wide?: boolean;
  role?: "dialog" | "alertdialog";
  dismissible?: boolean;
}) {
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={title} footer={footer} wide={wide} role={role}
      dismissible={dismissible} showClose={dismissible} className="rp-data" restoreOpenerFocus focusCloseOnOpen={role === "alertdialog"}>
      {children}
    </Modal>
  );
}

export function ArchiveDialog({ d, onClose }: { d: Extract<DialogState, { type: "archive" }>; onClose: () => void }) {
  const { run, busy, toast } = useData();
  const [confirmed, setConfirmed] = useState(false);
  const [operator, setOperator] = useState(d.operator);
  const [location, setLocation] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const saving = busy("archive");
  const submit = async () => {
    const err: Record<string, string> = {};
    if (!confirmed) err.confirmed = "请先勾选确认已留存到团队存储";
    if (blank(operator)) err.operator = "请填写归档人";
    setErrors(err);
    if (Object.keys(err).length) return;
    await run("archive", () => dataApi.archive(d.id, { confirmed, operator, location }), {
      onOk: () => { onClose(); toast("已标记归档 · 系统仅记录归档状态, 未拷贝或上传文件", "ok"); },
      onError: (e) => setErrors(fieldErrors(e)),
    });
  };
  return (
    <Frame title="标记已归档" onClose={onClose}
      footer={<button type="button" className={cx("btn btn--primary btn--block", saving && "is-busy")} disabled={saving} onClick={submit}>{saving && <Spin />}确认标记已归档</button>}>
      <p className="modal__text">录制 <span className="dp-code">{d.id}</span>{d.legacy ? " (旧格式, 不要求质检)" : ""}</p>
      <form className="dp-form" noValidate onSubmit={(ev) => { ev.preventDefault(); void submit(); }}>
        <label className="check">
          <input type="checkbox" checked={confirmed} autoFocus onChange={(ev) => setConfirmed(ev.target.checked)} />
          <span>我已将该数据留存到团队存储 <span className="muted">(系统仅记录归档状态, 不会拷贝或上传文件)</span></span>
        </label>
        <FieldError msg={errors.confirmed} alert />
        <div className="ios-group">
          <label className="ios-row"><span className="ios-row__k">归档人<span className="req">*</span></span>
            <input className="ios-input" value={operator} placeholder="填写姓名" autoComplete="off" onChange={(ev) => setOperator(ev.target.value)} />
          </label>
          <label className="ios-row"><span className="ios-row__k">存放位置</span>
            <input className="ios-input" value={location} placeholder="可选, 如 NAS 路径, 硬盘编号" autoComplete="off" onChange={(ev) => setLocation(ev.target.value)} />
          </label>
        </div>
        <FieldError msg={errors.operator} alert />
        <FieldError msg={errors.form} alert />
      </form>
    </Frame>
  );
}

export function SmoothDialog({ d, onClose }: { d: Extract<DialogState, { type: "smooth" }>; onClose: () => void }) {
  const { run, busy, toast } = useData();
  const [sigma, setSigma] = useState("60");
  const [gap, setGap] = useState("100");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const saving = busy("smooth");
  const submit = async () => {
    const err: Record<string, string> = {};
    if (!(Number(sigma) > 0)) err.sigma = "请输入正数, 如 60";
    if (!(Number(gap) > 0)) err.gap = "请输入正数, 如 100";
    setErrors(err);
    if (Object.keys(err).length) return;
    await run("smooth", () => dataApi.createJob("smooth", [d.id], { sigma_ms: Number(sigma), gap_ms: Number(gap) }), {
      onOk: () => { onClose(); toast("已开始生成平滑版本, 完成后显示在原录制下方", "ok"); },
      onError: (e) => setErrors(fieldErrors(e)),
    });
  };
  const s = Number(sigma);
  return (
    <Frame title="生成平滑版本 (上半身)" onClose={onClose}
      footer={<button type="button" className={cx("btn btn--primary btn--block", saving && "is-busy")} disabled={saving} onClick={submit}>{saving && <Spin />}开始生成</button>}>
      <p className="modal__text">原录制 <span className="dp-code">{d.id}</span></p>
      <div className="dp-note"><Ico name="info" />
        <p>离线处理, 使用未来样本, 不能用于实时控制; 原始数据不变; 平滑会同时抑制快速动作, 请对比后再决定是否采用.
          处理后的 <code>/joint_states</code> 和 <code>/action</code> 仍描述原始执行, 不是机器人对平滑目标的响应.</p>
      </div>
      <form className="dp-form" noValidate onSubmit={(ev) => { ev.preventDefault(); void submit(); }}>
        <div className="ios-group">
          <label className="ios-row"><span className="ios-row__k">sigma</span>
            <input className="ios-input tnum" type="number" min={1} step={1} inputMode="numeric" value={sigma} autoFocus onChange={(ev) => setSigma(ev.target.value)} />
            <span className="ios-unit">ms</span>
          </label>
          <label className="ios-row"><span className="ios-row__k">gap</span>
            <input className="ios-input tnum" type="number" min={1} step={1} inputMode="numeric" value={gap} onChange={(ev) => setGap(ev.target.value)} />
            <span className="ios-unit">ms</span>
          </label>
        </div>
        <FieldError msg={errors.sigma} alert />
        <FieldError msg={errors.gap} alert />
      </form>
      <p className="help">输出到 <code>processed/{d.id}_upper_gaussian{s > 0 ? s : "…"}ms</code>, 只平滑腰部与双臂的跟踪参考. 完成后在原录制下方以派生子行展示.</p>
      <FieldError msg={errors.form} alert />
    </Frame>
  );
}

// ---------- two-phase cleanup ----------

type Step = { step: "scope" } | { step: "confirm"; plan: Plan } | { step: "running"; plan: Plan; jobId: string };

function ScopeStep({ d, scopes, scope, setScope, error, busy, onNext, onClose }: {
  d: Extract<DialogState, { type: "cleanup" }>;
  scopes: Scope[] | null;
  scope: string | null;
  setScope: (s: string) => void;
  error: string | null;
  busy: boolean;
  onNext: () => void;
  onClose: () => void;
}) {
  const n = d.derived.length || d.targets.length;
  return (
    <Frame title="清理 · 选择范围" onClose={onClose}
      footer={<button type="button" className={cx("btn btn--primary btn--block", busy && "is-busy")} disabled={!scope || busy} onClick={onNext}>{busy && <Spin />}生成清理计划</button>}>
      <p className="modal__text">已选 <b className="tnum">{n}</b> {d.derived.length ? "个派生版本" : "段录制"}: {(d.derived.length ? d.derived : d.targets).slice(0, 3).map(shortId).join(", ")}{n > 3 ? " …" : ""}</p>
      <div className="dp-scopes" role="radiogroup" aria-label="清理范围">
        {scopes === null ? <p className="help"><Spin /> 正在核对可清理范围…</p> : scopes.map((s) => {
          const off = !s.available;
          const on = scope === s.id;
          return (
            <label key={s.id} className={cx("dp-scope", on && "is-on", off && "is-off")}>
              <input type="radio" className="dp-radio" name="cl-scope" value={s.id} checked={on} disabled={off} autoFocus={on} onChange={() => setScope(s.id)} />
              <span className="dp-scope__main"><b>{s.label}</b><span>{s.desc}</span></span>
              <span className={cx("dp-scope__n tnum", off && "muted")} title={s.reason ?? ""}>{off ? s.reason || "不适用" : `可执行 ${s.available} / ${s.total} 段`}</span>
            </label>
          );
        })}
      </div>
      <p className="help">下一步生成清理计划, 在确认页核对完整路径与风险后才会删除. 不符合条件的录制会被单独列出并自动排除.</p>
      <FieldError msg={error} alert />
    </Frame>
  );
}

function ConfirmStep({ plan, busy, error, onRun, onClose }: { plan: Plan; busy: boolean; error: string | null; onRun: (ack: string[], text: string) => void; onClose: () => void }) {
  const [ack, setAck] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [showItems, setShowItems] = useState(plan.items.length <= 3);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const needs = plan.risks.filter((r) => r.requires_ack);
  const allAck = needs.every((r) => ack.includes(r.code));
  const textOk = text === "删除";
  const ready = plan.items.length > 0 && allAck && textOk;
  const left = Math.max(0, Math.round((plan.expires_at - now) / 1000));
  const unit = plan.scope === "processed" ? "个派生" : "段";
  const hint = !plan.items.length ? "" : !allAck ? "请逐项勾选风险确认" : !textOk ? "请输入\"删除\"" : "";
  const blocked = plan.blocked.length > 0 && (
    <div className="dp-blocked">
      <h4><Ico name="info" className="ico--sm" />以下 {plan.blocked.length} 项不满足条件, 已自动排除</h4>
      <ul>{plan.blocked.map((b) => <li key={b.session_id}><span className="dp-code">{b.session_id}</span><span>{b.reason}</span></li>)}</ul>
    </div>
  );
  return (
    <Frame title={`确认清理 · ${plan.scope_label}`} role="alertdialog" wide onClose={onClose}
      footer={plan.items.length > 0 && (
        <button type="button" className={cx("btn btn--danger-solid btn--block", busy && "is-busy")} disabled={!ready || busy} title={hint} onClick={() => onRun(ack, text)}>
          {busy && <Spin />}删除 {plan.items.length} {unit} (释放 {fmtBytes(plan.total_bytes)})
        </button>
      )}>
      {plan.items.length ? (
        <>
          <div className="dp-plan">
            <div><span>目标位置</span><b>{plan.target_location}</b></div>
            <div><span>待删</span><b className="tnum">{plan.items.length} {unit}</b></div>
            <div><span>预计释放</span><b className="tnum">{fmtBytes(plan.total_bytes)}</b></div>
            <div><span>计划有效期</span><b className={cx("tnum", left < 60 && "tone-err")}>{left ? `至 ${fmtClock(plan.expires_at)}` : "已过期"}</b></div>
          </div>
          <button type="button" className="btn btn--link btn--sm" aria-expanded={showItems} onClick={() => setShowItems((x) => !x)}>
            {showItems ? "收起" : "展开"}核对每段录制编号与完整路径 <Ico name={showItems ? "chevron" : "chevronRight"} className="ico--sm" />
          </button>
          {showItems && (
            <ol className="dp-plan__items">
              {plan.items.map((i) => (
                <li key={i.session_id}>
                  <span className="dp-code">{i.session_id}</span><span className="tnum muted">{fmtBytes(i.bytes)}</span>
                  <ul>{i.objects.map((o) => <li key={o.path}><code>{o.path}</code><span className="tnum muted">{fmtBytes(o.bytes)}</span></li>)}</ul>
                </li>
              ))}
            </ol>
          )}
          {blocked}
          <div className="dp-risks" role="group" aria-label="风险确认">
            {plan.risks.map((r) => r.requires_ack ? (
              <label key={r.code} className={`dp-risk is-${r.level}`}>
                <input type="checkbox" className="dp-check" checked={ack.includes(r.code)}
                  onChange={(ev) => setAck(ev.target.checked ? [...new Set([...ack, r.code])] : ack.filter((c) => c !== r.code))} />
                <span><b>{r.ack}</b><span>{r.message}: {r.session_ids.map(shortId).join(", ")}</span></span>
              </label>
            ) : (
              <div key={r.code} className="dp-risk is-fixed"><Ico name="lock" className="ico--sm" /><span><b>{r.message}</b></span></div>
            ))}
          </div>
          <p className="ios-list__head">输入"删除"两字以确认</p>
          <div className="ios-group">
            <label className="ios-row"><span className="ios-row__k">确认</span>
              <input className="ios-input" value={text} autoComplete="off" spellCheck={false} placeholder="删除" onChange={(ev) => setText(ev.target.value)} />
            </label>
          </div>
          <FieldError msg={error} alert />
        </>
      ) : (
        <>
          {blocked}
          <p className="modal__text">没有可执行的清理项, 磁盘不会改动.</p>
          <FieldError msg={error} alert />
        </>
      )}
    </Frame>
  );
}

const DONE = new Set(["succeeded", "failed", "interrupted", "cancelled"]);

function RunStep({ plan, jobId, onClose }: { plan: Plan; jobId: string; onClose: () => void }) {
  const [job, setJob] = useState<Job | null>(null);
  useEffect(() => {
    let live = true;
    const tick = async () => {
      const res = await dataApi.job(jobId);
      if (!live) return;
      if (res.ok) setJob(res.data);
      if (!res.ok || !DONE.has(res.data.state)) setTimeout(tick, 400);
    };
    void tick();
    return () => { live = false; };
  }, [jobId]);
  const finished = !!job && DONE.has(job.state);
  const items = job?.items ?? plan.items.map((i) => ({ session_id: i.session_id, state: "queued", stage_text: "", progress: 0, error: null }));
  const ok = items.filter((i) => i.state === "succeeded").length;
  const bad = items.filter((i) => i.state === "failed");
  const done = items.filter((i) => i.state === "succeeded" || i.state === "failed").length;
  const unit = plan.scope === "processed" ? "个" : "段";
  const close = async () => {
    if (finished) await dataApi.dismissNotice(`n_${jobId}`); // the result is already shown here
    onClose();
  };
  return (
    <Frame title={finished ? "清理结果" : "正在清理"} dismissible={finished} onClose={close}
      footer={finished && <button type="button" className="btn btn--primary btn--block" autoFocus onClick={close}>完成</button>}>
      {finished ? (
        <>
          <p className={cx("dp-result", bad.length ? "tone-warn" : "tone-ok")}><Ico name={bad.length ? "alert" : "okCircle"} /><b>成功 {ok} {unit}, 失败 {bad.length} {unit}</b></p>
          {bad.length > 0 && <p className="field-error">已删除项无法回滚, 请刷新列表核对.</p>}
        </>
      ) : (
        <p className="modal__text" role="status">正在逐项复核指纹并删除 <span className="tnum">{done}/{items.length}</span>. 已删除的项不会回滚.</p>
      )}
      <ol className="dp-run">
        {items.map((i) => (
          <li key={i.session_id} className={`is-${i.state}`}>
            <span className="dp-run__ico" aria-hidden="true">
              {i.state === "succeeded" ? <Ico name="check" className="ico--sm" /> : i.state === "failed" ? <Ico name="close" className="ico--sm" /> : i.state === "running" ? <Spin /> : null}
            </span>
            <span className="dp-code">{i.session_id}</span>
            <span className="dp-run__st">
              {i.state === "failed" && i.error ? `${i.error.problem}. ${i.error.next_step}` : i.state === "succeeded" ? "已删除" : i.state === "running" ? "删除中" : i.state === "waiting" ? i.stage_text : "等待"}
            </span>
          </li>
        ))}
      </ol>
    </Frame>
  );
}

export function CleanupDialog({ d, onClose }: { d: Extract<DialogState, { type: "cleanup" }>; onClose: () => void }) {
  const { run, busy } = useData();
  const [scopes, setScopes] = useState<Scope[] | null>(null);
  const [scope, setScope] = useState<string | null>(d.scope ?? (d.derived.length ? "processed" : null));
  const [step, setStep] = useState<Step>({ step: "scope" });
  const [error, setError] = useState<string | null>(null);

  const makePlan = async (chosen: string) => {
    setError(null);
    await run("cleanup-plan", () => dataApi.cleanupPlan(chosen, d.derived.length ? d.derived : d.targets), {
      onOk: (plan) => setStep({ step: "confirm", plan }),
      onError: (e) => setError(errText(e)),
    });
  };

  useEffect(() => {
    let live = true;
    void dataApi.cleanupScopes(d.targets, d.derived).then((res) => {
      if (!live) return;
      if (res.ok) {
        setScopes(res.data);
        if (!scope) setScope(res.data.find((s) => s.available)?.id ?? null);
      } else setError(errText(res.error));
    });
    if (d.scope) void makePlan(d.scope);
    return () => { live = false; };
  }, []);

  if (step.step === "confirm") {
    return (
      <ConfirmStep plan={step.plan} busy={busy("cleanup-exec")} error={error} onClose={onClose}
        onRun={(ack, text) => void run("cleanup-exec", () => dataApi.cleanupExecute(step.plan.plan_id, ack, text), {
          onOk: (r) => r.job_id && setStep({ step: "running", plan: step.plan, jobId: r.job_id }),
          onError: (e) => setError(errText(e)),
        })} />
    );
  }
  if (step.step === "running") return <RunStep plan={step.plan} jobId={step.jobId} onClose={onClose} />;
  return (
    <ScopeStep d={d} scopes={scopes} scope={scope} setScope={setScope} error={error} busy={busy("cleanup-plan")}
      onNext={() => scope && void makePlan(scope)} onClose={onClose} />
  );
}

export function DialogHost({ dialog, onClose }: { dialog: DialogState | null; onClose: () => void }) {
  if (!dialog) return null;
  if (dialog.type === "archive") return <ArchiveDialog d={dialog} onClose={onClose} />;
  if (dialog.type === "smooth") return <SmoothDialog d={dialog} onClose={onClose} />;
  return <CleanupDialog key={[...dialog.targets, ...dialog.derived].join(",")} d={dialog} onClose={onClose} />;
}
