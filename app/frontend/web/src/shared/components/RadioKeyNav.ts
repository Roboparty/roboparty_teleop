import React from "react";

/**
 * Arrow-key navigation helper for role="radiogroup" containers with roving tabindex.
 */
export function handleRadioGroupKeyDown(ev: React.KeyboardEvent<HTMLElement>): void {
  const stepMap: Record<string, number> = {
    ArrowDown: 1,
    ArrowRight: 1,
    ArrowUp: -1,
    ArrowLeft: -1,
  };
  const step = stepMap[ev.key];
  if (!step) return;
  const target = ev.target as HTMLElement;
  if (target.getAttribute("role") !== "radio") return;
  const group = target.closest("[role='radiogroup']");
  if (!group) return;
  const radios = Array.from(group.querySelectorAll<HTMLButtonElement>("[role='radio']:not(:disabled)"));
  if (radios.length < 2) return;
  const idx = radios.indexOf(target as HTMLButtonElement);
  if (idx === -1) return;
  ev.preventDefault();
  const next = radios[(idx + step + radios.length) % radios.length];
  next.focus();
  next.click();
}
