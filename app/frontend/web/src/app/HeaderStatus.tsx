import React from "react";
import { useAuthStore } from "../features/auth/authStore";
import { clockTime, formatDuration } from "../features/auth/format";
import type { SessionView } from "../shared/api/generated/ws-stream";
import { Button } from "../shared/components/Button";
import { useAppStore } from "../shared/store/appStore";
import styles from "./HeaderStatus.module.css";

/** Why 「在此处操作」 is unavailable, or what it does (auth/design.md §6.1). */
function occupyTitle(session: SessionView): string {
  const holder = session.occupied_by;
  if (session.account_free || !holder) return `在此处获得账号 ${session.account} 的操作权`;
  if (!holder.online) return `账号 ${session.account} 的此前会话已离线，操作权仍在保留期内。保留期结束后可在此处操作。`;
  return `账号 ${session.account} 正在另一处操作 (登录于 ${clockTime(holder.created_at)}, ${holder.ip}). 对方退出, 被服务端下线或离线 ${formatDuration(session.grace_s)}后可在此处操作.`;
}

/**
 * Global status on the right of the header: backend link, why this page is read-only, and mock mode.
 * Read-only has two causes (auth/design.md §2): the account is operated elsewhere (`watch`), or this
 * session operates but another of its tabs holds the operator lease.
 */
export function HeaderStatus(): React.ReactElement | null {
  const connection = useAppStore((s) => s.connection);
  const clientId = useAppStore((s) => s.clientId);
  const holderId = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  const mockMode = useAppStore((s) => s.snapshot?.mock_mode ?? false);
  const claimControl = useAppStore((s) => s.claimControl);
  const session = useAuthStore((s) => s.session);
  const occupying = useAuthStore((s) => s.occupying);
  const occupy = useAuthStore((s) => s.occupy);

  const watch = session?.mode === "watch";
  const watchReason = session?.account_free
    ? "操作权已释放"
    : session?.occupied_by?.online === false
      ? "此前会话离线，操作权暂时保留"
      : "本账号已在另一处登录";
  const leaseReadOnly = !watch && Boolean(holderId && holderId !== clientId);
  const disconnected = connection !== "connected";

  if (!disconnected && !watch && !leaseReadOnly && !mockMode) return null;

  const connectionText = connection === "connecting" ? "正在连接后端…" : "后端连接中断, 正在重连…";

  return (
    <div className={styles.statuses} data-wide-status={disconnected || watch || leaseReadOnly || undefined}>
      {disconnected && (
        <span className={`${styles.pill} ${styles.connection}`} role="status" title={connectionText}>
          <span className={styles.message}>{connectionText}</span>
        </span>
      )}

      {watch && session && (
        <span className={`${styles.pill} ${styles.control}`} role="status" title={`只读观看 (${watchReason})`}>
          <span className={styles.message}>
            只读观看<span className={styles.detail}> ({watchReason})</span>
          </span>
          <Button
            variant="primary"
            size="sm"
            className={styles.claimBtn}
            busy={occupying}
            disabled={!session.account_free}
            title={occupyTitle(session)}
            onClick={() => void occupy()}
          >
            {occupying ? "处理中…" : "在此处操作"}
          </Button>
        </span>
      )}

      {leaseReadOnly && (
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
