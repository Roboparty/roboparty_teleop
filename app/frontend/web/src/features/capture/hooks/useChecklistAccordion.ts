import { useCallback, useState } from "react";
import type { ChecklistItemView } from "../../../shared/api/generated/ws-stream";
import { firstPending } from "../captureView";

/**
 * A manual choice only holds while the state it was made against is unchanged: an opened item
 * until its pass state flips, a collapse until the first pending item moves on.
 */
type ManualChoice = { kind: "open"; id: string; pass: boolean } | { kind: "collapse"; firstId: string | null };

export interface ChecklistAccordion {
  openId: string | null;
  activeId: string | null;
  toggle: (id: string) => void;
  reset: () => void;
}

/** Accordion over the readiness checklist that auto-advances to the first pending item. */
export function useChecklistAccordion(checks: ChecklistItemView[]): ChecklistAccordion {
  const [manual, setManual] = useState<ManualChoice | null>(null);
  const firstId = firstPending(checks)?.id ?? null;

  let openId = firstId;
  if (manual?.kind === "open") {
    const item = checks.find((c) => c.id === manual.id);
    if (item && item.pass === manual.pass) openId = manual.id;
  } else if (manual?.kind === "collapse" && manual.firstId === firstId) {
    openId = null;
  }
  const activeId = manual?.kind === "open" ? openId : firstId;

  const toggle = (id: string) => {
    const item = checks.find((c) => c.id === id);
    if (!item) return;
    setManual(openId === id ? { kind: "collapse", firstId } : { kind: "open", id, pass: item.pass });
  };

  const reset = useCallback(() => setManual(null), []);

  return { openId, activeId, toggle, reset };
}
