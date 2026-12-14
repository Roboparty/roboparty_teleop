import React from "react";
import type { ChecklistItemView } from "../../../shared/api/generated/ws-stream";
import { Button } from "../../../shared/components/Button";
import { Icon } from "../../../shared/components/Icon";
import type { NextStage, RunCommand } from "../captureView";
import { ChecklistItems } from "./ChecklistItems";

export function ChecklistCard({
  checks,
  passCount,
  openId,
  activeId,
  nextStage,
  busy,
  onToggleOpen,
  onEnterPrecheck,
  onCommand,
  onOpenFloatPreview,
  onOpenStartBoard,
}: {
  checks: ChecklistItemView[];
  passCount: number;
  openId: string | null;
  activeId: string | null;
  nextStage: NextStage;
  busy: boolean;
  onToggleOpen: (id: string) => void;
  onEnterPrecheck: () => void;
  onCommand: RunCommand;
  onOpenFloatPreview: () => void;
  onOpenStartBoard: () => void;
}): React.ReactElement {
  return (
    <section className="card checklist" aria-labelledby="cl-title">
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h3 className="card__title" id="cl-title">
            准备清单
          </h3>
          <span className="spacer" />
          <div className={`cl-count tnum${passCount === checks.length ? " cl-count--done" : ""}`}>
            <span id="cl-progress-label">
              已通过 <b>{passCount}</b> / {checks.length}
            </span>
            <progress className="cl-meter" value={passCount} max={checks.length} aria-labelledby="cl-progress-label" />
          </div>
        </div>
      </header>

      <div className="panel__body">
        <ChecklistItems
          checks={checks}
          openId={openId}
          activeId={activeId}
          onToggleOpen={onToggleOpen}
          onCommand={onCommand}
          onOpenFloatPreview={onOpenFloatPreview}
          onOpenStartBoard={onOpenStartBoard}
        />
      </div>

      {nextStage && (
        <footer className="panel__foot checklist__foot">
          {nextStage === "trial" ? (
            <Button
              variant="primary"
              size="xl"
              busy={busy}
              lead={<Icon name="play" className="ico--fill" />}
              onClick={() => onCommand("batch_start")}
            >
              开始体验
            </Button>
          ) : (
            <Button variant="primary" size="xl" lead={<Icon name="next" className="ico--lead" />} onClick={onEnterPrecheck}>
              进入批次前检查
            </Button>
          )}
        </footer>
      )}
    </section>
  );
}
