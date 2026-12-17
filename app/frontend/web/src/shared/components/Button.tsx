import React from "react";
import { cx } from "../lib/cx";

export interface ButtonProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "type"> {
  /** Plain button unless it submits a form. */
  type?: "button" | "submit";
  variant?: "primary" | "secondary" | "danger" | "warn";
  size?: "sm" | "xl";
  /** Disables the button and shows a spinner in place of `lead`. */
  busy?: boolean;
  /** Leading icon, replaced by the spinner while busy. */
  lead?: React.ReactNode;
  /** Unavailable but still focusable (aria-disabled, like the data page actionBtn): looks disabled, the click is
   *  swallowed, and the reason stays reachable by keyboard and screen readers via `title` / `aria-describedby`.
   *  Use `disabled` / `busy` only while something is in progress. */
  unavailable?: boolean;
}

/** `.btn` with the busy convention: a busy button is always disabled and shows exactly one spinner;
 *  an unavailable one stays focusable (`unavailable`). */
export function Button({
  type = "button",
  variant = "secondary",
  size,
  busy = false,
  lead,
  unavailable = false,
  disabled,
  className,
  children,
  onClick,
  ...rest
}: ButtonProps): React.ReactElement {
  const icon = busy ? <span className="spin" aria-hidden="true" /> : lead;
  return (
    <button
      type={type}
      className={cx("btn", `btn--${variant}`, size && `btn--${size}`, size === "xl" && "btn--center", busy && "is-busy", className)}
      disabled={disabled || busy}
      aria-disabled={unavailable || undefined}
      {...rest}
      onClick={(ev) => {
        if (unavailable) {
          ev.preventDefault();
          return;
        }
        onClick?.(ev);
      }}
    >
      {size === "xl" ? (
        <span className="btn__label">
          {icon}
          {children}
        </span>
      ) : (
        <>
          {icon}
          {children}
        </>
      )}
    </button>
  );
}
