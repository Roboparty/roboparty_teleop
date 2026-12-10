import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { ChecklistItemView } from "../../shared/api/generated/ws-stream";
import { useAppStore } from "../../shared/api/store";
import { Icon } from "../../shared/components/Icon";
import { ActivityLog } from "./ActivityLog";
import { Batchbar } from "./Batchbar";
import { BeatsCard } from "./BeatsCard";
import { CalibrationGuide } from "./CalibrationGuide";
import {
  ChangeWearerModal,
  ConfirmModal,
  EndBatchWizardModal,
  RecheckModal,
  StartBoardServicesModal,
} from "./CaptureDialogs";
import { ChecklistCard } from "./ChecklistCard";
import { PrecheckCard } from "./PrecheckCard";
import { PreviewCard, PreviewModal } from "./PreviewCard";
import { ReviewCard } from "./ReviewCard";
import { Statusbar } from "./Statusbar";

const SHORTCUTS: Record<string, string> = {
  b: "record_start",
  a: "follow",
  x: "restore",
  s: "stop_save",
  e: "publish_toggle",
  c: "calib_open",
};

function firstPending(checks: ChecklistItemView[]): ChecklistItemView | null {
  return checks.find((c) => !c.pass && !c.blocked) ?? checks.find((c) => !c.pass) ?? null;
}

export function CapturePage(): React.ReactElement {
  const navigate = useNavigate();
  const capture = useAppStore((s) => s.snapshot?.capture ?? null);
  const confirmDialog = useAppStore((s) => s.confirmDialog);
  const sendCommand = useAppStore((s) => s.sendCommand);
  const confirmPendingDialog = useAppStore((s) => s.confirmPendingDialog);
  const dismissConfirmDialog = useAppStore((s) => s.dismissConfirmDialog);
  const logLocalNote = useAppStore((s) => s.logLocalNote);

  const sideRef = useRef<HTMLDivElement | null>(null);
  const [precheckEntered, setPrecheckEntered] = useState(false);
  const [manualCheck, setManualCheck] = useState<{ id: string | null; pass?: boolean; first?: string | null } | null>(
    null,
  );
  const [previewModalOpen, setPreviewModalOpen] = useState(false);
  const [recheckOpen, setRecheckOpen] = useState(false);
  const [wearerOpen, setWearerOpen] = useState(false);
  const [startBoardOpen, setStartBoardOpen] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const runCmd = useCallback(
    async (cmd: string, args: Record<string, unknown> = {}, who?: string) => {
      await sendCommand(cmd, args, { who });
    },
    [sendCommand],
  );

  // Sync local UI state with backend page mode changes.
  useEffect(() => {
    if (!capture) return;
    if (capture.mode === "not_ready") {
      setPrecheckEntered(false);
      setManualCheck(null);
    }
    if (capture.batch?.state !== "draft") {
      setPrecheckEntered(false);
    }
    const capturing = capture.mode === "capturing" || capture.mode === "saving";
    if (!capturing && document.fullscreenElement && sideRef.current?.contains(document.fullscreenElement)) {
      void document.exitFullscreen?.();
    }
  }, [capture?.mode, capture?.batch?.state]);

  useEffect(() => {
    const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement && sideRef.current?.contains(document.fullscreenElement)));
    document.addEventListener("fullscreenchange", onFs);
    return () => document.removeEventListener("fullscreenchange", onFs);
  }, []);

  // Capture page keyboard shortcuts (A/B/S/X/E/C, design.md §7.3).
  useEffect(() => {
    if (!capture || !capture.shortcuts_enabled) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return;
      if (previewModalOpen || recheckOpen || wearerOpen || startBoardOpen || confirmDialog || capture.calib || capture.wizard) return;
      const target = ev.target;
      if (target instanceof HTMLElement) {
        const tag = target.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable) return;
        if (target.closest("[role='menu'], [role='dialog']")) return;
      }
      const cmd = SHORTCUTS[ev.key.toLowerCase()];
      if (!cmd) return;
      if (cmd === "calib_open" && capture.device === "pico") {
        ev.preventDefault();
        void logLocalNote("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准", "warn");
        return;
      }
      ev.preventDefault();
      void runCmd(cmd, {}, "操作员 (键盘)");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [capture, previewModalOpen, recheckOpen, wearerOpen, startBoardOpen, confirmDialog, runCmd, logLocalNote]);

  if (!capture) {
    return (
      <main className="cp" id="capture" aria-label="采集">
        <section className="card" role="status">
          <span className="spin" aria-hidden="true" /> 正在连接采集后端并加载状态…
        </section>
      </main>
    );
  }

  // Accordion checklist selection (auto-advances when current item passes).
  const firstId = firstPending(capture.checks)?.id ?? null;
  let openCheckId: string | null = firstId;
  let activeCheckId: string | null = firstId;
  if (manualCheck) {
    if (manualCheck.id) {
      const found = capture.checks.find((c) => c.id === manualCheck.id);
      if (found && found.pass === manualCheck.pass) {
        openCheckId = manualCheck.id;
        activeCheckId = manualCheck.id;
      }
    } else if (manualCheck.first === firstId) {
      openCheckId = null;
      activeCheckId = firstId;
    }
  }

  const toggleCheck = (id: string) => {
    const item = capture.checks.find((c) => c.id === id);
    if (!item) return;
    if (openCheckId === id) {
      setManualCheck({ id: null, first: firstId });
    } else {
      setManualCheck({ id, pass: item.pass });
    }
  };

  const nextStage: "precheck" | "trial" | null =
    capture.mode === "ready" && capture.batch?.state === "draft"
      ? capture.batch.trial
        ? "trial"
        : capture.precheck
          ? "precheck"
          : null
      : null;

  const showChecklist =
    capture.mode === "not_ready" || nextStage === "trial" || (nextStage === "precheck" && !precheckEntered);
  const capturing = capture.mode === "capturing" || capture.mode === "saving";

  const toggleFullscreen = () => {
    if (document.fullscreenElement) {
      void document.exitFullscreen?.();
    } else {
      void sideRef.current?.requestFullscreen?.();
    }
  };

  return (
    <main className="cp" id="capture" aria-label="采集">
      <Statusbar
        sb={capture.statusbar}
        boardServices={capture.board_services ?? null}
        onRecheck={() => {
          if (showChecklist) {
            document.getElementById("cl-title")?.scrollIntoView({ behavior: "smooth", block: "start" });
          } else {
            setRecheckOpen(true);
          }
        }}
        onTogglePublish={() => void runCmd("publish_toggle")}
      />

      {/* Formal design.md §7.2: actionable disk space alert above batch bar */}
      {capture.disk_alert && (
        <div className="cp-disk-banner" role="alert">
          <Icon name="alert" className="ico--sm" />
          <span className="cp-disk-banner__text">{capture.disk_alert.text}</span>
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => navigate("/data")}>
            去数据页回传并清理
          </button>
        </div>
      )}

      <Batchbar
        batch={capture.batch ?? null}
        reviewSegId={capture.mode === "review" && capture.review ? capture.review.session_id : ""}
        onSelectTask={(taskId) => void runCmd("task_select", { taskId })}
        onRename={(name) => void runCmd("batch_rename", { name })}
        onOpenWizard={() => void runCmd("wizard_open")}
        onNote={(text, level) => void logLocalNote(text, level)}
      />

      <div className="cp-grid">
        <div className="cp-grid__main" id="cp-main">
          {showChecklist ? (
            <ChecklistCard
              checks={capture.checks}
              passCount={capture.pass_count}
              openId={openCheckId}
              activeId={activeCheckId}
              nextStage={nextStage}
              busy={Boolean(capture.batch_applying)}
              onToggleOpen={toggleCheck}
              onEnterPrecheck={() => setPrecheckEntered(true)}
              onStartTrial={() => void runCmd("batch_start")}
              onCommand={(cmd, args) => void runCmd(cmd, args)}
              onOpenFloatPreview={() => setPreviewModalOpen(true)}
              onOpenStartBoard={() => setStartBoardOpen(true)}
            />
          ) : capture.mode === "review" && capture.review ? (
            <ReviewCard
              review={capture.review}
              markTags={capture.mark_tags}
              restoreNote={capture.restore_note}
              onCommand={(cmd, args) => void runCmd(cmd, args)}
            />
          ) : capture.precheck && nextStage === "precheck" ? (
            <PrecheckCard
              precheck={capture.precheck}
              onStartBatch={(payload) => void runCmd("batch_start", payload)}
            />
          ) : (
            <BeatsCard
              capture={capture}
              onCommand={(cmd, args) => void runCmd(cmd, args)}
              onOpenChangeWearer={() => setWearerOpen(true)}
            />
          )}
        </div>

        <div className="cp-grid__side" id="cp-side" ref={sideRef}>
          <PreviewCard
            preview={capture.preview}
            telemetry={capture.telemetry}
            verify={Boolean(capture.focus_preview)}
            capturing={capturing}
            isFullscreen={isFullscreen}
            onOpenModal={() => setPreviewModalOpen(true)}
            onToggleFullscreen={toggleFullscreen}
          />
        </div>
      </div>

      <ActivityLog entries={capture.log} />

      <PreviewModal
        open={previewModalOpen}
        onClose={() => setPreviewModalOpen(false)}
        preview={capture.preview}
        telemetry={capture.telemetry}
      />

      <RecheckModal
        open={recheckOpen}
        onClose={() => setRecheckOpen(false)}
        capture={capture}
        onCommand={(cmd, args) => void runCmd(cmd, args)}
        onOpenFloatPreview={() => {
          setRecheckOpen(false);
          setPreviewModalOpen(true);
        }}
      />

      <ChangeWearerModal
        open={wearerOpen}
        onClose={() => setWearerOpen(false)}
        wearers={capture.wearers}
        currentWearer={capture.last_wearer}
        device={capture.device}
        onSubmit={(wearer) => void runCmd("change_wearer", { wearer })}
      />

      <StartBoardServicesModal
        open={startBoardOpen}
        onClose={() => setStartBoardOpen(false)}
        boardServices={capture.board_services ?? null}
        onSubmit={(payload) => void runCmd("board_services_start", payload)}
      />

      <EndBatchWizardModal wizard={capture.wizard ?? null} onCommand={(cmd, args) => runCmd(cmd, args)} />

      <ConfirmModal
        dialog={confirmDialog}
        onConfirm={() => void confirmPendingDialog()}
        onCancel={dismissConfirmDialog}
      />

      {capture.calib && (
        <CalibrationGuide
          calib={capture.calib}
          onCommand={(cmd, args) => void runCmd(cmd, args)}
          onNote={(text) => void logLocalNote(text, "info")}
        />
      )}
    </main>
  );
}
