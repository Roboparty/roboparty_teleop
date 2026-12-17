import React from "react";
import { Link, matchPath, useLocation, type LinkProps } from "react-router-dom";
import type { IconName } from "../shared/components/Icon";
import { useAppStore } from "../shared/store/appStore";

interface SectionDef {
  id: string;
  path: `/${string}`;
  label: string;
  icon: IconName;
}

/** Top-level sections in side-nav order (side-nav/design.md §2, tasks/design.md §2.2). */
export const SECTIONS = [
  { id: "tasks", path: "/tasks", label: "任务", icon: "navTasks" },
  { id: "capture", path: "/capture", label: "采集", icon: "navCapture" },
  { id: "data", path: "/data", label: "数据", icon: "navData" },
  { id: "settings", path: "/settings", label: "设置", icon: "navSettings" },
] as const satisfies readonly SectionDef[];

export type Section = (typeof SECTIONS)[number];
export type SectionId = Section["id"];

export const TASKS_SECTION: Section = SECTIONS[0];
const CAPTURE_SECTION: Section = SECTIONS[1];

/**
 * Home follows the backend's `tasks.home` (tasks/design.md §2.2): back to capture while a batch is
 * running or a segment is in flight, otherwise the task page. Until a snapshot arrives it is tasks.
 */
export function useHomeSection(): Section {
  const home = useAppStore((s) => s.snapshot?.tasks?.home ?? "tasks");
  return home === "capture" ? CAPTURE_SECTION : TASKS_SECTION;
}

/** The section owning the current URL; unknown paths fall back to the task page for the title. */
export function useCurrentSection(): Section {
  const { pathname } = useLocation();
  return SECTIONS.find((s) => matchPath({ path: s.path, end: false }, pathname)) ?? TASKS_SECTION;
}

function isPlainLeftClick(ev: React.MouseEvent): boolean {
  return ev.button === 0 && !ev.metaKey && !ev.ctrlKey && !ev.shiftKey && !ev.altKey;
}

interface SectionLinkProps extends Omit<LinkProps, "to" | "onClick" | "aria-current"> {
  section: Section;
  /** Expose `aria-current="page"` while this section is current (nav items, not the brand). */
  markCurrent?: boolean;
}

/** Link to a section that does not re-navigate when it is already current, while new-tab clicks still work (§5). */
export function SectionLink({ section, markCurrent = false, ...rest }: SectionLinkProps): React.ReactElement {
  const current = useCurrentSection().id === section.id;
  return (
    <Link
      {...rest}
      to={section.path}
      aria-current={markCurrent && current ? "page" : undefined}
      onClick={(ev) => {
        if (current && isPlainLeftClick(ev)) ev.preventDefault();
      }}
    />
  );
}
