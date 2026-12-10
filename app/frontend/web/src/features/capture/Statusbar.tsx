import React from "react";
import { useNavigate } from "react-router-dom";
import type { BoardServiceView, StatusPillView, StatusbarView } from "../../shared/api/generated/ws-stream";
import { useLiveElapsed } from "./useLiveElapsed";

const BOARD_SESSION_LABELS: Record<string, string> = {
  inference_session: "推理 (WBC)",
  joy_session: "手柄",
  dexhand_session: "灵巧手",
  capture_session: "录制采集",
};

const TONE_CLASS: Record<string, string> = {
  success: "is-ok",
  warn: "is-warn",
  error: "is-err",
  primary: "is-primary",
  busy: "is-busy",
  neutral: "",
};

function StatusPill({
  k,
  pill,
  extra,
  lead = false,
  onClick,
  title,
}: {
  k?: string;
  pill: StatusPillView;
  extra?: React.ReactNode;
  lead?: boolean;
  onClick?: () => void;
  title?: string;
}): React.ReactElement {
  const cls = `sb-pill ${TONE_CLASS[pill.tone] || ""}${lead ? " sb-pill--lead" : ""}`;
  const dot = pill.tone === "busy" ? <span className="spin" aria-hidden="true" /> : <span className="sb-dot" aria-hidden="true" />;
  const content = (
    <>
      {dot}
      {k && <span className="k">{k}</span>}
      <span className="v">{pill.text}</span>
      {extra}
    </>
  );
  if (onClick) {
    return (
      <button type="button" className={cls} onClick={onClick} title={title}>
        {content}
      </button>
    );
  }
  return (
    <span className={cls} title={title}>
      {content}
    </span>
  );
}

export function Statusbar({
  sb,
  boardServices,
  onRecheck,
  onTogglePublish,
}: {
  sb: StatusbarView;
  boardServices?: BoardServiceView | null;
  onRecheck: () => void;
  onTogglePublish: () => void;
}): React.ReactElement {
  const navigate = useNavigate();
  const rec = sb.recording;
  const elapsedText = useLiveElapsed(rec.elapsed_s ?? 0, rec.elapsed_at_ms, Boolean(rec.running));
  const boardSessions = boardServices?.sessions ?? [];

  return (
    <section className="cp-statusbar" aria-label="状态">
      <div className="sb" role="group" aria-label="全局状态栏">
        <StatusPill pill={sb.ready} lead onClick={onRecheck} title="点击查看全部检查项" />
        <span className="sb-sep" aria-hidden="true" />
        <StatusPill k="机器人" pill={sb.robot} />
        <StatusPill k={sb.input.name || "输入设备"} pill={sb.input} />
        {sb.aux && <StatusPill k={sb.aux.name || "辅助设备"} pill={sb.aux} />}
        <StatusPill k="遥操作" pill={sb.teleop} />
        <StatusPill
          k="录制"
          pill={rec}
          extra={
            rec.timer ? (
              <span className={`tnum${rec.stale ? " is-stale" : ""}`}> {elapsedText}</span>
            ) : undefined
          }
        />
        <StatusPill k="遥测" pill={sb.telemetry} />
        {boardSessions.length > 0 && (
          <>
            <span className="sb-sep" aria-hidden="true" />
            <div
              className="sb-board"
              role="group"
              aria-label="板端服务状态"
              title="screen 会话仅作重复启动保护, 不代表组件健康; 需等待录制状态就绪"
            >
              {boardSessions.map((s) => (
                <span
                  key={s.name}
                  className={`sb-pill sb-pill--board${s.alive ? " is-ok" : ""}`}
                  title={`${s.name} (${s.alive ? "运行中" : "未运行"})`}
                >
                  <span className="sb-dot" aria-hidden="true" />
                  <span className="v">{BOARD_SESSION_LABELS[s.name] ?? s.name}</span>
                </span>
              ))}
            </div>
          </>
        )}
        <span className="sb-sep" aria-hidden="true" />
        <span
          className={`sb-switch${sb.publish.on ? "" : " is-off"}`}
          title="是否向机器人发送目标, 不等于停机"
        >
          <span id="sb-publish-label">发布许可</span>
          <button
            type="button"
            className="switch"
            role="switch"
            aria-checked={sb.publish.on}
            aria-labelledby="sb-publish-label"
            aria-describedby="sb-publish-note"
            aria-keyshortcuts="E"
            disabled={sb.publish.processing}
            onClick={onTogglePublish}
          />
          <span className="sb-switch__state" aria-hidden="true">
            {sb.publish.on ? "开" : "关"}
          </span>
          <kbd aria-hidden="true">E</kbd>
          <span className="sb-switch__note" id="sb-publish-note">
            不等于停机
          </span>
        </span>
        <span className="sb-spacer" aria-hidden="true" />
        <button
          type="button"
          className="sb-pill sb-pill--nav"
          title="待回传 + 待质检 + 待补记 + 可清理"
          onClick={() => navigate("/data")}
        >
          待办 <span className="sb-count">{sb.todo}</span>
        </button>
      </div>
    </section>
  );
}
