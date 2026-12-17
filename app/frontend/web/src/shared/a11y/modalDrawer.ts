/** Shared plumbing for a modal side sheet (the data and task page detail drawers). */

/** Selector for the focusable parts of a drawer. Unavailable (aria-disabled) buttons stay in: they are focusable. */
export const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Keeps Tab inside the drawer; it is the only way out other than closing. */
export function trapTab(ev: React.KeyboardEvent<HTMLElement>): void {
  if (ev.key !== "Tab") return;
  const items = [...ev.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (x) => x.getClientRects().length || x === document.activeElement,
  );
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (ev.shiftKey && (document.activeElement === first || !ev.currentTarget.contains(document.activeElement))) {
    ev.preventDefault();
    last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault();
    first.focus();
  }
}

/** Every element beside the drawer, up its ancestors up to <body> (header, side nav, list, scrim), unless it holds
 *  the toast region, which stays live so drawer action results are still announced. */
export function siblingsToInert(drawer: HTMLElement): HTMLElement[] {
  const out: HTMLElement[] = [];
  for (let node: HTMLElement | null = drawer; node && node.parentElement && node.parentElement !== document.body; node = node.parentElement) {
    for (const sib of node.parentElement.children) {
      if (sib === node || !(sib instanceof HTMLElement) || sib.inert || sib.querySelector(".toast-region")) continue;
      out.push(sib);
    }
  }
  return out;
}
