import * as Dialog from "@radix-ui/react-dialog";
import React, { useState } from "react";
import type { PreviewView, TelemetryChannelView } from "../../shared/api/generated/ws-stream";
import { Icon } from "../../shared/components/Icon";

function TelemetryLinks({ telemetry }: { telemetry: TelemetryChannelView[] }): React.ReactElement {
  return (
    <>
      {telemetry.map((t) => (
        <span key={t.ch} className={`link-pill link-pill--${t.state}`}>
          <span className="sb-dot" aria-hidden="true" />
          <b>{t.name}</b>{" "}
          <span className="tnum">
            {t.state === "na"
              ? "—"
              : t.hz != null
                ? `${t.hz.toFixed(1)} Hz · ${t.age_ms ?? 0} ms`
                : t.state === "live"
                  ? "实时"
                  : "数据过期"}
          </span>
        </span>
      ))}
    </>
  );
}

function PreviewStageContent({
  preview,
  reloadKey,
}: {
  preview: PreviewView;
  reloadKey: number;
}): React.ReactElement {
  return (
    <>
      {preview.available && preview.url ? (
        <iframe
          key={reloadKey}
          className="pv-iframe"
          src={preview.url}
          title="Viser 只读实时预览"
        />
      ) : (
        <div className="pv-diagram">
          <div className="pv-figures">
            <svg viewBox="76 0 360 246" role="img" aria-label="人体骨架与机器人目标示意">
              <g className="pv-fig pv-human">
                <circle cx="150" cy="62" r="18" />
                <path d="M150 80v86" />
                <path className="arm-l" d="M150 96l-44 40" />
                <path className="arm-r" d="M150 96l44 40" />
                <path d="M150 166l-26 68M150 166l26 68" />
              </g>
              <g className="pv-fig pv-robot">
                <rect className="solid" x="324" y="40" width="32" height="30" rx="7" />
                <rect className="solid" x="314" y="78" width="52" height="82" rx="9" />
                <path className="arm-l" d="M314 100l-30 46" />
                <path className="arm-r" d="M366 100l30 46" />
                <path d="M328 160l-4 74M352 160l4 74" />
              </g>
            </svg>
            <div className="pv-captions">
              <span className="pv-caption">人体骨架{preview.human ? "" : " (无数据)"}</span>
              <span className="pv-caption pv-caption--robot">机器人目标</span>
            </div>
          </div>
        </div>
      )}

      {preview.publish_off && (
        <div className="pv-overlay" role="status">
          <Icon name="alert" />
          发布许可已关闭: 目标不会发给机器人
        </div>
      )}
      {!preview.human && <div className="pv-empty">尚未连接输入设备, 暂无人体数据</div>}
    </>
  );
}

function previewModifierClasses(p: PreviewView): string {
  const cls = [p.human ? "pv--live" : "pv--nohuman"];
  if (p.robot_follow) cls.push("pv--follow");
  if (p.held_ch) cls.push(`pv--hold-${p.held_ch}`);
  return cls.join(" ");
}

export function PreviewCard({
  preview,
  telemetry,
  verify,
  capturing,
  isFullscreen,
  onOpenModal,
  onToggleFullscreen,
}: {
  preview: PreviewView;
  telemetry: TelemetryChannelView[];
  verify: boolean;
  capturing: boolean;
  isFullscreen: boolean;
  onOpenModal: () => void;
  onToggleFullscreen: () => void;
}): React.ReactElement {
  const [reloadKey, setReloadKey] = useState(0);

  return (
    <section
      className={`card pv ${previewModifierClasses(preview)}${verify ? " pv--verify" : ""}`}
      aria-labelledby="pv-title"
    >
      <header className="card__head">
        <h3 className="card__title" id="pv-title">
          实时预览 <span className="tag">只读</span>
        </h3>
        {preview.device && <span className="tag">{preview.device}</span>}
        {verify && <span className="tag tag--primary">待核对</span>}
        <span className="spacer" />
        {preview.available && (
          <button
            type="button"
            className="head-btn"
            aria-label="重新加载预览画面"
            title="重新加载预览画面 (不重启遥操)"
            onClick={() => setReloadKey((k) => k + 1)}
          >
            <Icon name="refresh" />
          </button>
        )}
        {!capturing ? (
          <button
            type="button"
            className="head-btn"
            aria-haspopup="dialog"
            aria-label="展开预览"
            title="展开预览"
            onClick={onOpenModal}
          >
            <Icon name="expand" />
          </button>
        ) : isFullscreen ? (
          <button
            type="button"
            className="head-btn"
            aria-label="收起预览 (Esc)"
            title="收起预览 (Esc)"
            onClick={onToggleFullscreen}
          >
            <Icon name="close" />
          </button>
        ) : (
          <button
            type="button"
            className="head-btn"
            aria-label="展开预览"
            title="展开预览 (全屏, 快捷键照常可用)"
            onClick={onToggleFullscreen}
          >
            <Icon name="expand" />
          </button>
        )}
      </header>

      <div className="pv-stage">
        <PreviewStageContent preview={preview} reloadKey={reloadKey} />
      </div>

      <p className="pv-note">
        <Icon name="info" className="ico--sm" />
        显示的是目标, 不是机器人实际姿态
      </p>

      <div className="pv-links">
        <span className="pv-links__k" title="约 5 Hz 刷新. 任一路异常时变为错误色并写明是哪一路.">
          实时链路
        </span>
        <TelemetryLinks telemetry={telemetry} />
      </div>
    </section>
  );
}

export function PreviewModal({
  open,
  onClose,
  preview,
  telemetry,
}: {
  open: boolean;
  onClose: () => void;
  preview: PreviewView;
  telemetry: TelemetryChannelView[];
}): React.ReactElement {
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !next && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="pf-backdrop">
          <Dialog.Content className="pf">
            <header className="pf-head">
              <Dialog.Title className="pf-title">
                实时预览 <span className="tag">只读</span>
              </Dialog.Title>
              {preview.device && <span className="tag">{preview.device}</span>}
              <span className="spacer" />
              <button
                type="button"
                className="head-btn"
                aria-label="收起预览 (Esc)"
                title="收起预览 (Esc)"
                onClick={onClose}
              >
                <Icon name="close" />
              </button>
            </header>
            <Dialog.Description className="sr-only">放大查看实时目标预览画面</Dialog.Description>
            <div className={`pv ${previewModifierClasses(preview)}`}>
              <div className="pv-stage pf-stage">
                <PreviewStageContent preview={preview} reloadKey={0} />
              </div>
            </div>
            <footer className="pf-foot">
              <p className="pv-note">
                <Icon name="info" className="ico--sm" />
                显示的是目标, 不是机器人实际姿态
              </p>
              <div className="pf-links">
                <TelemetryLinks telemetry={telemetry} />
              </div>
            </footer>
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
