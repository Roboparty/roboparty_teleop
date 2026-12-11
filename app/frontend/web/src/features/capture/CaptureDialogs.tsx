import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { BoardServiceView, CaptureStateView, WizardView } from "../../shared/api/generated/ws-stream";
import type { PendingConfirmDialog } from "../../shared/api/store";
import { Icon } from "../../shared/components/Icon";
import { Modal } from "../../shared/components/Modal";
import { handleRadioGroupKeyDown } from "../../shared/components/RadioKeyNav";
import { ChecklistItems } from "./ChecklistCard";

export function ConfirmModal({
  dialog,
  onConfirm,
  onCancel,
}: {
  dialog: PendingConfirmDialog | null;
  onConfirm: () => void;
  onCancel: () => void;
}): React.ReactElement | null {
  if (!dialog) return null;
  const { prompt } = dialog;
  return (
    <Modal
      open={Boolean(dialog)}
      onOpenChange={(open) => !open && onCancel()}
      role="alertdialog"
      title={prompt.title || "确认操作"}
      description={prompt.text}
      focusCloseOnOpen
      restoreOpenerFocus
      footer={
        <button type="button" className="btn btn--primary" onClick={onConfirm}>
          {prompt.confirm_label || "确认"}
        </button>
      }
    >
      <></>
    </Modal>
  );
}

export function RecheckModal({
  open,
  onClose,
  capture,
  onCommand,
  onOpenFloatPreview,
}: {
  open: boolean;
  onClose: () => void;
  capture: CaptureStateView;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
  onOpenFloatPreview: () => void;
}): React.ReactElement {
  return (
    <Modal open={open} onOpenChange={(next) => !next && onClose()} title="就绪检查 · 复查" closeLabel="关闭" wide>
      <p className="help" style={{ marginBottom: 12 }}>
        只读. 每段开始跟随前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿, 人工项不需要重做. 需要重做标定或换人时,
        用单段采集流程右上角「更多」中的重新标定 / 更换穿戴者.
      </p>
      <ChecklistItems
        checks={capture.checks}
        openId={null}
        activeId={null}
        inDialog
        onCommand={onCommand}
        onOpenFloatPreview={onOpenFloatPreview}
      />
    </Modal>
  );
}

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
  device: "pnlink" | "pico" | null | undefined;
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
        <button
          type="button"
          className="btn btn--primary"
          disabled={selected === currentWearer}
          onClick={() => {
            onClose();
            onSubmit(selected);
          }}
        >
          更换
        </button>
      }
    >
      <p className="ios-list__head" id="dlg-wearer-k">
        新的穿戴者
      </p>
      <div
        className="ios-group ios-list"
        role="radiogroup"
        aria-labelledby="dlg-wearer-k"
        onKeyDown={handleRadioGroupKeyDown}
      >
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

const DEFAULT_BOARD_PASSWORD = "robo";

export function StartBoardServicesModal({
  open,
  onClose,
  boardServices,
  onSubmit,
}: {
  open: boolean;
  onClose: () => void;
  boardServices: BoardServiceView | null;
  onSubmit: (payload: { ego: boolean; password?: string; require_password?: boolean }) => void;
}): React.ReactElement {
  const defaultEgo = boardServices?.default_ego ?? false;
  const requiresPassword = boardServices?.requires_password ?? true;
  const robotUser = boardServices?.robot_user || "robo";
  const robotHost = boardServices?.robot_host || "192.168.137.250";

  const [ego, setEgo] = useState(defaultEgo);
  const [password, setPassword] = useState(DEFAULT_BOARD_PASSWORD);
  const [error, setError] = useState("");

  useEffect(() => {
    if (open) {
      setEgo(defaultEgo);
      setPassword(DEFAULT_BOARD_PASSWORD);
      setError("");
    }
  }, [open, defaultEgo]);

  const handleSubmit = (ev?: React.FormEvent) => {
    ev?.preventDefault();
    if (requiresPassword && !password) {
      setError(`请输入板端 SSH 用户 ${robotUser} 的密码.`);
      return;
    }
    const payload: { ego: boolean; password?: string; require_password?: boolean } = { ego };
    if (requiresPassword) {
      payload.password = password;
      payload.require_password = true;
    }
    setPassword(DEFAULT_BOARD_PASSWORD);
    onClose();
    onSubmit(payload);
  };

  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          setPassword(DEFAULT_BOARD_PASSWORD);
          onClose();
        }
      }}
      title="启动板端服务"
      focusCloseOnOpen={false}
      footer={
        <button
          type="button"
          className="btn btn--primary"
          disabled={requiresPassword && !password}
          onClick={() => handleSubmit()}
        >
          启动板端服务
        </button>
      }
    >
      <form className="board-start-form" onSubmit={handleSubmit}>
        <p className="help" style={{ margin: 0 }}>
          启动前请确认机器人已物理支撑且周围无人。
        </p>

        <label className="board-start-form__field" htmlFor="dlg-board-host">
          <span className="board-start-form__label-row">
            <span>机器人 IP</span>
            <span className="board-start-form__meta">{robotUser}</span>
          </span>
          <input
            id="dlg-board-host"
            type="text"
            className="board-start-form__input board-start-form__input--readonly tnum"
            value={robotHost}
            readOnly
          />
        </label>

        {requiresPassword && (
          <label className="board-start-form__field" htmlFor="dlg-board-password">
            <span>密码</span>
            <input
              id="dlg-board-password"
              type="password"
              className="board-start-form__input"
              autoComplete="off"
              spellCheck={false}
              autoFocus
              value={password}
              placeholder={`输入 ${robotUser} 密码`}
              onChange={(ev) => {
                setPassword(ev.target.value);
                if (error) setError("");
              }}
            />
          </label>
        )}

        <label className="check board-start-form__check">
          <input type="checkbox" checked={ego} onChange={(ev) => setEgo(ev.target.checked)} />
          <span>启用 EGO 双目相机</span>
        </label>

        {ego && (
          <p className="help" style={{ margin: 0 }}>
            使用 EGO 相机时请先拔下 USB，待机器人上电启动完成后再插回，然后启动采集。
          </p>
        )}

        {error && (
          <p className="help" role="alert" style={{ color: "var(--rp-err)", margin: 0 }}>
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}

export function EndBatchWizardModal({
  wizard,
  onCommand,
}: {
  wizard: WizardView | null;
  onCommand: (cmd: string, args?: Record<string, unknown>) => Promise<{ ok: boolean }>;
}): React.ReactElement | null {
  const navigate = useNavigate();
  const [closing, setClosing] = useState(false);
  if (!wizard) return null;

  const stepState = (i: number) => {
    const done = Boolean([wizard.step1.pass, wizard.robot_supported, wizard.exited, wizard.board_closed, false][i - 1]);
    const unlocked = Boolean(
      [
        true,
        wizard.step1.pass,
        wizard.step1.pass && wizard.robot_supported,
        wizard.exited,
        wizard.exited && wizard.board_closed,
      ][i - 1],
    );
    const tone = done ? "ok" : unlocked ? "active" : "warn";
    return {
      done,
      unlocked,
      cls: `${done ? "is-done" : unlocked ? "is-current" : "is-locked"} cl-tone--${tone}`,
    };
  };

  const s1 = stepState(1);
  const s2 = stepState(2);
  const s3 = stepState(3);
  const s4 = stepState(4);
  const s5 = stepState(5);
  const sm = wizard.summary;
  const bs = wizard.board_services ?? null;
  const stoppingBoard = bs?.busy_action === "stop";
  const checkingBoard = bs?.busy_action === "check";
  const boardResult = bs?.last_result;
  const stopUnconfirmed = boardResult?.action === "stop" && boardResult.status !== "succeeded";
  const boardStopped = bs?.state === "stopped" && !bs.busy && !stopUnconfirmed;
  const showBoardCheck = !boardStopped &&
    (checkingBoard || !bs?.can_stop || stopUnconfirmed || boardResult?.action === "check");
  const showBoardResult = s4.unlocked && !bs?.busy &&
    (stopUnconfirmed || (boardResult?.action === "check" && !boardStopped));
  const closeDisabled = stoppingBoard || closing;
  const canDismiss = !wizard.exited && !wizard.exiting && !stoppingBoard;

  async function closeWizard(upload: boolean) {
    if (closeDisabled) return;
    setClosing(true);
    try {
      const result = await onCommand("wizard_close");
      if (result.ok && upload) navigate(`/data?batch=${encodeURIComponent(sm.batch)}`);
    } finally {
      setClosing(false);
    }
  }

  const dot = (i: number, done: boolean) => (
    <span className="cl-status" aria-hidden="true">
      {done ? <Icon name="check" className="ico--sm" /> : i}
    </span>
  );

  return (
    <Modal
      open={Boolean(wizard)}
      onOpenChange={(next) => {
        if (!next && canDismiss) void closeWizard(false);
      }}
      wide
      dismissible={canDismiss}
      showClose={canDismiss}
      title={
        <>
          {sm.trial ? "结束体验" : "结束批次"} <span className="tag tag--seg">{sm.batch}</span>
        </>
      }
      footer={
        wizard.exited ? (
          <>
            {s5.unlocked && (
              <button type="button" className="btn btn--primary" disabled={closeDisabled} onClick={() => void closeWizard(true)}>
                去回传本批次
              </button>
            )}
            <button type="button" className="btn btn--secondary" disabled={closeDisabled} onClick={() => void closeWizard(false)}>
              完成, 留在采集页
            </button>
          </>
        ) : undefined
      }
    >
      <p className="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
      <ol className="wz">
        <li className={`wz-step ${s1.cls}`}>
          {dot(1, s1.done)}
          <div>
            <h4>
              核对录制 <span className="tag">自动</span>
            </h4>
            <p>{wizard.step1.text}</p>
            {wizard.step1.wrap_up && (
              <button type="button" className="btn btn--primary btn--sm" onClick={() => void onCommand("wrap_up")}>
                一键收尾
              </button>
            )}
          </div>
        </li>

        <li className={`wz-step ${s2.cls}`}>
          {dot(2, s2.done)}
          <div>
            <h4>
              支撑机器人并失能 <span className="tag">人工</span>
            </h4>
            <label className="check">
              <input
                type="checkbox"
                checked={wizard.robot_supported}
                disabled={!s2.unlocked || wizard.exited}
                onChange={(ev) => void onCommand("wizard_set", { field: "robotSupported", value: ev.target.checked })}
              />
              <span>已按实机流程支撑机器人, 并用板端手柄停止推理, 失能</span>
            </label>
          </div>
        </li>

        <li className={`wz-step ${s3.cls}`}>
          {dot(3, s3.done)}
          <div>
            <h4>
              退出遥操 <span className="tag">自动执行</span>
            </h4>
            <p className="help" style={{ marginBottom: 8 }}>
              退出遥操不会停止板端录制. 前置核对已保证没有进行中的录制.
            </p>
            {wizard.exited ? (
              <p style={{ color: "var(--rp-ok)", margin: 0 }}>已退出遥操</p>
            ) : (
              <button
                type="button"
                className={`btn btn--primary btn--sm${wizard.exiting ? " is-busy" : ""}`}
                disabled={!s3.unlocked || wizard.exiting}
                onClick={() => void onCommand("exit_teleop")}
              >
                {wizard.exiting ? (
                  <>
                    <span className="spin" aria-hidden="true" />
                    退出中…
                  </>
                ) : (
                  "退出遥操"
                )}
              </button>
            )}
          </div>
        </li>

        <li className={`wz-step ${s4.cls}`}>
          {dot(4, s4.done)}
          <div>
            <h4>
              板端关闭采集服务 <span className="tag">网页停止 / 人工</span>
            </h4>
            {bs && s4.unlocked && (
              <div className="wz-board-actions">
                {stoppingBoard ? (
                  <button type="button" className="btn btn--danger btn--sm is-busy" disabled>
                    <span className="spin" aria-hidden="true" />
                    正在停止板端服务…
                  </button>
                ) : boardStopped ? (
                  <span style={{ color: "var(--rp-ok)", fontSize: 13 }}>已确认 4 个板端 screen 会话均已退出</span>
                ) : (
                  <>
                    {showBoardCheck && (
                      <button
                        type="button"
                        className={`btn btn--secondary btn--sm${checkingBoard ? " is-busy" : ""}`}
                        disabled={Boolean(bs.busy)}
                        onClick={() => void onCommand("board_services_check")}
                      >
                        {checkingBoard && <span className="spin" aria-hidden="true" />}
                        重新检查板端会话
                      </button>
                    )}
                    {bs.can_stop && (
                      <button
                        type="button"
                        className="btn btn--danger btn--sm"
                        disabled={Boolean(bs.busy)}
                        onClick={() => void onCommand("board_services_stop")}
                      >
                        停止板端服务
                      </button>
                    )}
                  </>
                )}
              </div>
            )}
            {boardResult && showBoardResult && (
              <p
                className="help"
                role={boardResult.status === "succeeded" ? "status" : "alert"}
                style={{
                  color: boardResult.status === "failed"
                    ? "var(--rp-err)"
                    : boardResult.status === "unknown" ? "var(--rp-warn)" : undefined,
                  margin: "0 0 8px",
                }}
              >
                {boardResult.label}: {boardResult.message}
                {boardResult.log_path && !boardResult.message.includes(boardResult.log_path)
                  ? ` (日志: ${boardResult.log_path})`
                  : ""}
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={wizard.board_closed}
                disabled={!s4.unlocked || stoppingBoard}
                onChange={(ev) => void onCommand("wizard_set", { field: "boardClosed", value: ev.target.checked })}
              />
              <span>板端已关闭遥操并退出采集服务</span>
            </label>
          </div>
        </li>

        <li className={`wz-step ${s5.cls}`}>
          {dot(5, s5.done)}
          <div>
            <h4>本批次摘要</h4>
            {s5.unlocked ? (
              <>
                <dl className="wz-sum">
                  {sm.task && (
                    <div>
                      <dt>任务</dt>
                      <dd>
                        {sm.task}
                        {sm.trial ? " (体验)" : ""}
                      </dd>
                    </div>
                  )}
                  <div>
                    <dt>段数</dt>
                    <dd>{sm.segments}</dd>
                  </div>
                  <div>
                    <dt>成功 / 失败 / 中断</dt>
                    <dd>
                      {sm.success} / {sm.failed} / {sm.interrupted}
                    </dd>
                  </div>
                  <div>
                    <dt>待回传</dt>
                    <dd>{sm.upload}</dd>
                  </div>
                  <div>
                    <dt>待补记</dt>
                    <dd>{sm.deferred}</dd>
                  </div>
                  <div>
                    <dt>待重采</dt>
                    <dd>{sm.redo}</dd>
                  </div>
                </dl>
              </>
            ) : (
              <p className="help">完成前面各步后显示.</p>
            )}
          </div>
        </li>
      </ol>
    </Modal>
  );
}
