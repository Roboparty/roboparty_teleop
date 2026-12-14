import { useEffect, useRef } from "react";
import type { CaptureStateView } from "../../../shared/api/generated/ws-stream";

/** Single-key capture shortcuts (design.md §7.3). */
const SHORTCUTS: Record<string, string> = {
  b: "record_start",
  a: "follow",
  x: "restore",
  s: "stop_save",
  e: "publish_toggle",
  c: "calib_open",
};

function isEditingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return true;
  return Boolean(target.closest("[role='menu'], [role='dialog']"));
}

interface ShortcutOptions {
  capture: CaptureStateView | null;
  /** True while any page-level dialog is open. */
  suspended: boolean;
  onCommand: (cmd: string) => void;
  onWarn: (text: string) => void;
}

/** Binds the shortcuts once; the handler always reads the latest options. */
export function useCaptureShortcuts(options: ShortcutOptions): void {
  const latest = useRef(options);
  useEffect(() => {
    latest.current = options;
  });

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      const { capture, suspended, onCommand, onWarn } = latest.current;
      if (!capture?.shortcuts_enabled || suspended || capture.calib || capture.wizard) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat || isEditingTarget(ev.target)) return;
      const cmd = SHORTCUTS[ev.key.toLowerCase()];
      if (!cmd) return;
      ev.preventDefault();
      if (cmd === "calib_open" && capture.device === "pico") {
        onWarn("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准");
        return;
      }
      onCommand(cmd);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
