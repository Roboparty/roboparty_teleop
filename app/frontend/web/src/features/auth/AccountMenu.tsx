import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useRef, useState } from "react";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import { Modal } from "../../shared/components/Modal";
import { useAuthStore } from "./authStore";
import { Facts, Status } from "./Facts";
import { dayTime } from "./format";
import styles from "./AccountMenu.module.css";

/**
 * Account entry at the right end of the header (auth/design.md §6.1, §7): who is logged in here,
 * this place's mode, the session's times, and logging out. Logging out while operating asks first.
 */
export function AccountMenu(): React.ReactElement | null {
  const session = useAuthStore((s) => s.session);
  const loggingOut = useAuthStore((s) => s.loggingOut);
  const logout = useAuthStore((s) => s.logout);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  // Read when the menu closes, in the same tick the item is chosen; state would still be stale.
  const openingConfirm = useRef(false);
  const pointerSelection = useRef(false);
  const [confirmSource, setConfirmSource] = useState<"pointer" | "keyboard" | null>(null);
  if (!session) return null;

  const watch = session.mode === "watch";
  const initial = session.account.slice(0, 1).toUpperCase();
  const label = loggingOut ? "正在退出登录…" : `${session.account} · ${session.display_name}`;

  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button
            ref={buttonRef}
            type="button"
            className={styles.button}
            disabled={loggingOut}
            aria-busy={loggingOut}
            aria-label={label}
            title={label}
          >
            {loggingOut ? (
              <span className={styles.busy} aria-hidden="true">
                <span className="spin" />
              </span>
            ) : (
              <span className={styles.avatar} aria-hidden="true">
                {initial}
              </span>
            )}
            <span className={styles.name}>{loggingOut ? "退出中…" : session.account}</span>
            <Icon name="chevron" className={`ico--sm ${styles.caret}`} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content
            className={styles.menu}
            align="end"
            sideOffset={6}
            // The confirmation dialog takes focus; it hands it back to this button itself.
            onCloseAutoFocus={(ev) => {
              if (openingConfirm.current) ev.preventDefault();
              openingConfirm.current = false;
              pointerSelection.current = false;
            }}
          >
            <div className={styles.head}>
              <span className={`${styles.avatar} ${styles.avatarLarge}`} aria-hidden="true">
                {initial}
              </span>
              <div className={styles.ident}>
                <div className={styles.account}>{session.account}</div>
                <div className={styles.displayName}>{session.display_name}</div>
              </div>
            </div>
            <div className={styles.facts}>
              <Facts
                rows={[
                  ["本处状态", <Status tone={watch ? "warn" : "ok"} tag>{watch ? "只读观看" : "操作中"}</Status>],
                  ["登录时间", dayTime(session.created_at)],
                  ["到期时间", dayTime(session.expires_at)],
                ]}
              />
            </div>
            <DropdownMenu.Separator className={styles.separator} />
            <DropdownMenu.Item
              className={styles.item}
              // Radix's select event doesn't carry the input source. Pointer-up also covers
              // pressing the trigger and dragging onto the item before releasing.
              onPointerUp={(ev) => {
                pointerSelection.current = ev.button === 0;
              }}
              onKeyDown={() => {
                pointerSelection.current = false;
              }}
              onSelect={() => {
                if (watch) return void logout();
                openingConfirm.current = true;
                setConfirmSource(pointerSelection.current ? "pointer" : "keyboard");
              }}
            >
              <Icon name="logout" />
              退出登录
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>

      <Modal
        open={confirmSource !== null}
        onOpenChange={(open) => !open && setConfirmSource(null)}
        hideInitialCloseRing={confirmSource === "pointer"}
        role="alertdialog"
        title="退出登录?"
        description="退出后此处不能再操作, 账号可以在其他地方登录并操作. 板端录制与遥操不会因此停止."
        returnFocusRef={buttonRef}
        footer={
          <Button
            variant="primary"
            onClick={() => {
              setConfirmSource(null);
              void logout();
            }}
          >
            退出登录
          </Button>
        }
      />
    </>
  );
}
