import { useEffect, type RefObject } from "react";

/**
 * Fits `--rp-side-nav-width` on `root` to the widest label as actually rendered (side-nav/design.md §2):
 * `2 × padding + item-start + icon + gap + label + item-end`, clamped to the min/max tokens.
 * All geometry is read from the `--rp-side-nav-*` properties declared on `root` (SideNav.module.css).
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
      const px = (name: string) => parseFloat(css.getPropertyValue(`--rp-side-nav-${name}`));

      const probe = document.createElement("span");
      probe.className = probeClassName;
      root.append(probe);
      let widest = 0;
      for (const label of labels) {
        probe.textContent = label;
        widest = Math.max(widest, probe.getBoundingClientRect().width);
      }
      probe.remove();

      const padding = 2 * px("padding") + px("item-start") + px("item-end");
      const iconSpace = px("icon-size") + px("item-gap");
      const ideal = Math.ceil(widest + padding + iconSpace);
      const clamped = Math.min(px("max-width"), Math.max(px("min-width"), ideal));
      // Geometry is unreadable until the stylesheet applies; keep the declared default width meanwhile.
      if (Number.isFinite(clamped)) root.style.setProperty("--rp-side-nav-width", `${clamped}px`);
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
