import React, { useEffect } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import brandLogoBlue from "@assets/logo/logo矢量_蓝色.svg";
import { useAppStore } from "../shared/store/appStore";
import { CommandConfirmDialog } from "./CommandConfirmDialog";
import { SideNav, type NavItem } from "./SideNav";
import styles from "./Shell.module.css";

const NAV_ITEMS: NavItem[] = [
  { id: "capture", label: "采集", to: "/capture", icon: "navCapture" },
  { id: "data", label: "数据", to: "/data", icon: "navData" },
  { id: "settings", label: "设置", to: "/settings", icon: "navSettings" },
];

const TITLES: Record<string, string> = {
  capture: "采集 · RoboParty 遥操作",
  data: "数据 · RoboParty 遥操作",
  settings: "设置 · RoboParty 遥操作",
};

export function AppShell(): React.ReactElement {
  const location = useLocation();
  const connect = useAppStore((s) => s.connect);
  const clientId = useAppStore((s) => s.clientId);
  const connection = useAppStore((s) => s.connection);
  const mockMode = useAppStore((s) => s.snapshot?.mock_mode ?? false);
  const operator = useAppStore((s) => s.snapshot?.operator ?? null);
  const claimControl = useAppStore((s) => s.claimControl);

  useEffect(() => connect(), [connect]);

  const currentId = location.pathname.startsWith("/data")
    ? "data"
    : location.pathname.startsWith("/settings")
      ? "settings"
      : "capture";

  useEffect(() => {
    document.title = TITLES[currentId] || TITLES.capture;
  }, [currentId]);

  const isReadOnly = Boolean(operator?.holder_id && operator.holder_id !== clientId);

  return (
    <div className={styles.app}>
      <header className={styles.appHeader}>
        <div id="brand" className={styles.brand}>
          <Link
            to="/capture"
            className={styles.brandLink}
            aria-label="RoboParty, 返回采集"
            onClick={(ev) => {
              if (currentId === "capture" && !ev.metaKey && !ev.ctrlKey && !ev.shiftKey && !ev.altKey && ev.button === 0) {
                ev.preventDefault();
              }
            }}
          >
            <img className={styles.brandLogo} src={brandLogoBlue} alt="" />
          </Link>
        </div>

        <span className={styles.headerSpacer} />

        {connection !== "connected" && (
          <span className={styles.operatorPill} role="status">
            {connection === "connecting" ? "正在连接后端…" : "后端连接中断, 正在重连…"}
          </span>
        )}

        {isReadOnly && (
          <span className={styles.operatorPill} role="status">
            只读观看 (另一窗口持有操作权)
            <button type="button" className={styles.operatorBtn} onClick={() => void claimControl()}>
              接管操作
            </button>
          </span>
        )}

        {mockMode && (
          <span className={styles.mockBadge} title="当前以模拟适配器运行, 不连接实机机器人">
            模拟模式
          </span>
        )}
      </header>

      <div className={styles.appRow}>
        <SideNav items={NAV_ITEMS} currentId={currentId} />
        <div className={styles.appBody}>
          <Outlet />
        </div>
      </div>

      <CommandConfirmDialog />
    </div>
  );
}
