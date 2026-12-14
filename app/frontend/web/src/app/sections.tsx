import React from "react";
import { Link, matchPath, useLocation, type LinkProps } from "react-router-dom";
import type { IconName } from "../shared/components/Icon";

interface SectionDef {
  id: string;
  path: `/${string}`;
  label: string;
  icon: IconName;
}

/** Top-level sections in side-nav order (side-nav/design.md §2); the first one is home. */
export const SECTIONS = [
  { id: "capture", path: "/capture", label: "采集", icon: "navCapture" },
  { id: "data", path: "/data", label: "数据", icon: "navData" },
  { id: "settings", path: "/settings", label: "设置", icon: "navSettings" },
] as const satisfies readonly SectionDef[];

export type Section = (typeof SECTIONS)[number];
export type SectionId = Section["id"];

export const HOME_SECTION: Section = SECTIONS[0];

/** The section owning the current URL; unknown paths fall back to home, where they redirect. */
export function useCurrentSection(): Section {
  const { pathname } = useLocation();
  return SECTIONS.find((s) => matchPath({ path: s.path, end: false }, pathname)) ?? HOME_SECTION;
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
