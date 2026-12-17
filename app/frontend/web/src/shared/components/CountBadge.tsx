import React from "react";
import { cx } from "../lib/cx";

/** Fixed-width count badge (data/design.md §3.1, tasks/design.md §3.2): above 99 shows "99+", the full number
 *  goes to the title and screen-reader text, so a changing digit count never shifts the neighbours.
 *  tone: "" (neutral grey) | "primary" (solid brand blue) | "warn" (solid warning).
 *  Styles: `.dp-num` in data.css, mirrored in tasks.css. */
export function CountBadge({ n, tone = "" }: { n: number | null; tone?: "" | "primary" | "warn" }): React.ReactElement {
  const cls = cx("dp-num tnum", tone && `dp-num--${tone}`);
  // Not loaded yet: keep the badge's width so nothing shifts when the number arrives.
  if (n == null) return <span className={cls}><span aria-hidden="true">—</span><span className="sr-only">读取中</span></span>;
  if (n <= 99) return <span className={cls}>{n}</span>;
  return <span className={cls} title={String(n)}><span aria-hidden="true">99+</span><span className="sr-only">{n}</span></span>;
}
