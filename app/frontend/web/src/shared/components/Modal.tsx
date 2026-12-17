import * as Dialog from "@radix-ui/react-dialog";
import React, { useRef } from "react";
import { Icon } from "./Icon";

export interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  description?: string;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  wide?: boolean;
  dismissible?: boolean;
  showClose?: boolean;
  closeLabel?: string;
  focusCloseOnOpen?: boolean;
  /** For pointer activation: keep focus but hide its ring until a key press or blur. */
  hideInitialCloseRing?: boolean;
  restoreOpenerFocus?: boolean;
  /** Element to focus on close instead of the opener, e.g. when a menu item that opened the dialog is gone. */
  returnFocusRef?: React.RefObject<HTMLElement | null>;
  role?: "dialog" | "alertdialog";
  /** Extra class on the dialog surface (feature-scoped styles). */
  className?: string;
}

function restoreCloseRing(ev: React.SyntheticEvent<HTMLButtonElement>): void {
  delete ev.currentTarget.dataset.pointerInitial;
}

/**
 * Accessible modal dialog built on Radix Dialog: handles focus trap, inert background,
 * Esc closing, and focus restoration to the opener. Matches capture/design.md §7.4:
 * single primary button footer + top-right X button (auto-focused on confirm dialogs).
 */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  wide = false,
  dismissible = true,
  showClose = true,
  closeLabel = "取消",
  focusCloseOnOpen = true,
  hideInitialCloseRing = false,
  restoreOpenerFocus = false,
  returnFocusRef,
  role = "dialog",
  className,
}: ModalProps): React.ReactElement {
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  return (
    <Dialog.Root open={open} onOpenChange={(next) => (next || dismissible ? onOpenChange(next) : undefined)}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop">
          <Dialog.Content
            className={`modal${wide ? " modal--wide" : ""}${className ? ` ${className}` : ""}`}
            role={role}
            onOpenAutoFocus={(ev) => {
              if (restoreOpenerFocus && document.activeElement instanceof HTMLElement) {
                openerRef.current = document.activeElement;
              }
              if (focusCloseOnOpen && closeRef.current) {
                ev.preventDefault();
                if (hideInitialCloseRing) closeRef.current.dataset.pointerInitial = "";
                closeRef.current.focus();
              }
            }}
            onCloseAutoFocus={(ev) => {
              const opener = returnFocusRef?.current ?? openerRef.current;
              openerRef.current = null;
              if (!opener?.isConnected || opener.matches(":disabled")) return;
              opener.focus({ preventScroll: true });
              if (document.activeElement === opener) {
                ev.preventDefault();
                opener.scrollIntoView?.({ block: "nearest", inline: "nearest" });
              }
            }}
            onEscapeKeyDown={(ev) => {
              if (!dismissible) ev.preventDefault();
            }}
            onPointerDownOutside={(ev) => {
              if (!dismissible) ev.preventDefault();
            }}
          >
            <header className="modal__head">
              <Dialog.Title className="modal__title">{title}</Dialog.Title>
              <span className="spacer" />
              {showClose && (
                <button
                  ref={closeRef}
                  type="button"
                  className="head-btn"
                  aria-label={dismissible ? `${closeLabel} (Esc)` : closeLabel}
                  title={dismissible ? `${closeLabel} (Esc)` : closeLabel}
                  onKeyDown={restoreCloseRing}
                  onBlur={restoreCloseRing}
                  onClick={() => onOpenChange(false)}
                >
                  <Icon name="close" />
                </button>
              )}
            </header>
            {description ? (
              <Dialog.Description className="modal__text">{description}</Dialog.Description>
            ) : (
              <Dialog.Description className="sr-only">对话框</Dialog.Description>
            )}
            {children}
            {footer && <div className="modal__foot">{footer}</div>}
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
