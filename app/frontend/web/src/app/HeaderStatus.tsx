import React from "react";
import { Button } from "../shared/components/Button";
import { useAppStore } from "../shared/store/appStore";
import styles from "./HeaderStatus.module.css";

/** Global status on the right of the header: backend link, operator control, and mock mode. */
export function HeaderStatus(): React.ReactElement | null {
  const connection = useAppStore((s) => s.connection);
  const clientId = useAppStore((s) => s.clientId);
  const holderId = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  const mockMode = useAppStore((s) => s.snapshot?.mock_mode ?? false);
  const claimControl = useAppStore((s) => s.claimControl);

  const isReadOnly = Boolean(holderId && holderId !== clientId);

  if (connection === "connected" && !isReadOnly && !mockMode) return null;

  const connectionText = connection === "connecting" ? "正在连接后端…" : "后端连接中断, 正在重连…";

  return (
    <div className={styles.statuses}>
      {connection !== "connected" && (
        <span className={`${styles.pill} ${styles.connection}`} role="status" title={connectionText}>
          <span className={styles.message}>{connectionText}</span>
        </span>
      )}

      {isReadOnly && (
        <span className={`${styles.pill} ${styles.control}`} role="status" title="只读观看 (另一窗口持有操作权)">
          <span className={styles.message}>
            只读观看<span className={styles.detail}> (另一窗口持有操作权)</span>
          </span>
          <Button variant="primary" size="sm" className={styles.claimBtn} onClick={() => void claimControl()}>
            接管操作
          </Button>
        </span>
      )}

      {mockMode && (
        <span className={styles.mockBadge} title="当前以模拟适配器运行, 不连接实机机器人">
          模拟模式
        </span>
      )}
    </div>
  );
}
