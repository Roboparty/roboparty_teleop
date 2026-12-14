import React, { useEffect, useRef, useState } from "react";
import { Icon } from "../shared/components/Icon";
import { SECTIONS, SectionLink } from "./sections";
import { useFittedNavWidth } from "./useFittedNavWidth";
import styles from "./SideNav.module.css";

const LABELS = SECTIONS.map((s) => s.label);
const CLOSE_DELAY_MS = 80;

/** Icon rail that expands on hover or keyboard focus and floats over the content (side-nav/design.md). */
export function SideNav(): React.ReactElement {
  const rootRef = useRef<HTMLElement | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [collapsed, setCollapsed] = useState(true);

  useFittedNavWidth(rootRef, LABELS, styles.probe);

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
      <nav id="side-nav-items" className={styles.panel} aria-label="主导航">
        {SECTIONS.map((section) => (
          <SectionLink
            key={section.id}
            section={section}
            markCurrent
            className={styles.item}
            data-page={section.id}
            title={section.label}
          >
            <Icon name={section.icon} className={styles.icon} />
            <span className={styles.label}>{section.label}</span>
          </SectionLink>
        ))}
      </nav>
    </aside>
  );
}
