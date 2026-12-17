import React from "react";
import type { SessionView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Modal } from "../../shared/components/Modal";
import { Facts, Status } from "./Facts";
import { dayTime, formatDuration, placeLine, presenceText } from "./format";
import styles from "./LoginPage.module.css";

/**
 * "账号已在另一处登录" (auth/design.md §5): a read-only session was just created. Esc, the backdrop
 * and the close button all mean 换个账号, so nobody ends up watching without having chosen to.
 */
export function InUseDialog({
  session,
  onEnter,
  error,
  busy = false,
  onSwitchAccount,
  returnFocusRef,
}: {
  /** The pending read-only session; the dialog is open while it is set. */
  session: SessionView | null;
  onEnter: () => void;
  error?: string;
  busy?: boolean;
  onSwitchAccount: () => void;
  returnFocusRef: React.RefObject<HTMLElement | null>;
}): React.ReactElement | null {
  if (!session) return null;
  const other = session.occupied_by;
  const offline = other?.online === false;
  const title = session.account_free ? "的操作权已释放" : offline ? "的此前会话已离线" : "已在另一处登录";
  const description = session.account_free
    ? "账号操作权已释放。进入页面后，可在顶部栏点击「在此处操作」获得操作权。"
    : offline
      ? "此前会话已离线，操作权仍在离线保留期内。保留期结束后，可只读进入并在顶部栏点击「在此处操作」。反复登录不会立即释放此前会话的操作权。"
      : `本处只能只读观看, 不能修改设置或开始任务. 对方退出登录, 被服务端下线或离线 ${formatDuration(session.grace_s)}后, 可在顶部栏点「在此处操作」.`;

  return (
    <Modal
      open
      onOpenChange={(open) => !open && !busy && onSwitchAccount()}
      dismissible={!busy}
      showClose={!busy}
      title={
        <>
          账号 <span className={styles.accountTag}>{session.account}</span> {title}
        </>
      }
      description={description}
      closeLabel="换个账号"
      focusCloseOnOpen={false}
      returnFocusRef={returnFocusRef}
      footer={
        <>
          <Button variant="primary" autoFocus disabled={busy} onClick={onEnter}>
            {session.account_free ? "进入页面" : "只读进入"}
          </Button>
          <Button busy={busy} onClick={onSwitchAccount}>{busy ? "退出中…" : "换个账号"}</Button>
        </>
      }
    >
      {error && <p className={styles.formError} role="alert">{error}</p>}
      {other && (
        <Facts
          boxed
          rows={[
            ["登录时间", dayTime(other.created_at)],
            ["来源", placeLine(other)],
            ["状态", <Status tone={other.online ? "ok" : "warn"}>{presenceText(other)}</Status>],
          ]}
        />
      )}
    </Modal>
  );
}
