import React from "react";
import type { ChecklistItemView } from "../../../shared/api/generated/ws-stream";
import { Modal } from "../../../shared/components/Modal";
import type { RunCommand } from "../captureView";
import { ChecklistItems } from "../checklist/ChecklistItems";

/** Read-only view of every checklist item while a batch is running. */
export function RecheckModal({
  open,
  onClose,
  checks,
  onCommand,
  onOpenFloatPreview,
}: {
  open: boolean;
  onClose: () => void;
  checks: ChecklistItemView[];
  onCommand: RunCommand;
  onOpenFloatPreview: () => void;
}): React.ReactElement {
  return (
    <Modal open={open} onOpenChange={(next) => !next && onClose()} title="就绪检查 · 复查" closeLabel="关闭" wide>
      <p className="help recheck__note">
        只读. 每段开始跟随前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿, 人工项不需要重做. 需要重做标定或换人时,
        用单段采集流程右上角「更多」中的重新标定 / 更换穿戴者.
      </p>
      <ChecklistItems
        checks={checks}
        openId={null}
        activeId={null}
        inDialog
        onCommand={onCommand}
        onOpenFloatPreview={onOpenFloatPreview}
      />
    </Modal>
  );
}
