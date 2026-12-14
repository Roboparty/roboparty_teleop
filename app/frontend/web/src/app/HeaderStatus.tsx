import React from "react";
import { useAppStore } from "../shared/store/appStore";
import styles from "./HeaderStatus.module.css";

/** Global status on the right of the header: backend link, operator control, and mock mode. */
export function HeaderStatus(): React.ReactElement {
  const connection = useAppStore((s) => s.connection);
  const clientId = useAppStore((s) => s.clientId);
  const holderId = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  const mockMode = useAppStore((s) => s.snapshot?.mock_mode ?? false);
  const claimControl = useAppStore((s) => s.claimControl);

  const isReadOnly = Boolean(holderId && holderId !== clientId);

  return (
    <>
      {connection !== "connected" && (
        <span className={styles.pill} role="status">
          {connection === "connecting" ? "正在连接后端…" : "后端连接中断, 正在重连…"}
        </span>
      )}

      {isReadOnly && (
        <span className={styles.pill} role="status">
          只读观看 (另一窗口持有操作权)
          <button type="button" className={styles.claimBtn} onClick={() => void claimControl()}>
            接管操作
          </button>
        </span>
      )}

      {mockMode && (
        <span className={styles.mockBadge} title="当前以模拟适配器运行, 不连接实机机器人">
          模拟模式
        </span>
      )}
    </>
  );
}
