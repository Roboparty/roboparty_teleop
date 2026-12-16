import React from "react";
import type { TaskCardView } from "../../shared/api/generated/ws-stream";
import { cx } from "../../shared/lib/cx";
import { barTone, pct } from "./taskView";

/** Settled progress as a solid fill, the open batch as a dashed segment after it (tasks/design.md §6.2). */
export function TaskProgressBar({ card, large = false }: { card: TaskCardView; large?: boolean }): React.ReactElement {
  const { progress: p, target } = card;
  const settled = Math.min(p.settled, target);
  const current = Math.min(p.current, Math.max(0, target - settled));
  const tone = barTone(card.status.id);
  return (
    <span className={cx("tk-pbar", large && "tk-pbar--lg", tone && `tk-pbar--${tone}`)} aria-hidden="true">
      <span className="tk-pbar__fill" style={{ width: pct(settled, target) }} />
      {current > 0 && <span className="tk-pbar__cur" style={{ left: pct(settled, target), width: pct(current, target) }} />}
    </span>
  );
}
