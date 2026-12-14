import React, { useEffect } from "react";
import { Outlet } from "react-router-dom";
import brandLogoBlue from "@assets/logo/logo矢量_蓝色.svg";
import { useAppStore } from "../shared/store/appStore";
import { CommandConfirmDialog } from "./CommandConfirmDialog";
import { HeaderStatus } from "./HeaderStatus";
import { HOME_SECTION, SectionLink, useCurrentSection } from "./sections";
import { SideNav } from "./SideNav";
import styles from "./AppShell.module.css";

const APP_NAME = "RoboParty 遥操作";

/** Header + side nav around the routed page; owns the backend connection for the app's lifetime. */
export function AppShell(): React.ReactElement {
  const connect = useAppStore((s) => s.connect);
  const section = useCurrentSection();

  useEffect(() => connect(), [connect]);

  useEffect(() => {
    document.title = `${section.label} · ${APP_NAME}`;
  }, [section]);

  return (
    <div className={styles.app}>
      <header className={styles.header}>
        <div id="brand" className={styles.brand}>
          <SectionLink section={HOME_SECTION} className={styles.brandLink} aria-label={`RoboParty, 返回${HOME_SECTION.label}`}>
            <img className={styles.brandLogo} src={brandLogoBlue} alt="" />
          </SectionLink>
        </div>
        <span className={styles.spacer} />
        <HeaderStatus />
      </header>

      <div className={styles.row}>
        <SideNav />
        <div className={styles.body}>
          <Outlet />
        </div>
      </div>

      <CommandConfirmDialog />
    </div>
  );
}
