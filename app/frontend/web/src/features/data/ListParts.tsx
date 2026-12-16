// Areas 1–3 of the list page (design §3): overview bar, filter / bulk toolbar, recording rows.
import React, { useEffect, useRef, useState } from "react";
import { cx } from "../../shared/lib/cx";
import type { DerivedRow, ListParams, ListView, Notice, Row, Sub } from "./api";
import { fmtBytes, fmtDur, fmtShort, fmtStart, shortId } from "./format";
import { SUB_LABELS } from "./hooks";
import { type ActionHandler, ActionButton, CopyButton, Ico, InlineJob, MoreMenu, PrimaryButton, ProgressCells, Spin, Tag } from "./ui";

const SUBS: Sub[] = ["transfer", "qc", "deferred", "cleanup"];

// ---------- 1. overview ----------

type Side = ListView["storage"]["local"];

function StorageItem({ name, icon, s, offline, onDiag }: { name: string; icon: "laptop" | "robot"; s: Side; offline: boolean; onDiag: () => void }) {
  if (offline) {
    return (
      <div className="dp-store is-offline" role="group" aria-label={`${name}存储`}>
        <Ico name={icon} />
        <span className="dp-store__k">{name}</span>
        <span className="dp-store__v">板端未连接</span>
        <button type="button" className="btn btn--link btn--xs" onClick={onDiag}>查看诊断</button>
      </div>
    );
  }
  const used = s.pct != null ? 100 - s.pct : null;
  const title = `${name}剩余 ${s.free_text}${s.pct != null ? ` (${s.pct}%)` : ""}${s.segments != null ? `, 约可再录 ${s.segments} 段` : ""}`;
  return (
    <div className={cx("dp-store", s.low && "is-low")} role="group" aria-label={`${name}存储`} title={title}>
      <Ico name={icon} />
      <span className="dp-store__k">{name}剩余</span>
      <span className="dp-store__v tnum">{s.free_text}</span>
      <span className="dp-store__bar" aria-hidden="true"><i style={{ width: `${used ?? 0}%` }} /></span>
      <span className="dp-store__sub tnum">{s.low ? "偏低 · " : ""}{s.segments != null ? `约 ${s.segments} 段` : ""}</span>
    </div>
  );
}

export function Overview({ v, params, onSub, onSuggest, onDiag, onGate }: {
  v: ListView;
  params: ListParams;
  onSub: (s: Sub) => void;
  onSuggest: () => void;
  onDiag: () => void;
  onGate: () => void;
}) {
  const low = v.storage.local.low || v.storage.robot.low;
  return (
    <section className="dp-ov" aria-label="概览">
      <div className="dp-ov__counts" role="group" aria-label={`待办分项 (合计 ${v.counts.total})`}>
        {SUBS.map((k) => {
          const on = params.tab === "pending" && params.subfilter === k;
          return (
            <button key={k} type="button" className={cx("dp-count", on && "is-on")} aria-pressed={on} title={on ? "再次点击取消筛选" : `只看${SUB_LABELS[k]}`} onClick={() => onSub(k)}>
              <span>{SUB_LABELS[k]}</span><b className="tnum">{v.counts[k]}</b>
            </button>
          );
        })}
      </div>
      {v.recording_gate.active && (
        <button type="button" className="dp-gate" title="录制期间不回传与清理, 避免占用链路和磁盘. 点击回到采集页" onClick={onGate}>
          <span className="dp-gate__dot" aria-hidden="true" />
          {v.recording_gate.state === "saving" ? "保存中" : "采集中"} · 暂不可回传与清理
        </button>
      )}
      <span className="dp-ov__spacer" aria-hidden="true" />
      <div className="dp-ov__store">
        <StorageItem name="本机" icon="laptop" s={v.storage.local} offline={false} onDiag={onDiag} />
        <StorageItem name="板端" icon="robot" s={v.storage.robot} offline={!v.robot_online} onDiag={onDiag} />
        {low && (
          <button type="button" className="btn btn--warn-soft btn--sm" title="筛选出可清理的录制: 已归档且仍有副本, 或不合格且已记录原因" onClick={onSuggest}>
            清理建议 <span className="tnum">({v.counts.cleanup})</span>
          </button>
        )}
      </div>
    </section>
  );
}

// ---------- 2. toolbar ----------

function NoticeBar({ n, onRetry, onDismiss, onOpen }: { n: Notice; onRetry: () => void; onDismiss: () => void; onOpen: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const failed = n.failed.length;
  const title = n.kind === "transfer" ? "回传完成" : "清理完成";
  const head = n.kind === "transfer" ? `${title}: 成功 ${n.succeeded}, 失败 ${failed}` : `${title}: 成功 ${n.succeeded} 段, 失败 ${failed} 段`;
  const extra = [...n.failed.map((f) => ({ ...f, kind: "失败" })), ...n.skipped.map((s) => ({ ...s, kind: "跳过" }))];
  return (
    <div className={cx("dp-notice", failed ? "is-warn" : "is-ok")} role="status">
      <Ico name={failed ? "alert" : "okCircle"} />
      <span className="dp-notice__text">
        <b>{head}</b>
        {n.skipped.length > 0 && <span className="muted">, 跳过 {n.skipped.length} 段</span>}
        {n.kind === "cleanup" && failed > 0 && <span className="dp-notice__warn">已删除项无法回滚, 请刷新列表核对</span>}
      </span>
      {extra.length > 0 && (
        <button type="button" className="btn btn--link btn--xs" aria-expanded={open} onClick={() => setOpen((x) => !x)}>{open ? "收起" : "展开"}明细</button>
      )}
      {n.kind === "transfer" && failed > 0 && <button type="button" className="btn btn--secondary btn--xs" onClick={onRetry}>重试失败项</button>}
      <button type="button" className="icon-btn icon-btn--sm" aria-label="关闭汇总" onClick={onDismiss}><Ico name="close" className="ico--sm" /></button>
      {open && (
        <ul className="dp-notice__list">
          {extra.map((f) => (
            <li key={`${f.kind}-${f.session_id}`}>
              <span className={cx("tag", f.kind === "失败" && "tag--err")}>{f.kind}</span>
              <button type="button" className="btn btn--link btn--xs tnum" onClick={() => onOpen(f.session_id)}>{f.session_id}</button>
              <span>{f.reason}{f.next_step ? `. ${f.next_step}` : ""}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export interface ToolbarProps {
  v: ListView;
  params: ListParams;
  selected: number;
  refreshing: boolean;
  busyBulk: boolean;
  onParams: (patch: Partial<ListParams>) => void;
  onRefresh: () => void;
  onExport: () => void;
  onSelectTransferable: () => void;
  onBulkTransfer: () => void;
  onBulkCleanup: () => void;
  onSelectNone: () => void;
  onNoticeRetry: (n: Notice) => void;
  onNoticeDismiss: (n: Notice) => void;
  onOpen: (id: string) => void;
  searchRef: React.RefObject<HTMLInputElement | null>;
}

export function Toolbar(p: ToolbarProps) {
  const { v, params } = p;
  const [q, setQ] = useState(params.q);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => setQ(params.q), [params.q]);
  const onSearch = (value: string) => {
    setQ(value);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => p.onParams({ q: value }), 200);
  };
  const tabs: [ListParams["tab"], string][] = [["pending", "待处理"], ["all", "全部"], ["abnormal", "异常"]];
  const locs: [ListParams["location"], string][] = [["all", "全部"], ["local", "仅本机"], ["remote", "仅板端"]];
  const arrow = (ev: React.KeyboardEvent<HTMLElement>, ids: string[], cur: string, pick: (id: string) => void) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    const i = ids.indexOf(cur);
    const next = ids[(i + (ev.key === "ArrowRight" ? 1 : -1) + ids.length) % ids.length];
    pick(next);
    requestAnimationFrame(() => (ev.currentTarget.parentElement?.querySelector(`[data-id="${next}"]`) as HTMLElement | null)?.focus());
  };
  const sel = p.selected;
  return (
    <section className="dp-tb" aria-label="筛选与批量操作">
      <div className="dp-tb__row">
        <div className="dp-tabs" role="tablist" aria-label="数据范围">
          {tabs.map(([id, label]) => {
            const on = params.tab === id;
            const pick = (t: string) => p.onParams({ tab: t as ListParams["tab"], subfilter: t === "pending" ? params.subfilter : null });
            return (
              <button key={id} type="button" data-id={id} className={cx("dp-tab", on && "is-on")} role="tab" aria-selected={on} tabIndex={on ? 0 : -1}
                onClick={() => pick(id)} onKeyDown={(ev) => arrow(ev, tabs.map((t) => t[0]), params.tab, pick)}>
                {label} <span className="tnum">({v.tab_counts[id]})</span>
              </button>
            );
          })}
        </div>
        {params.tab === "pending" && params.subfilter && (
          <button type="button" className="dp-chip" title="取消子筛选" onClick={() => p.onParams({ subfilter: null })}>
            仅{SUB_LABELS[params.subfilter]} <Ico name="close" className="ico--sm" />
          </button>
        )}
        <span className="dp-tb__sep" aria-hidden="true" />
        <label className="dp-select">
          <span className="sr-only">批次筛选</span>
          <select className="input input--sm" value={params.batch} onChange={(ev) => p.onParams({ batch: ev.target.value })}>
            <option value="">批次: 全部</option>
            {v.batches.map((b) => <option key={b.id} value={b.id}>{`${b.name} · ${b.task ?? "—"}${b.trial ? " (体验)" : ""}`}</option>)}
            <option value="__none__">无记录单 (历史/命令行数据)</option>
          </select>
        </label>
        <div className="dp-seg" role="radiogroup" aria-label="位置">
          {locs.map(([id, label]) => {
            const on = params.location === id;
            const pick = (l: string) => p.onParams({ location: l as ListParams["location"] });
            return (
              <button key={id} type="button" data-id={id} className={cx("dp-seg__opt", on && "is-on")} role="radio" aria-checked={on} tabIndex={on ? 0 : -1}
                onClick={() => pick(id)} onKeyDown={(ev) => arrow(ev, locs.map((l) => l[0]), params.location, pick)}>
                {label}
              </button>
            );
          })}
        </div>
        <label className="dp-search">
          <Ico name="search" className="ico--sm" />
          <span className="sr-only">搜索</span>
          <input ref={p.searchRef} type="search" className="input input--sm" placeholder="搜索编号 / 任务 / 批次 / 穿戴者 / 备注" value={q}
            onChange={(ev) => onSearch(ev.target.value)} aria-keyshortcuts="/" />
          <kbd aria-hidden="true">/</kbd>
        </label>
        <span className="dp-tb__spacer" aria-hidden="true" />
        <button type="button" className={cx("btn btn--secondary btn--sm", p.refreshing && "is-busy")} disabled={p.refreshing} onClick={p.onRefresh}
          title="重新扫描本机目录并重新读取板端清单">
          {p.refreshing ? <Spin /> : <Ico name="refresh" className="ico--sm" />}刷新
        </button>
        <button type="button" className="btn btn--secondary btn--sm" onClick={p.onExport} title="下载当前筛选范围的记录单 (CSV, Excel 可直接打开)">
          <Ico name="download" className="ico--sm" />导出 CSV
        </button>
      </div>
      <div className="dp-tb__row dp-tb__bulk" role="group" aria-label="批量操作">
        <span className={cx("dp-bulk__count", sel > 0 && "is-on")}>{sel ? <>已选 <b className="tnum">{sel}</b> 项</> : "未选择"}</span>
        <button type="button" className="btn btn--secondary btn--sm" onClick={p.onSelectTransferable} title="仅勾选当前列表中待回传且允许回传的行">全选待回传</button>
        <button type="button" className={cx("btn btn--primary btn--sm", p.busyBulk && "is-busy")} disabled={!sel || p.busyBulk} onClick={p.onBulkTransfer}>
          {p.busyBulk && <Spin />}回传选中{sel ? ` (${sel})` : ""}
        </button>
        <button type="button" className="btn btn--secondary btn--sm" disabled={!sel} onClick={p.onBulkCleanup}>清理…{sel ? ` (${sel})` : ""}</button>
        {sel > 0 && <button type="button" className="btn btn--link btn--sm" onClick={p.onSelectNone}>取消选择</button>}
        <span className="dp-tb__spacer" aria-hidden="true" />
        <span className="help">批量勾选严格不预选 · 逐段独立执行</span>
      </div>
      {v.notices.length > 0 && (
        <div className="dp-notices">
          {v.notices.map((n) => (
            <NoticeBar key={n.id} n={n} onRetry={() => p.onNoticeRetry(n)} onDismiss={() => p.onNoticeDismiss(n)} onOpen={p.onOpen} />
          ))}
        </div>
      )}
    </section>
  );
}

// ---------- 3. list ----------

export function ListHead() {
  return (
    <div className="dp-row dp-row--head" role="row">
      <div className="dp-c dp-c--sel" role="columnheader"><span className="sr-only">选择</span></div>
      <div className="dp-c" role="columnheader">录制编号 / 任务与批次</div>
      <div className="dp-c dp-c--meta" role="columnheader">关键元数据</div>
      <div className="dp-c dp-c--loc" role="columnheader">位置与校验</div>
      <div className="dp-c dp-c--prog" role="columnheader">进度</div>
      <div className="dp-c dp-c--concl" role="columnheader">采集 / 质检结论</div>
      <div className="dp-c dp-c--act" role="columnheader">下一步操作</div>
    </div>
  );
}

export interface RowProps {
  r: Row;
  selected: boolean;
  active: boolean;
  focus: boolean;
  onSelect: (checked: boolean) => void;
  onOpen: (section?: string) => void;
  onAction: ActionHandler;
  onCancel: () => void;
  onKeyNav: (ev: React.KeyboardEvent<HTMLDivElement>) => void;
}

export const RecordingRow = React.memo(function RecordingRow({ r, selected, active, focus, onSelect, onOpen, onAction, onCancel, onKeyNav }: RowProps) {
  const tags = (
    <>
      {r.trial && <Tag>体验</Tag>}
      {!r.has_sheet && <Tag>无记录单</Tag>}
      {r.flags.includes("field_redo") && <Tag>现场判重采</Tag>}
    </>
  );
  const form = r.ego_enabled == null ? null : r.ego_enabled ? "含 EGO" : "纯关节";
  const selTitle = r.selectable_for_batch ? `选择 ${r.session_id}` : r.select_disabled_reason ?? "";
  return (
    <div
      className={cx("dp-row", active && "is-active", selected && "is-selected", focus && "is-focus")}
      role="row"
      aria-selected={active}
      tabIndex={focus ? 0 : -1}
      data-row={r.session_id}
      onClick={() => onOpen()}
      onKeyDown={onKeyNav}
    >
      <div className="dp-c dp-c--sel" role="cell" onClick={(ev) => ev.stopPropagation()}>
        <input type="checkbox" className="dp-check" aria-label={selTitle} title={selTitle} checked={selected} disabled={!r.selectable_for_batch}
          onChange={(ev) => onSelect(ev.target.checked)} />
      </div>
      <div className="dp-c dp-c--id" role="cell">
        <div className="dp-l1">
          <span className="dp-id tnum" title={r.session_id}>{shortId(r.session_id)}</span>
          <CopyButton text={r.session_id} icon />
        </div>
        <div className="dp-l2">
          <span className="dp-ellip">{r.batch_name ? `${r.task_name || "—"} · ${r.batch_name}` : r.task_name || "—"}</span>
          {tags}
        </div>
      </div>
      <div className="dp-c dp-c--meta" role="cell">
        <div className="dp-l1 tnum">{fmtStart(r.started_at)} · {fmtDur(r.duration_s)} · {fmtBytes(r.total_bytes)}</div>
        <div className="dp-l2 dp-dots">
          {r.wearer && <span>{r.wearer}</span>}
          {r.device && <span className="dp-hide-md">{r.device}</span>}
          {form && <span>{form}</span>}
          {r.mark_count > 0 && <span className="dp-warn-text">异常标记 {r.mark_count}</span>}
        </div>
      </div>
      <div className="dp-c dp-c--loc" role="cell">
        <div className={`dp-l1 tone-${r.location.tone}`}>{r.location.main}</div>
        <div className="dp-l2">{r.location.sub}</div>
      </div>
      <div className="dp-c dp-c--prog" role="cell">
        <div className="dp-l1"><ProgressCells cells={r.progress_cells} /></div>
        <div className={`dp-l2 tone-${r.stage_pill.tone}`}>{r.stage_pill.text}</div>
      </div>
      <div className="dp-c dp-c--concl" role="cell">
        <div className="dp-l1">{r.qc_text === "—" ? <span className="muted">—</span> : <Tag tone={r.qc_tone}>{r.qc_text}</Tag>}</div>
        <div className={cx("dp-l2", ["待补记", "无记录单"].includes(r.capture_outcome) && "dp-warn-text")}>采集: {r.capture_outcome}</div>
      </div>
      <div className="dp-c dp-c--act" role="cell" onClick={(ev) => ev.stopPropagation()}>
        {r.active_job ? <InlineJob job={r.active_job} onCancel={onCancel} />
          : r.next_action ? <PrimaryButton action={r.next_action} onAction={onAction} />
            : <span className="dp-act__none muted">{r.stage === "gone" ? "无需操作" : "—"}</span>}
        <MoreMenu actions={r.actions} onAction={onAction} />
      </div>
    </div>
  );
});

export function DerivedRowView({ d, onAction, onOpen, onCancel }: { d: DerivedRow; onAction: ActionHandler; onOpen: () => void; onCancel: () => void }) {
  const tail = d.derived_id.slice(d.source_session_id.length + 1);
  return (
    <div className={cx("dp-row dp-row--derived", d.pending && "is-pending")} role="row" tabIndex={-1} onClick={onOpen}>
      <div className="dp-c dp-c--sel" role="cell" />
      <div className="dp-c dp-c--id" role="cell">
        <div className="dp-l1"><Ico name="corner" className="dp-drv__corner" /><Tag tone="primary">派生</Tag><span className="dp-ellip">{d.label.replace("派生 · ", "")}</span></div>
      </div>
      <div className="dp-c dp-c--meta" role="cell">
        <div className="dp-l1 tnum dp-ellip" title={`processed/${d.derived_id}`}>{d.pending ? "生成中…" : `${shortId(d.source_session_id)}_…${tail} · ${fmtBytes(d.bytes)}`}</div>
      </div>
      <div className="dp-c dp-c--loc" role="cell"><div className="dp-l1 muted">本机派生{d.pending ? "" : ` · ${fmtShort(d.created_at)}`}</div></div>
      <div className="dp-c dp-c--prog" role="cell"><span className="muted">—</span></div>
      <div className="dp-c dp-c--concl" role="cell"><span className="muted">—</span></div>
      <div className="dp-c dp-c--act" role="cell" onClick={(ev) => ev.stopPropagation()}>
        {d.pending ? (
          <InlineJob job={{ job_id: d.job_id ?? "", kind: "smooth", state: "running", stage_text: d.stage_text ?? "平滑处理中", progress: d.progress ?? null, cancellable: true }} onCancel={onCancel} />
        ) : (
          <>
            <ActionButton action={d.actions[0]} onAction={onAction} derived={d.derived_id} />
            <MoreMenu actions={d.actions.slice(1)} onAction={onAction} label="派生操作" derived={d.derived_id} />
          </>
        )}
      </div>
    </div>
  );
}

export function EmptyState({ params, filtered, onAll, onClear }: { params: ListParams; filtered: boolean; onAll: () => void; onClear: () => void }) {
  if (params.tab === "pending" && !filtered) {
    return (
      <div className="dp-empty">
        <Ico name="okCircle" className="ico--xl" />
        <h3>当前没有待处理数据</h3>
        <p className="help">待回传, 待质检, 待补记与可清理均已处理完.</p>
        <button type="button" className="btn btn--primary" onClick={onAll}>查看全部已录制数据</button>
      </div>
    );
  }
  return (
    <div className="dp-empty">
      <Ico name="search" className="ico--xl" />
      <h3>没有符合筛选条件的录制</h3>
      <p className="help">{params.tab === "abnormal" ? "当前没有异常录制." : "调整标签页, 批次, 位置或关键字后重试."}</p>
      {filtered && <button type="button" className="btn btn--secondary" onClick={onClear}>清除筛选</button>}
    </div>
  );
}

export function Legend() {
  return (
    <div className="dp-legend" aria-hidden="true">
      <span>进度四格</span>
      <span className="dp-legend__i"><i className="is-done" />已保存</span>
      <span className="dp-legend__i"><i className="is-done" />已回传</span>
      <span className="dp-legend__i"><i className="is-done tone-ok" />已质检</span>
      <span className="dp-legend__i"><i className="is-done" />已归档</span>
      <span className="dp-legend__i"><i className="is-active" />进行中</span>
      <span className="dp-legend__i"><i className="is-error" />异常 / 不合格</span>
      <span className="dp-legend__sep" />
      <span>深蓝主按钮始终代表该行的下一步: 回传 → 回放质检 → 标记已归档 → 清理…</span>
    </div>
  );
}
