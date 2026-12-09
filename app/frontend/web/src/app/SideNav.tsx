import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon, type IconName } from "../shared/components/Icon";
import styles from "./Shell.module.css";

export interface NavItem {
  id: string;
  label: string;
  to: string;
  icon: IconName;
}

const CLOSE_DELAY_MS = 80;

export function SideNav({ items, currentId }: { items: NavItem[]; currentId: string }): React.ReactElement {
  const rootRef = useRef<HTMLElement | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [collapsed, setCollapsed] = useState(true);

  const clearTimer = () => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  const setNow = (next: boolean) => {
    clearTimer();
    setCollapsed(next);
  };

  const scheduleClose = () => {
    clearTimer();
    timerRef.current = setTimeout(() => setCollapsed(true), CLOSE_DELAY_MS);
  };

  useEffect(() => clearTimer, []);

  // Measure expanded width dynamically from actual label glyphs (side-nav/design.md §2).
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    const fitWidth = () => {
      const css = getComputedStyle(root);
      const px = (name: string, fallback: number) => parseFloat(css.getPropertyValue(`--rp-side-nav-${name}`)) || fallback;

      const probe = document.createElement("span");
      probe.className = styles.sideNavProbe;
      root.append(probe);
      let widest = 0;
      for (const item of items) {
        probe.textContent = item.label;
        widest = Math.max(widest, probe.getBoundingClientRect().width);
      }
      probe.remove();

      const padding = 2 * px("padding", 12) + px("item-start", 10) + px("item-end", 14);
      const iconSpace = px("icon-size", 20) + px("item-gap", 12);
      const ideal = Math.ceil(widest + padding + iconSpace);
      const clamped = Math.min(px("max-width", 240), Math.max(px("min-width", 120), ideal));
      root.style.setProperty("--rp-side-nav-width", `${clamped}px`);
    };

    fitWidth();
    document.fonts?.ready.then(fitWidth);
    window.addEventListener("resize", fitWidth);
    return () => window.removeEventListener("resize", fitWidth);
  }, [items]);

  const hasKeyboardFocus = () => Boolean(rootRef.current?.querySelector(":focus-visible"));

  return (
    <aside
      ref={rootRef}
      id="side-nav"
      className={styles.sideNav}
      data-collapsed={String(collapsed)}
      onPointerEnter={(ev) => {
        if (ev.pointerType !== "touch") setNow(false);
      }}
      onPointerLeave={(ev) => {
        if (ev.pointerType !== "touch" && !hasKeyboardFocus()) scheduleClose();
      }}
      onFocus={(ev) => {
        if (ev.target.matches?.(":focus-visible")) setNow(false);
      }}
      onBlur={(ev) => {
        const root = rootRef.current;
        if (!root) return;
        const related = ev.relatedTarget as Node | null;
        if (!root.contains(related) && !root.matches(":hover")) setNow(true);
      }}
      onKeyDown={(ev) => {
        if (ev.key === "Escape") setNow(true);
      }}
    >
      <nav id="side-nav-items" className={styles.sideNavPanel} aria-label="主导航">
        {items.map((item) => {
          const active = item.id === currentId;
          return (
            <Link
              key={item.id}
              to={item.to}
              className={styles.sideNavItem}
              data-page={item.id}
              title={item.label}
              aria-current={active ? "page" : undefined}
              onClick={(ev) => {
                if (active && !ev.metaKey && !ev.ctrlKey && !ev.shiftKey && !ev.altKey && ev.button === 0) {
                  ev.preventDefault();
                }
              }}
            >
              <Icon name={item.icon} className={styles.sideNavIcon} />
              <span className={styles.sideNavLabel}>{item.label}</span>
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}
