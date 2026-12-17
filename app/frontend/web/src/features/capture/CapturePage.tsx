import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import "./capture.css";
import { useAuthStore } from "../auth/authStore";
import { mergeActivityLog, useAppStore } from "../../shared/store/appStore";
import { ActivityLog } from "./ActivityLog";
import { Batchbar } from "./Batchbar";
import { BeatsCard } from "./BeatsCard";
import { CalibrationGuide } from "./CalibrationGuide";
import { isCapturing, mainView, type RunCommand } from "./captureView";
import { ChecklistCard } from "./checklist/ChecklistCard";
import { ChangeWearerModal } from "./dialogs/ChangeWearerModal";
import { EndBatchWizard } from "./dialogs/EndBatchWizard";
import { RecheckModal } from "./dialogs/RecheckModal";
import { StartBoardServicesModal } from "./dialogs/StartBoardServicesModal";
import { useCaptureShortcuts } from "./hooks/useCaptureShortcuts";
import { useChecklistAccordion } from "./hooks/useChecklistAccordion";
import { useScopedFullscreen } from "./hooks/useScopedFullscreen";
import { PrecheckCard } from "./PrecheckCard";
import { PreviewCard, PreviewModal } from "./PreviewCard";
import { ReviewCard } from "./ReviewCard";
import { Statusbar } from "./Statusbar";

/** Page-owned dialogs; at most one is open at a time. */
type PageDialog = "preview" | "recheck" | "wearer" | "startBoard";

export function CapturePage(): React.ReactElement {
  const capture = useAppStore((s) => s.snapshot?.capture ?? null);
  const confirmPending = useAppStore((s) => s.confirmDialog !== null);
  const sendCommand = useAppStore((s) => s.sendCommand);
  const logLocalNote = useAppStore((s) => s.logLocalNote);
  const pageLog = useAppStore((s) => s.pageLog);
  // Watching only: the account is operated elsewhere, so shortcuts stay off (auth/design.md §6.2).
  const watchOnly = useAuthStore((s) => s.session?.mode === "watch");

  const navigate = useNavigate();
  const sideRef = useRef<HTMLDivElement | null>(null);
  const [dialog, setDialog] = useState<PageDialog | null>(null);
  const [precheckEntered, setPrecheckEntered] = useState(false);
  const accordion = useChecklistAccordion(capture?.checks ?? []);
  const backendLog = capture?.log;
  const logRows = useMemo(() => mergeActivityLog(backendLog ?? [], pageLog), [backendLog, pageLog]);
  const capturing = capture ? isCapturing(capture) : false;
  const fullscreen = useScopedFullscreen(sideRef, capturing);

  const send = useCallback(
    (cmd: string, args: Record<string, unknown> = {}, who?: string) => sendCommand(cmd, args, { who }),
    [sendCommand],
  );
  const run: RunCommand = useCallback((cmd, args) => void send(cmd, args), [send]);
  const note = useCallback((text: string) => void logLocalNote(text, "info"), [logLocalNote]);
  const closeDialog = () => setDialog(null);

  useCaptureShortcuts({
    capture,
    suspended: dialog !== null || confirmPending || watchOnly,
    onCommand: (cmd) => void send(cmd, {}, "操作员 (键盘)"),
    onWarn: (text) => void logLocalNote(text, "warn"),
  });

  // Local UI state follows the backend: losing readiness or leaving the draft batch starts over.
  const mode = capture?.mode;
  const batchState = capture?.batch?.state;
  const resetAccordion = accordion.reset;
  useEffect(() => {
    if (!mode) return;
    if (mode === "not_ready") resetAccordion();
    if (mode === "not_ready" || batchState !== "draft") setPrecheckEntered(false);
  }, [mode, batchState, resetAccordion]);

  if (!capture) {
    return (
      <main className="cp" id="capture" aria-label="采集">
        <section className="card" role="status">
          <span className="spin" aria-hidden="true" /> 正在连接采集后端并加载状态…
        </section>
      </main>
    );
  }

  const view = mainView(capture, precheckEntered);
  const boardServices = capture.board_services ?? null;

  return (
    <main className="cp" id="capture" aria-label="采集">
      <Statusbar
        sb={capture.statusbar}
        boardServices={boardServices}
        onRecheck={() => {
          if (view.kind === "checklist") {
            document.getElementById("cl-title")?.scrollIntoView({ behavior: "smooth", block: "start" });
          } else {
            setDialog("recheck");
          }
        }}
        onTogglePublish={() => run("publish_toggle")}
      />

      <Batchbar
        batch={capture.batch ?? null}
        reviewSegId={view.kind === "review" ? view.review.session_id : ""}
        onSelectTask={(taskId) => run("task_select", { taskId })}
        onRename={(name) => run("batch_rename", { name })}
        onOpenWizard={() => run("wizard_open")}
        onNote={(text, level) => void logLocalNote(text, level)}
      />

      <div className="cp-grid">
        <div className="cp-grid__main" id="cp-main">
          {view.kind === "checklist" && (
            <ChecklistCard
              checks={capture.checks}
              passCount={capture.pass_count}
              openId={accordion.openId}
              activeId={accordion.activeId}
              nextStage={view.stage}
              busy={Boolean(capture.batch_applying)}
              onToggleOpen={accordion.toggle}
              onEnterPrecheck={() => setPrecheckEntered(true)}
              onCommand={run}
              onOpenFloatPreview={() => setDialog("preview")}
              onOpenStartBoard={() => setDialog("startBoard")}
            />
          )}
          {view.kind === "review" && (
            <ReviewCard
              review={view.review}
              markTags={capture.mark_tags}
              restoreNote={capture.restore_note}
              onCommand={run}
            />
          )}
          {view.kind === "precheck" && (
            <PrecheckCard
              precheck={view.precheck}
              onStartBatch={(payload) => run("batch_start", payload)}
              onViewTask={(id) => navigate(`/tasks/${encodeURIComponent(id)}`)}
            />
          )}
          {view.kind === "beats" && <BeatsCard capture={capture} onCommand={run} onOpenChangeWearer={() => setDialog("wearer")} />}
        </div>

        <div className="cp-grid__side" id="cp-side" ref={sideRef}>
          <PreviewCard
            preview={capture.preview}
            telemetry={capture.telemetry}
            verify={Boolean(capture.focus_preview)}
            capturing={capturing}
            isFullscreen={fullscreen.isFullscreen}
            onOpenModal={() => setDialog("preview")}
            onToggleFullscreen={fullscreen.toggle}
          />
        </div>
      </div>

      <ActivityLog entries={logRows} />

      <PreviewModal
        open={dialog === "preview"}
        onClose={closeDialog}
        preview={capture.preview}
        telemetry={capture.telemetry}
      />

      <RecheckModal
        open={dialog === "recheck"}
        onClose={closeDialog}
        checks={capture.checks}
        onCommand={run}
        onOpenFloatPreview={() => setDialog("preview")}
      />

      <ChangeWearerModal
        open={dialog === "wearer"}
        onClose={closeDialog}
        wearers={capture.wearers}
        currentWearer={capture.last_wearer}
        device={capture.device}
        onSubmit={(wearer) => run("change_wearer", { wearer })}
      />

      {boardServices && (
        <StartBoardServicesModal
          open={dialog === "startBoard"}
          onClose={closeDialog}
          boardServices={boardServices}
          onSubmit={(payload) => run("board_services_start", payload)}
        />
      )}

      {capture.wizard && <EndBatchWizard wizard={capture.wizard} onCommand={send} />}

      {capture.calib && (
        <CalibrationGuide
          calib={capture.calib}
          onCommand={run}
          onNote={note}
        />
      )}
    </main>
  );
}
