// Pieces shared by the list, detail drawer and QC workspace (prototype view/common.js).
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Icon, type IconName } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import type { Action, ProgressCell, RowJob } from "./api";

export type Tone = "neutral" | "primary" | "ok" | "warn" | "err";

export function Tag({ tone = "neutral", children, title }: { tone?: Tone | string | null; children: React.ReactNode; title?: string }) {
  return <span className={cx("tag", tone && tone !== "neutral" && `tag--${tone}`)} title={title}>{children}</span>;
}

export const Spin = () => <span className="spin" aria-hidden="true" />;

export function Ico({ name, className }: { name: IconName; className?: string }) {
  return <Icon name={name} className={className} />;
}

export type ActionHandler = (action: Action, extra?: { derived?: string }) => void;

/** An action button; disabled ones stay focusable (aria-disabled) so clicking explains why. */
export function ActionButton({
  action, onAction, variant = "secondary", size = "btn--sm", derived, className,
}: {
  action: Action | null | undefined;
  onAction: ActionHandler;
  variant?: "primary" | "secondary";
  size?: string;
  derived?: string;
  className?: string;
}) {
  if (!action) return null;
  const off = !action.enabled;
  const cls = action.placeholder ? "btn--secondary btn--placeholder" : `btn--${variant}`;
  return (
    <button
      type="button"
      className={cx("btn", cls, size, className)}
      aria-disabled={off || undefined}
      title={off ? action.disabled_reason ?? undefined : undefined}
      onClick={(ev) => {
        ev.stopPropagation();
        onAction(action, { derived });
      }}
    >
      {action.label}
    </button>
  );
}

export const PrimaryButton = (p: { action: Action | null | undefined; onAction: ActionHandler; size?: string }) => (
  <ActionButton {...p} variant="primary" />
);

/** "···" menu with secondary actions; disabled items show their reason as helper text. */
export function MoreMenu({
  actions, onAction, label = "更多操作", text, derived,
}: {
  actions: Action[];
  onAction: ActionHandler;
  label?: string;
  text?: string;
  derived?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const pop = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (ev: MouseEvent) => {
      if (!root.current?.contains(ev.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  useLayoutEffect(() => {
    if (!open || !pop.current) return;
    pop.current.querySelector<HTMLElement>("[role^='menuitem']")?.focus({ preventScroll: true });
    pop.current.scrollIntoView?.({ block: "nearest" });
  }, [open]);

  if (!actions.length) return null;
  const close = (restore: boolean) => {
    setOpen(false);
    if (restore) trigger.current?.focus();
  };
  const onKey = (ev: React.KeyboardEvent) => {
    const items = [...(pop.current?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      close(true);
    } else if (ev.key === "Tab") close(false);
    else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(ev.key)) {
      ev.preventDefault();
      const next = ev.key === "Home" ? 0 : ev.key === "End" ? items.length - 1 : (i + (ev.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    }
  };
  return (
    <div className="menu" ref={root} onKeyDown={onKey} onClick={(ev) => ev.stopPropagation()}>
      <button
        ref={trigger}
        type="button"
        className={text ? "btn btn--secondary btn--sm" : "head-btn"}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        title={label}
        onClick={() => setOpen((v) => !v)}
      >
        {text ? (<>{text} <Ico name="chevron" className="ico--sm" /></>) : <Ico name="more" />}
      </button>
      {open && (
        <div className="menu__pop" role="menu" aria-label={label} ref={pop}>
          {actions.map((a) => (
            <button
              key={a.id}
              type="button"
              className="menu__item"
              role="menuitem"
              tabIndex={-1}
              aria-disabled={!a.enabled || undefined}
              onClick={() => {
                if (a.enabled) setOpen(false);
                onAction(a, { derived });
              }}
            >
              <b>{a.label}</b>
              {!a.enabled && a.disabled_reason && <span>{a.disabled_reason}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** The step each progress cell stands for. Position is the step (the list head labels each cell); colour is only its state. */
export const CELL_STEPS = ["保存", "回传", "质检", "归档"];

/** Progress cells: 保存 → 回传 → 质检 → 归档, each with a readable label (screen readers and hover). */
export function ProgressCells({ cells }: { cells: ProgressCell[] }) {
  const desc = cells.map((c, i) => `${CELL_STEPS[i]}: ${c.label}`).join("; ");
  return (
    <span className="dp-cells" role="img" aria-label={desc} title={desc}>
      {cells.map((c, i) => (
        <span
          key={CELL_STEPS[i]}
          className={cx("dp-cell-seg", `is-${c.state}`, c.tone && `tone-${c.tone}`)}
          style={c.state === "active" && c.progress != null ? ({ "--p": `${Math.round(c.progress * 100)}%` } as React.CSSProperties) : undefined}
        />
      ))}
    </span>
  );
}

/** Progress column header: the four step names line up with the cells below. */
export function ProgressHead() {
  return (
    <>
      <span className="sr-only">进度: {CELL_STEPS.join(", ")}</span>
      <span className="dp-cells dp-cells--head" aria-hidden="true">{CELL_STEPS.map((n) => <em key={n}>{n}</em>)}</span>
    </>
  );
}

/** Fixed-width count badge: above 99 shows "99+", the full number goes to the title and screen-reader text.
 *  tone: "" (neutral grey) | "primary" (solid brand blue, like the capture page todo count) | "warn" (solid warning). */
export function CountBadge({ n, tone = "" }: { n: number | null; tone?: "" | "primary" | "warn" }) {
  const cls = cx("dp-num tnum", tone && `dp-num--${tone}`);
  // Not loaded yet: keep the badge's width so nothing shifts when the number arrives.
  if (n == null) return <span className={cls}><span aria-hidden="true">—</span><span className="sr-only">读取中</span></span>;
  if (n <= 99) return <span className={cls}>{n}</span>;
  return <span className={cls} title={String(n)}><span aria-hidden="true">99+</span><span className="sr-only">{n}</span></span>;
}

/** Inline job progress (bar + stage + cancel) in place of the primary button. */
export function InlineJob({ job, onCancel }: { job: RowJob; onCancel?: () => void }) {
  const pct = job.progress != null && job.state === "running" ? Math.round(job.progress * 100) : null;
  const text = job.kind === "replay_build" ? `生成回放 ${pct ?? 0}%` : job.stage_text;
  return (
    <div className={cx("dp-job", job.state === "waiting" && "is-waiting")} role="status" aria-label={job.stage_text}>
      <div className="dp-job__main">
        <span className={cx("bar dp-job__bar", pct == null && "is-indeterminate")}><i style={{ width: `${pct ?? 100}%` }} /></span>
        <span className="dp-job__text tnum">{text}</span>
      </div>
      {job.cancellable && onCancel && (
        <button type="button" className="btn btn--secondary btn--sm" onClick={(ev) => { ev.stopPropagation(); onCancel(); }}>取消</button>
      )}
    </div>
  );
}

export interface Col {
  label: string;
  num?: boolean;
  title?: string;
}

export function CompactTable({ cols, rows, className, rowClass }: {
  cols: (string | Col)[];
  rows: React.ReactNode[][];
  className?: string;
  rowClass?: (i: number) => string | undefined;
}) {
  const c = cols.map((x) => (typeof x === "string" ? { label: x } : x));
  return (
    <table className={cx("dp-table dp-table--compact", className)}>
      <thead>
        <tr>{c.map((x) => <th key={x.label} className={x.num ? "num" : undefined} title={x.title}>{x.label}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className={rowClass?.(i)}>
            {r.map((v, j) => <td key={j} className={c[j].num ? "num tnum" : undefined}>{v}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const OUTCOME_TONE: Record<string, Tone> = { 成功: "ok", 失败: "err", 中断: "warn", 待补记: "warn", 待验收: "primary", 无记录单: "neutral" };

export function OutcomeTag({ outcome, fieldRedo = false }: { outcome: string; fieldRedo?: boolean }) {
  return (
    <>
      <Tag tone={OUTCOME_TONE[outcome] ?? "neutral"}>{outcome}</Tag>
      {fieldRedo && <> <Tag>现场判重采</Tag></>}
    </>
  );
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    area.remove();
    return ok;
  }
}

/** Copy button that briefly shows "已复制". */
export function CopyButton({ text, label = "复制", icon = false, onFail }: { text: string; label?: string; icon?: boolean; onFail?: () => void }) {
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const t = setTimeout(() => setDone(false), 1500);
    return () => clearTimeout(t);
  }, [done]);
  const click = async (ev: React.MouseEvent) => {
    ev.stopPropagation();
    if (await copyText(text)) setDone(true);
    else onFail?.();
  };
  if (icon) {
    return (
      <button type="button" className={cx("copy-btn", done && "is-done")} aria-label={`复制录制编号 ${text}`} title={done ? "已复制" : "复制完整编号"} onClick={click}>
        <Ico name={done ? "check" : "copy"} className="ico--sm" />
      </button>
    );
  }
  return (
    <button type="button" className={cx("btn btn--secondary btn--sm", done && "is-done")} aria-label={`${label} ${text}`} onClick={click}>
      {done ? (<><Ico name="check" className="ico--sm" />已复制</>) : label}
    </button>
  );
}

export function FieldError({ msg, alert = false }: { msg?: string | null; alert?: boolean }) {
  return msg ? <p className="field-error" role={alert ? "alert" : undefined}>{msg}</p> : null;
}

/** Toggle link `收起 ▾` / `展开 ▸`. */
export function Toggle({ open, label, onClick }: { open: boolean; label: string; onClick: () => void }) {
  return (
    <button type="button" className="btn btn--link btn--sm" aria-expanded={open} onClick={onClick}>
      {label} <Ico name={open ? "chevron" : "chevronRight"} className="ico--sm" />
    </button>
  );
}
