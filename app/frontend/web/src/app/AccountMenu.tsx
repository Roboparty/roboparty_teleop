import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React from "react";
import { Icon } from "../shared/components/Icon";
import { useAppStore } from "../shared/store/appStore";
import styles from "./AccountMenu.module.css";

/** Header account pill (tasks/design.md §8.1). Login itself belongs to the account platform. */
export function AccountMenu(): React.ReactElement | null {
  const summary = useAppStore((s) => s.snapshot?.tasks ?? null);
  if (!summary) return null;
  const { account, sync } = summary;
  const info = account.account;

  if (account.state === "signed_out" || !info) {
    return (
      <span className={`${styles.pill} ${styles.out}`} title="未登录. 账号平台接入后在这里登录.">
        <Icon name="user" className="ico--sm" />
        未登录
      </span>
    );
  }

  const name = info.display_name;
  return (
    <div className={styles.wrap}>
      {account.mock && (
        <span className={styles.mock} title="账号平台尚未接入, 使用模拟账号">
          模拟账号
        </span>
      )}
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button type="button" className={styles.pill} title={name} aria-label={`账号: ${name}`}>
            <span className={styles.avatar} aria-hidden="true">
              {name.slice(0, 1)}
            </span>
            <span className={styles.name}>{name}</span>
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className={`menu__pop ${styles.menu}`} align="end" sideOffset={6}>
            <DropdownMenu.Label className={styles.info}>
              <b>{name}</b>
              <span>
                账号 ID <span className="tnum">{info.account_id}</span>
              </span>
              <span>
                采集电脑 <span className="tnum">{account.station_id}</span>
              </span>
            </DropdownMenu.Label>
            <DropdownMenu.Label className={`menu__item ${styles.static}`}>
              <b>任务同步</b>
              <span title={sync.title}>{sync.text}</span>
            </DropdownMenu.Label>
            <DropdownMenu.Item className="menu__item" disabled title="账号平台尚未接入">
              <b>退出登录</b>
              <span>账号平台尚未接入</span>
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
  );
}
