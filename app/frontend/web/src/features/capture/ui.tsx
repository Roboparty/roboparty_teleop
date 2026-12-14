import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React from "react";
import { Icon, type IconName } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";

/** Titled block inside a task card: icon badge + title, optional aside, body. */
export function Section({
  icon,
  title,
  aside,
  className,
  children,
}: {
  icon: IconName;
  title: string;
  aside?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <section className={cx("sec", className)}>
      <header className="sec__head">
        <span className="sec__ico" aria-hidden="true">
          <Icon name={icon} />
        </span>
        <div className="sec__hd">
          <h4 className="sec__title">{title}</h4>
        </div>
        {aside}
      </header>
      <div className="sec__body">{children}</div>
    </section>
  );
}

/** One labelled value tile inside a `.res-group`. */
export function Metric({
  icon,
  label,
  tone,
  tnum = false,
  children,
}: {
  icon: IconName;
  label: string;
  tone?: "ok" | "warn" | "err" | "rec";
  tnum?: boolean;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <div className={cx("res", tone && `is-${tone}`)}>
      <span className="res__ico" aria-hidden="true">
        <Icon name={icon} />
      </span>
      <span className="res__txt">
        <span className="res__k">{label}</span>
        <span className={cx("res__v", tnum && "tnum")}>{children}</span>
      </span>
    </div>
  );
}

/** "More" menu trigger used in task card heads. */
export function MoreMenu({
  label,
  title = label,
  disabled,
  icon = <Icon name="more" />,
  children,
}: {
  label: string;
  title?: string;
  disabled?: boolean;
  icon?: React.ReactNode;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button type="button" className="head-btn" aria-label={label} title={title} disabled={disabled}>
          {icon}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="menu__pop" align="end" sideOffset={6}>
          {children}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/** Menu entry with a bold label and a one-line explanation; selecting a disabled entry is a no-op. */
export function MenuAction({
  label,
  hint,
  disabled = false,
  onSelect,
  ...rest
}: {
  label: React.ReactNode;
  hint: React.ReactNode;
  disabled?: boolean;
  onSelect: () => void;
  title?: string;
  "aria-keyshortcuts"?: string;
}): React.ReactElement {
  return (
    <DropdownMenu.Item className="menu__item" disabled={disabled} onSelect={() => !disabled && onSelect()} {...rest}>
      <b>{label}</b>
      <span>{hint}</span>
    </DropdownMenu.Item>
  );
}
