import type { CaptureStateView, ChecklistItemView, KeyHint, PrecheckView, ReviewView } from "../../shared/api/generated/ws-stream";

/** Fire-and-forget command dispatch handed to presentational components. */
export type RunCommand = (cmd: string, args?: Record<string, unknown>) => void;

export type NextStage = "precheck" | "trial" | null;

/** The task card that fills the main column, with the data it needs. */
export type MainView =
  | { kind: "checklist"; stage: NextStage }
  | { kind: "review"; review: ReviewView }
  | { kind: "precheck"; precheck: PrecheckView }
  | { kind: "beats" };

/** A segment is live from recording start until its save completes. */
export function isCapturing(capture: CaptureStateView): boolean {
  return capture.mode === "capturing" || capture.mode === "saving";
}

/** First unpassed checklist item, preferring ones that are not waiting on a prerequisite. */
export function firstPending(checks: ChecklistItemView[]): ChecklistItemView | null {
  return checks.find((c) => !c.pass && !c.blocked) ?? checks.find((c) => !c.pass) ?? null;
}

/** What the checklist footer leads to once every item has passed in a draft batch. */
export function nextStage(capture: CaptureStateView): NextStage {
  if (capture.mode !== "ready" || capture.batch?.state !== "draft") return null;
  if (capture.batch.trial) return "trial";
  return capture.precheck ? "precheck" : null;
}

export function mainView(capture: CaptureStateView, precheckEntered: boolean): MainView {
  const stage = nextStage(capture);
  if (capture.mode === "not_ready" || stage === "trial" || (stage === "precheck" && !precheckEntered)) {
    return { kind: "checklist", stage };
  }
  if (capture.mode === "review" && capture.review) return { kind: "review", review: capture.review };
  if (stage === "precheck" && capture.precheck) return { kind: "precheck", precheck: capture.precheck };
  return { kind: "beats" };
}

export function keyboardKey(keys: KeyHint[] | null | undefined): string | undefined {
  return keys?.find((k) => k.dev === "键盘")?.key;
}

export function keysText(keys: KeyHint[] | null | undefined): string {
  return (keys || []).map((k) => `${k.dev} ${k.key}`).join(" / ");
}
