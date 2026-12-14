import { useEffect, type RefObject } from "react";

/**
 * Fits `--rp-side-nav-width` on `root` to the widest label as actually rendered (side-nav/design.md §2):
 * `2 × padding + item-start + icon + gap + label + item-end`, clamped to the min/max tokens.
 * Re-measured once web fonts load and on window resize. `probeClassName` must render text like a nav label.
 */
export function useFittedNavWidth(
  rootRef: RefObject<HTMLElement | null>,
  labels: readonly string[],
  probeClassName: string,
): void {
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    let disposed = false;

    const fit = () => {
      if (disposed) return;
      const css = getComputedStyle(root);
      const px = (name: string, fallback: number) => parseFloat(css.getPropertyValue(`--rp-side-nav-${name}`)) || fallback;

      const probe = document.createElement("span");
      probe.className = probeClassName;
      root.append(probe);
      let widest = 0;
      for (const label of labels) {
        probe.textContent = label;
        widest = Math.max(widest, probe.getBoundingClientRect().width);
      }
      probe.remove();

      const padding = 2 * px("padding", 12) + px("item-start", 10) + px("item-end", 14);
      const iconSpace = px("icon-size", 20) + px("item-gap", 12);
      const ideal = Math.ceil(widest + padding + iconSpace);
      const clamped = Math.min(px("max-width", 240), Math.max(px("min-width", 120), ideal));
      root.style.setProperty("--rp-side-nav-width", `${clamped}px`);
    };

    fit();
    void document.fonts?.ready.then(fit);
    window.addEventListener("resize", fit);
    return () => {
      disposed = true;
      window.removeEventListener("resize", fit);
    };
  }, [rootRef, labels, probeClassName]);
}
