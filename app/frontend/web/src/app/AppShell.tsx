import React, { useEffect } from "react";
import { Outlet } from "react-router-dom";
import brandLogoBlue from "@assets/logo/logo矢量_蓝色.svg";
import { AccountMenu } from "../features/auth/AccountMenu";
import { useAuthStore } from "../features/auth/authStore";
import { APP_NAME } from "../shared/lib/appName";
import { useAppStore } from "../shared/store/appStore";
import { CommandConfirmDialog } from "./CommandConfirmDialog";
import { HeaderStatus } from "./HeaderStatus";
import { SectionLink, TASKS_SECTION, useCurrentSection } from "./sections";
import { SideNav } from "./SideNav";
import styles from "./AppShell.module.css";

/** Header + side nav around the routed page; owns the backend connection for the app's lifetime. */
export function AppShell(): React.ReactElement {
  const connect = useAppStore((s) => s.connect);
  const applySession = useAuthStore((s) => s.applySession);
  const leaveFor = useAuthStore((s) => s.leaveFor);
  const section = useCurrentSection();

  useEffect(() => connect({ onSession: applySession, onSessionClosed: leaveFor }), [connect, applySession, leaveFor]);

  useEffect(() => {
    document.title = `${section.label} · ${APP_NAME}`;
  }, [section]);

  return (
    <div className={styles.app}>
      <header className={styles.header}>
        <SectionLink
          section={TASKS_SECTION}
          className={styles.brandLink}
          aria-label={`RoboParty, 返回${TASKS_SECTION.label}`}
        >
          <img className={styles.brandLogo} src={brandLogoBlue} alt="" />
        </SectionLink>
        <div className={styles.headerEnd}>
          <HeaderStatus />
          <AccountMenu />
        </div>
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
