import React, { useEffect, useState } from "react";
import type { CaptureStateView } from "../../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../../shared/a11y/radioGroup";
import { Button } from "../../../shared/components/Button";
import { Icon } from "../../../shared/components/Icon";
import { Modal } from "../../../shared/components/Modal";

export function ChangeWearerModal({
  open,
  onClose,
  wearers,
  currentWearer,
  device,
  onSubmit,
}: {
  open: boolean;
  onClose: () => void;
  wearers: string[];
  currentWearer: string;
  device: CaptureStateView["device"];
  onSubmit: (wearer: string) => void;
}): React.ReactElement {
  const [selected, setSelected] = useState(currentWearer);

  useEffect(() => {
    if (open) setSelected(currentWearer);
  }, [open, currentWearer]);

  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="更换穿戴者"
      description={`更换穿戴者后需重新${device === "pico" ? "在头显内校准" : "标定"}, 并重新核对预览.`}
      focusCloseOnOpen={false}
      footer={
        <Button
          variant="primary"
          disabled={selected === currentWearer}
          onClick={() => {
            onClose();
            onSubmit(selected);
          }}
        >
          更换
        </Button>
      }
    >
      <p className="ios-list__head" id="dlg-wearer-k">
        新的穿戴者
      </p>
      <div className="ios-group ios-list" role="radiogroup" aria-labelledby="dlg-wearer-k" onKeyDown={handleRadioGroupKeyDown}>
        {wearers.map((w) => (
          <button
            key={w}
            type="button"
            className="ios-row ios-list__opt"
            role="radio"
            aria-checked={w === selected}
            tabIndex={w === selected ? 0 : -1}
            autoFocus={w === selected}
            onClick={() => setSelected(w)}
          >
            <span>{w}</span>
            {w === currentWearer && <span className="ios-list__sub">当前</span>}
            <span className="ios-list__check" aria-hidden="true">
              {w === selected ? <Icon name="check" /> : null}
            </span>
          </button>
        ))}
      </div>
    </Modal>
  );
}
