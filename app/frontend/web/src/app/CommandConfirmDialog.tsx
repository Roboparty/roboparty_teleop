import React from "react";
import { Button } from "../shared/components/Button";
import { Modal } from "../shared/components/Modal";
import { useAppStore } from "../shared/store/appStore";

/** Second-step confirmation for any command the backend answers with `confirm_required`. */
export function CommandConfirmDialog(): React.ReactElement | null {
  const dialog = useAppStore((s) => s.confirmDialog);
  const confirm = useAppStore((s) => s.confirmPendingDialog);
  const dismiss = useAppStore((s) => s.dismissConfirmDialog);
  if (!dialog) return null;

  const { prompt } = dialog;
  return (
    <Modal
      open
      onOpenChange={(open) => !open && dismiss()}
      role="alertdialog"
      title={prompt.title || "确认操作"}
      description={prompt.text}
      restoreOpenerFocus
      footer={
        <Button variant="primary" onClick={() => void confirm()}>
          {prompt.confirm_label || "确认"}
        </Button>
      }
    />
  );
}
