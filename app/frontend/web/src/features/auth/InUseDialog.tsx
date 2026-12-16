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
  onSwitchAccount,
  returnFocusRef,
}: {
  /** The pending read-only session; the dialog is open while it is set. */
  session: SessionView | null;
  onEnter: () => void;
  onSwitchAccount: () => void;
  returnFocusRef: React.RefObject<HTMLElement | null>;
}): React.ReactElement | null {
  if (!session) return null;
  const other = session.occupied_by;

  return (
    <Modal
      open
      onOpenChange={(open) => !open && onSwitchAccount()}
      title={
        <>
          账号 <span className={styles.accountTag}>{session.account}</span> 已在另一处登录
        </>
      }
      description={`本处只能只读观看, 不能修改设置或开始任务. 对方退出登录, 被服务端下线或离线 ${formatDuration(session.grace_s)}后, 可在顶部栏点「在此处操作」.`}
      closeLabel="换个账号"
      focusCloseOnOpen={false}
      returnFocusRef={returnFocusRef}
      footer={
        <>
          <Button variant="primary" autoFocus onClick={onEnter}>
            只读进入
          </Button>
          <Button onClick={onSwitchAccount}>换个账号</Button>
        </>
      }
    >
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
